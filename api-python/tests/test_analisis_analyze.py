"""Módulo 2, parte 6: valores (A_Const) → EXPLAIN (ANALYZE, BUFFERS).

Los tests con BBDD objetivo necesitan PostgreSQL (se saltan si no está arrancado). Usan la misma BBDD de pruebas
que la parte 5 (tabla «a» con 10.000 filas e índice) y comprueban que, tras cada EXPLAIN ANALYZE, nada ha cambiado.
"""

import pytest

from sqlanalyzer_api.plano_consultas import parsear
from sqlanalyzer_api.plano_consultas.plan import NodoPlan, _Efectos, _nodos
from test_analisis_plan import SIN_SERVIDOR, _sql, analizar, con_bbdd, postgres  # noqa: F401 (fixture)


def efectos(sql):
    visitante = _Efectos()
    visitante(parsear(sql, False).sentencia.stmt)
    return visitante


# --- Sin PostgreSQL ---

@pytest.mark.parametrize("sql, funciones", [
    ("select nextval('s')", ["nextval"]),
    ("select pg_catalog.setval('s', 1)", ["setval"]),
    ("select * from a where id in (select pg_advisory_lock(1))", ["pg_advisory_lock"]),
    ("with b as (select dblink_exec('x', 'delete from t')) select * from b", ["dblink_exec"]),
    # Las de transacción sí se deshacen; currval no cambia nada.
    ("select pg_advisory_xact_lock(1), currval('s'), now()", []),
])
def test_funciones_que_rollback_no_deshace(sql, funciones):
    assert list(efectos(sql).funciones) == funciones


@pytest.mark.parametrize("sql, escribe, inserciones", [
    ("select * from a", False, []),
    ("select * from a for update", True, []),
    ("delete from a where id = 1", True, []),
    ("with b as (update a set id = 1 returning *) select * from b", True, []),
    ("insert into s.a select * from b", True, ["s.a"]),
    ("merge into a using b on a.id = b.id when not matched then insert values (b.id)", True, ["a"]),
])
def test_escrituras_e_inserciones(sql, escribe, inserciones):
    e = efectos(sql)
    assert (e.escribe, e.inserciones) == (escribe, inserciones)


def test_desviacion_de_la_estimacion():
    def nodo(filas, reales, bucles=1):
        return NodoPlan(0, "Seq Scan", "a", None, 0, 1, filas, 4, filas_reales=reales, bucles=bucles)
    assert nodo(10, 100).desviacion == 10 and nodo(100, 10).desviacion == 10
    assert nodo(1, 0).desviacion == 1           # 0 filas cuenta como 1: no es un error de ×∞
    assert nodo(10, 5, bucles=0).desviacion is None   # nunca ejecutado
    assert NodoPlan(0, "Seq Scan", "a", None, 0, 1, 10, 4).desviacion is None   # sin ANALYZE


def test_sin_bbdd_no_hay_plan():
    assert analizar({"sql": "select 1"}, SIN_SERVIDOR)["plan"] is None


# --- Con el PostgreSQL de Docker ---

def _intacta(nombre):
    """La tabla «a» sigue como la creó la fixture: 10.000 filas sin cambios."""
    return _sql(nombre, "SELECT count(*), count(*) FILTER (WHERE nombre = 'n' || id) FROM a") == [(10000, 10000)]


@postgres
def test_select_con_valores_da_el_plan_real(con_bbdd):
    con, nombre = con_bbdd
    r = analizar({"sql": "select * from a where id < 100", "bbdd": nombre}, con)
    plan = r["plan"]
    assert plan["modo"] == "ANALYZE" and plan["error"] is None and plan["solo_lectura"] is True
    assert plan["motivo"] is None
    assert plan["tiempo_planificacion"] >= 0 and plan["tiempo_ejecucion"] >= 0
    raiz = plan["nodos"][0]
    assert raiz["filas_reales"] == 99 and raiz["bucles"] == 1 and raiz["tiempo"] >= 0
    assert raiz["bloques_memoria"] + raiz["bloques_disco"] > 0
    assert raiz["desviacion"] >= 1


@postgres
def test_delete_se_ejecuta_y_se_deshace(con_bbdd):
    con, nombre = con_bbdd
    r = analizar({"sql": "delete from a where id > 5000", "bbdd": nombre}, con)
    plan = r["plan"]
    assert plan["modo"] == "ANALYZE" and plan["solo_lectura"] is False
    assert plan["nodos"][0]["tipo"] == "ModifyTable"
    # Se ha ejecutado de verdad (ha leído las 5.000 filas a borrar)...
    assert plan["nodos"][1]["filas_reales"] == 5000
    # ...pero el ROLLBACK lo ha deshecho.
    assert _intacta(nombre)


@postgres
def test_cte_con_update_se_deshace(con_bbdd):
    con, nombre = con_bbdd
    r = analizar({"sql": "with b as (update a set nombre = 'x' returning *) select count(*) from b",
                  "bbdd": nombre}, con)
    assert r["plan"]["modo"] == "ANALYZE" and r["plan"]["error"] is None and r["plan"]["solo_lectura"] is False
    assert _intacta(nombre)


@postgres
def test_casilla_desmarcada_ningun_plan(con_bbdd):
    con, nombre = con_bbdd
    # Sin análisis dinámico: ni EXPLAIN ANALYZE, ni plan estimado, ni plan genérico.
    for sql in ("delete from a", "select * from a where id = $1"):
        r = analizar({"sql": sql, "bbdd": nombre, "analyze": False}, con)
        assert r["valido"] and r["plan"] is None and r["explain"] is False
        assert "«Análisis dinámico (EXPLAIN)» está desmarcado: solo análisis estático" in r["motivo"]
    assert _intacta(nombre)


@postgres
def test_con_parametros_sigue_el_plan_generico(con_bbdd):
    con, nombre = con_bbdd
    r = analizar({"sql": "select * from a where id = $1", "bbdd": nombre, "analyze": True}, con)
    assert r["plan"]["modo"] == "GENERIC_PLAN"


@postgres
def test_nextval_no_se_ejecuta(con_bbdd):
    con, nombre = con_bbdd
    _sql(nombre, "CREATE SEQUENCE s")
    r = analizar({"sql": "select nextval('s')", "bbdd": nombre}, con)
    plan = r["plan"]
    assert plan["modo"] == "EXPLAIN" and "nextval()" in plan["motivo"] and plan["nodos"]
    # La secuencia no ha avanzado: nunca se ha llamado a nextval().
    assert _sql(nombre, "SELECT is_called FROM s") == [(False,)]


@postgres
def test_insert_en_tabla_con_serial_no_se_ejecuta(con_bbdd):
    con, nombre = con_bbdd
    _sql(nombre, "CREATE TABLE c (id serial PRIMARY KEY, x int)")
    _sql(nombre, "CREATE TABLE d (id int GENERATED ALWAYS AS IDENTITY, x int)")
    for tabla, columna in (("c", "id"), ("d", "id")):
        r = analizar({"sql": f"insert into {tabla} (x) values (1)", "bbdd": nombre}, con)
        assert r["plan"]["modo"] == "EXPLAIN" and f"«{tabla}»" in r["plan"]["motivo"]
        assert f"columna {columna} usa una secuencia" in r["plan"]["motivo"]
    assert _sql(nombre, "SELECT is_called FROM c_id_seq") == [(False,)]
    # En una tabla sin secuencias, el INSERT sí se ejecuta (y se deshace).
    r = analizar({"sql": "insert into a values (20000, 'z')", "bbdd": nombre}, con)
    assert r["plan"]["modo"] == "ANALYZE" and r["plan"]["error"] is None
    assert _intacta(nombre)


@postgres
def test_funcion_que_escribe_desde_un_select_falla_en_solo_lectura(con_bbdd):
    con, nombre = con_bbdd
    _sql(nombre, "CREATE FUNCTION borra() RETURNS int LANGUAGE sql AS 'DELETE FROM a RETURNING 1'")
    r = analizar({"sql": "select borra()", "bbdd": nombre}, con)
    assert r["plan"]["modo"] == "ANALYZE" and "solo lectura" in r["plan"]["error"]
    assert _intacta(nombre)


@postgres
def test_error_al_ejecutar(con_bbdd):
    con, nombre = con_bbdd
    r = analizar({"sql": "select 1 / (id - id) from a", "bbdd": nombre}, con)
    assert "no ha podido ejecutar" in r["plan"]["error"] and "division by zero" in r["plan"]["error"]


@postgres
def test_error_de_tabla_con_su_posicion(con_bbdd):
    con, nombre = con_bbdd
    r = analizar({"sql": "select *\nfrom no_existe", "bbdd": nombre}, con)
    assert 'relation "no_existe" does not exist' in r["plan"]["error"]
    assert (r["plan"]["linea"], r["plan"]["columna"]) == (2, 6)


@postgres
def test_tiempo_maximo(con_bbdd, monkeypatch):
    monkeypatch.setattr("sqlanalyzer_api.plano_consultas.plan.TIEMPO_MAXIMO", "200ms")
    con, nombre = con_bbdd
    r = analizar({"sql": "select pg_sleep(2)", "bbdd": nombre}, con)
    assert r["plan"]["error"] == "La ejecución ha tardado más de 200ms: se ha cancelado y deshecho"


def test_ordenacion_en_disco_en_los_detalles():
    # Los bloques temporales de un nodo incluyen los de sus hijos: en cada uno solo se muestran los suyos.
    base = {"Startup Cost": 0, "Total Cost": 1, "Plan Rows": 1, "Plan Width": 4}
    sort = {**base, "Node Type": "Sort", "Sort Method": "external merge", "Sort Space Used": 2832,
            "Sort Space Type": "Disk", "Temp Read Blocks": 354, "Temp Written Blocks": 1355,
            "Plans": [{**base, "Node Type": "Seq Scan", "Temp Read Blocks": 0, "Temp Written Blocks": 0}]}
    raiz, orden, lectura = _nodos({**base, "Node Type": "Unique", "Temp Read Blocks": 354,
                                   "Temp Written Blocks": 1355, "Plans": [sort]})
    assert orden.detalles == ["Sort Method: external merge, 2.832 kB en disco",
                              "Bloques temporales (disco): 354 leídos / 1.355 escritos"]
    assert raiz.detalles == [] and lectura.detalles == []
    [memoria] = _nodos({**base, "Node Type": "Sort", "Sort Method": "quicksort", "Sort Space Used": 25,
                        "Sort Space Type": "Memory"})
    assert memoria.detalles == ["Sort Method: quicksort, 25 kB en memoria"]
