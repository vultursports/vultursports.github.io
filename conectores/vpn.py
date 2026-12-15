"""VPN — Virtual Pro Network (virtualpronetwork.com).

Lee los mismos JSON públicos que carga la web de VPN al navegar (Next.js /_next/data/...).
Trae: fixture completo de la temporada, tabla de nuestro grupo y estadísticas por jugador
de cada partido jugado.
"""
from __future__ import annotations

import json
import re

from .base import ErrorConector, cliente, guardar_raw, pedir

BASE = "https://virtualpronetwork.com"
# Tops de la liga que se muestran en "Jugadores destacados" (las tarjetas no)
TOPS_VPN = {"goal": "goles", "assist": "asistencias", "clean%20sheet": "vallas", "Clean%20Sheet%20Def": "vallas_def",
            "motm": "mvp"}
EVENTOS = {"1": "goles", "2": "asistencias", "3": "vallas", "7": "vallas_def", "5": "amarillas", "6": "rojas"}


def _build_id(c, comunidad: str, team_slug: str) -> str:
    html = pedir(c, f"{BASE}/{comunidad}/teams/{team_slug}", como_json=False)
    m = re.search(r'"buildId":"([^"]+)"', html)
    if not m:
        raise ErrorConector("VPN: no encontré buildId")
    return m.group(1)


def _data(c, bid: str, ruta: str, params: str):
    return pedir(c, f"{BASE}/_next/data/{bid}/{ruta}.json?{params}")["pageProps"]


def fecha_de_ficha(c, bid: str, com: str, mid, fecha_lista: str) -> str:
    """Fecha (UTC) que publica la ficha del partido; si no se puede leer, la de la lista."""
    try:
        f = (_data(c, bid, f"{com}/matches/{mid}", f"communitySlug={com}&id={mid}")["report"]["match"] or {}).get("date")
    except (ErrorConector, KeyError, TypeError) as e:
        print(f"  aviso VPN fecha del partido {mid}:", e)
        return fecha_lista
    if not f:
        return fecha_lista
    if f.replace(".000Z", "Z") != fecha_lista.replace(".000Z", "Z"):
        print(f"  VPN partido {mid}: la lista dice {fecha_lista} y la ficha {f}; se usa la ficha")
    return f


def sincronizar(cfg: dict, cfg_club: dict, partidos_previos: dict) -> dict:
    """Devuelve {"partidos": [...], "tablas": [...]} normalizados."""
    com = cfg["comunidad"]
    tid = cfg["team_id"]
    slug = cfg["team_slug"]
    partidos, tablas, sanciones, destacados = [], [], [], []
    sin_nosotros = []   # competencias de las que VPN nos sacó (sync quita nuestros partidos sin jugar)

    with cliente() as c:
        bid = _build_id(c, com, slug)
        try:
            hist = _data(c, bid, f"{com}/teams/{slug}/seasons", f"communitySlug={com}&id={slug}&tab=seasons")["history"]
            guardar_raw("vpn", "temporadas", hist)
        except (ErrorConector, KeyError) as e:
            print("  aviso VPN temporadas:", e)
            hist = None
        competencias = competencias_actuales(cfg["competencias"], hist)

        for comp in competencias:
            ruta = f"{com}/league/{comp['league_id']}/{comp['league_slug']}/season/{comp['season_id']}/standings"
            params = (f"communitySlug={com}&id={comp['league_id']}&url={comp['league_slug']}"
                      f"&seasonId={comp['season_id']}&tab=standings")
            st = _data(c, bid, ruta, params)
            guardar_raw("vpn", f"standings_{comp['season_id']}", st)

            liga = st["league"]
            grupos = {g["tid"]: g["name"] for g in (st.get("groups") or [])}
            mi_grupo = grupos.get(tid)
            filas = [r for r in st["table"] if not grupos or grupos.get(r["tid"]) == mi_grupo]
            filas.sort(key=lambda r: r["pos"])
            # VPN publica posiciones de la tabla general; el movimiento se calcula dentro del grupo
            # El líder se muestra como "Ascenso/Campeón", igual que en la LVA (pedido del club)
            zonas_liga = {"leader": "ascenso", "playoffs": "playoff", "promotion": "ascenso", "relegation": "descenso"}
            zona_de = {}
            for z in liga.get("standingsZones") or []:
                for n in range(z.get("position_from") or 0, (z.get("position_to") or 0) + 1):
                    zona_de[n] = zonas_liga.get(z.get("outcome"), z.get("outcome"))
            # Tops que publica VPN (pestaña Estadísticas de la liga), en el orden en que los muestra
            for top, stat in TOPS_VPN.items():
                try:
                    pagina = _data(c, bid, f"{com}/league/{comp['league_id']}/{comp['league_slug']}/season/{comp['season_id']}/stats/{top}",
                                   f"{params.replace('tab=standings', 'tab=stats')}&stat={top}")
                    for n, r in enumerate((pagina.get("initialStats") or {}).get("rows", [])[:5]):
                        if (r.get("team") or {}).get("id") == tid:
                            destacados.append({
                                "liga": "vpn", "competencia": liga["name"], "stat": stat, "pos": n + 1,
                                "alias": (r.get("user") or {}).get("username", "").strip(), "valor": r.get("total"),
                                "url_origen": f"{BASE}/{com}/league/{comp['league_id']}/{comp['league_slug']}/season/{comp['season_id']}/stats/{top}",
                            })
                except ErrorConector as e:
                    print("  aviso VPN tops:", e)
            orden_ant = sorted((r for r in filas if r.get("prevPos")), key=lambda r: r["prevPos"])
            pos_ant_grupo = {r["tid"]: i + 1 for i, r in enumerate(orden_ant)}
            nombre_comp = liga["name"] + (f" ({mi_grupo.title()})" if mi_grupo else "")
            comp_id = f"vpn-{comp['season_id']}"
            url_tabla = f"{BASE}/{com}/league/{comp['league_id']}/{comp['league_slug']}/season/{comp['season_id']}/standings"

            tablas.append({
                **({"terminado": True} if comp.get("terminado") else {}),
                "id": comp_id,
                "liga": "vpn",
                "competencia": nombre_comp,
                "temporada": comp.get("temporada", ""),
                "nombres_zona": {"ascenso": "Ascenso/Campeón"},
                "logo": liga.get("logoBigUrl") or liga.get("logoUrl"),
                "url_origen": url_tabla,
                "filas": [{
                    "pos": i + 1,
                    "equipo": r["team"]["name"],
                    "escudo": r["team"].get("logoSmallUrl") or r["team"].get("logoUrl"),
                    "pj": r["gp"], "g": r["gw"], "e": r["gt"], "p": r["gl"],
                    "gf": r["gf"], "gc": r["gc"], "dg": r["gd"], "pts": r["pts"],
                    "zona": zona_de.get(i + 1),
                    "pos_fuente": i + 1, "pos_ant_fuente": pos_ant_grupo.get(r["tid"]),
                    "es_vultur": r["tid"] == tid,
                } for i, r in enumerate(filas)],
            })

            # Playoffs (pestaña "Playoffs" de la temporada): la tabla solo trae los partidos de la fase
            # regular, así que los cruces y nuestros partidos de eliminación se leen aparte.
            llaves = []
            try:
                po = _data(c, bid, ruta.replace("/standings", "/playoffs"), params.replace("tab=standings", "tab=playoffs"))
                llaves = po.get("playoffs") or []
                if llaves:
                    guardar_raw("vpn", f"playoffs_{comp['season_id']}", llaves)
            except (ErrorConector, KeyError) as e:
                print("  aviso VPN playoffs:", e)
            # La fecha de nuestros partidos sin jugar sale de la ficha de cada partido: la lista de
            # playoffs (y la tabla) de VPN puede quedar con la fecha vieja cuando la liga reprograma.
            # Pasó el 14/12/2026 con los cuartos contra Ricura (lista: 16/12, ficha: 15/12 a las 23:00)
            # y el sitio mostró el partido un día tarde. Se corrige antes de armar la llave y los partidos.
            mia_previa = next((r for r in st["table"] if r["tid"] == tid), None)
            for m in [x for x in llaves if tid in (x["team1"], x["team2"])] + (mia_previa["matches"] if mia_previa else []):
                if not m["published"] and m.get("date"):
                    m["date"] = fecha_de_ficha(c, bid, com, m["id"], m["date"])
            nombres_ronda = nombres_rondas(llaves)
            elim = eliminatoria(llaves, tid, nombres_ronda)
            if elim:
                tablas[-1]["eliminatoria"] = elim

            mia = next((r for r in st["table"] if r["tid"] == tid), None)
            if not mia:
                if len(st["table"]) >= 4:   # tabla leída bien y no figuramos: la liga nos sacó
                    sin_nosotros.append(comp_id)
                    tablas.pop()            # una tabla sin nosotros no se muestra
                continue
            nuestros_po = [m for m in llaves if tid in (m["team1"], m["team2"])]
            for m in mia["matches"] + nuestros_po:
                local = m["team1"] == tid
                rival = m["awayTeam"] if local else m["homeTeam"]
                jugado = bool(m["published"])
                pid = f"vpn-{m['id']}"
                p = {
                    "id": pid,
                    "liga": "vpn",
                    "competencia_id": comp_id,
                    "competencia": nombre_comp,
                    "jornada": nombres_ronda.get(m["round"], f"Ronda {m['round']}") if m in nuestros_po else f"Jornada {m['round']}",
                    "fecha_utc": m["date"].replace(".000Z", "Z"),
                    "local": local,
                    "rival": {"nombre": rival["name"], "escudo": rival.get("logoSmallUrl") or rival.get("logoUrl")},
                    "gf": (m["gteam1"] if local else m["gteam2"]) if jugado else None,
                    "gc": (m["gteam2"] if local else m["gteam1"]) if jugado else None,
                    "estado": ("wo" if m.get("forfeit") else "finalizado") if jugado else "programado",
                    "url_origen": f"{BASE}/{com}/matches/{m['id']}",
                    "temporada": {"clave": comp_id, "nombre": f"{liga['name']} {_corto(comp.get('temporada', ''))}".strip()},
                    "stats": [],
                }
                # Detalle por jugador: solo partidos jugados y que todavía no tenemos con stats.
                previo = partidos_previos.get(pid)
                if jugado and previo and previo.get("stats") and previo.get("gf") == p["gf"] and "formacion" in previo:
                    p["stats"], p["equipo_stats"], p["formacion"] = previo["stats"], previo.get("equipo_stats"), previo["formacion"]
                elif jugado:
                    try:
                        rep = _data(c, bid, f"{com}/matches/{m['id']}", f"communitySlug={com}&id={m['id']}")["report"]
                        lado = rep["home"] if rep["home"]["teamId"] == tid else rep["away"]
                        otro = rep["away"] if lado is rep["home"] else rep["home"]
                        p["stats"] = [_stat_jugador(j) for j in lado.get("players", [])]
                        p["equipo_stats"] = _equipo(lado, otro)
                        p["formacion"] = _formacion(lado)
                    except ErrorConector as e:
                        print("  aviso VPN detalle:", e)
                partidos.append(p)

        # Temporadas anteriores (todo el historial disponible en VPN). Las cerradas se bajan una
        # sola vez: si ya tenemos partidos guardados de esa temporada, no se vuelven a pedir.
        actuales = {f"vpn-{x['season_id']}" for x in competencias}
        # El historial del equipo lista todas las temporadas en las que estuvimos: un torneo guardado
        # con partidos por jugar que ya no figura ahí es uno del que VPN nos sacó.
        if hist and hist.get("seasons"):
            en_historial = {f"vpn-{s.get('key')}" for s in hist["seasons"]}
            sin_nosotros += sorted({p.get("competencia_id") for p in partidos_previos.values()
                                    if p.get("gf") is None and p.get("competencia_id") not in en_historial} - {None})
        if hist:
            partidos += _historial(c, bid, com, slug, tid, partidos_previos, actuales, hist)
        else:  # sin historial: se conservan los partidos guardados de otras temporadas
            partidos += [p for p in partidos_previos.values() if p.get("competencia_id") not in actuales]

        # Jugadores no habilitados para los próximos partidos (lo publica VPN en cada partido)
        for p in [x for x in partidos if x["estado"] == "programado"][:3]:
            mid = p["id"].split("-", 1)[1]
            try:
                rep = _data(c, bid, f"{com}/matches/{mid}", f"communitySlug={com}&id={mid}")["report"]
                lado = rep["home"] if rep["home"]["teamId"] == tid else rep["away"]
                for j in lado.get("ineligible") or []:
                    sanciones.append({
                        "liga": "vpn", "competencia": p["competencia"],
                        "jugador": (j.get("name") or j.get("username") or str(j)).strip() if isinstance(j, dict) else str(j),
                        "motivo": (j.get("reason") if isinstance(j, dict) else None) or "No habilitado para este partido",
                        "cumple": f"{p['jornada']} vs {p['rival']['nombre']}", "partido_id": p["id"], "vigente": True,
                    })
            except ErrorConector as e:
                print("  aviso VPN habilitados:", e)
        alineacion = _alineacion_oficial(c, bid, com, slug)
    return {"partidos": partidos, "tablas": tablas, "sanciones": sanciones, "titulos": _titulos_vpn(),
            "destacados": destacados, "alineacion": alineacion, "sin_nosotros": sin_nosotros}


RONDA_POR_CRUCES = {1: "Final", 2: "Semifinal", 4: "Cuartos de Final", 8: "Octavos de Final",
                    16: "Dieciseisavos de Final"}


def _par(m: dict) -> frozenset:
    return frozenset((m["team1"], m["team2"]))


def nombres_rondas(llaves: list) -> dict:
    """VPN numera las rondas de los playoffs (1, 2, 3...): el nombre sale de cuántos cruces tiene cada
    una (8 cruces = octavos). Ida y vuelta entre los mismos equipos cuentan como un solo cruce."""
    cruces: dict[int, set] = {}
    for m in llaves:
        cruces.setdefault(m["round"], set()).add(_par(m))
    return {r: RONDA_POR_CRUCES.get(len(c), f"Ronda {r}") for r, c in cruces.items()}


def eliminatoria(llaves: list, tid: int, nombres: dict) -> list | None:
    """Cuadro de playoffs con el mismo formato que la fase eliminatoria de la LVA: rondas en orden, cada
    una con sus cruces (uno o más partidos entre los mismos dos equipos, por la ida y vuelta). Avanza el
    equipo que aparece en la ronda siguiente (los penales no se deducen de los goles)."""
    if not llaves:
        return None
    rondas: dict[int, dict] = {}
    for m in sorted(llaves, key=lambda m: (m["round"], m["date"])):
        r = rondas.setdefault(m["round"], {"nombre": nombres.get(m["round"], f"Ronda {m['round']}"), "cruces": {}})
        c = r["cruces"].setdefault(_par(m), {"equipos": [m["homeTeam"], m["awayTeam"]], "partidos": []})
        jugado = bool(m["published"])
        a_es_local = m["homeTeam"]["id"] == c["equipos"][0]["id"]
        ga, gb = (m["gteam1"], m["gteam2"]) if a_es_local else (m["gteam2"], m["gteam1"])
        c["partidos"].append({"fecha_utc": m["date"].replace(".000Z", "Z"),
                              "ga": ga if jugado else None, "gb": gb if jugado else None})
    lista = [rondas[k] for k in sorted(rondas)]
    for i, r in enumerate(lista):
        siguientes = {e["id"] for x in lista[i + 1:] for c in x["cruces"].values() for e in c["equipos"]}
        cruces = []
        for c in r["cruces"].values():
            a, b = c["equipos"]
            avanza = "a" if a["id"] in siguientes and b["id"] not in siguientes else (
                "b" if b["id"] in siguientes and a["id"] not in siguientes else None)
            cruces.append({
                "a": {"nombre": a["name"].strip(), "escudo": a.get("logoSmallUrl") or a.get("logoUrl"), "nos": a["id"] == tid},
                "b": {"nombre": b["name"].strip(), "escudo": b.get("logoSmallUrl") or b.get("logoUrl"), "nos": b["id"] == tid},
                "partidos": c["partidos"], "avanza": avanza})
        r["cruces"] = cruces
    return lista


def _alineacion_oficial(c, bid: str, com: str, slug: str) -> dict | None:
    """"Alineación habitual" que el club carga en VPN (pestaña Plantel): formación y jugador por puesto."""
    try:
        lin = _data(c, bid, f"{com}/teams/{slug}/roster", f"communitySlug={com}&id={slug}&tab=roster")["roster"]["active"]["lineup"]
    except Exception as e:  # si VPN cambia la página, se sigue con el 11 calculado
        print("  aviso VPN alineación oficial:", e)
        return None
    jugadores = [{"alias": (x["player"].get("name") or "").strip(), "pos": x.get("positionCode"), "x": x.get("x"), "y": x.get("y")}
                 for x in lin.get("placed") or [] if x.get("player")]
    if len(jugadores) < 11 or not lin.get("formationName"):
        return None
    return {"formacion": lin["formationName"], "jugadores": jugadores,
            "url_origen": f"{BASE}/{com}/teams/{slug}?tab=squad"}


def _corto(temporada: str) -> str:
    """'Temporada 11' -> 'T11'."""
    n = "".join(ch for ch in temporada if ch.isdigit())
    return f"T{n}" if n else temporada


def competencias_actuales(config: list, hist: dict | None) -> list:
    """Temporadas de liga en curso según el historial del equipo en VPN. Así una temporada nueva o un
    ascenso/descenso se toman solos, sin cambiar la configuración. Si VPN no marca ninguna en curso
    (entre temporadas), se sigue leyendo la última que jugamos, marcada como terminada: su tabla queda
    como final (y se actualiza si VPN carga resultados atrasados) hasta que empiece la siguiente. Si el
    historial no se pudo leer, se usa la de config/ligas.yaml."""
    activas, ligas = [], []
    for s in (hist or {}).get("seasons", []):
        m = re.search(r"/league/(\d+)/([^/]+)/season/(\d+)", s.get("competitionHref") or "")
        if s.get("kind") == "league" and m:
            c = {"nombre": s.get("competitionName"), "league_id": int(m[1]), "league_slug": m[2],
                 "season_id": int(m[3]), "temporada": s.get("seasonLabel") or ""}
            ligas.append(c)
            if s.get("active"):
                activas.append(c)
    if activas:
        return activas
    if ligas:
        return [{**max(ligas, key=lambda c: c["season_id"]), "terminado": True}]
    return config


def _historial(c, bid: str, com: str, slug: str, tid: int, previos: dict, actuales: set, hist: dict) -> list:
    try:
        vitrina = _data(c, bid, f"{com}/teams/{slug}/trophies", f"communitySlug={com}&id={slug}&tab=trophies")["cabinet"]
        guardar_raw("vpn", "vitrina", vitrina)
    except ErrorConector as e:
        print("  aviso VPN vitrina:", e)
    salida = []
    for s in hist.get("seasons", []):
        comp_id = f"vpn-{s['key']}"
        if comp_id in actuales:
            continue
        ya = [p for p in previos.values() if p.get("competencia_id") == comp_id]
        if ya and not s.get("active") and all("formacion" in p for p in ya if p.get("stats")):
            salida += ya  # temporada cerrada y ya guardada
            continue
        nombre = s["competitionName"]
        temporada = {"clave": comp_id, "nombre": f"{nombre} {s.get('seasonShort', '')}".strip()}
        pagina, items = 1, []
        while True:
            m = _data(c, bid, f"{com}/teams/{slug}/matches",
                      f"communitySlug={com}&id={slug}&tab=matches&view=results&comp={s['key']}&page={pagina}")["matches"]
            items += m.get("items", [])
            if not m.get("hasMore") or pagina > 10:
                break
            pagina += 1
        for it in items:
            if it.get("status") != "played":
                continue
            pid = f"vpn-{it['id']}"
            if pid in previos and previos[pid].get("stats") and "formacion" in previos[pid]:
                salida.append(previos[pid])
                continue
            try:
                rep = _data(c, bid, f"{com}/matches/{it['id']}", f"communitySlug={com}&id={it['id']}")["report"]
            except ErrorConector as e:
                print("  aviso VPN historial:", e)
                continue
            local = rep["home"]["teamId"] == tid
            lado, otro = (rep["home"], rep["away"]) if local else (rep["away"], rep["home"])
            sc = rep["match"].get("score") or {}
            gf, gc = (sc.get("home"), sc.get("away")) if local else (sc.get("away"), sc.get("home"))
            salida.append({
                "id": pid, "liga": "vpn", "competencia_id": comp_id, "competencia": nombre,
                "jornada": it.get("roundLabel") or f"Jornada {rep['match'].get('round')}",
                "fecha_utc": rep["match"]["date"].replace(".000Z", "Z"),
                "local": local,
                "rival": {"nombre": otro["team"]["name"], "escudo": otro["team"].get("logoUrl")},
                "gf": gf, "gc": gc,
                "estado": "wo" if rep["match"].get("forfeit") else "finalizado",
                "url_origen": f"{BASE}/{com}/matches/{it['id']}",
                "temporada": temporada,
                "stats": [_stat_jugador(j) for j in lado.get("players", [])],
                "equipo_stats": _equipo(lado, otro),
                "formacion": _formacion(lado),
            })
    return salida


def _titulos_vpn() -> list:
    """Títulos de la vitrina oficial de VPN (se leen del archivo guardado al sincronizar)."""
    from .base import RAW
    f = RAW / "vpn" / "vitrina.json"
    if not f.exists():
        return []
    v = json.loads(f.read_text(encoding="utf-8"))
    return [{"liga": "vpn", "nombre": t.get("name") or t.get("competitionName") or t.get("label") or "Título",
             "fecha": (t.get("date") or t.get("spanLabel") or ""), "fuente": f"{BASE}/uy/teams/vultur-sports/trophies"}
            for t in (v.get("titles") or [])]


def _formacion(lado: dict) -> str | None:
    """Nombre de la formación que publica VPN para ese partido (por ejemplo "4-3-1-2")."""
    return ((lado.get("report") or {}).get("formation") or {}).get("name")


def _equipo(lado: dict, otro: dict) -> dict | None:
    """Estadísticas del partido por equipo (las publica VPN desde EA)."""
    def conv(e):
        if not e:
            return None
        return {"tiros": e.get("shots"), "pases": e.get("passesMade"), "pases_int": e.get("passAttempts"),
                "entradas": e.get("tacklesMade"), "entradas_int": e.get("tackleAttempts"),
                "atajadas": e.get("saves"), "nota": e.get("averageRating")}
    a, b = conv(lado.get("eaTotals")), conv(otro.get("eaTotals"))
    return {"nosotros": a, "rival": b} if (a or b) else None


def _stat_jugador(j: dict) -> dict:
    s = {v: 0 for v in EVENTOS.values()}
    for k, n in (j.get("stats") or {}).items():
        if k in EVENTOS:
            s[EVENTOS[k]] += n
    ea = j.get("ea") or {}
    pos = j.get("position") or {}
    return {
        "alias": (j.get("name") or "").strip(),
        "alias_id": str(j.get("userId")),
        "posicion": pos.get("code"),
        "goles": s["goles"],
        "asistencias": s["asistencias"],
        "mvp": bool(j.get("motm")),
        "rating": ea.get("rating"),
        "amarillas": s["amarillas"],
        "rojas": s["rojas"],
        "valla_invicta": bool(s["vallas"] or s["vallas_def"]),
    }


if __name__ == "__main__":  # prueba rápida: python -m conectores.vpn
    import yaml
    from .base import RAIZ
    cfg = yaml.safe_load((RAIZ / "config" / "ligas.yaml").read_text(encoding="utf-8"))
    out = sincronizar(cfg["ligas"]["vpn"], cfg["club"], {})
    print(json.dumps(out["tablas"][0]["filas"][:3], ensure_ascii=False, indent=1))
    print(len(out["partidos"]), "partidos")
