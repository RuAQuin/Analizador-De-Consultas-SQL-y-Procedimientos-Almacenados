"""Módulo 2: procedimientos, funciones y bloques DO. Cada sentencia de su cuerpo se analiza como una consulta: con
los valores de su llamada (CALL) si llega con ella; si no, parametrizada (variables → $1, $2...) y con un aviso.

Los tests con BBDD objetivo necesitan PostgreSQL (se saltan si no está arrancado): usan la BBDD de pruebas de la
parte 5 (tabla «a» con 10.000 filas e índice), que se borra al terminar.
"""

import pytest
from pglast import parse_sql

from sqlanalyzer_api.plano_consultas import parsear
from sqlanalyzer_api.plano_consultas.rutinas import MAX_SENTENCIAS, rutina
from test_analisis_plan import _sql, analizar, con_bbdd, postgres  # noqa: F401 (fixture)

PROCEDIMIENTO = """CREATE OR REPLACE PROCEDURE consultar_tabla(
    IN p_id INTEGER,
    INOUT resultado REFCURSOR
)
LANGUAGE plpgsql
AS $$
DECLARE
    r record;
    v_n int;
BEGIN
    OPEN resultado FOR
        SELECT *
        FROM a
        WHERE id = p_id;
    SELECT count(*) INTO v_n FROM a WHERE id > v_n;
    IF v_n > 0 THEN
        FOR r IN SELECT id FROM a WHERE nombre = 'n1' LOOP
            UPDATE a SET nombre = nombre WHERE id = r.id;
        END LOOP;
    END IF;
    EXECUTE 'SELECT 1';
END;
$$;"""

FUNCION = """CREATE OR REPLACE FUNCTION consultar_tabla(p_id INTEGER)
RETURNS SETOF a
LANGUAGE sql
AS $$
    SELECT *
    FROM a
    WHERE id = p_id OR id = $1;
$$;"""


def sentencias(sql):
    r = rutina(sql, parsear(sql, False).sentencia.stmt)
    return [(s.linea, s.analizada, s.variables) for s in r.sentencias]


# --- Sentencias del cuerpo (sin BBDD) ---

def test_procedimiento_plpgsql():
    r = rutina(PROCEDIMIENTO, parsear(PROCEDIMIENTO, False).sentencia.stmt)
    assert (r.tipo, r.nombre, r.lenguaje, r.motivo) == ("PROCEDIMIENTO", "consultar_tabla", "plpgsql", None)
    # En el orden del cuerpo, con su línea; el INTO y la condición del IF no son sentencias; EXECUTE tampoco.
    assert sentencias(PROCEDIMIENTO) == [
        (11, "SELECT * FROM a WHERE id = $1", ["p_id"]),
        (15, "SELECT count(*) FROM a WHERE id > $1", ["v_n"]),
        (17, "SELECT id FROM a WHERE nombre = 'n1'", []),
        (18, "UPDATE a SET nombre = nombre WHERE id = $1", ["r.id"]),     # campo de un record
    ]
    assert r.sentencias[0].sql == "SELECT * FROM a WHERE id = p_id"     # tal como está, en una línea


def test_funcion_sql():
    r = rutina(FUNCION, parsear(FUNCION, False).sentencia.stmt)
    assert (r.tipo, r.lenguaje) == ("FUNCION", "sql")
    # $1 es su primer parámetro: el mismo que p_id.
    assert sentencias(FUNCION) == [(5, "SELECT * FROM a WHERE id = $1 OR id = $1", ["p_id"])]


def test_varias_sentencias_en_una_funcion_sql():
    sql = "CREATE FUNCTION f(x int) RETURNS void LANGUAGE sql AS $$\nDELETE FROM a WHERE id = x;\nSELECT 1;\n$$"
    assert sentencias(sql) == [(2, "DELETE FROM a WHERE id = $1", ["x"]), (3, "SELECT 1", [])]


def test_bloque_do():
    sql = "DO $$\nDECLARE n int := 5;\nBEGIN\n  PERFORM * FROM a WHERE id = n;\nEND $$"
    r = rutina(sql, parsear(sql, False).sentencia.stmt)
    assert (r.tipo, r.nombre) == ("DO", None)
    assert sentencias(sql) == [(4, "SELECT * FROM a WHERE id = 5", [])]
    # Si el bloque le da otro valor (INTO o :=), no se usa el inicial.
    sql = "DO $$\nDECLARE n int := 5; m int := 1;\nBEGIN\n  SELECT max(id) INTO n FROM a; m := 2;\n  PERFORM * FROM a WHERE id = n AND x = m;\nEND $$"
    assert sentencias(sql)[-1] == (5, "SELECT * FROM a WHERE id = $1 AND x = $2", ["n", "m"])


def test_columna_que_no_es_variable_no_se_cambia():
    sql = "CREATE FUNCTION f(p int) RETURNS int LANGUAGE sql AS $$ SELECT x.id FROM a x WHERE x.nombre = 'p' $$"
    assert sentencias(sql) == [(1, "SELECT x.id FROM a AS x WHERE x.nombre = 'p'", [])]


@pytest.mark.parametrize("sql, motivo", [
    ("CREATE FUNCTION f() RETURNS int LANGUAGE c AS 'lib', 'f'", "No tiene cuerpo"),
    ("CREATE FUNCTION f() RETURNS int LANGUAGE plpython3u AS $$ return 1 $$", "Está escrita en plpython3u"),
])
def test_rutinas_que_no_se_pueden_analizar(sql, motivo):
    r = rutina(sql, parsear(sql, False).sentencia.stmt)
    assert r.sentencias == [] and motivo in r.motivo


def test_como_mucho_max_sentencias():
    cuerpo = "\n".join(f"SELECT {i};" for i in range(MAX_SENTENCIAS + 3))
    sql = f"CREATE FUNCTION f() RETURNS int LANGUAGE sql AS $$\n{cuerpo}\n$$"
    r = rutina(sql, parsear(sql, False).sentencia.stmt)
    assert (len(r.sentencias), r.omitidas) == (MAX_SENTENCIAS, 3)


def test_una_consulta_no_es_una_rutina():
    assert rutina("select 1", parsear("select 1", False).sentencia.stmt) is None


GUION_PROCEDIMIENTO = """CREATE OR REPLACE PROCEDURE consultar_tabla(
    IN p_id INTEGER,
    INOUT resultado REFCURSOR
)
LANGUAGE plpgsql
AS $$
BEGIN
    OPEN resultado FOR
        SELECT *
        FROM mi_tabla
        WHERE id = p_id;
END;
$$;

-- Consultar el registro con id = 5
BEGIN;
CALL consultar_tabla(5, 'mi_cursor');
FETCH ALL FROM mi_cursor;
COMMIT;"""

GUION_FUNCION = """CREATE OR REPLACE FUNCTION consultar_tabla(p_id INTEGER)
RETURNS SETOF mi_tabla
LANGUAGE sql
AS $$
    SELECT *
    FROM mi_tabla
    WHERE id = p_id;
$$;

-- Ejecutar la función
SELECT * FROM consultar_tabla(5);"""


# --- Guion: la definición y sus llamadas ---

def test_separar_el_guion():
    from sqlanalyzer_api.plano_consultas.guion import separar
    g = separar(GUION_PROCEDIMIENTO)
    assert g.definicion.startswith("CREATE OR REPLACE PROCEDURE") and g.error is None
    assert g.llamadas == ["BEGIN", "CALL consultar_tabla(5, 'mi_cursor')", "FETCH ALL FROM mi_cursor", "COMMIT"]
    assert separar("select 1") is None and separar("select 1; select 2") is None
    assert "«DELETE FROM a» no lo es" in separar("CREATE FUNCTION f() RETURNS int LANGUAGE sql AS $$ SELECT 1 $$;\n"
                                                 "DELETE FROM a").error


def _con_valores(guion):
    from sqlanalyzer_api.plano_consultas.guion import separar, valores_llamada
    g = separar(guion)
    stmt = parse_sql(g.definicion)[0].stmt
    return [(s.analizada, s.variables, s.valores)
            for s in rutina(g.definicion, stmt, valores_llamada(g, stmt)).sentencias]


def test_valores_del_call_y_del_select():
    assert _con_valores(GUION_PROCEDIMIENTO) == [("SELECT * FROM mi_tabla WHERE id = 5", [], ["p_id = 5"])]
    assert _con_valores(GUION_FUNCION) == [("SELECT * FROM mi_tabla WHERE id = 5", [], ["p_id = 5"])]


def test_valores_por_posicion_por_nombre_y_por_defecto():
    guion = ("CREATE FUNCTION f(integer, p_desde date DEFAULT '2024-01-01', p_x int DEFAULT 3) RETURNS SETOF a "
             "LANGUAGE sql AS $$ SELECT * FROM a WHERE id = $1 AND fecha > p_desde AND x = p_x $$;\n"
             "SELECT * FROM f(7, p_x => -2);")
    assert _con_valores(guion) == [("SELECT * FROM a WHERE id = 7 AND fecha > '2024-01-01' AND x = -2", [],
                                     ["$1 = 7", "p_desde = '2024-01-01'", "p_x = -2"])]


def test_en_el_call_van_los_out():
    guion = ("CREATE PROCEDURE p(IN a int, OUT total bigint, IN b text) LANGUAGE plpgsql AS $$ BEGIN "
             "SELECT count(*) INTO total FROM t WHERE x = a AND y = b; END $$;\nCALL p(1, NULL, 'hola');")
    assert _con_valores(guion) == [("SELECT count(*) FROM t WHERE x = 1 AND y = 'hola'", [], ["a = 1", "b = 'hola'"])]


def test_sin_valor_constante_queda_el_parametro():
    guion = "CREATE FUNCTION g(p int) RETURNS int LANGUAGE sql AS $$ SELECT x FROM t WHERE id = p $$;\nSELECT g(id) FROM t;"
    assert _con_valores(guion) == [("SELECT x FROM t WHERE id = $1", ["p"], [])]


def test_variable_interna_sin_valor_y_parametro_con_valor():
    guion = ("CREATE PROCEDURE p(p_id int) LANGUAGE plpgsql AS $$ DECLARE v_n int; BEGIN "
             "SELECT count(*) INTO v_n FROM t WHERE id = p_id AND n > v_n; END $$;\nCALL p(3);")
    assert _con_valores(guion) == [("SELECT count(*) FROM t WHERE id = 3 AND n > $1", ["v_n"], ["p_id = 3"])]


def test_parametro_que_el_cuerpo_modifica_no_toma_el_valor_de_la_llamada():
    guion = ("CREATE PROCEDURE p(p_id int, p_x int) LANGUAGE plpgsql AS $$ BEGIN p_id := p_id + 1; "
             "DELETE FROM t WHERE id = p_id AND x = p_x; END $$;\nCALL p(5, 7);")
    assert _con_valores(guion) == [("DELETE FROM t WHERE id = $1 AND x = 7", ["p_id"], ["p_x = 7"])]


# --- POST /analisis ---

def test_sin_bbdd_solo_el_analisis_estatico_de_cada_sentencia():
    r = analizar({"sql": PROCEDIMIENTO, "tipo": "PROCEDIMIENTO"})
    assert r["valido"] and r["rutina"]["tipo"] == "PROCEDIMIENTO"
    assert "se analizan las 4 sentencias de su cuerpo una a una como consultas" in r["motivo"]
    primera = r["rutina"]["sentencias"][0]
    assert primera["variables"] == ["p_id"] and primera["analisis"]["parametros"] == [1]
    assert primera["analisis"]["hallazgos"][0]["codigo"] == "SELECT_ASTERISCO"
    assert primera["analisis"]["plan"] is None
    # Sin CALL: parametrizada, y se avisa de por qué.
    assert primera["aviso"].startswith("No hay ninguna llamada (CALL) que dé valores a sus parámetros: se analiza "
                                       "como consulta parametrizada ($1 = p_id)")
    assert r["avisos"] == []    # tipo «Procedimiento» y es un procedimiento


def test_sin_bbdd_con_call_la_sentencia_con_sus_valores():
    r = analizar({"sql": GUION_FUNCION, "tipo": "PROCEDIMIENTO", "formatear": True})
    s = r["rutina"]["sentencias"][0]
    assert (s["analizada"], s["valores"], s["aviso"]) == ("SELECT * FROM mi_tabla WHERE id = 5", ["p_id = 5"], None)
    # El mismo análisis que la consulta escrita a mano.
    a = analizar({"sql": "SELECT * FROM mi_tabla WHERE id = 5", "formatear": True})
    for campo in ("sentencia", "formateado", "fingerprint", "tablas", "hallazgos", "parametros", "categoria"):
        assert s["analisis"][campo] == a[campo], campo


def test_en_el_guion_solo_llamadas():
    r = analizar({"sql": "CREATE FUNCTION f() RETURNS int LANGUAGE sql AS $$ SELECT 1 $$;\nDROP TABLE a",
                  "tipo": "PROCEDIMIENTO"})
    assert not r["valido"] and "solo se admiten sus llamadas" in r["errores"][0]["mensaje"]


def test_una_consulta_no_trae_rutina():
    assert analizar({"sql": "select 1"})["rutina"] is None


# --- Con el PostgreSQL de Docker ---

@postgres
def test_sin_call_cada_sentencia_con_su_plan_generico(con_bbdd):
    con, nombre = con_bbdd
    r = analizar({"sql": PROCEDIMIENTO, "tipo": "PROCEDIMIENTO", "bbdd": nombre}, con)
    planes = [s["analisis"]["plan"] for s in r["rutina"]["sentencias"]]
    # Con variables: plan genérico (y aviso); sin variables, como cualquier consulta: EXPLAIN ANALYZE.
    assert [p["modo"] for p in planes] == ["GENERIC_PLAN", "GENERIC_PLAN", "ANALYZE", "GENERIC_PLAN"]
    assert [s["aviso"] is not None for s in r["rutina"]["sentencias"]] == [True, True, False, True]
    assert all(p["error"] is None for p in planes)
    assert planes[0]["nodos"][0]["indice"] == "a_pkey"      # WHERE id = $1: por el índice
    # El UPDATE del bucle no se ha ejecutado (tiene la variable r.id: plan genérico).
    assert _sql(nombre, "SELECT count(*) FROM a WHERE nombre = 'n' || id") == [(10000,)]
    # El procedimiento no se ha creado.
    assert _sql(nombre, "SELECT count(*) FROM pg_proc WHERE proname = 'consultar_tabla'") == [(0,)]


@postgres
def test_funcion_con_su_plan(con_bbdd):
    con, nombre = con_bbdd
    r = analizar({"sql": FUNCION, "tipo": "PROCEDIMIENTO", "bbdd": nombre}, con)
    sentencia = r["rutina"]["sentencias"][0]
    assert sentencia["analisis"]["plan"]["modo"] == "GENERIC_PLAN" and sentencia["analisis"]["plan"]["error"] is None


@pytest.fixture
def con_mi_tabla(con_bbdd):
    """La BBDD de pruebas con la tabla «mi_tabla» de los ejemplos (1.000 filas e índice)."""
    con, nombre = con_bbdd
    _sql(nombre, "CREATE TABLE mi_tabla (id int PRIMARY KEY, x int)")
    _sql(nombre, "INSERT INTO mi_tabla SELECT g, g * 10 FROM generate_series(1, 1000) g")
    _sql(nombre, "ANALYZE mi_tabla")
    return con, nombre


@postgres
@pytest.mark.parametrize("guion", [GUION_PROCEDIMIENTO, GUION_FUNCION])
def test_con_call_el_mismo_analisis_que_la_consulta(con_mi_tabla, guion):
    con, nombre = con_mi_tabla
    r = analizar({"sql": guion, "tipo": "PROCEDIMIENTO", "bbdd": nombre}, con)
    assert r["valido"] and r["sentencia"] == "CreateFunctionStmt" and r["tarea_ia"] is None
    (s,) = r["rutina"]["sentencias"]
    assert (s["analizada"], s["valores"], s["aviso"]) == ("SELECT * FROM mi_tabla WHERE id = 5", ["p_id = 5"], None)
    v = s["analisis"]
    # Estático y dinámico (EXPLAIN ANALYZE con id = 5), como la consulta escrita a mano.
    a = analizar({"sql": "SELECT * FROM mi_tabla WHERE id = 5", "bbdd": nombre}, con)
    assert [h["codigo"] for h in v["hallazgos"]] == [h["codigo"] for h in a["hallazgos"]] == ["SELECT_ASTERISCO"]
    assert v["plan"]["modo"] == a["plan"]["modo"] == "ANALYZE"
    assert v["plan"]["nodos"][0]["indice"] == "mi_tabla_pkey" and v["plan"]["nodos"][0]["filas_reales"] == 1
    assert v["plan"]["tiempo_ejecucion"] is not None and v["parametros"] == []
    # No se ha creado la rutina ni se ha ejecutado el CALL.
    assert _sql(nombre, "SELECT count(*) FROM pg_proc WHERE proname = 'consultar_tabla'") == [(0,)]


@postgres
def test_con_call_sin_analisis_dinamico_ningun_plan(con_mi_tabla):
    con, nombre = con_mi_tabla
    r = analizar({"sql": GUION_FUNCION, "tipo": "PROCEDIMIENTO", "bbdd": nombre, "analyze": False}, con)
    v = r["rutina"]["sentencias"][0]["analisis"]
    assert v["plan"] is None and v["explain"] is False


@postgres
def test_con_call_un_delete_se_deshace(con_mi_tabla):
    con, nombre = con_mi_tabla
    guion = ("CREATE PROCEDURE borrar_fila(p_id int) LANGUAGE plpgsql AS $$ BEGIN DELETE FROM mi_tabla WHERE id = p_id; "
             "END $$;\nCALL borrar_fila(5);")
    r = analizar({"sql": guion, "tipo": "PROCEDIMIENTO", "bbdd": nombre}, con)
    v = r["rutina"]["sentencias"][0]["analisis"]
    # Como un DELETE escrito a mano: EXPLAIN ANALYZE y ROLLBACK.
    assert r["rutina"]["sentencias"][0]["analizada"] == "DELETE FROM mi_tabla WHERE id = 5"
    assert v["plan"]["modo"] == "ANALYZE" and v["plan"]["error"] is None
    assert _sql(nombre, "SELECT count(*) FROM mi_tabla") == [(1000,)]
