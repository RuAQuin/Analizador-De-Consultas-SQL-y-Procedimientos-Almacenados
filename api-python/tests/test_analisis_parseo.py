"""Módulo 2, parte 2: ¿parsea con pglast? Error de sintaxis con línea, columna y marca; SQL formateado.

No necesitan PostgreSQL: con un error de sintaxis la API ni siquiera se conecta con el servidor.
"""

import pytest
from fastapi.testclient import TestClient

from sqlanalyzer_api.app import app, conexion
from sqlanalyzer_api.plano_consultas import marca_error, parsear
from sqlanalyzer_api.plano_datos import Conexion, parsear_ddl

cliente = TestClient(app)
# Puerto 1: ahí no escucha ningún PostgreSQL. Si la API intentara conectarse, el error sería otro.
SIN_SERVIDOR = Conexion(host="127.0.0.1", puerto=1)


def analizar(cuerpo):
    app.dependency_overrides[conexion] = lambda: SIN_SERVIDOR
    try:
        return cliente.post("/analisis", json=cuerpo).json()
    finally:
        app.dependency_overrides.clear()


def unico_error(p):
    assert not p.valido
    [e] = p.errores
    return e


# --- Parsea ---

def test_consulta_valida_y_formateada():
    p = parsear("select c.nombre, count(*) from clientes c join pedidos p on p.cliente_id=c.id group by c.nombre")
    assert p.valido and p.tipo == "SelectStmt"
    assert p.formateado == ("SELECT c.nombre\n     , count(*)\nFROM clientes AS c\n"
                            "     INNER JOIN pedidos AS p ON p.cliente_id = c.id\nGROUP BY c.nombre")


def test_el_formato_conserva_los_comentarios():
    p = parsear("-- clientes activos\nselect * from clientes where activo")
    assert p.formateado.startswith("-- clientes activos\nSELECT *")


def test_sin_formatear():
    p = parsear("select 1", formatear=False)
    assert p.valido and p.formateado is None


def test_punto_y_coma_final():
    assert parsear("select 1;").valido


@pytest.mark.parametrize("sql, tipo", [
    ("UPDATE clientes SET nombre = 'x' WHERE id = $1", "UpdateStmt"),
    ("CREATE INDEX ON clientes (nombre)", "IndexStmt"),
    ("VACUUM clientes", "VacuumStmt"),
    ("CALL mi_procedimiento()", "CallStmt"),
])
def test_tipos_de_sentencia(sql, tipo):
    assert parsear(sql).tipo == tipo


# --- Errores de sintaxis ---

def test_error_con_linea_columna_y_marca():
    e = unico_error(p := parsear("SELECT * FORM clientes"))
    assert (e.mensaje, e.linea, e.columna) == ('Error de sintaxis: syntax error at or near "FORM"', 1, 10)
    assert p.marca == "SELECT * FORM clientes\n         ^"


def test_error_en_otra_linea_con_tabulador():
    p = parsear("-- clientes\nSELECT *\n\tFORM x y")
    e = unico_error(p)
    assert (e.linea, e.columna) == (3, 2)
    # El tabulador se copia en la marca para que «^» quede debajo de FORM.
    assert p.marca == "\tFORM x y\n\t^"


def test_error_con_tildes_y_enes_antes():
    # pglast descuadra la posición con caracteres de más de un byte: se corrige.
    p = parsear("-- categoría\nSELECT 'ñññ', '€😀' FORM x")
    e = unico_error(p)
    assert (e.linea, e.columna) == (2, 25)  # la «x» (FORM se toma como alias)
    assert p.marca == "SELECT 'ñññ', '€😀' FORM x\n" + " " * 24 + "^"


def test_error_al_final():
    p = parsear("SELECT nombre FROM clientes WHERE")
    e = unico_error(p)
    assert "end of input" in e.mensaje and (e.linea, e.columna) == (1, 34)
    assert p.marca == "SELECT nombre FROM clientes WHERE\n" + " " * 33 + "^"


def test_saltos_de_linea_de_windows():
    # Los navegadores envían el texto de un textarea con \r\n: la marca no lleva el \r.
    p = parsear("SELECT *\r\nFORM x")
    assert (p.errores[0].linea, p.errores[0].columna) == (2, 1)
    assert p.marca == "FORM x\n^"


@pytest.mark.parametrize("sql", ["", "   ", " ; ", "-- solo un comentario", "/* nada */ ;"])
def test_sin_sentencias(sql):
    assert "No hay ninguna sentencia SQL" in unico_error(parsear(sql)).mensaje


def test_una_sola_sentencia():
    p = parsear("SELECT 1;\n  SELECT 2;\nSELECT 3")
    e = unico_error(p)
    assert "Escribe una sola sentencia: hay 3" in e.mensaje
    assert (e.linea, e.columna) == (2, 3) and p.marca == "  SELECT 2;\n  ^"


# --- Funciones, procedimientos y bloques DO: también se valida el cuerpo ---

def test_funcion_plpgsql_correcta():
    p = parsear("CREATE FUNCTION f(int) RETURNS int LANGUAGE plpgsql AS $$ BEGIN RETURN $1 + 1; END $$")
    assert p.valido and p.tipo == "CreateFunctionStmt"


def test_procedimiento_plpgsql_con_error_en_el_cuerpo():
    e = unico_error(parsear("CREATE PROCEDURE p() LANGUAGE plpgsql AS $$ BEGIN retun; END $$"))
    assert e.mensaje == ('Error de sintaxis en el cuerpo del procedimiento «p» (PL/pgSQL): '
                         'syntax error at or near "retun"')
    assert (e.linea, e.columna) == (1, 51)


def test_error_plpgsql_en_otra_linea_con_marca():
    # El parser de PL/pgSQL no da la posición: se busca en el cuerpo la palabra del mensaje.
    p = parsear("CREATE PROCEDURE subir(n int) LANGUAGE plpgsql AS $$\nBEGIN\n  UPDTE a SET id = id + n;\nEND\n$$")
    e = unico_error(p)
    assert (e.linea, e.columna) == (3, 3)
    assert p.marca == "  UPDTE a SET id = id + n;\n  ^"


def test_error_plpgsql_con_la_palabra_repetida_queda_sin_posicion():
    # «1» aparece dos veces en el cuerpo: no se sabe cuál es.
    p = parsear("DO $$ BEGIN PERFORM 1; PERFORM 1 1; END $$")
    e = unico_error(p)
    assert 'near "1"' in e.mensaje and e.linea is None and p.marca is None


def test_funcion_sql_con_error_en_el_cuerpo_tiene_posicion():
    p = parsear("CREATE FUNCTION g() RETURNS int LANGUAGE sql AS $$ selec 1 $$")
    e = unico_error(p)
    assert "en el cuerpo de la función «g» (SQL)" in e.mensaje and (e.linea, e.columna) == (1, 52)


def test_funcion_sql_correcta():
    assert parsear("CREATE FUNCTION h() RETURNS int LANGUAGE sql AS $$ SELECT 1 $$").valido


def test_bloque_do():
    assert parsear("DO $$ BEGIN RAISE NOTICE 'hola'; END $$").valido
    assert "en el cuerpo del bloque DO" in unico_error(parsear("DO $$ BEGIN retun; END $$")).mensaje


# --- La marca ---

def test_marca_en_la_primera_columna():
    assert marca_error("FORM x", 0) == "FORM x\n^"


# --- Paso 1 del módulo 1: la misma corrección de la posición con tildes ---

def test_ddl_con_tildes_antes_del_error():
    r = parsear_ddl("-- Tabla de categorías\nCREATE TABLE categorías (id int PRIMARY KEY,, nombre text);")
    [e] = r.errores
    assert (e.linea, e.columna) == (2, 45)


# --- Endpoint ---

def test_endpoint_con_error_de_sintaxis_no_se_conecta():
    # Con BBDD y el servidor apagado: si se conectara, el error sería «No se ha podido conectar».
    r = analizar({"sql": "SELECT * FORM clientes", "bbdd": "tienda"})
    assert r["valido"] is False
    assert r["errores"] == [{"mensaje": 'Error de sintaxis: syntax error at or near "FORM"', "linea": 1, "columna": 10}]
    assert r["marca"] == "SELECT * FORM clientes\n         ^"
    assert r["formateado"] is None and r["sentencia"] is None


def test_endpoint_formatea_si_se_pide():
    assert analizar({"sql": "select a from t", "formatear": True})["formateado"] == "SELECT a\nFROM t"
    sin = analizar({"sql": "select a from t", "formatear": False})
    assert sin["valido"] is True and sin["formateado"] is None and sin["sentencia"] == "SelectStmt"


def test_endpoint_varias_sentencias():
    r = analizar({"sql": "select 1; select 2"})
    assert r["valido"] is False and "una sola sentencia" in r["errores"][0]["mensaje"]
