"""LVA — Liga Virtual Argentina (ligavirtualargentina.com).

Abre las páginas públicas de la LVA con un navegador automático (Playwright), igual que un
visitante, y lee los datos que esas páginas reciben para mostrarse: fixture, tabla y
estadísticas por jugador. No usa claves ni accesos propios.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import json
import re

from .base import RAW, guardar_raw

SITIO = "https://ligavirtualargentina.com"
ESTADOS = {"approved": "finalizado", "live": "en_vivo", "scheduled": "programado"}
# Tope de seguridad: días desde nuestro último partido en que un torneo terminado se sigue leyendo
# si alguno de sus partidos nunca llega a aprobarse (lo normal es que se deje antes, al estar completo)
DIAS_RELEER_FIN = 30
LEER_TABLAS = """() => [...document.querySelectorAll('table')].map(t =>
    [...t.querySelectorAll('tbody tr')].map(tr => ({
        celdas: [...tr.querySelectorAll('td')].map(td => td.innerText.trim()),
        escudo: tr.querySelector('img') ? tr.querySelector('img').src : null,
        clase: tr.querySelector('td') ? tr.querySelector('td').className : ''
    })))"""


def _torneo_de(url: str) -> str | None:
    v = parse_qs(urlparse(url).query).get("tournament_id", [""])[0]
    return v[3:] if v.startswith("eq.") else None


def ir(pg, url: str) -> None:
    """La web de la LVA a veces tarda en cargar (~7% de las actualizaciones fallaban por un timeout
    de 30 s): se espera más y se reintenta una vez antes de darla por caída."""
    try:
        pg.goto(url, wait_until="networkidle", timeout=60000)
    except Exception:
        pg.wait_for_timeout(5000)
        pg.goto(url, wait_until="networkidle", timeout=60000)


def sincronizar(cfg: dict, cfg_club: dict, partidos_previos: dict) -> dict:
    from playwright.sync_api import sync_playwright

    nombre_club = cfg_club["nombre"].lower()
    respuestas: list[tuple[str, object]] = []
    base_datos: dict = {}  # dirección y claves públicas de la base de la LVA, para pedir lo que la página no trae

    def capturar(r):
        if "/rest/v1/" in r.url and not base_datos:
            h = r.request.headers
            if h.get("apikey"):
                base_datos.update(url=r.url.split("/rest/v1/")[0], apikey=h["apikey"],
                                  authorization=h.get("authorization") or f"Bearer {h['apikey']}")
        if "/rest/v1/" in r.url and r.request.method == "GET" and r.ok:
            try:
                respuestas.append((r.url, r.json()))
            except Exception:  # respuestas HEAD/vacías
                pass

    partidos, tablas = [], []
    with sync_playwright() as p:
        nav = p.chromium.launch()
        pg = nav.new_page(locale="es-AR", timezone_id="America/Argentina/Buenos_Aires")
        pg.on("response", capturar)

        # 1) Fixture: un pedido por torneo
        ir(pg, f"{SITIO}/fixture")
        torneos = pg.eval_on_selector_all("select option", "os => os.map(o => [o.value, o.text.trim()])")
        for val, _ in torneos:
            pg.select_option("select", val)
            pg.wait_for_timeout(2000)
        fixture = {}
        for url, datos in respuestas:
            t = _torneo_de(url)
            if "/matches?" in url and t and isinstance(datos, list):
                fixture[t] = datos

        # Torneos terminados ("Ver Finalizados"): cada uno se revisa y queda anotado. Los nuestros se
        # siguen leyendo (partidos y tabla) hasta que todos los partidos del torneo, de todos los
        # equipos, estén aprobados por la LVA: ahí la tabla final ya es la definitiva y se deja de
        # consultar. Por si algún partido queda trabado sin aprobar, se deja de leer igual pasados
        # DIAS_RELEER_FIN días de nuestro último partido.
        archivo_fin = RAW / "lva" / "finalizados.json"
        revisados = json.loads(archivo_fin.read_text(encoding="utf-8")) if archivo_fin.exists() else {}
        activos = {t for t, _ in torneos}
        limite_fin = (datetime.now(timezone.utc) - timedelta(days=DIAS_RELEER_FIN)).strftime("%Y-%m-%dT%H:%M:%SZ")
        releer = {t for t, v in revisados.items() if v.get("con_vultur") and not v.get("completo") and t not in activos
                  and any(p.get("competencia_id") == f"lva-{t[:8]}" and p["fecha_utc"] >= limite_fin
                          for p in partidos_previos.values())}
        nuevos_fin = []
        try:
            pg.click("text=Ver Finalizados")
            pg.wait_for_timeout(2500)
            for val, nom in pg.eval_on_selector_all("select option", "os => os.map(o => [o.value, o.text.trim()])"):
                if val not in activos and (val not in revisados or val in releer):
                    pg.select_option("select", val)
                    pg.wait_for_timeout(2000)
                    nuevos_fin.append((val, nom))
        except Exception as e:
            print("  aviso LVA finalizados:", e)
        for url, datos in respuestas:
            t = _torneo_de(url)
            if "/matches?" in url and t and isinstance(datos, list):
                fixture[t] = datos

        mios = {}
        for tid, nombre in torneos + nuevos_fin:
            ms = [m for m in fixture.get(tid, [])
                  if nombre_club in (m["home_team"]["name"] + " " + m["away_team"]["name"]).lower()]
            if ms:
                mios[tid] = (nombre, ms)
        guardar_raw("lva", "fixture", {t: fixture.get(t) for t, _ in torneos})
        # Torneos en juego cuyo fixture se leyó entero y ya no nos incluye: la liga nos sacó (15/12/2026:
        # la LVA rearmó la Copa Último Tango con otros equipos en nuestro grupo). Con pocos partidos
        # leídos no se concluye nada (a veces la respuesta llega vacía).
        sin_nosotros = [f"lva-{t[:8]}" for t, _ in torneos if t not in mios and len(fixture.get(t) or []) >= 6]
        if not mios:
            # Sin torneos nuestros en juego (entre torneos): se conservan los partidos ya guardados
            nav.close()
            _anotar_finalizados(archivo_fin, revisados, nuevos_fin, mios)
            return {"partidos": list(partidos_previos.values()), "tablas": [], "sin_nosotros": sin_nosotros}

        team_id = next(m["home_team"]["id"] if nombre_club in m["home_team"]["name"].lower() else m["away_team"]["id"]
                       for _, ms in mios.values() for m in ms)

        # 2) Tablas (se leen de la tabla que muestra la página)
        ir(pg, f"{SITIO}/tabla-posiciones")
        for tid, (nombre, _) in [(t, v) for t, v in mios.items() if t in activos]:
            pg.select_option("select", tid)
            pg.wait_for_timeout(2500)
            filas = pg.evaluate(LEER_TABLAS)
            # Leyenda que publica la LVA debajo de la tabla ("REFERENCIAS: Ascenso/Campeón · Descenso")
            texto = pg.inner_text("main")
            refs = texto.split("REFERENCIAS:", 1)[1].strip().split("\n")[:4] if "REFERENCIAS:" in texto else []
            tabla = next((t for t in filas if any(nombre_club in " ".join(r["celdas"]).lower() for r in t)), None)
            if tabla:
                tablas.append({**_tabla(tid, nombre, tabla, nombre_club, refs),
                               "eliminatoria": eliminatoria(fixture.get(tid), nombre_club)})
        # Tablas de los torneos nuestros que terminaron hace poco (se marcan como terminadas: solo
        # actualizan una tabla final que todavía se muestra, nunca vuelven a aparecer solas). Si el
        # torneo ya está completo y su tabla se leyó bien, queda anotado y no se consulta más.
        fin_tabla = [t for t in mios if t not in activos]
        completos = set()
        if fin_tabla:
            try:
                pg.click("text=Ver Finalizados")
                pg.wait_for_timeout(2500)
                for tid in fin_tabla:
                    pg.select_option("select", tid)
                    pg.wait_for_timeout(2500)
                    filas = pg.evaluate(LEER_TABLAS)
                    texto = pg.inner_text("main")
                    refs = texto.split("REFERENCIAS:", 1)[1].strip().split("\n")[:4] if "REFERENCIAS:" in texto else []
                    tabla = next((t for t in filas if any(nombre_club in " ".join(r["celdas"]).lower() for r in t)), None)
                    if tabla:
                        tablas.append({**_tabla(tid, mios[tid][0], tabla, nombre_club, refs), "terminado": True,
                                       "eliminatoria": eliminatoria(fixture.get(tid), nombre_club)})
                        if _completo(fixture.get(tid)):
                            completos.add(tid)
            except Exception as e:
                print("  aviso LVA tablas finalizadas:", e)

        # 3) Estadísticas por jugador (la página carga las de todos los partidos del torneo)
        respuestas.clear()
        ir(pg, f"{SITIO}/estadisticas")
        destacados = []
        for tid in [t for t in mios if t in activos]:
            try:
                pg.select_option("select", tid)
                texto = _esperar_estable(pg, respuestas)
                destacados += _tops(texto, _nombre_torneo(mios[tid][0]), nombre_club)
            except Exception as e:
                print("  aviso LVA tops:", e)
        fin_con_vultur = [t for t in mios if t not in activos]
        if fin_con_vultur:
            try:
                pg.click("text=Ver Finalizados")
                pg.wait_for_timeout(2500)
                for tid in fin_con_vultur:
                    pg.select_option("select", tid)
                    _esperar_estable(pg, respuestas)
            except Exception as e:
                print("  aviso LVA estadísticas finalizados:", e)
        # Partidos recientes con resultado pero sin estadísticas en /estadisticas (por ejemplo, "en disputa"
        # porque el rival no cargó las suyas): se abre su "Ver detalles" en el fixture, que ya muestra las nuestras.
        con_stats = {s.get("match_id") for url, datos in respuestas
                     if "/player_match_stats?" in url and isinstance(datos, list) for s in datos if s.get("team_id") == team_id}
        hace_2_semanas = datetime.now(timezone.utc) - timedelta(days=14)
        faltan = [(tid, m) for tid, (_, ms) in mios.items() if tid in activos for m in ms
                  if m["status"] in ("approved", "pending_approval") and m.get("home_goals") is not None
                  and m["id"] not in con_stats
                  and hace_2_semanas < datetime.fromisoformat(m["match_date"]) < datetime.now(timezone.utc)]
        for tid, m in faltan:
            try:
                _abrir_detalle(pg, tid, m, fixture.get(tid) or [])
                _esperar_estable(pg, respuestas, maximo=15)
            except Exception as e:
                print("  aviso LVA detalle:", m["home_team"]["name"], "-", m["away_team"]["name"], e)
        stats_por_partido: dict[str, list] = {}
        for url, datos in respuestas:
            if "/player_match_stats?" in url and isinstance(datos, list):
                for s in datos:
                    if s.get("team_id") == team_id:
                        stats_por_partido.setdefault(s["match_id"], []).append(s)
        # Sanciones publicadas por la LVA (páginas públicas de estadísticas y de sanciones)
        ir(pg, f"{SITIO}/equipos")  # carga todos los torneos con su campeón
        pg.wait_for_timeout(1500)
        ir(pg, f"{SITIO}/sanciones")
        pg.wait_for_timeout(2500)
        sanciones_raw = {}
        for url, datos in respuestas:
            if "/sanctions?" in url and isinstance(datos, list):
                for x in datos:
                    sanciones_raw[x.get("id") or len(sanciones_raw)] = x
        guardar_raw("lva", "sanciones", list(sanciones_raw.values()))
        # Jugadores sin cuenta en la LVA: /estadisticas no trae el nombre que les cargó la liga
        # (custom_name). Se pide aparte, también para partidos ya guardados que quedaron sin nombre.
        ids = {mid for mid, ss in stats_por_partido.items() if any(not s.get("player_id") for s in ss)}
        ids |= {p["id"][4:] for p in partidos_previos.values() if p.get("liga") == "lva"
                and any(not s.get("alias") and s.get("alias_id") == "None" for s in p.get("stats") or [])}
        sin_cuenta = _pedir_sin_cuenta(pg, base_datos, team_id, ids)
        reportes = _pedir_reportes(pg, base_datos, [m["id"] for tid, (_, ms) in mios.items() if tid in activos for m in ms
                                                    if m["status"] == "approved"])
        nav.close()

    for tid, (nombre, ms) in mios.items():
        comp_id = f"lva-{tid[:8]}"
        for i, m in enumerate(sorted(ms, key=lambda m: m["match_date"])):
            local = m["home_team"]["id"] == team_id
            rival = m["away_team"] if local else m["home_team"]
            estado = ESTADOS.get(m["status"], "programado")
            # Resultado cargado pero aún sin aprobar por la LVA: se muestra igual (si cambia, se actualiza)
            if m["status"] == "pending_approval" and m.get("home_goals") is not None and m.get("away_goals") is not None:
                estado = "finalizado"
            # La LVA aprueba por adelantado los partidos de un equipo dado de baja: W.O.
            fecha = datetime.fromisoformat(m["match_date"])
            previo = partidos_previos.get(f"lva-{m['id']}") or {}
            vistos = {}
            for n, s in enumerate(stats_por_partido.get(m["id"], [])):
                # sin duplicados por jugador; los registros sin cuenta en la LVA se conservan todos
                vistos[s.get("player_id") or f"sin-jugador-{n}"] = _stat(s)
            if estado == "finalizado" and (fecha > datetime.now(timezone.utc) or previo.get("estado") == "wo"
                                           or (not vistos and es_wo(m, reportes, ms))):
                estado = "wo"
            jugado = estado in ("finalizado", "wo")
            _poner_nombres(list(vistos.values()), m["id"], sin_cuenta)
            partidos.append({
                "id": f"lva-{m['id']}",
                "liga": "lva",
                "competencia_id": comp_id,
                "competencia": _nombre_torneo(nombre),
                "jornada": (m.get("stage") or f"Fecha {i + 1}").strip(),
                "fecha_utc": m["match_date"].replace("+00:00", "Z"),
                "local": local,
                "rival": {"nombre": rival["name"].strip(), "escudo": rival.get("logo_url")},
                "gf": (m["home_goals"] if local else m["away_goals"]) if jugado else None,
                "gc": (m["away_goals"] if local else m["home_goals"]) if jugado else None,
                "estado": estado,
                "url_origen": f"{SITIO}/fixture",
                "temporada": {"clave": comp_id, "nombre": _nombre_torneo(nombre)},
                "stats": list(vistos.values()),
            })
    _anotar_finalizados(archivo_fin, revisados, nuevos_fin, mios, completos)
    ya = {p["id"] for p in partidos}
    claves_fin = {f"lva-{t[:8]}" for t, v in revisados.items() if v.get("con_vultur")}
    partidos += [p for p in partidos_previos.values() if p.get("competencia_id") in claves_fin and p["id"] not in ya]
    for p in partidos:
        if p["id"] not in ya:
            _poner_nombres(p.get("stats") or [], p["id"][4:], sin_cuenta)
    # Títulos: torneos donde la LVA marca a Vultur como campeón
    todos_torneos = {}
    for url, datos in respuestas:
        if "/tournaments?" in url and isinstance(datos, list):
            for t in datos:
                todos_torneos.setdefault(t.get("id"), {}).update({k: v for k, v in t.items() if v is not None})
    titulos = [{"liga": "lva", "nombre": _nombre_torneo(t.get("name", "")), "fecha": (t.get("created_at") or "")[:10],
                "fuente": f"{SITIO}/equipos"}
               for t in todos_torneos.values() if t.get("champion_id") == team_id]
    nombres_torneo = {tid: _nombre_torneo(n) for tid, n in torneos}
    sanciones = [{
        "liga": "lva",
        "competencia": nombres_torneo.get(x.get("tournament_id"), ""),
        "jugador": ((x.get("player") or {}).get("game_user") or (x.get("player") or {}).get("name") or "").strip(),
        "motivo": x.get("reason") or x.get("sanction_type"),
        "fechas": x.get("matches_count"),
        "cumple": x.get("match_to_serve_stage"),
        "vigente": x.get("status") != "served",
    } for x in sanciones_raw.values() if x.get("team_id") == team_id]
    return {"partidos": partidos, "tablas": tablas, "sanciones": sanciones, "titulos": titulos, "destacados": destacados,
            "sin_nosotros": sin_nosotros}


def ronda_fixture(stage: str) -> str:
    """Título de la página del fixture donde está un partido: la LVA junta los grupos en una sola
    fecha ("Fecha 4 (Gr. D)" está en "FECHA 4") y las llaves van con su nombre ("OCTAVOS DE FINAL")."""
    return re.sub(r"\s*\(Gr\.?[^)]*\)", "", stage or "").strip().upper()


def orden_fixture(matches: list) -> list:
    """Títulos de las páginas del fixture en el orden en que se recorren con las flechas (por fecha)."""
    orden = []
    for x in sorted(matches, key=lambda x: x["match_date"]):
        r = ronda_fixture(x.get("stage"))
        if r not in orden:
            orden.append(r)
    return orden


def _abrir_detalle(pg, tid: str, m: dict, matches: list) -> None:
    """Abre en el fixture el "Ver detalles" de un partido: va a su fecha (o ronda de la fase
    eliminatoria) con las flechas y toca el botón de la tarjeta que tiene a los dos equipos."""
    ir(pg, f"{SITIO}/fixture")
    pg.select_option("select", tid)
    pg.wait_for_timeout(2500)
    orden = orden_fixture(matches)
    meta = ronda_fixture(m.get("stage"))
    for _ in range(40):
        actual = pg.locator("main h2").first.inner_text().strip().upper()
        if actual == meta:
            break
        if actual not in orden or meta not in orden:
            raise RuntimeError(f"no se encontró la fecha {meta!r} en el fixture (la página muestra {actual!r})")
        flecha = "chevron-right" if orden.index(actual) < orden.index(meta) else "chevron-left"
        pg.locator(f"main button:has(svg.lucide-{flecha})").first.click()
        pg.wait_for_timeout(1200)
    local, visita = m["home_team"]["name"].strip(), m["away_team"]["name"].strip()
    botones = pg.locator("text=Ver detalles")
    for k in range(botones.count()):
        tarjeta = botones.nth(k).locator(f"xpath=ancestor::*[contains(., \"{local}\") and contains(., \"{visita}\")][1]")
        if tarjeta.count() and len(tarjeta.first.inner_text()) < 200:
            botones.nth(k).click()
            return
    raise RuntimeError("no se encontró la tarjeta del partido")


def _esperar_estable(pg, respuestas: list, maximo: int = 40) -> str:
    """Después de elegir un torneo, la LVA manda las estadísticas y los tops en varias tandas (y en
    los servidores de GitHub tardan más). Se espera a que el texto de la página y la cantidad de
    respuestas no cambien durante 3 segundos seguidos (como máximo `maximo` segundos)."""
    pg.wait_for_timeout(2500)
    previo, quietos = None, 0
    for _ in range(maximo):
        actual = (pg.inner_text("main"), len(respuestas))
        quietos = quietos + 1 if actual == previo else 0
        if quietos >= 3 and "PJ" in actual[0]:
            break
        previo = actual
        pg.wait_for_timeout(1000)
    return pg.inner_text("main")


def _nombre_torneo(n: str) -> str:
    return n.replace("DiV", "Div").strip()


def _num(x: str) -> int:
    try:
        return int(x.replace("+", "").strip())
    except ValueError:
        return 0


def _completo(partidos_torneo: list | None) -> bool:
    """Todos los partidos del torneo (de todos los equipos) aprobados oficialmente por la LVA."""
    return bool(partidos_torneo) and all(m.get("status") == "approved" for m in partidos_torneo)


def _anotar_finalizados(archivo, revisados: dict, nuevos_fin: list, mios: dict, completos: set = frozenset()) -> None:
    # Un torneo nuestro que se vuelve a leer sigue siendo nuestro aunque esta vez su fixture no cargue.
    # "completo": ya se leyó su tabla definitiva (todos los partidos aprobados); no se vuelve a consultar.
    for tid, nom in nuevos_fin:
        revisados[tid] = {"nombre": nom, "con_vultur": tid in mios or bool((revisados.get(tid) or {}).get("con_vultur")),
                          "completo": tid in completos}
    archivo.parent.mkdir(parents=True, exist_ok=True)
    archivo.write_text(json.dumps(revisados, ensure_ascii=False, indent=1), encoding="utf-8")


def _tabla(tid: str, nombre: str, filas: list, nombre_club: str, refs: list | None = None) -> dict:
    # Zonas: la LVA pinta el número de puesto de verde (asciende / clasifica) o de rojo (desciende)
    refs = [r.strip() for r in (refs or []) if r.strip()]
    verde = next((r for r in refs if not r.lower().startswith("descen")), "")
    zona_verde = "clasifica" if verde.lower().startswith("clasific") else "ascenso"
    nombres = {zona_verde: verde or zona_verde.title()}
    if any(r.lower().startswith("descen") for r in refs):
        nombres["descenso"] = next(r for r in refs if r.lower().startswith("descen"))
    out = []
    for r in filas:
        c = r["celdas"]
        if len(c) < 10:
            continue
        # Columnas de la LVA: Pos, Equipo, PJ, G, E, P, GF, GC, DG, Pts
        out.append({
            "pos": _num(c[0]) or len(out) + 1,
            "equipo": c[1].strip(),
            "escudo": r["escudo"],
            "pj": _num(c[2]), "g": _num(c[3]), "e": _num(c[4]), "p": _num(c[5]),
            "gf": _num(c[6]), "gc": _num(c[7]), "dg": _num(c[8]), "pts": _num(c[9]),
            "zona": zona_verde if "green" in (r.get("clase") or "") else ("descenso" if "red" in (r.get("clase") or "") else None),
            "es_vultur": nombre_club in c[1].lower(),
        })
    return {
        "id": f"lva-{tid[:8]}",
        "liga": "lva",
        "competencia": _nombre_torneo(nombre),
        "temporada": "",
        "logo": None,
        "url_origen": f"{SITIO}/tabla-posiciones",
        "nombres_zona": nombres,
        "filas": out,
    }


def eliminatoria(matches: list | None, nombre_club: str) -> list | None:
    """Fase eliminatoria de un torneo (copas con grupos y después llaves, como Gloria Eterna), tal como
    la publica la LVA en el fixture: los partidos cuya fecha no es "Fecha N" ("Octavos de Final",
    "Cuartos de Final", "Semifinal", "Final"...). Devuelve las rondas en orden, cada una con sus cruces
    (uno o más partidos entre los mismos dos equipos, por si hay ida y vuelta).
    Quién avanza no se calcula con los goles (la LVA no publica penales): avanza el equipo que aparece
    en la ronda siguiente."""
    llaves = [m for m in matches or [] if m.get("stage") and not re.match(r"\s*fecha\s*\d", m["stage"], re.I)]
    if not llaves:
        return None
    rondas: dict[str, dict] = {}
    for m in sorted(llaves, key=lambda m: m["match_date"]):
        r = rondas.setdefault(m["stage"].strip(), {"nombre": m["stage"].strip(), "cruces": {}})
        ids = frozenset((m["home_team"]["id"], m["away_team"]["id"]))
        c = r["cruces"].setdefault(ids, {"equipos": [m["home_team"], m["away_team"]], "partidos": []})
        jugado = m["status"] in ("approved", "pending_approval") and m.get("home_goals") is not None
        a_es_local = m["home_team"]["id"] == c["equipos"][0]["id"]
        ga, gb = (m["home_goals"], m["away_goals"]) if a_es_local else (m["away_goals"], m["home_goals"])
        c["partidos"].append({"fecha_utc": m["match_date"].replace("+00:00", "Z"),
                              "ga": ga if jugado else None, "gb": gb if jugado else None})
    lista = list(rondas.values())
    for i, r in enumerate(lista):
        siguientes = {e["id"] for x in lista[i + 1:] for c in x["cruces"].values() for e in c["equipos"]}
        cruces = []
        for c in r["cruces"].values():
            a, b = c["equipos"]
            avanza = "a" if a["id"] in siguientes and b["id"] not in siguientes else (
                "b" if b["id"] in siguientes and a["id"] not in siguientes else None)
            cruces.append({
                "a": {"nombre": a["name"].strip(), "escudo": a.get("logo_url"), "nos": nombre_club in a["name"].lower()},
                "b": {"nombre": b["name"].strip(), "escudo": b.get("logo_url"), "nos": nombre_club in b["name"].lower()},
                "partidos": c["partidos"], "avanza": avanza})
        r["cruces"] = cruces
    return lista


TOPS_LVA = {"GOLEADORES": "goles", "ASISTENCIAS": "asistencias", "MEJOR VALORACIÓN": "nota",
            "VALLAS INVICTAS": "vallas", "MVPS": "mvp"}


def _tops(texto: str, competencia: str, nombre_club: str) -> list:
    """Lee los tops tal como los muestra la página (puesto, bandera, jugador, club, valor, PJ)."""
    lineas = [x.strip() for x in texto.split("\n") if x.strip()]
    out, stat, i = [], None, 0
    while i < len(lineas):
        x = lineas[i]
        if x.upper() in TOPS_LVA or x.upper() == "DISCIPLINA":
            stat = TOPS_LVA.get(x.upper()); i += 1; continue
        if stat and x.isdigit() and i + 4 < len(lineas) and lineas[i + 5:i + 6] and lineas[i + 5].endswith("PJ"):
            pos, alias, club, valor = int(x), lineas[i + 2], lineas[i + 3], lineas[i + 4]
            if pos <= 5 and nombre_club in club.lower():
                out.append({"liga": "lva", "competencia": competencia, "stat": stat, "pos": pos, "alias": alias,
                            "valor": valor, "url_origen": f"{SITIO}/estadisticas"})
            i += 6; continue
        i += 1
    return out


def _pedir_sin_cuenta(pg, base_datos: dict, team_id: str, ids: set) -> dict:
    """match_id -> registros nuestros sin cuenta en la LVA, con el nombre que cargó la liga."""
    out: dict[str, list] = {}
    ids = sorted(ids)
    if not ids or not base_datos:
        return out
    cab = {"apikey": base_datos["apikey"], "authorization": base_datos["authorization"]}
    for i in range(0, len(ids), 40):
        url = (f"{base_datos['url']}/rest/v1/player_match_stats?select=match_id,custom_name,position_played,rating,is_bot"
               f"&team_id=eq.{team_id}&player_id=is.null&match_id=in.({','.join(ids[i:i + 40])})")
        try:
            r = pg.request.get(url, headers=cab)
            for x in r.json() if r.ok else []:
                out.setdefault(x["match_id"], []).append(x)
        except Exception as e:
            print("  aviso LVA jugadores sin cuenta:", e)
    return out


def _pedir_reportes(pg, base_datos: dict, ids: list) -> dict:
    """match_id -> reporte y pruebas (video o transmisión) que cargaron los equipos en la LVA.
    Si no se pueden pedir, queda vacío y no se marca ningún W.O."""
    out: dict[str, dict] = {}
    ids = sorted(set(ids))
    if not ids or not base_datos:
        return out
    cab = {"apikey": base_datos["apikey"], "authorization": base_datos["authorization"]}
    for i in range(0, len(ids), 40):
        url = (f"{base_datos['url']}/rest/v1/matches?select=id,report_data,home_proof_url,away_proof_url"
               f"&id=in.({','.join(ids[i:i + 40])})")
        try:
            r = pg.request.get(url, headers=cab)
            for x in r.json() if r.ok else []:
                out[x["id"]] = x
        except Exception as e:
            print("  aviso LVA reportes:", e)
    return out


def _con_pruebas(x: dict | None) -> bool:
    return bool(x and (x.get("report_data") or (x.get("home_proof_url") or "").strip()
                       or (x.get("away_proof_url") or "").strip()))


def es_wo(m: dict, reportes: dict, ms: list) -> bool:
    """W.O. que la LVA carga como un resultado más (Los Andes FC, 04/12/2026): aprobado 1-0 (o 0-1)
    sin reporte, sin pruebas de ningún equipo y sin estadísticas de jugadores (esto último lo
    verifica quien llama). Cada partido jugado tiene al menos una prueba (video o transmisión); por
    eso solo se aplica en torneos donde nuestros otros partidos tienen reporte o pruebas (los torneos
    viejos no las tenían y no se puede saber)."""
    if m["status"] != "approved" or m["id"] not in reportes or _con_pruebas(reportes[m["id"]]):
        return False
    goles = sorted((m.get("home_goals") or 0, m.get("away_goals") or 0))
    if goles[0] != 0 or goles[1] == 0:   # 0-0, 1-1, etc.: no es un W.O.
        return False
    return any(_con_pruebas(reportes.get(x["id"])) for x in ms if x["id"] != m["id"])


def _poner_nombres(stats: list, match_id: str, sin_cuenta: dict) -> None:
    """Completa el nombre de los registros sin cuenta (misma posición y nota; si hay uno solo, ese)."""
    libres = [x for x in sin_cuenta.get(match_id, []) if (x.get("custom_name") or "").strip()]
    for s in stats:
        if s.get("alias") or s.get("alias_id") != "None" or not libres:
            continue
        x = next((x for x in libres if x.get("position_played") == s.get("posicion") and x.get("rating") == s.get("rating")),
                 libres[0] if len(libres) == 1 else None)
        if x:
            s["alias"] = x["custom_name"].strip()
            if x.get("is_bot"):
                s["bot"] = True  # se muestra en el partido, pero no cuenta como jugador del plantel
            libres.remove(x)


def _stat(s: dict) -> dict:
    jug = s.get("player") or {}
    extra = {"bot": True} if s.get("is_bot") else {}
    return {**extra,
        # un jugador sin cuenta en la LVA viene sin "player" y con el nombre cargado a mano en custom_name
        "alias": (jug.get("game_user") or jug.get("name") or s.get("custom_name") or "").strip(),
        "alias_id": str(s.get("player_id")),
        "posicion": s.get("position_played") or jug.get("position"),
        "goles": s.get("goals") or 0,
        "asistencias": s.get("assists") or 0,
        "mvp": bool(s.get("is_mvp")),
        "rating": s.get("rating"),
        "amarillas": s.get("yellow_cards") or 0,
        "rojas": s.get("red_cards") or 0,
        "valla_invicta": False,
    }
