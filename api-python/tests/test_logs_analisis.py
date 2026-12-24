"""Módulo 3, punto 3.3: agrupación de las consultas del log y análisis de cada consulta distinta (POST /logs/analizar).

Sin BBDD objetivo: solo análisis estático, no usa PostgreSQL.
"""

from fastapi.testclient import TestClient

from sqlanalyzer_api.app import app, conexion
from sqlanalyzer_api.plano_datos import Conexion
from sqlanalyzer_api.plano_logs import agrupacion, agrupar, extraer

cliente = TestClient(app)
SIN_SERVIDOR = Conexion(host="127.0.0.1", puerto=1)

LOG = ("Hibernate: select u1_0.id from usuario u1_0 where u1_0.id=?\n"
       "Hibernate: select u1_0.id from usuario u1_0 where u1_0.id=?\n"
       "binding parameter (1:INTEGER) <- [7]\n"
       "Hibernate: select * from pedido\n"
       "Hibernate: select u1_0.id from usuario u1_0 where u1_0.id=?\n"
       "binding parameter (1:INTEGER) <- [9]\n")


def analizar(cuerpo):
    app.dependency_overrides[conexion] = lambda: SIN_SERVIDOR
    try:
        return cliente.post("/logs/analizar", json=cuerpo)
    finally:
        app.dependency_overrides.clear()


def test_agrupa_por_fingerprint_en_orden_de_aparicion():
    grupos = agrupar(extraer(LOG).consultas)
    assert [g.veces for g in grupos] == [3, 1]
    assert grupos[0].lineas == [1, 2, 5]
    assert grupos[1].representante.sql == "select * from pedido"


def test_representante_con_los_valores_del_log():
    [usuario, _] = agrupar(extraer(LOG).consultas)
    # La primera no trae valores: se analiza la de la línea 2, con el 7.
    assert usuario.representante.linea == 2
    assert usuario.representante.analizable == "select u1_0.id from usuario u1_0 where u1_0.id=7"


def test_sin_valores_se_analiza_parametrizada():
    [g] = agrupar(extraer("Hibernate: select * from a where id=?\nHibernate: select * from a where id=?\n").consultas)
    assert g.veces == 2 and g.representante.analizable == "select * from a where id=$1"


def test_in_con_distinto_numero_de_elementos_es_la_misma():
    log = "Hibernate: select * from a where id in (?,?)\nHibernate: select * from a where id in (?,?,?)\n"
    assert [g.veces for g in agrupar(extraer(log).consultas)] == [2]


def test_las_que_no_parsean_se_agrupan_por_su_texto():
    log = "Hibernate: selec x\nHibernate: SELEC   x\nHibernate: selec y\n"
    grupos = agrupar(extraer(log).consultas)
    assert [(g.fingerprint, g.veces) for g in grupos] == [(None, 2), (None, 1)]


def test_endpoint_analiza_una_de_cada_grupo():
    r = analizar({"texto": LOG})
    assert r.status_code == 200
    datos = r.json()
    assert datos["total"] == 4 and datos["distintas"] == 2
    usuario, pedido = datos["grupos"]
    assert usuario["veces"] == 3 and usuario["lineas"] == [1, 2, 5]
    assert usuario["consulta"]["valores"] == ["7"]
    assert usuario["analisis"]["valido"] and usuario["analisis"]["plan"] is None
    # El análisis estático del módulo 2: SELECT * es una mala práctica.
    assert "SELECT_ASTERISCO" in [h["codigo"] for h in pedido["analisis"]["hallazgos"]]
    # Sin IA.
    assert pedido["analisis"]["tarea_ia"] is None


def test_sin_analisis_estatico():
    [_, pedido] = analizar({"texto": LOG, "estatico": False}).json()["grupos"]
    assert pedido["analisis"]["hallazgos"] is None


def test_error_de_sintaxis_en_su_analisis():
    [g] = analizar({"texto": "Hibernate: selec x\n"}).json()["grupos"]
    assert g["fingerprint"] is None and not g["analisis"]["valido"] and g["analisis"]["errores"]


def test_bbdd_que_no_es_del_modulo_1():
    [g, _] = analizar({"texto": LOG, "bbdd": "postgres"}).json()["grupos"]
    assert not g["analisis"]["valido"] and "reservada" in g["analisis"]["errores"][0]["mensaje"]


def test_limite_de_grupos(monkeypatch):
    monkeypatch.setattr("sqlanalyzer_api.app.MAX_GRUPOS", 2)
    log = "".join(f"Hibernate: select c{i} from t{i}\n" for i in range(5))
    datos = analizar({"texto": log}).json()
    assert datos["distintas"] == 5 and len(datos["grupos"]) == 2


def test_log_sin_consultas():
    assert analizar({"texto": "nada\n"}).json() == {"total": 0, "distintas": 0, "grupos": []}


def test_max_grupos_por_defecto():
    assert agrupacion.MAX_GRUPOS == 50
