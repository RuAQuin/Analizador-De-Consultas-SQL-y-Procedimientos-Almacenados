"""Módulo 2, parte 5: parámetros (ParamRef) → EXPLAIN (GENERIC_PLAN).

Los tests con BBDD objetivo necesitan PostgreSQL (se saltan si no está arrancado): crean un repositorio
«test_repo_...» y una BBDD «test_...» con una tabla, y los borran al terminar.
"""

import dataclasses
import uuid

import psycopg
import pytest
from fastapi.testclient import TestClient

from sqlanalyzer_api.app import app, conexion
from sqlanalyzer_api.plano_consultas import parametros, parsear, plan_generico
from sqlanalyzer_api.plano_consultas.plan import _nodos
from sqlanalyzer_api.plano_datos import Conexion
from sqlanalyzer_api.plano_datos.exportacion import _TABLA_REGISTRO

cliente = TestClient(app)
SIN_SERVIDOR = Conexion(host="127.0.0.1", puerto=1)


def stmt(sql):
    p = parsear(sql, formatear=False)
    assert p.valido, p.errores
    return p.sentencia.stmt


def analizar(cuerpo, con=SIN_SERVIDOR):
    app.dependency_overrides[conexion] = lambda: con
    try:
        return cliente.post("/analisis", json=cuerpo).json()
    finally:
        app.dependency_overrides.clear()


# --- ¿Tiene parámetros? ---

@pytest.mark.parametrize("sql, numeros", [
    ("select * from a where id = $1", [1]),
    ("select * from a where id = $2 or nombre = $1 or id = $2", [1, 2]),
    ("update a set nombre = $1 where id = $2", [1, 2]),
    ("select * from a where id in (select id from b where x = $3)", [3]),   # también en subconsultas
    ("with c as (select * from a where id = $1) select * from c", [1]),
    # Sin parámetros: tiene sus valores (A_Const) → parte 6.
    ("select * from a where id = 1", []),
    ("select '$1' from a", []),                                           # «$1» dentro de un texto no es un parámetro
])
def test_parametros(sql, numeros):
    assert parametros(stmt(sql)) == numeros


# --- Lectura del plan JSON ---

def test_el_plan_se_aplana_con_su_nivel_y_detalles():
    plan = {"Node Type": "Hash Join", "Join Type": "Inner", "Hash Cond": "(p.cliente_id = c.id)",
            "Startup Cost": 1.5, "Total Cost": 30.25, "Plan Rows": 100, "Plan Width": 40, "Plans": [
                {"Node Type": "Seq Scan", "Relation Name": "pedidos", "Alias": "p", "Filter": "(total > $1)",
                 "Startup Cost": 0.0, "Total Cost": 20.0, "Plan Rows": 100, "Plan Width": 20},
                {"Node Type": "Hash", "Startup Cost": 1.2, "Total Cost": 1.2, "Plan Rows": 10, "Plan Width": 20,
                 "Plans": [{"Node Type": "Index Scan", "Relation Name": "clientes", "Alias": "clientes",
                            "Index Name": "clientes_pkey", "Index Cond": "(id = $2)", "Startup Cost": 0.15,
                            "Total Cost": 1.2, "Plan Rows": 1, "Plan Width": 20}]}]}
    nodos = _nodos(plan)
    assert [(n.nivel, n.tipo) for n in nodos] == [(0, "Hash Join"), (1, "Seq Scan"), (1, "Hash"), (2, "Index Scan")]
    assert nodos[0].detalles == ["Join Type: Inner", "Hash Cond: (p.cliente_id = c.id)"]
    assert nodos[1].relacion == "pedidos p" and nodos[1].detalles == ["Filter: (total > $1)"]
    assert nodos[3].relacion == "clientes" and nodos[3].indice == "clientes_pkey"


def test_generic_plan_necesita_postgresql_16():
    p = plan_generico("select * from a where id = $1", [1], "tienda", "15.4", SIN_SERVIDOR)
    assert not p.nodos and "necesita PostgreSQL 16" in p.error


# --- Endpoint sin servidor ---

def test_sin_bbdd_se_detectan_los_parametros_pero_no_hay_plan():
    r = analizar({"sql": "select * from a where id = $1"})
    assert r["parametros"] == [1] and r["explain"] is False and r["plan"] is None


def test_sin_parametros_no_hay_plan_generico():
    r = analizar({"sql": "select * from a where id = 1"})
    assert r["parametros"] == [] and r["plan"] is None


# --- Con el PostgreSQL de Docker ---

def _servidor() -> Conexion | None:
    con = Conexion.desde_entorno()
    try:
        con.conectar(con.bd_mantenimiento).close()
        return con
    except psycopg.Error:
        return None


SERVIDOR = _servidor()
postgres = pytest.mark.skipif(SERVIDOR is None, reason="PostgreSQL no está arrancado (docker compose up -d)")


def _sql(bd, orden, *parametros_sql):
    with SERVIDOR.conectar(bd, autocommit=True) as c:
        return c.execute(orden, *parametros_sql).fetchall() if orden.lstrip().lower().startswith("select") \
            else c.execute(orden, *parametros_sql)


@pytest.fixture
def con_bbdd():
    """Repositorio de pruebas con una BBDD objetivo registrada, con la tabla «a» (10.000 filas e índice)."""
    repositorio, nombre = f"test_repo_{uuid.uuid4().hex[:8]}", f"test_{uuid.uuid4().hex[:12]}"
    _sql(SERVIDOR.bd_mantenimiento, f"CREATE DATABASE {repositorio}")
    _sql(SERVIDOR.bd_mantenimiento, f"CREATE DATABASE {nombre}")
    _sql(nombre, "CREATE TABLE a (id int PRIMARY KEY, nombre text)")
    _sql(nombre, "INSERT INTO a SELECT g, 'n' || g FROM generate_series(1, 10000) g")
    _sql(nombre, "ANALYZE a")
    _sql(repositorio, _TABLA_REGISTRO)
    _sql(repositorio, """INSERT INTO bbdd_objetivo (nombre, ddl, filas, tablas, total_filas, fichero_dump, bytes_dump)
                         VALUES (%s, 'CREATE TABLE a (id int);', '{"a": 10000}', 1, 10000, 'x.dump', 1)""", (nombre,))
    yield dataclasses.replace(SERVIDOR, bd_repositorio=repositorio), nombre
    for bd in (repositorio, nombre):
        _sql(SERVIDOR.bd_mantenimiento, f"DROP DATABASE IF EXISTS {bd} WITH (FORCE)")


@postgres
def test_select_con_parametro_da_el_plan_generico(con_bbdd):
    con, nombre = con_bbdd
    r = analizar({"sql": "select * from a where id = $1", "bbdd": nombre}, con)
    assert r["valido"] is True and r["parametros"] == [1]
    plan = r["plan"]
    assert plan["modo"] == "GENERIC_PLAN" and plan["error"] is None
    raiz = plan["nodos"][0]
    assert raiz["tipo"] == "Index Scan" and raiz["indice"] == "a_pkey" and raiz["relacion"] == "a"
    assert "Index Cond: (id = $1)" in raiz["detalles"]
    assert plan["coste"] == raiz["coste_total"] > 0


@postgres
def test_dml_con_parametros_se_planifica_sin_ejecutarse(con_bbdd):
    con, nombre = con_bbdd
    r = analizar({"sql": "delete from a where id > $1", "bbdd": nombre}, con)
    assert r["plan"]["nodos"][0]["tipo"] == "ModifyTable"
    r = analizar({"sql": "with b as (update a set nombre = $1 returning *) select count(*) from b",
                  "bbdd": nombre}, con)
    assert r["plan"]["error"] is None
    # Nada se ha ejecutado: siguen las 10.000 filas, sin cambios.
    assert _sql(nombre, "SELECT count(*), count(*) FILTER (WHERE nombre = 'n' || id) FROM a") == [(10000, 10000)]


@postgres
def test_sin_parametros_no_hay_plan_generico(con_bbdd):
    con, nombre = con_bbdd
    r = analizar({"sql": "select * from a where id = 1", "bbdd": nombre}, con)
    assert r["explain"] is True and r["parametros"] == [] and r["plan"]["modo"] == "ANALYZE"   # parte 6


@postgres
def test_error_de_postgresql_con_su_posicion(con_bbdd):
    con, nombre = con_bbdd
    sql = "select *\nfrom no_existe\nwhere id = $1"
    r = analizar({"sql": sql, "bbdd": nombre}, con)
    plan = r["plan"]
    assert not plan["nodos"] and 'relation "no_existe" does not exist' in plan["error"]
    assert (plan["linea"], plan["columna"]) == (2, 6)
    assert plan["marca"] == "from no_existe\n     ^"


@postgres
def test_columna_que_no_existe(con_bbdd):
    con, nombre = con_bbdd
    r = analizar({"sql": "  select x from a where id = $1;", "bbdd": nombre}, con)
    assert 'column "x" does not exist' in r["plan"]["error"]
    assert (r["plan"]["linea"], r["plan"]["columna"]) == (1, 10)
