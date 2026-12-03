"""Módulo 2, parte 3: análisis estático con pglast (fingerprint, tablas y malas prácticas).

No necesitan PostgreSQL: el análisis estático no toca la BBDD.
"""

import pytest
from fastapi.testclient import TestClient

from sqlanalyzer_api.app import app, conexion
from sqlanalyzer_api.plano_consultas import analizar_estatico, parsear
from sqlanalyzer_api.plano_datos import Conexion

cliente = TestClient(app)
SIN_SERVIDOR = Conexion(host="127.0.0.1", puerto=1)


def estatico(sql):
    p = parsear(sql, formatear=False)
    assert p.valido, p.errores
    return analizar_estatico(sql, p.sentencia)


def codigos(sql):
    return [h.codigo for h in estatico(sql).hallazgos]


def analizar(cuerpo):
    app.dependency_overrides[conexion] = lambda: SIN_SERVIDOR
    try:
        return cliente.post("/analisis", json=cuerpo).json()
    finally:
        app.dependency_overrides.clear()


# --- Fingerprint y tablas ---

def test_fingerprint_igual_aunque_cambien_los_valores():
    a = estatico("select * from a where id = 1").fingerprint
    assert a == estatico("SELECT *\nFROM a\nWHERE id = 99").fingerprint == estatico("select * from a where id = $1").fingerprint
    assert a != estatico("select * from a where nombre = 1").fingerprint


def test_tablas_sin_repetir_y_sin_las_cte():
    e = estatico("with r as (select id from clientes) "
                 "select * from r join pedidos p on p.id = r.id join ventas.pedidos v on v.id = p.id "
                 "where exists (select 1 from pedidos)")
    assert e.tablas == ["pedidos", "ventas.pedidos", "clientes"] or sorted(e.tablas) == ["clientes", "pedidos", "ventas.pedidos"]
    assert "r" not in e.tablas


# --- Consultas sin hallazgos ---

@pytest.mark.parametrize("sql", [
    "select id, nombre from clientes where id = 3",
    "select count(*) from clientes",                       # count(*) no es SELECT *
    "select id from clientes where nombre = upper('ana')",  # la función es sobre el valor, no la columna
    "update clientes set nombre = 'x' where id = 1",
    "insert into clientes (id, nombre) values (1, 'x')",
    "select c.id from clientes c join pedidos p on p.cliente_id = c.id",
    "select id from clientes where nombre like 'An%'",      # comodín al final: el índice sirve
    "select id from clientes order by nombre limit 10 offset 20",
    "select id from clientes where not exists (select 1 from pedidos p where p.cliente_id = clientes.id)",
])
def test_sin_malas_practicas(sql):
    assert codigos(sql) == []


# --- Cada regla ---

@pytest.mark.parametrize("sql, codigo, gravedad", [
    ("select * from clientes", "SELECT_ASTERISCO", "AVISO"),
    ("select c.* from clientes c", "SELECT_ASTERISCO", "AVISO"),
    ("update clientes set activo = false", "SIN_WHERE", "GRAVE"),
    ("delete from pedidos", "SIN_WHERE", "GRAVE"),
    ("select id from clientes where upper(nombre) = 'ANA'", "FUNCION_EN_COLUMNA", "AVISO"),
    ("select c.id from clientes c join pedidos p on lower(p.estado) = 'x'", "FUNCION_EN_COLUMNA", "AVISO"),
    ("select id from clientes where length(nombre) > 3", "FUNCION_EN_COLUMNA", "INFO"),
    ("select id from pedidos where date_trunc('month', fecha) = '2024-01-01'", "FUNCION_EN_FECHA", "AVISO"),
    ("select id from pedidos where fecha::date = '2024-01-01'", "CONVERSION_EN_COLUMNA", "AVISO"),
    ("select id from clientes where id not in (select cliente_id from pedidos)", "NOT_IN_SUBCONSULTA", "AVISO"),
    ("select id from clientes where email like '%@x.com'", "LIKE_COMODIN_INICIAL", "AVISO"),
    ("select id from clientes where email ilike '_ana%'", "LIKE_COMODIN_INICIAL", "AVISO"),
    ("select a.id from a, b", "PRODUCTO_CARTESIANO", "GRAVE"),
    ("select id from clientes order by id limit 10 offset 5000", "OFFSET_GRANDE", "AVISO"),
    ("select id, nombre from clientes order by 2", "ORDER_BY_POSICION", "INFO"),
    ("insert into clientes values (1, 'x')", "INSERT_SIN_COLUMNAS", "INFO"),
])
def test_reglas(sql, codigo, gravedad):
    [h] = estatico(sql).hallazgos
    assert (h.codigo, h.gravedad) == (codigo, gravedad)
    assert h.mensaje and h.recomendacion


def test_from_con_comas_y_where_no_es_producto_cartesiano():
    assert codigos("select a.id from a, b where a.id = b.id") == []


def test_reglas_dentro_de_subconsultas():
    assert codigos("select id from clientes where id in (select cliente_id from pedidos where upper(estado) = 'X')") \
        == ["FUNCION_EN_COLUMNA"]


# --- Posición, orden y repetidos ---

def test_posiciones_de_cada_hallazgo():
    sql = "select * from clientes where upper(nombre) = 'ANA' order by 2"
    posiciones = {h.codigo: h.posicion for h in estatico(sql).hallazgos}
    assert posiciones == {"SELECT_ASTERISCO": sql.index("*"), "FUNCION_EN_COLUMNA": sql.index("upper"),
                          "ORDER_BY_POSICION": sql.index("order")}


def test_posiciones_con_tildes_antes():
    # Las posiciones de los nodos de pglast son correctas con tildes (el fallo es solo de los errores de sintaxis).
    sql = "-- categorías y años\nselect id from clientes where upper(nombre) = 'ÑAÑA'"
    [h] = estatico(sql).hallazgos
    assert h.posicion == sql.index("upper")


def test_sin_posicion_si_no_se_puede_saber():
    # UPDATE sin WHERE es de toda la sentencia; ORDER BY aparece dos veces (pglast no da la posición del 2).
    assert [h.posicion for h in estatico("update clientes set activo = false").hallazgos] == [None]
    sql = "select id from (select id from a order by id) t order by 1"
    assert [h.posicion for h in estatico(sql).hallazgos] == [None]


def test_de_mas_grave_a_menos_y_en_orden_del_texto():
    sql = "select * from a, b order by 1"
    assert [(h.gravedad, h.codigo) for h in estatico(sql).hallazgos] == [
        ("GRAVE", "PRODUCTO_CARTESIANO"), ("AVISO", "SELECT_ASTERISCO"), ("INFO", "ORDER_BY_POSICION")]


def test_varias_veces_la_misma_regla():
    sql = "select id from clientes where upper(nombre) = 'A' or upper(apellido) = 'B'"
    assert [h.posicion for h in estatico(sql).hallazgos] == [sql.index("upper(nombre)"), sql.index("upper(apellido)")]


# --- Endpoint ---

def test_endpoint_devuelve_hallazgos_con_linea_columna_y_marca():
    r = analizar({"sql": "select id\nfrom clientes\nwhere upper(nombre) = 'ANA'"})
    assert r["valido"] is True and r["tablas"] == ["clientes"] and r["fingerprint"]
    [h] = r["hallazgos"]
    assert (h["codigo"], h["gravedad"], h["linea"], h["columna"]) == ("FUNCION_EN_COLUMNA", "AVISO", 3, 7)
    assert h["marca"] == "where upper(nombre) = 'ANA'\n      ^"


def test_endpoint_hallazgo_sin_posicion():
    [h] = analizar({"sql": "delete from pedidos"})["hallazgos"]
    assert h["codigo"] == "SIN_WHERE" and h["linea"] is None and h["marca"] is None


def test_endpoint_sin_analisis_estatico():
    r = analizar({"sql": "select * from clientes", "estatico": False})
    # El fingerprint y las tablas se devuelven igual; los hallazgos no se han pedido.
    assert r["hallazgos"] is None and r["tablas"] == ["clientes"] and r["fingerprint"]


def test_endpoint_con_error_de_sintaxis_no_hay_analisis_estatico():
    r = analizar({"sql": "select * form clientes"})
    assert r["valido"] is False and r["hallazgos"] is None and r["fingerprint"] is None
