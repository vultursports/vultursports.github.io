"""Pruebas automáticas. Uso:  python -m unittest discover -s tests -v

Cubren lo que más fácil se rompe: la lectura de los datos de cada liga, la unión de jugadores y
rivales, las correcciones de posiciones y que la web completa se genere sin errores.
"""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

import build  # noqa: E402
import jugadores  # noqa: E402
import rivales  # noqa: E402
import sync  # noqa: E402
from conectores import lva, vpn, vpug  # noqa: E402

LIGAS = {k: {"corto": k.upper(), "nombre": k, "clave": k} for k in ("vpn", "lva", "vpug")}


class LecturaVPN(unittest.TestCase):
    def test_temporada_corta(self):
        self.assertEqual(vpn._corto("Temporada 11"), "T11")

    def test_estadisticas_de_jugador(self):
        j = {"userId": 1, "name": " VSP-Ch4cKaL ", "position": {"code": "DD"}, "motm": True,
             "stats": {"1": 2, "2": 1, "5": 1}, "ea": {"rating": 8.1}}
        s = vpn._stat_jugador(j)
        self.assertEqual((s["alias"], s["goles"], s["asistencias"], s["amarillas"], s["mvp"], s["rating"]),
                         ("VSP-Ch4cKaL", 2, 1, 1, True, 8.1))

    def test_formacion_publicada(self):
        self.assertEqual(vpn._formacion({"report": {"formation": {"name": "4-1-2-1-2"}}}), "4-1-2-1-2")
        self.assertIsNone(vpn._formacion({}))


class LecturaLVA(unittest.TestCase):
    def test_torneo_desde_url(self):
        self.assertEqual(lva._torneo_de("https://x/rest/v1/matches?select=*&tournament_id=eq.abc-123"), "abc-123")

    def test_tabla(self):
        filas = [{"celdas": ["1", "Deportivo Centro", "14", "11", "2", "1", "29", "10", "+19", "35"], "escudo": None},
                 {"celdas": ["14", "Vultur Sports", "15", "4", "3", "8", "12", "22", "-10", "15"], "escudo": None}]
        t = lva._tabla("ecfa9127-xxxx", "1ra DiV - Legacy", filas, "vultur sports")
        self.assertEqual(t["competencia"], "1ra Div - Legacy")
        v = t["filas"][1]
        self.assertEqual((v["pos"], v["pts"], v["dg"], v["es_vultur"]), (14, 15, -10, True))

    def test_jugador_sin_cuenta_en_la_lva(self):
        # vs United Mito (02/12/2026): la LVA cargó a PipaMaidana sin cuenta, solo con custom_name
        s = {"player_id": None, "player": None, "custom_name": "PipaMaidana", "position_played": "MC", "rating": 7.0}
        self.assertEqual(lva._stat(s)["alias"], "PipaMaidana")

    def test_nombres_pedidos_aparte_y_bots(self):
        # /estadisticas no trae custom_name: se completa con el pedido aparte (misma posición y nota)
        stats = [{"alias": "", "alias_id": "None", "posicion": "POR", "rating": 6.0},
                 {"alias": "", "alias_id": "None", "posicion": "MC", "rating": 7.0},
                 {"alias": "Zk__godd", "alias_id": "e38", "posicion": "LI", "rating": 7.6}]
        sin_cuenta = {"m1": [{"custom_name": "PipaMaidana", "position_played": "MC", "rating": 7.0, "is_bot": False},
                             {"custom_name": "Bot 1", "position_played": "POR", "rating": 6.0, "is_bot": True}]}
        lva._poner_nombres(stats, "m1", sin_cuenta)
        self.assertEqual([s["alias"] for s in stats], ["Bot 1", "PipaMaidana", "Zk__godd"])
        self.assertEqual([bool(s.get("bot")) for s in stats], [True, False, False])


class LecturaVPUG(unittest.TestCase):
    def test_estadisticas_y_figura(self):
        j = {"id": 7, "idExterno": "Corona_ruso ", "nombre": "Matías", "posicion": "DFC", "goles": 1, "nota": 7.6}
        self.assertTrue(vpug._stat(j, 7)["mvp"])
        self.assertEqual(vpug._stat(j, 8)["alias"], "Corona_ruso")


class WOdeVPUG(unittest.TestCase):
    """VPUG no marca los W.O.: los carga como partidos jugados 1-0 (casos reales de nov. 2026:
    Claypole eSp, CA Colegiales y Familia Torque, dados de baja)."""

    def sincronizar(self, previos=None, club=141, todo=False):
        from contextlib import contextmanager
        from datetime import datetime, timedelta, timezone
        from unittest import mock
        ahora = datetime.now(timezone.utc)
        f = lambda d: (ahora + timedelta(days=d)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        eq = lambda i: {"id": i, "nombre": f"Equipo {i}", "escudo": None}
        par = lambda pid, loc, vis, dias, jugado, gl=None, gv=None: {
            "id": pid, "jornada": pid, "fase": "LIGA", "fechaHora": f(dias), "local": eq(loc), "visitante": eq(vis),
            "golesLocal": gl, "golesVisitante": gv, "jugado": jugado}
        partidos = [
            par(1, 141, 138, -1, True, 1, 0),   # rival de baja (ya no tiene pendientes), sin datos: W.O.
            par(2, 141, 145, 10, True, 1, 0),   # cargado por adelantado: W.O.
            par(3, 141, 150, -1, True, 2, 1),   # jugado de verdad, con datos
            par(4, 141, 160, -1, True, 1, 0),   # sin datos todavía, rival con pendientes: no es W.O.
            par(5, 141, 150, 5, False),         # nos queda un partido
            par(6, 150, 160, 5, False),
        ]
        detalle = {1: {}, 4: {},
                   3: {"figura": {"id": 7}, "local": {"jugadores": [{"id": 7, "idExterno": "X", "goles": 2}]}, "visitante": {}}}
        tabla = {"division": {"nombre": "Tercera"}, "temporada": {"nombre": "2026 T1"}, "filas": [], "formato": {}}

        def pedir(c, url):
            if "/rankings" in url or "/eliminatorias" in url:
                return {}
            if "/clubes/" in url:
                return {}
            if "/partidos?" in url:
                return {"temporada": {"nombre": "2026 · Temporada 1"}, "jornadas": [{"partidos": partidos}]}
            pid = int(url.rsplit("/", 1)[1])
            return {"figura": None, "ea": None, "local": {}, "visitante": {}, **detalle[pid]}

        @contextmanager
        def cliente():
            yield mock.MagicMock(headers={})

        with mock.patch.object(vpug, "cliente", cliente), mock.patch.object(vpug, "pedir", pedir), \
                mock.patch.object(vpug, "_login", lambda c, api: "tok"), mock.patch.object(vpug, "guardar_raw"), \
                mock.patch.object(vpug, "temporada_y_division", lambda *a: (7, 3, tabla)):
            res = vpug.sincronizar({"api_base": "x", "club_id": club, "temporada_id": 7, "division_id": 3}, {}, previos or {})
        return res if todo else {p["id"]: p for p in res["partidos"]}

    def test_reconoce_los_wo(self):
        ps = self.sincronizar()
        self.assertEqual(ps["vpug-1"]["estado"], "wo")
        self.assertEqual(ps["vpug-2"]["estado"], "wo")
        self.assertEqual((ps["vpug-2"]["gf"], ps["vpug-2"]["gc"]), (1, 0))  # el resultado es el de la liga
        self.assertEqual(ps["vpug-3"]["estado"], "finalizado")
        self.assertEqual(ps["vpug-3"]["stats"][0]["goles"], 2)
        self.assertEqual(ps["vpug-4"]["estado"], "finalizado")

    def test_un_wo_queda_marcado(self):
        ps = self.sincronizar()
        # Un partido que ya quedó como W.O. se conserva aunque el fixture ya no muestre al rival de baja
        ps2 = self.sincronizar(previos={**ps, "vpug-4": {**ps["vpug-4"], "estado": "wo"}})
        self.assertEqual(ps2["vpug-4"]["estado"], "wo")

    def test_nos_sacan_de_la_division(self):
        # El fixture se lee bien pero ya no tiene partidos nuestros: se avisa, sin tabla, y se devuelven
        # los partidos guardados (sync quita los sin jugar)
        previos = self.sincronizar()
        res = self.sincronizar(previos=previos, club=999, todo=True)
        self.assertEqual(res["sin_nosotros"], ["vpug-7-3"])
        self.assertEqual(res["tablas"], [])
        self.assertEqual({p["id"] for p in res["partidos"]}, set(previos))
        self.assertEqual(self.sincronizar(todo=True)["sin_nosotros"], [])


class UnionDeNombres(unittest.TestCase):
    def test_clave_ignora_mayusculas_signos_y_acentos(self):
        self.assertEqual(jugadores.clave("VSP-Ch4cKaL"), jugadores.clave("VSP-ch4cKaL"))
        self.assertEqual(jugadores.clave("Fc Echeverría"), jugadores.clave("Fc Echeverria"))

    def test_jugador_por_nombre_real(self):
        # Los goleadores de VPUG publican el nombre ("ARIELORTEGA"), no el gamertag
        plantel = [{"idExterno": "VSP-Ch4cKaL", "nombreCompleto": "ARIELORTEGA"}]
        p = {"liga": "lva", "resultado": "g", "fecha_utc": "2026-11-01T00:00:00Z",
             "stats": [{"alias": "Otro", "nombre": "Juan Perez"}, {"alias": "Tercero", "nombre": "Juan Perez"},
                       {"alias": "Solo", "nombre": "Pedro Gomez"}]}
        js = jugadores.armar([p], plantel, {})["jugadores"]
        buscar = jugadores.buscador(js)
        self.assertEqual(buscar("ARIELORTEGA")["alias"], "VSP-Ch4cKaL")
        self.assertEqual(buscar("vsp-ch4ckal")["alias"], "VSP-Ch4cKaL")
        self.assertEqual(buscar("Pedro Gómez")["alias"], "Solo")
        self.assertIsNone(buscar("Juan Perez"))  # dos jugadores con el mismo nombre: no se adivina
        self.assertIsNone(buscar("Nadie"))

    def test_rivales(self):
        self.assertTrue(rivales._puede_unir({"San Miguel eSports"}, {"San Miguel eSp"}, 111))   # mismo club, escudo rediseñado
        self.assertFalse(rivales._puede_unir({"Instituto Reserva"}, {"Instituto Senior"}, 26))  # reserva: nunca
        self.assertFalse(rivales._puede_unir({"Tu Vieja Crew"}, {"Emporio Zamudio"}, 9))       # nombres sin relación
        self.assertFalse(rivales._puede_unir({"Talleres Esports"}, {"Talleres Reserva"}, 10))


class Posiciones(unittest.TestCase):
    def partido(self, formacion, posiciones, liga="vpn"):
        return {"id": "x", "liga": liga, "competencia": "c", "jornada": "Fecha 1", "fecha_utc": "2026-11-19T02:00:00Z",
                "local": True, "rival": {"nombre": "R"}, "gf": 1, "gc": 0, "estado": "finalizado", "formacion": formacion,
                "stats": [{"alias": f"j{i}", "posicion": q} for i, q in enumerate(posiciones)]}

    def test_correcciones_vpn(self):
        p = build.preparar_partido(self.partido("4-1-2-1-2", ["PO", "LTD", "DFC", "DFC", "LTI", "MCD", "MD", "MI", "MCO", "DD", "DI"]), LIGAS)
        pos = sorted(s["posicion"] for s in p["stats"])
        self.assertEqual(pos.count("MC"), 2)   # MD/MI -> MC en la 4-1-2-1-2
        self.assertEqual(pos.count("DC"), 2)   # DD/DI -> DC con dos puntas

    def test_tres_delanteros_se_respetan(self):
        p = build.preparar_partido(self.partido("4-3-2-1", ["PO", "DFC", "DFC", "LTD", "LTI", "MCD", "MC", "MC", "DD", "DI", "DC"]), LIGAS)
        self.assertIn("DD", [s["posicion"] for s in p["stats"]])

    def test_alineacion_ubica_en_la_cancha(self):
        stats = [{"alias": "a", "posicion": "POR"}, {"alias": "b", "posicion": "DFC"}, {"alias": "c", "posicion": "DFC"}]
        xs = {x["alias"]: x for x in build.alineacion(stats, {})}
        self.assertGreater(xs["a"]["y"], xs["b"]["y"])          # el arquero abajo
        self.assertNotEqual(xs["b"]["x"], xs["c"]["x"])         # dos centrales separados


class Movimientos(unittest.TestCase):
    def test_vpn_usa_posicion_anterior_del_grupo(self):
        tablas = {"t": {"id": "t", "filas": [
            {"equipo": "A", "pos": 1, "pos_fuente": 1, "pos_ant_fuente": 2},
            {"equipo": "B", "pos": 2, "pos_fuente": 2, "pos_ant_fuente": 1}]}}
        hist = sync.DATOS / "historial_posiciones.json"
        antes = hist.read_text(encoding="utf-8") if hist.exists() else None
        try:
            sync.calcular_movimientos(tablas)
        finally:
            if antes is not None:
                hist.write_text(antes, encoding="utf-8")
        self.assertEqual([f["mov"] for f in tablas["t"]["filas"]], [1, -1])

    def test_flechas_quedan_hasta_la_fecha_siguiente(self):
        hist = sync.DATOS / "historial_posiciones.json"
        antes = hist.read_text(encoding="utf-8") if hist.exists() else None
        fila = lambda e, pos, pj: {"equipo": e, "pos": pos, "pj": pj}
        try:
            sync.escribir("historial_posiciones.json", {"t": {
                "2000-01-01": {"pos": {"a": 2, "b": 1}, "pj_max": 3},   # antes de la fecha 4
                "2000-01-02": {"pos": {"a": 1, "b": 2}, "pj_max": 4},   # se jugó la fecha 4
            }})
            tablas = {"t": {"id": "t", "filas": [fila("A", 1, 4), fila("B", 2, 4)]}}  # hoy no se jugó nada
            sync.calcular_movimientos(tablas)
        finally:
            if antes is not None:
                hist.write_text(antes, encoding="utf-8")
        self.assertEqual([f["mov"] for f in tablas["t"]["filas"]], [1, -1])


class DatosEA(unittest.TestCase):
    """EA solo completa partidos de nuestras competencias: misma hora, mismo marcador, rival parecido."""

    def ea(self, mid, fecha, rival, gf, gc):
        return {"id": mid, "fecha_utc": fecha, "gf": gf, "gc": gc, "rival": {"nombre": rival}, "jugadores": []}

    def liga(self, pid, fecha, rival, gf, gc, **extra):
        return {"id": pid, "fecha_utc": fecha, "rival": {"nombre": rival}, "gf": gf, "gc": gc, **extra}

    def test_reinicio_y_resultado_tecnico(self):
        """Se salen todos para reiniciar: EA registra el intento cortado y el partido real con 3-0 técnico."""
        from conectores import ea
        p = [self.liga("m", "2026-11-20T02:00:00Z", "MARPLA FC", 0, 0)]
        corto = {**self.ea("1", "2026-11-20T02:06:17Z", "Marpla FC", 0, 3), "goles_jugadores": [0, 0], "minutos": 2}
        real = {**self.ea("2", "2026-11-20T02:27:10Z", "Marpla FC", 0, 3), "goles_jugadores": [0, 0], "minutos": 92}
        u = ea.unir(p, {"1": corto, "2": real})
        self.assertEqual(u["m"]["id"], "2")
        # Reinicio después de 30 minutos y la liga con otro resultado: vale el último intento completo
        r1 = {**self.ea("3", "2026-11-21T02:35:00Z", "Rival", 1, 0), "goles_jugadores": [1, 0], "minutos": 35}
        r2 = {**self.ea("4", "2026-11-21T02:58:00Z", "Rival", 2, 2), "goles_jugadores": [2, 2], "minutos": 92}
        p3 = [self.liga("r", "2026-11-21T02:00:00Z", "Rival", 0, 3)]  # la liga sancionó
        self.assertEqual(ea.unir(p3, {"3": r1, "4": r2})["r"]["id"], "4")
        # Un solo partido con otro marcador (sanción, como Villa San Carlos): no se une
        self.assertEqual(ea.unir(p3, {"4": r2}), {})
        # EA no guardó nuestras estadísticas (todos con 0 pases en 90 minutos): datos descartados
        jug = lambda pases: [{"pases_int": pases, "segundos": 5500}]
        self.assertFalse(ea.datos_completos({"jugadores": jug(10) + jug(0) * 10}))
        self.assertTrue(ea.datos_completos({"jugadores": jug(10) * 10 + jug(0)}))
        # Sin resultado de la liga y con marcador dudoso: no hay resultado provisorio
        p2 = [self.liga("n", "2026-11-20T02:00:00Z", "MARPLA FC", None, None)]
        self.assertEqual(ea.unir(p2, {"2": real}), {})

    def test_ida_y_vuelta_mismo_rival(self):
        """10/12/2026 contra Alma Criolla: VPUG a las 01:30 y la ida y vuelta de VPN a las 02:00 y 02:30
        (EA guarda la hora de fin). El partido de la ida no es un reinicio del de VPUG, ni la vuelta
        de la ida."""
        from conectores import ea
        p = [self.liga("vpug", "2026-12-10T01:30:00Z", "ALMA CRIOLLA", None, None, competencia_id="vpug"),
             self.liga("ida", "2026-12-10T02:00:00Z", "Alma Criolla CF", None, None, competencia_id="vpn"),
             self.liga("vuelta", "2026-12-10T02:30:00Z", "Alma Criolla CF", None, None, competencia_id="vpn")]
        eas = {"1": {**self.ea("1", "2026-12-10T02:04:20Z", "ALMA CRIOLLA", 0, 1), "goles_jugadores": [0, 1],
                     "goles_recibidos": [0, 1], "minutos": 91},
               "2": {**self.ea("2", "2026-12-10T02:27:10Z", "ALMA CRIOLLA", 0, 3), "goles_jugadores": [0, 2],
                     "goles_recibidos": [2, 2], "minutos": 92},
               "3": {**self.ea("3", "2026-12-10T02:57:18Z", "ALMA CRIOLLA", 2, 1), "goles_jugadores": [1, 1],
                     "goles_recibidos": [2, 1], "minutos": 92}}
        u = ea.unir(p, eas)
        self.assertEqual(u["vpug"]["id"], "1")   # otra liga: el orden sale del horario
        self.assertNotIn("ida", u)                # ida y vuelta sin resultado: no se sabe el orden
        self.assertNotIn("vuelta", u)
        # Con los oficiales (ida 2-1, vuelta 2-2): se jugó primero la vuelta, se une por el marcador
        p[1].update(gf=2, gc=1)
        p[2].update(gf=2, gc=2)
        u = ea.unir(p, eas)
        self.assertEqual((u["vpug"]["id"], u["ida"]["id"], u["vuelta"]["id"]), ("1", "3", "2"))

    def test_goles_perdidos_de_un_expulsado(self):
        """Al goleador lo sacaron del lobby al final: EA dejó su registro vacío y perdió sus goles,
        pero los rivales tienen los goles recibidos."""
        from conectores import ea
        fumeta = {**self.ea("1", "2026-11-25T01:59:30Z", "DeportivoFumeta", 3, 0), "goles_jugadores": [0, 0],
                  "goles_recibidos": [3, 0]}
        self.assertEqual(ea.marcador_seguro(fumeta), (3, 0))
        p = [self.liga("f", "2026-11-25T01:30:00Z", "DeportivoFumeta", None, None)]
        self.assertEqual(ea.unir(p, {"1": fumeta})["f"]["id"], "1")  # resultado provisorio
        # 3-0 técnico falso (fue 0-0, AllBoysCantera): nadie recibió goles, no se acepta
        allboys = {**self.ea("2", "2026-11-24T01:53:56Z", "AllBoysCantera", 3, 0), "goles_jugadores": [0, 0],
                   "goles_recibidos": [0, 0]}
        self.assertIsNone(ea.marcador_seguro(allboys))
        # Partido guardado antes de existir el dato: se sigue exigiendo que coincidan los goles de los jugadores
        self.assertIsNone(ea.marcador_seguro({**fumeta, "goles_recibidos": None}))

    def test_goles_recibidos_desde_ea(self):
        from conectores import ea
        jug = lambda n, recib, seg=5600: {f"p{n}{k}": {"playername": f"j{k}", "goalsconceded": str(recib), "goals": "0",
                                                       "secondsPlayed": str(seg), "rating": "7"} for k in range(3)}
        crudo = {"matchId": 9, "timestamp": 1795571970,
                 "clubs": {"1": {"goals": "3"}, "2": {"goals": "0", "details": {"name": "Rival"}}},
                 "players": {"1": {**jug("a", 0), "vacio": {"playername": "x", "goalsconceded": "0", "secondsPlayed": "0", "rating": "3.00"}},
                             "2": {**jug("b", 3), "suplente": {"playername": "s", "goalsconceded": "1", "secondsPlayed": "900", "rating": "6"}}}}
        n = ea.normalizar(crudo, "1")
        self.assertEqual(n["goles_recibidos"], [3, 0])  # el máximo: un suplente que entró tarde recibió menos
        self.assertEqual(ea.marcador_seguro(n), (3, 0))

    def test_nombres_parecidos(self):
        from conectores import ea
        self.assertEqual(ea.parecido("BOCA   JUNIORS", "BOCA JUNIORS"), 1.0)
        self.assertGreaterEqual(ea.parecido("ESPANYOL FC", "Espanyol Barcelona fc"), 0.9)
        self.assertLess(ea.parecido("Marpla FC", "Motor Psico"), 0.6)

    def test_union(self):
        from conectores import ea
        partidos = [self.liga("a", "2026-11-19T02:00:00Z", "Real Envido", 2, 0),
                    self.liga("b", "2026-11-19T02:30:00Z", "Espanyol Barcelona fc", 1, 0),
                    self.liga("c", "2026-11-20T02:00:00Z", "MARPLA FC", 0, 0),        # EA dice 0-3: no se une
                    self.liga("d", "2026-11-21T02:00:00Z", "LMJ eSports", None, None),  # sin resultado: provisorio
                    self.liga("e", "2026-11-22T02:00:00Z", "Otro", 3, 0, estado="wo")]  # W.O.: no se jugó
        eas = {m["id"]: m for m in [
            self.ea("1", "2026-11-19T02:23:13Z", "Real Envido", 2, 0),
            self.ea("2", "2026-11-19T02:50:54Z", "ESPANYOL FC", 1, 0),
            self.ea("3", "2026-11-20T02:06:17Z", "Marpla FC", 0, 3),
            self.ea("4", "2026-11-21T02:20:00Z", "LMJ eSports", 4, 1),
            self.ea("5", "2026-11-22T02:20:00Z", "Otro", 3, 0),
            self.ea("6", "2026-11-19T05:00:00Z", "Real Envido", 2, 0)]}  # fuera de horario
        u = ea.unir(partidos, eas)
        self.assertEqual({k: m["id"] for k, m in u.items()}, {"a": "1", "b": "2", "d": "4"})

    def test_amistoso_con_el_mismo_marcador(self):
        """W.O. contra Los Andes FC (1-0) y a esa hora un amistoso contra JOVATOS JUNIORS que también
        terminó 1-0: no es el partido de la liga."""
        from conectores import ea
        p = [self.liga("w", "2026-12-04T02:00:00Z", "Los Andes FC", 1, 0)]
        amistoso = {**self.ea("1", "2026-12-04T02:38:00Z", "JOVATOS JUNIORS", 1, 0), "minutos": 93}
        self.assertEqual(ea.unir(p, {"1": amistoso}), {})


class EliminatoriaLva(unittest.TestCase):
    """Copa con grupos y llaves: los cruces salen del fixture; avanza quien aparece en la ronda siguiente."""

    def m(self, stage, a, b, fecha, ga=None, gb=None):
        return {"stage": stage, "match_date": fecha, "status": "approved" if ga is not None else "scheduled",
                "home_goals": ga, "away_goals": gb, "home_team": {"id": a, "name": a}, "away_team": {"id": b, "name": b}}

    def test_rondas(self):
        from conectores.lva import eliminatoria
        self.assertIsNone(eliminatoria([self.m("Fecha 1 (Gr. D)", "Vultur Sports", "X", "2026-12-02T02:00:00+00:00", 1, 0)], "vultur sports"))
        ms = [self.m("Fecha 5 (Gr. D)", "Vultur Sports", "X", "2026-12-04T02:00:00+00:00", 1, 0),
              self.m("Octavos de Final", "Vultur Sports", "Y", "2026-12-09T02:00:00+00:00", 1, 1),
              self.m("Octavos de Final", "Z", "W", "2026-12-09T02:00:00+00:00", 0, 2),
              self.m("Cuartos de Final", "Y", "W", "2026-12-16T02:00:00+00:00")]
        r = eliminatoria(ms, "vultur sports")
        self.assertEqual([x["nombre"] for x in r], ["Octavos de Final", "Cuartos de Final"])
        nuestro = r[0]["cruces"][0]
        self.assertTrue(nuestro["a"]["nos"])
        self.assertEqual(nuestro["avanza"], "b")   # 1-1, pero Y está en cuartos (penales)
        self.assertIsNone(r[1]["cruces"][0]["avanza"])


class PlayoffsVpn(unittest.TestCase):
    """Playoffs de VPN: la tabla no los trae; las rondas se nombran por la cantidad de cruces."""

    def m(self, rnd, a, b, fecha, ga=None, gb=None):
        eq = lambda t: {"id": t, "name": f"Equipo {t}"}
        return {"id": hash((rnd, a, b, fecha)), "round": rnd, "team1": a, "team2": b, "homeTeam": eq(a), "awayTeam": eq(b),
                "gteam1": ga or 0, "gteam2": gb or 0, "published": int(ga is not None), "date": fecha}

    def test_rondas(self):
        ms = [self.m(1, 1, 2, "2026-12-10T02:00:00.000Z", 1, 1), self.m(1, 2, 1, "2026-12-10T02:30:00.000Z", 2, 0),
              self.m(1, 3, 4, "2026-12-10T02:00:00.000Z", 3, 0), self.m(1, 4, 3, "2026-12-10T02:30:00.000Z", 0, 0),
              self.m(2, 2, 3, "2026-12-15T02:00:00.000Z")]
        nombres = vpn.nombres_rondas(ms)
        self.assertEqual(nombres, {1: "Semifinal", 2: "Final"})
        r = vpn.eliminatoria(ms, 1, nombres)
        self.assertEqual([x["nombre"] for x in r], ["Semifinal", "Final"])
        nuestro = r[0]["cruces"][0]
        self.assertTrue(nuestro["a"]["nos"])
        self.assertEqual([(x["ga"], x["gb"]) for x in nuestro["partidos"]], [(1, 1), (0, 2)])
        self.assertEqual(nuestro["avanza"], "b")
        self.assertIsNone(r[1]["cruces"][0]["partidos"][0]["ga"])
        self.assertIsNone(vpn.eliminatoria([], 1, {}))

    def test_fecha_sale_de_la_ficha(self):
        """14/12/2026: la lista de playoffs decía 16/12 y la ficha del partido 15/12 (la real). Manda
        la ficha; si la ficha no se puede leer, queda la de la lista."""
        original = vpn._data
        try:
            vpn._data = lambda c, bid, ruta, params: {"report": {"match": {"date": "2026-12-15T02:00:00.000Z"}}}
            self.assertEqual(vpn.fecha_de_ficha(None, "b", "uy", 786394, "2026-12-16T02:00:00.000Z"),
                             "2026-12-15T02:00:00.000Z")
            def falla(*a):
                raise vpn.ErrorConector("caída")
            vpn._data = falla
            self.assertEqual(vpn.fecha_de_ficha(None, "b", "uy", 786394, "2026-12-16T02:00:00.000Z"),
                             "2026-12-16T02:00:00.000Z")
        finally:
            vpn._data = original

    def test_ronda_siguiente_sin_publicar(self):
        """Octavos jugados y VPN sin publicar los cuartos (10/12/2026): avanzamos por el global y la
        ronda siguiente se arma con los ganadores, de a dos llaves seguidas."""
        ms = [self.m(1, 1, 2, "2026-12-10T02:00:00.000Z", 0, 2), self.m(1, 2, 1, "2026-12-10T02:30:00.000Z", 1, 0),
              self.m(1, 3, 4, "2026-12-10T02:00:00.000Z", 2, 1), self.m(1, 4, 3, "2026-12-10T02:30:00.000Z", 2, 2),
              self.m(1, 5, 6, "2026-12-10T02:00:00.000Z", 1, 1), self.m(1, 6, 5, "2026-12-10T02:30:00.000Z", 1, 1),
              self.m(1, 7, 8, "2026-12-10T02:00:00.000Z", 1, 0), self.m(1, 8, 7, "2026-12-10T02:30:00.000Z", 0, 0)]
        t = {"filas": [], "eliminatoria": vpn.eliminatoria(ms, 3, vpn.nombres_rondas(ms))}
        build.fase_eliminatoria(t, [])
        cuartos = t["eliminatoria"][-1]
        self.assertEqual(cuartos["nombre"], "Semifinal")
        self.assertEqual([(c["a"]["nombre"], c["b"]["nombre"]) for c in cuartos["cruces"]],
                         [("Equipo 2", "Equipo 3"), ("Por definir", "Equipo 7")])  # 5-6 empatada: penales
        self.assertEqual(t["elim"]["titulo"], "En semifinal")
        self.assertEqual(t["elim"]["rival"]["nombre"], "Equipo 2")
        self.assertFalse(t["arbol"][1]["publicada"])


class FixtureLva(unittest.TestCase):
    def test_orden_de_las_paginas(self):
        """La página del fixture junta los grupos en una fecha y las llaves van con su nombre (así
        lo muestra la LVA en Gloria Eterna, 15/12/2026)."""
        from conectores.lva import orden_fixture, ronda_fixture
        ms = [{"stage": s, "match_date": f"2026-12-{d:02d}T02:00:00+00:00"} for s, d in
              [("Fecha 1 (Gr. B)", 1), ("Fecha 1 (Gr. D)", 1), ("Fecha 2 (Gr. A)", 2), ("Octavos de Final", 9),
               ("Cuartos de Final (Ida)", 10), ("Cuartos de Final (Vuelta)", 10), ("Semifinal (Ida)", 16)]]
        ms[5]["match_date"] = "2026-12-10T02:30:00+00:00"
        self.assertEqual(orden_fixture(ms), ["FECHA 1", "FECHA 2", "OCTAVOS DE FINAL", "CUARTOS DE FINAL (IDA)",
                                             "CUARTOS DE FINAL (VUELTA)", "SEMIFINAL (IDA)"])
        self.assertEqual(ronda_fixture("Fecha 4 (Gr. D)"), "FECHA 4")


class ReducidoVpug(unittest.TestCase):
    """Reducido de VPUG (GET /eliminatorias): publica las rondas (también las vacías) y el ganador."""

    def eq(self, i):
        return {"id": i, "nombre": f"Equipo {i} ", "escudo": None}

    def llave(self, lid, orden, a, b, partidos, ganador=None):
        return {"id": lid, "orden": orden, "clubA": a and self.eq(a), "clubB": b and self.eq(b), "ganador": ganador,
                "partidos": [{"id": lid * 10 + n, "fechaHora": f, "local": self.eq(l), "visitante": self.eq(v),
                              "golesLocal": gl, "golesVisitante": gv, "jugado": gl is not None, "numeroEnLlave": n + 1}
                             for n, (f, l, v, gl, gv) in enumerate(partidos)]}

    def test_cuadro(self):
        from conectores.vpug import eliminatoria
        cuadro = {"rondas": [
            {"ronda": 1, "nombre": "Cuartos de final", "llaves": [
                self.llave(13, 1, 3, 10, [("2026-12-16T02:00:00.000Z", 10, 3, 1, 1), ("2026-12-16T02:30:00.000Z", 3, 10, 0, 0)], ganador=10),
                self.llave(15, 3, 5, 141, [("2026-12-16T02:00:00.000Z", 141, 5, None, None), ("2026-12-16T02:30:00.000Z", 5, 141, None, None)])]},
            {"ronda": 2, "nombre": "Semifinal", "llaves": [self.llave(17, 1, 10, None, [])]},
            {"ronda": 3, "nombre": "Final", "llaves": []}]}
        r, ronda_de = eliminatoria(cuadro, 141)
        self.assertEqual([x["nombre"] for x in r], ["Cuartos de final", "Semifinal"])   # la final vacía no va
        self.assertEqual(ronda_de[15], "Cuartos de final")
        empatada, nuestra = r[0]["cruces"]
        self.assertEqual(empatada["avanza"], "b")                       # por penales: lo dice VPUG
        self.assertEqual([(x["ga"], x["gb"]) for x in empatada["partidos"]], [(1, 1), (0, 0)])
        self.assertTrue(nuestra["b"]["nos"])
        self.assertEqual(nuestra["a"]["nombre"], "Equipo 5")
        self.assertIsNone(nuestra["partidos"][0]["ga"])
        self.assertEqual(r[1]["cruces"][0]["b"]["nombre"], "Por definir")
        t = {"filas": [], "eliminatoria": r}
        build.fase_eliminatoria(t, [{"jornada": "Cuartos de final"}])
        self.assertEqual(t["elim"]["titulo"], "Clasificados a cuartos de final")
        self.assertEqual(len(t["arbol"]), 2)
        self.assertEqual(eliminatoria({"rondas": [{"ronda": 1, "nombre": "Final", "llaves": []}]}, 141), (None, {}))


class WoLva(unittest.TestCase):
    """La LVA carga algunos W.O. como un resultado más: 1-0 sin reporte, sin pruebas y sin estadísticas."""

    def m(self, mid, hg, ag):
        return {"id": mid, "status": "approved", "home_goals": hg, "away_goals": ag}

    def test_wo(self):
        from conectores.lva import es_wo
        jugado = {"report_data": {}, "home_proof_url": "https://twitch.tv/x", "away_proof_url": None}
        vacio = {"report_data": {}, "home_proof_url": None, "away_proof_url": ""}
        ms = [self.m("a", 1, 0), self.m("b", 0, 4), self.m("c", 0, 0)]
        rep = {"a": vacio, "b": jugado, "c": vacio}
        self.assertTrue(es_wo(ms[0], rep, ms))
        self.assertFalse(es_wo(ms[1], rep, ms))              # con pruebas: se jugó
        self.assertFalse(es_wo(ms[2], rep, ms))              # 0-0 no es W.O.
        self.assertFalse(es_wo(ms[0], {"a": vacio}, ms))     # torneo sin reportes (viejo): no se sabe
        self.assertFalse(es_wo(ms[0], {}, ms))               # no se pudo consultar: no se marca



class PrecisionSeApaga(unittest.TestCase):
    """Si EA deja de dar datos, la sección Precisión desaparece sola (no queda congelada)."""

    def jugador(self, con_ea):  # con_ea: índices (0 = más reciente) de los partidos con datos de EA
        ea = {"tiros": 2, "pases": 10, "pases_int": 12, "entradas": 1, "entradas_int": 3, "atajadas": 0}
        return {"partidos": [{"p": {"resultado": "g"}, "s": {"goles": 1, **({"ea": ea} if i in con_ea else {})}}
                             for i in range(30)]}

    def test_con_datos_recientes(self):
        j = self.jugador({0, 1, 2, 3})
        build.ficha_ea(j)
        self.assertEqual(j["precision"]["pj"], 4)

    def test_api_vencida(self):
        j = self.jugador(set(range(10, 30)))  # los últimos 10 partidos ya no tienen datos de EA
        build.ficha_ea(j)
        self.assertNotIn("precision", j)

    def test_pocos_datos(self):
        j = self.jugador({0, 1})
        build.ficha_ea(j)
        self.assertNotIn("precision", j)


class Extras(unittest.TestCase):
    """Jugador de la noche, hitos y récords: lo actual se apaga solo, lo histórico queda."""

    def partido(self, pid, noche, stats, gf=1, gc=0):
        from datetime import date
        n = date.fromisoformat(noche)
        return {"id": pid, "fecha_utc": f"{noche}T02:00:00Z", "noche": n, "noche_txt": noche, "resultado": "g" if gf > gc else "p",
                "gf": gf, "gc": gc, "rival": {"nombre": "X"}, "stats": stats}

    def stats(self, notas, goles=None):
        base = [{"alias": f"j{i}", "rating": 6.0, "goles": 0} for i in range(7)]
        for i, n in enumerate(notas):
            base[i]["rating"] = n
        for i, g in (goles or {}).items():
            base[i]["goles"] = g
        return base

    def test_hitos_y_records(self):
        import extras
        j = {"partidos": [{"p": self.partido(str(i), "2026-11-20", []), "s": {"goles": 1}} for i in range(10)]}
        self.assertEqual([h["txt"] for h in extras.hitos(j)], ["10 goles"])
        ps = [self.partido("a", "2026-11-20", self.stats([], {0: 3})), self.partido("b", "2026-11-21", self.stats([], {1: 3}))]
        r = {x["titulo"]: x for x in extras.records_partido(ps, lambda a: a)}
        self.assertEqual(r["Más goles en un partido"]["id"], "j0")  # en empate, el primero que lo logró


class GenerarWeb(unittest.TestCase):
    def test_la_web_se_genera_completa(self):
        if not (RAIZ / "datos" / "partidos.json").exists():
            self.skipTest("todavía no hay datos")
        destino = Path(tempfile.mkdtemp(prefix="vultur-test-"))
        original = build.SITE
        try:
            build.SITE = destino
            build.main()
            for pagina in ("index.html", "calendario/index.html", "tablas/index.html", "plantel/index.html", "vitrina/index.html",
                           "estado/index.html", "404.html", "og.png"):
                self.assertTrue((destino / pagina).exists(), pagina)
            datos = (destino / "plantel" / "index.html").read_text(encoding="utf-8")
            self.assertIn('id="datos-plantel"', datos)
        finally:
            build.SITE = original
            shutil.rmtree(destino, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
