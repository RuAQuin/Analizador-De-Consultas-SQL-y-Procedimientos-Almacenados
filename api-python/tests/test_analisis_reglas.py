"""Módulo 2, parte 7.1: motor de reglas y recomendaciones.

Los tests sin PostgreSQL usan planes JSON como los que devuelve EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) (copiados
de planes reales, recortados). Los de PostgreSQL usan la BBDD de pruebas de la parte 5 (tabla «a», 10.000 filas).
"""

import pytest

from sqlanalyzer_api.plano_consultas.estatico import Hallazgo
from sqlanalyzer_api.plano_consultas.plan import ANALYZE, EXPLAIN, GENERIC_PLAN, Plan
from sqlanalyzer_api.plano_consultas.reglas import _condicion, recomendar
from test_analisis_plan import SIN_SERVIDOR, _sql, analizar, con_bbdd, postgres  # noqa: F401 (fixture)


def reglas(nodo, modo=ANALYZE, hallazgos=(), numeros=()):
    return recomendar(Plan(modo, json=[{"Plan": nodo}]), list(numeros), "DQL",
                      [Hallazgo(c, "AVISO", "m", "r") for c in hallazgos])


def codigos(nodo, **kw):
    return [r.codigo for r in reglas(nodo, **kw)]


def seq(filtro, devueltas, descartadas, bucles=1, estimadas=None, **extra):
    return {"Node Type": "Seq Scan", "Relation Name": "t", "Alias": "t", "Plan Rows": estimadas or devueltas,
            "Actual Rows": devueltas, "Actual Loops": bucles, "Filter": filtro, "Rows Removed by Filter": descartadas,
            **extra}


# --- Lectura de las condiciones del plan ---

def test_condicion():
    c = _condicion("((lower((estado)::text) = 'x'::text) AND (p.id > 5) AND ((f)::date = '2026-01-01'::date))")
    assert c.columnas == ["estado", "id", "f"] and c.mayusculas == [("lower", "estado")] and c.fechas == ["f"]
    assert ("p", "id") in c.calificadas
    assert _condicion("(txt ~~ '%55'::text)").like == ["txt"]
    assert _condicion("(txt ~~ 'a%'::text)").like == []           # comodín al final: un B-tree sirve
    assert _condicion("esto no es sql (").columnas == []


# --- Seq Scan en tabla grande que descarta mucho ---

def test_seq_scan_sin_indice():
    [r] = reglas(seq("(txt = 'x5'::text)", 1, 199_999))
    assert (r.codigo, r.gravedad, r.nodo, r.origen, r.confirmada) == ("SEQ_SCAN_SIN_INDICE", "AVISO", 0, "EXPLAIN", True)
    assert r.sql == "CREATE INDEX ON t (txt);"
    assert "lee 200.000 filas y se queda con 1" in r.evidencia


@pytest.mark.parametrize("nodo", [
    seq("(txt = 'x5'::text)", 1, 9_000),          # tabla pequeña (menos de 10.000 filas leídas)
    seq("(a < 50)", 100_000, 100_000),             # se queda con la mitad: un índice no ayuda
])
def test_seq_scan_que_no_merece_indice(nodo):
    assert codigos(nodo) == []


def test_seq_scan_en_paralelo_cuenta_todos_los_procesos():
    # 2 procesos (bucles) × 6.000 filas leídas = 12.000: tabla grande.
    assert codigos(seq("(txt = 'x'::text)", 0, 6_000, bucles=2, estimadas=1)) == ["SEQ_SCAN_SIN_INDICE"]


def test_seq_scan_grave_desde_un_millon_de_filas():
    assert reglas(seq("(txt = 'x'::text)", 0, 2_000_000, estimadas=1))[0].gravedad == "GRAVE"


def test_lower_confirmado_por_pglast_y_explain():
    rs = reglas(seq("(lower(estado) = 'pendiente'::text)", 100_000, 0, estimadas=500),
                hallazgos=["FUNCION_EN_COLUMNA", "SELECT_ASTERISCO"])
    # Lee 100.000 y devuelve 100.000: no descarta, no hay índice que proponer; pero la estimación ×200 sí.
    assert [r.codigo for r in rs] == ["ESTIMACION_FILAS"]
    assert rs[0].sql == ("CREATE STATISTICS t_lower_estado ON (lower(estado)) FROM t;\nANALYZE t;")
    assert (rs[0].origen, rs[0].relacionados) == ("pglast + EXPLAIN", ["FUNCION_EN_COLUMNA"])
    rs = reglas(seq("(lower(txt) = 'x5'::text)", 0, 100_000, bucles=2, estimadas=588),
                hallazgos=["FUNCION_EN_COLUMNA"])
    r = next(r for r in rs if r.codigo == "INDICE_EXPRESION")
    assert (r.origen, r.relacionados, r.sql) == ("pglast + EXPLAIN", ["FUNCION_EN_COLUMNA"],
                                                 "CREATE INDEX ON t (lower(txt));")


def test_like_y_fechas():
    r = reglas(seq("(txt ~~ '%55'::text)", 2_000, 198_000), hallazgos=["LIKE_COMODIN_INICIAL"])[0]
    assert r.codigo == "LIKE_SIN_TRIGRAMAS" and "gin_trgm_ops" in r.sql and r.origen == "pglast + EXPLAIN"
    r = reglas(seq("((f)::date = '2026-01-01'::date)", 0, 200_000, estimadas=1),
               hallazgos=["CONVERSION_EN_COLUMNA"])[0]
    assert r.codigo == "FECHA_SIN_RANGO" and r.sql == "CREATE INDEX ON t (f);"
    assert r.relacionados == ["CONVERSION_EN_COLUMNA"]


def test_sin_datos_reales_solo_si_pglast_lo_sospechaba():
    nodo = {"Node Type": "Seq Scan", "Relation Name": "t", "Alias": "t", "Plan Rows": 500,
            "Filter": "(lower(estado) = $1)"}
    assert codigos(nodo, modo=GENERIC_PLAN) == []
    [r] = reglas(nodo, modo=GENERIC_PLAN, hallazgos=["FUNCION_EN_COLUMNA"])
    assert (r.codigo, r.gravedad, r.confirmada) == ("INDICE_EXPRESION", "INFO", False)


# --- Estimación de filas ---

def test_estimacion_solo_en_el_origen_del_error():
    plan = {"Node Type": "Hash Join", "Plan Rows": 10, "Actual Rows": 5_000, "Actual Loops": 1,
            "Plans": [seq("((a = 1) AND (b = 2))", 5_000, 0, estimadas=10),
                      {"Node Type": "Hash", "Plan Rows": 100, "Actual Rows": 100, "Actual Loops": 1}]}
    [r] = reglas(plan)
    assert (r.codigo, r.nodo) == ("ESTIMACION_FILAS", 1)
    assert "se estimaban 10 filas y fueron 5.000" in r.evidencia
    assert r.sql == "CREATE STATISTICS t_a_b (dependencies, ndistinct) ON a, b FROM t;\nANALYZE t;"


def test_estimacion_bajo_limit_o_con_pocas_filas_no_cuenta():
    limite = {"Node Type": "Limit", "Plan Rows": 10, "Actual Rows": 10, "Actual Loops": 1,
              "Plans": [{"Node Type": "Seq Scan", "Relation Name": "t", "Plan Rows": 5_000, "Actual Rows": 10,
                         "Actual Loops": 1}]}
    assert codigos(limite) == []
    assert codigos(seq("(a = 1)", 12, 0, estimadas=1)) == []            # ×12, pero con 12 filas


# --- Index Scan con filtro, Heap Fetches, bitmaps ---

def test_index_scan_con_filtro_indice_compuesto():
    [r] = reglas({"Node Type": "Index Scan", "Index Name": "t_pkey", "Relation Name": "t", "Alias": "t",
                  "Plan Rows": 1, "Actual Rows": 1, "Actual Loops": 1, "Index Cond": "(id < 50000)",
                  "Filter": "(txt = 'x5'::text)", "Rows Removed by Filter": 49_998})
    # Primero la columna de igualdad (txt) y después la de rango (id).
    assert r.codigo == "INDICE_COMPUESTO" and r.sql == "CREATE INDEX ON t (txt, id);"


def test_indice_con_las_igualdades_primero():
    [r] = reglas(seq("((a < 5) AND (b = 3) AND (c = d))", 1, 50_000))
    assert r.sql == "CREATE INDEX ON t (b, a, c, d);"      # c = d compara dos columnas: no es un valor


def test_heap_fetches():
    nodo = {"Node Type": "Index Only Scan", "Index Name": "t_pkey", "Relation Name": "t", "Plan Rows": 980,
            "Actual Rows": 999, "Actual Loops": 1, "Heap Fetches": 999}
    assert reglas(nodo)[0].sql == "VACUUM (ANALYZE) t;"
    assert codigos({**nodo, "Heap Fetches": 50}) == []


def test_bitmap_lossy_y_bitmap_and():
    plan = {"Node Type": "Bitmap Heap Scan", "Relation Name": "t", "Plan Rows": 53, "Actual Rows": 54,
            "Actual Loops": 1, "Lossy Heap Blocks": 120, "Rows Removed by Index Recheck": 3_000,
            "Plans": [{"Node Type": "BitmapAnd", "Plan Rows": 53, "Actual Rows": 0, "Actual Loops": 1, "Plans": [
                {"Node Type": "Bitmap Index Scan", "Index Name": "t_a_idx", "Plan Rows": 1980, "Actual Rows": 2000,
                 "Actual Loops": 1, "Index Cond": "(a = 5)"},
                {"Node Type": "Bitmap Index Scan", "Index Name": "t_b_idx", "Plan Rows": 5327, "Actual Rows": 5406,
                 "Actual Loops": 1, "Index Cond": "(b = 7)"}]}]}
    rs = {r.codigo: r for r in reglas(plan)}
    assert set(rs) == {"BITMAP_LOSSY", "BITMAP_AND"}
    assert rs["BITMAP_AND"].sql == "CREATE INDEX ON t (a, b);" and rs["BITMAP_AND"].nodo == 1
    assert "work_mem" in rs["BITMAP_LOSSY"].sql


# --- Nested Loop: bucles y condición del JOIN ---

def test_seq_scan_interior_con_muchos_bucles_es_grave():
    plan = {"Node Type": "Nested Loop", "Join Type": "Inner", "Plan Rows": 2941, "Actual Rows": 2500,
            "Actual Loops": 1, "Join Filter": "((p.t_id)::text = t.txt)", "Rows Removed by Join Filter": 499_997_500,
            "Plans": [{"Node Type": "Seq Scan", "Parent Relationship": "Outer", "Relation Name": "t", "Alias": "t",
                       "Plan Rows": 100_000, "Actual Rows": 100_000, "Actual Loops": 1},
                      {"Node Type": "Seq Scan", "Parent Relationship": "Inner", "Relation Name": "p", "Alias": "p",
                       "Plan Rows": 5000, "Actual Rows": 5000, "Actual Loops": 100_000}]}
    # El Join Filter es el mismo problema que los bucles: una sola recomendación.
    [r] = reglas(plan)
    assert (r.codigo, r.gravedad, r.nodo) == ("BUCLES_SEQ_SCAN", "GRAVE", 2)
    assert r.sql == "CREATE INDEX ON p (t_id);"     # solo la columna de p, no t.txt


def test_index_scan_interior_solo_si_el_externo_se_equivoca():
    def plan(estimadas):
        return {"Node Type": "Nested Loop", "Plan Rows": 5000, "Actual Rows": 5000, "Actual Loops": 1, "Plans": [
            {"Node Type": "Seq Scan", "Parent Relationship": "Outer", "Relation Name": "p", "Alias": "p",
             "Plan Rows": estimadas, "Actual Rows": 5000, "Actual Loops": 1},
            {"Node Type": "Index Scan", "Parent Relationship": "Inner", "Index Name": "t_pkey", "Relation Name": "t",
             "Plan Rows": 1, "Actual Rows": 1, "Actual Loops": 5000}]}
    assert codigos(plan(5000)) == []
    # Las dos, en el orden del plan: la estimación es del nodo externo (1) y los bucles del interior (2).
    assert codigos(plan(10)) == ["ESTIMACION_FILAS", "BUCLES_ALTOS"]


def test_join_filtro():
    plan = {"Node Type": "Nested Loop", "Plan Rows": 6, "Actual Rows": 6, "Actual Loops": 1,
            "Join Filter": "((p.t_id + t.id) = 7)", "Rows Removed by Join Filter": 494_994,
            "Plans": [{"Node Type": "Seq Scan", "Parent Relationship": "Outer", "Relation Name": "p",
                       "Plan Rows": 5000, "Actual Rows": 5000, "Actual Loops": 1},
                      {"Node Type": "Materialize", "Parent Relationship": "Inner", "Plan Rows": 99,
                       "Actual Rows": 99, "Actual Loops": 5000}]}
    assert codigos(plan) == ["JOIN_FILTRO"]


# --- Function Scan, CTE Scan y memoria ---

def test_funcion_sin_rows():
    real = {"Node Type": "Function Scan", "Function Name": "fset", "Alias": "x", "Plan Rows": 1000,
            "Actual Rows": 5, "Actual Loops": 1}
    assert reglas(real)[0].sql == "ALTER FUNCTION fset ROWS 5;"
    estimado = {"Node Type": "Function Scan", "Function Name": "fset", "Plan Rows": 1000}
    [r] = reglas(estimado, modo=EXPLAIN)
    assert r.codigo == "FUNCION_FILAS" and r.sql is None and not r.confirmada


def test_funcion_de_postgresql_no_se_modifica():
    nodo = {"Node Type": "Function Scan", "Function Name": "regexp_split_to_table", "Plan Rows": 1000,
            "Actual Rows": 3, "Actual Loops": 1}
    plan = Plan(ANALYZE, json=[{"Plan": nodo}], funciones_sistema=["regexp_split_to_table"])
    [r] = recomendar(plan, [], "DQL")
    assert r.codigo == "FUNCION_FILAS" and r.sql is None and "no la modifiques" in r.recomendacion


def test_cte_que_filtra_casi_todo():
    plan = {"Node Type": "CTE Scan", "CTE Name": "c", "Alias": "c", "Plan Rows": 1, "Actual Rows": 1,
            "Actual Loops": 1, "Filter": "(id = 5)", "Rows Removed by Filter": 199_999,
            "Plans": [{"Node Type": "Seq Scan", "Parent Relationship": "InitPlan", "Relation Name": "t",
                       "Plan Rows": 200_000, "Actual Rows": 200_000, "Actual Loops": 1}]}
    [r] = reglas(plan)
    assert r.codigo == "CTE_FILTRA" and "NOT MATERIALIZED" in r.recomendacion


def test_ordenacion_y_hash_en_disco():
    sort = {"Node Type": "Sort", "Plan Rows": 200_000, "Actual Rows": 200_000, "Actual Loops": 1,
            "Sort Key": ["txt"], "Sort Method": "external merge", "Sort Space Used": 5840, "Sort Space Type": "Disk"}
    assert reglas(sort)[0].sql == "SET work_mem = '16MB';"
    assert codigos({**sort, "Sort Space Type": "Memory"}) == []
    hash_ = {"Node Type": "Hash", "Plan Rows": 200_000, "Actual Rows": 200_000, "Actual Loops": 1,
             "Hash Batches": 128, "Peak Memory Usage": 117}
    assert reglas(hash_)[0].codigo == "HASH_EN_DISCO"


# --- Orden, parámetros y casos sin plan ---

def test_parametros_sin_valores():
    [r] = recomendar(None, [1, 2], "DQL")
    assert (r.codigo, r.origen, r.confirmada) == ("PARAMETROS_SIN_VALORES", "pglast", True) and "$1, $2" in r.mensaje
    assert recomendar(None, [1], "DDL") == []
    assert recomendar(None, [], "DQL") == []


def test_plan_con_error_no_da_recomendaciones():
    assert recomendar(Plan(ANALYZE, error="relation does not exist"), [], "DQL") == []


def test_de_mas_grave_a_menos():
    plan = {"Node Type": "Hash Join", "Plan Rows": 1, "Actual Rows": 1, "Actual Loops": 1, "Plans": [
        seq("(txt = 'x'::text)", 0, 50_000, estimadas=1),
        seq("(txt = 'y'::text)", 0, 2_000_000, estimadas=1)]}
    assert [r.gravedad for r in reglas(plan)] == ["GRAVE", "AVISO"]


def test_sin_bbdd_solo_la_de_parametros():
    r = analizar({"sql": "select * from a where id = $1"}, SIN_SERVIDOR)
    assert [x["codigo"] for x in r["recomendaciones"]] == ["PARAMETROS_SIN_VALORES"]


# --- Con el PostgreSQL de Docker ---

@postgres
def test_lower_confirmado_en_postgresql(con_bbdd):
    con, nombre = con_bbdd
    r = analizar({"sql": "select * from a where lower(nombre) = 'n5'", "bbdd": nombre}, con)
    rs = {x["codigo"]: x for x in r["recomendaciones"]}
    indice = rs["INDICE_EXPRESION"]
    assert indice["origen"] == "pglast + EXPLAIN" and indice["confirmada"] is True
    assert indice["relacionados"] == ["FUNCION_EN_COLUMNA"]
    assert indice["sql"] == "CREATE INDEX ON a (lower(nombre));"
    assert r["plan"]["nodos"][indice["nodo"]]["tipo"] == "Seq Scan"


@postgres
def test_sin_analisis_estatico_no_se_cruzan_los_hallazgos(con_bbdd):
    con, nombre = con_bbdd
    r = analizar({"sql": "select * from a where lower(nombre) = 'n5'", "bbdd": nombre, "estatico": False}, con)
    indice = next(x for x in r["recomendaciones"] if x["codigo"] == "INDICE_EXPRESION")
    assert indice["origen"] == "EXPLAIN" and indice["relacionados"] == []


@postgres
def test_filtro_sin_indice_en_postgresql(con_bbdd):
    con, nombre = con_bbdd
    r = analizar({"sql": "select * from a where nombre = 'n5'", "bbdd": nombre}, con)
    [x] = r["recomendaciones"]
    assert x["codigo"] == "SEQ_SCAN_SIN_INDICE" and x["sql"] == "CREATE INDEX ON a (nombre);"
    # La BBDD no cambia: el SQL propuesto solo se muestra.
    assert _sql(nombre, "SELECT count(*) FROM pg_indexes WHERE tablename = 'a'") == [(1,)]


@postgres
def test_por_clave_primaria_sin_recomendaciones(con_bbdd):
    con, nombre = con_bbdd
    assert analizar({"sql": "select * from a where id = 5", "bbdd": nombre}, con)["recomendaciones"] == []


@postgres
def test_parametros_con_plan_generico(con_bbdd):
    con, nombre = con_bbdd
    r = analizar({"sql": "select * from a where lower(nombre) = $1", "bbdd": nombre}, con)
    rs = {x["codigo"]: x for x in r["recomendaciones"]}
    assert rs["PARAMETROS_SIN_VALORES"]["confirmada"] is True
    assert rs["INDICE_EXPRESION"]["confirmada"] is False and rs["INDICE_EXPRESION"]["gravedad"] == "INFO"


@postgres
def test_funcion_del_sistema_y_del_usuario(con_bbdd):
    con, nombre = con_bbdd
    _sql(nombre, "CREATE FUNCTION f() RETURNS SETOF int LANGUAGE plpgsql AS 'BEGIN RETURN NEXT 1; END'")
    sistema, usuario = (analizar({"sql": f"select * from {f}", "bbdd": nombre}, con)["recomendaciones"][0]
                        for f in ("regexp_split_to_table('a,b', ',') t", "f()"))
    assert sistema["codigo"] == "FUNCION_FILAS" and sistema["sql"] is None
    assert usuario["sql"] == "ALTER FUNCTION f ROWS 1;"
