"""Baja los datos públicos de cada liga activa y los guarda normalizados en datos/.

Uso:  python sync.py
Si una liga falla, se conservan sus datos anteriores y el error queda en datos/estado.json.
"""
from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path

import yaml

from conectores import ea, lva, vpn, vpug
from conectores.base import ahora_iso

RAIZ = Path(__file__).resolve().parent
DATOS = RAIZ / "datos"
CONECTORES = {"lva": lva, "vpn": vpn, "vpug": vpug}


def leer(nombre, defecto):
    f = DATOS / nombre
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else defecto


def escribir(nombre, datos):
    DATOS.mkdir(exist_ok=True)
    (DATOS / nombre).write_text(json.dumps(datos, ensure_ascii=False, indent=1), encoding="utf-8")


def cargar_env() -> None:
    """Lee .env (solo en la PC). En GitHub las variables vienen de los secretos del repo."""
    f = RAIZ / ".env"
    if not f.exists():
        return
    for linea in f.read_text(encoding="utf-8").splitlines():
        if "=" in linea and not linea.lstrip().startswith("#"):
            k, v = linea.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


def calcular_movimientos(tablas: dict) -> None:
    """Agrega a cada fila "mov": cuántos puestos subió (+) o bajó (-) con la última fecha jugada.
    Las flechas quedan hasta que se juega la fecha siguiente (como en VPN).
    VPN publica la posición anterior; para las otras ligas se guarda una foto de la tabla por noche
    (posiciones y partidos jugados) y se compara con la última foto de antes de la fecha actual,
    es decir, la última en la que el máximo de partidos jugados era menor que ahora."""
    import re
    from datetime import datetime, timedelta, timezone
    hist = leer("historial_posiciones.json", {})
    noche = (datetime.now(timezone(timedelta(hours=-3))) - timedelta(hours=6)).date().isoformat()
    clave = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
    for t in tablas.values():
        filas = t.get("filas", [])
        if filas and all(f.get("pos_ant_fuente") for f in filas):
            for f in filas:
                f["mov"] = f["pos_ant_fuente"] - f["pos_fuente"]
            continue
        fotos = hist.setdefault(t["id"], {})
        actual = {clave(f["equipo"]): f["pos"] for f in filas}
        pj_max = max((f.get("pj") or 0 for f in filas), default=0)
        fotos[noche] = {"pos": actual, "pj_max": pj_max}
        anteriores = [n for n in sorted(fotos) if n < noche]
        # Foto de antes de la fecha actual; las fotos viejas (sin pj_max) sirven si la tabla era distinta
        base, base_n = {}, None
        for n in reversed(anteriores):
            foto = fotos[n]
            pos = foto.get("pos", foto) if isinstance(foto, dict) else {}
            if ("pj_max" in foto and foto["pj_max"] < pj_max) or ("pj_max" not in foto and pos != actual):
                base, base_n = pos, n
                break
        for f in filas:
            ant = base.get(clave(f["equipo"]))
            f["mov"] = (ant - f["pos"]) if ant else None
        # Guardar las últimas 30 noches, sin borrar nunca la foto que se está usando como base
        for n in sorted(fotos)[:-30]:
            if n != base_n:
                del fotos[n]
    escribir("historial_posiciones.json", hist)


def sincronizar_ea(ecfg: dict, partidos: list, estado: dict) -> None:
    """Datos extra de EA. Solo se guardan los partidos que coinciden con uno de nuestras competencias
    (y los de los últimos 3 días, por si la liga todavía no cargó el resultado)."""
    from datetime import datetime, timedelta, timezone
    if not ecfg.get("activa") or not ecfg.get("club_id"):
        return
    print("→ ea")
    e = estado.setdefault("fuentes", {}).setdefault("ea", {})
    e["intento"] = ahora_iso()
    try:
        previos = leer("ea_partidos.json", {})
        todos = ea.sincronizar(ecfg, previos)
        unidos = {m["id"] for m in ea.unir(partidos, todos).values()}
        limite = (datetime.now(timezone.utc) - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
        guardar = {k: m for k, m in todos.items() if k in unidos or m["fecha_utc"] >= limite}
        escribir("ea_partidos.json", dict(sorted(guardar.items(), key=lambda kv: kv[1]["fecha_utc"])))
        e.update(ok=ahora_iso(), error=None, fallos_seguidos=0, partidos=len(unidos))
        print(f"  ok: {len(unidos)} partidos de EA unidos a nuestras competencias")
    except Exception as ex:  # si EA falla, la web sigue igual (sin los datos extra)
        traceback.print_exc()
        e.update(error=str(ex)[:300], fallos_seguidos=e.get("fallos_seguidos", 0) + 1)


def registrar_provisorios(partidos: list) -> None:
    """TEMPORAL (pedido del 10/12/2026, borrar cuando se termine de revisar): guarda cada resultado
    provisorio de EA y, cuando la liga carga el oficial, lo pone al lado para ver si las reglas de
    unión aciertan. Mismas condiciones que build.completar_con_ea para mostrar el provisorio."""
    registro = leer("provisorios_ea.json", {})
    ea_partidos = leer("ea_partidos.json", {})
    por_id = {x["id"]: x for x in partidos}
    for pid, m in (ea.unir(partidos, ea_partidos) if ea_partidos else {}).items():
        p, r = por_id[pid], registro.get(pid)
        if p.get("gf") is None and ea.datos_completos(m) and (not r or r.get("oficial") is None):
            registro[pid] = {"liga": p["liga"], "rival": p["rival"]["nombre"], "jornada": p.get("jornada"),
                             "fecha_utc": p["fecha_utc"], "ea_id": m["id"], "ea_fin": m["fecha_utc"],
                             "provisorio": list(ea.marcador_seguro(m)), "visto": (r or {}).get("visto") or ahora_iso(),
                             "oficial": None, "coincide": None}
    for pid, r in registro.items():
        p = por_id.get(pid)
        if r["oficial"] is None and p and p.get("gf") is not None:
            r.update(oficial=[p["gf"], p["gc"]], estado_oficial=p.get("estado"), cargado=ahora_iso())
            r["coincide"] = r["oficial"] == r["provisorio"]
    if registro:
        escribir("provisorios_ea.json", dict(sorted(registro.items(), key=lambda kv: kv[1]["fecha_utc"])))


def main() -> int:
    cargar_env()
    cfg = yaml.safe_load((RAIZ / "config" / "ligas.yaml").read_text(encoding="utf-8"))
    partidos = {p["id"]: p for p in leer("partidos.json", [])}
    tablas = {t["id"]: t for t in leer("tablas.json", [])}
    rankings = {r["id"]: r for r in leer("rankings.json", [])}
    carga = leer("carga_resultados.json", [])
    estado = leer("estado.json", {"ligas": {}})

    for clave, lcfg in cfg["ligas"].items():
        mod = CONECTORES.get(clave)
        if not lcfg.get("activa") or not mod:
            continue
        print(f"→ {clave}")
        e = estado["ligas"].setdefault(clave, {})
        e["intento"] = ahora_iso()
        try:
            previos = {k: v for k, v in partidos.items() if v["liga"] == clave}
            out = mod.sincronizar(lcfg, cfg["club"], previos)
            # Protección: si una liga devuelve de golpe muchos menos partidos (por ejemplo, porque
            # cambió su web), no se pisan los datos buenos y queda marcado como falla.
            if len(previos) > 10 and len(out["partidos"]) < len(previos) * 0.5:
                raise RuntimeError(f"devolvió {len(out['partidos'])} partidos y antes había {len(previos)}: "
                                   "se conservan los datos anteriores")
            # Reemplaza lo de esta liga (los partidos que desaparecen de la fuente se conservan).
            for p in out["partidos"]:
                previo = partidos.get(p["id"])
                # Registro de cuándo carga la liga cada resultado (para ajustar el horario del robot)
                if previo and previo.get("gf") is None and p.get("gf") is not None:
                    carga.append({"liga": clave, "partido": p["id"], "rival": p["rival"]["nombre"],
                                  "jugado": p["fecha_utc"], "detectado": ahora_iso()})
                partidos[p["id"]] = p
            # Un partido sin jugar que desaparece de una competencia que la fuente sigue devolviendo
            # fue borrado o reprogramado por la liga (p. ej. VPN rehace los cruces de playoffs con
            # otros ids): se descarta para no mostrarlo repetido. Los jugados se conservan siempre.
            nuevos = {p["id"] for p in out["partidos"]}
            comps = {p.get("competencia_id") for p in out["partidos"]}
            for pid, v in previos.items():
                if pid not in nuevos and v.get("gf") is None and v.get("competencia_id") in comps:
                    del partidos[pid]
            # Torneos en juego de los que la liga nos sacó antes de jugar (ya no figuramos en su
            # fixture): se borran nuestros partidos sin jugar y, si no jugamos ninguno, también la tabla.
            for cid in out.get("sin_nosotros") or []:
                for pid in [k for k, v in partidos.items() if v.get("competencia_id") == cid and v.get("gf") is None]:
                    print(f"  ya no estamos en {partidos[pid].get('competencia')}: se quita el partido vs {partidos[pid]['rival']['nombre']}")
                    del partidos[pid]
                if cid in tablas and not any(v.get("competencia_id") == cid for v in partidos.values()):
                    print(f"  ya no estamos en {tablas[cid].get('competencia')}: se quita la tabla")
                    del tablas[cid]
            ahora = ahora_iso()
            publicadas = set()  # tablas de torneos en juego
            for t in out["tablas"]:
                # "terminado": tabla de un torneo que la liga ya dio por finalizado (se sigue leyendo
                # por si carga resultados atrasados). Solo actualiza la tabla final que se está
                # mostrando; si ya se quitó porque empezó otro torneo, no vuelve.
                terminado = t.pop("terminado", False)
                previa = tablas.get(t["id"])
                if terminado and not previa:
                    continue
                t["actualizado"] = ahora
                # Desde cuándo se publica (para saber qué torneo empezó después de que otro terminó)
                t["desde"] = (previa or {}).get("desde") or ahora
                if terminado:
                    t["finalizada"] = previa.get("finalizada") or ahora
                else:
                    publicadas.add(t["id"])
                tablas[t["id"]] = t
            # Torneos terminados: si la liga dejó de publicar una tabla y no nos quedan partidos por
            # jugar en ese torneo, queda como tabla final (con nuestro puesto y números de cierre)
            # hasta que la liga empiece a publicar la de un torneo nuevo; ahí se quita (los partidos
            # y estadísticas quedan en el historial).
            pendientes = {p.get("competencia_id") for p in partidos.values()
                          if p["liga"] == clave and p.get("gf") is None and p.get("competencia_id")}
            for tid in [k for k, t in tablas.items() if t.get("liga") == clave and k not in publicadas and k not in pendientes]:
                t = tablas[tid]
                if not t.get("finalizada"):
                    t["finalizada"] = ahora
                    print(f"  torneo terminado, queda la tabla final: {t.get('competencia')}")
                if any(tablas[n]["desde"] >= t["finalizada"] for n in publicadas):
                    print(f"  empezó otro torneo, se quita la tabla final: {t.get('competencia')}")
                    del tablas[tid]
            if "titulos" in out:
                escribir(f"titulos_{clave}.json", out["titulos"])
            if "sanciones" in out:
                escribir(f"sanciones_{clave}.json", out["sanciones"])
            if "destacados" in out:
                escribir(f"destacados_{clave}.json", out["destacados"])
            if "alineacion" in out:
                escribir(f"alineacion_{clave}.json", out["alineacion"])
            if out.get("plantel"):
                escribir(f"plantel_{clave}.json", out["plantel"])
            if out.get("rankings"):
                rankings[out["rankings"]["id"]] = out["rankings"]
            e.update(ok=ahora_iso(), error=None, fallos_seguidos=0,
                     partidos=len(out["partidos"]), tablas=len(out["tablas"]))
            print(f"  ok: {len(out['partidos'])} partidos, {len(out['tablas'])} tablas")
        except Exception as ex:  # una liga caída no frena a las demás
            traceback.print_exc()
            e.update(error=str(ex)[:300], fallos_seguidos=e.get("fallos_seguidos", 0) + 1)

    # Partidos cargados a mano (opcional)
    manual = RAIZ / "datos" / "manual" / "partidos.yaml"
    if manual.exists():
        for p in yaml.safe_load(manual.read_text(encoding="utf-8")) or []:
            p.setdefault("stats", [])
            p["manual"] = True
            partidos[p["id"]] = p

    sincronizar_ea(cfg["ligas"].get("ea") or {}, list(partidos.values()), estado)
    try:  # TEMPORAL: registro para comparar provisorios con oficiales (no debe frenar al robot)
        registrar_provisorios(list(partidos.values()))
    except Exception:
        traceback.print_exc()
    calcular_movimientos(tablas)
    escribir("partidos.json", sorted(partidos.values(), key=lambda p: p["fecha_utc"]))
    escribir("tablas.json", list(tablas.values()))
    escribir("rankings.json", list(rankings.values()))
    escribir("carga_resultados.json", carga)
    estado["sync"] = ahora_iso()
    escribir("estado.json", estado)
    return 0


if __name__ == "__main__":
    sys.exit(main())
