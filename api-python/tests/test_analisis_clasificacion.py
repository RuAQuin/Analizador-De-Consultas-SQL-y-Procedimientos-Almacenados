"""Módulo 2, parte 4: ¿SELECT o DML? Si no, solo análisis estático.

Los tests del endpoint con BBDD objetivo necesitan PostgreSQL (se saltan si no está arrancado): crean un
repositorio «test_repo_...» y una BBDD «test_...», y los borran al terminar.
"""

import dataclasses
import uuid

import psycopg
import pytest
from fastapi.testclient import TestClient

from sqlanalyzer_api.app import app, conexion
from sqlanalyzer_api.plano_consultas import aviso_tipo, categoria, clasificar, parsear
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


# --- Categoría de cada sentencia ---

@pytest.mark.parametrize("sql, cat", [
    # DQL
    ("select 1", "DQL"),
    ("values (1), (2)", "DQL"),
    ("with x as (select 1) select * from x", "DQL"),
    # DML
    ("insert into a values (1)", "DML"),
    ("update a set id = 1 where id = 2", "DML"),
    ("delete from a where id = 1", "DML"),
    ("merge into a using b on a.id = b.id when matched then delete", "DML"),
    # DDL
    ("create table t (id int)", "DDL"),
    ("alter table a add column x int", "DDL"),
    ("drop table a", "DDL"),
    ("truncate a", "DDL"),
    ("create index on a (id)", "DDL"),
    ("create view v as select 1", "DDL"),
    ("create table t2 as select * from a", "DDL"),
    ("select * into nueva from a", "DDL"),          # SELECT ... INTO crea una tabla
    ("comment on table a is 'x'", "DDL"),
    ("alter table a rename to b", "DDL"),
    ("create function f() returns int language sql as $$ select 1 $$", "DDL"),
    ("create procedure p() language sql as $$ select 1 $$", "DDL"),
    # DCL (CREATE ROLE empieza por Create pero no es DDL)
    ("grant select on a to r", "DCL"),
    ("revoke select on a from r", "DCL"),
    ("create role r", "DCL"),
    ("drop role r", "DCL"),
    # TCL
    ("begin", "TCL"),
    ("commit", "TCL"),
    ("savepoint x", "TCL"),
    # Utilidad
    ("vacuum a", "Utilidad"),
    ("analyze a", "Utilidad"),
    ("reindex table a", "Utilidad"),
    ("call p()", "Utilidad"),
    ("do $$ begin end $$", "Utilidad"),
    ("set work_mem = '64MB'", "Utilidad"),
    ("copy a to stdout", "Utilidad"),
    ("explain select 1", "Utilidad"),
])
def test_categorias(sql, cat):
    assert categoria(stmt(sql)) == cat


# --- ¿Se hará EXPLAIN? ---

@pytest.mark.parametrize("sql", ["select 1", "update a set id = 1 where id = 2"])
def test_dql_y_dml_con_bbdd_admiten_explain(sql):
    c = clasificar(stmt(sql), "tienda")
    assert c.explain is True
    assert "admite EXPLAIN; se analizará su plan de ejecución en «tienda»" in c.motivo


def test_dql_sin_bbdd_solo_analisis_estatico():
    c = clasificar(stmt("select 1"), None)
    assert (c.categoria, c.explain) == ("DQL", False)
    assert c.motivo == "DQL: admitiría EXPLAIN, pero no hay BBDD objetivo donde ejecutarlo: solo análisis estático"


@pytest.mark.parametrize("sql, motivo", [
    ("create index on a (id)", "DDL: las sentencias de definición (CREATE, ALTER, DROP...) no tienen plan de ejecución"),
    ("grant select on a to r", "DCL: las sentencias de permisos (GRANT, REVOKE...) no tienen plan de ejecución"),
    ("begin", "TCL: las sentencias de control de transacciones (BEGIN, COMMIT...) no tienen plan de ejecución"),
    ("vacuum a", "Utilidad: VacuumStmt no tiene plan de ejecución"),
    ("select * into nueva from a", "DDL: SELECT ... INTO crea una tabla"),
    ("explain select 1", "escribe la consulta sin EXPLAIN"),
    ("call p()", "analiza las consultas de su cuerpo una a una"),
])
def test_el_resto_solo_analisis_estatico_aunque_haya_bbdd(sql, motivo):
    c = clasificar(stmt(sql), "tienda")
    assert c.explain is False
    assert motivo in c.motivo and c.motivo.endswith("solo análisis estático")


# --- Aviso si el tipo elegido no coincide ---

def test_aviso_procedimiento_que_es_una_consulta():
    assert aviso_tipo(stmt("select 1"), "PROCEDIMIENTO") == (
        "Has marcado «Procedimiento», pero es una sentencia DQL (SelectStmt): se analiza igual")


@pytest.mark.parametrize("sql", ["call p()", "do $$ begin end $$",
                                 "create procedure p() language sql as $$ select 1 $$"])
def test_aviso_consulta_que_es_un_procedimiento(sql):
    assert "Has marcado «Consulta», pero es un procedimiento" in aviso_tipo(stmt(sql), "CONSULTA")


@pytest.mark.parametrize("sql, tipo", [("select 1", "CONSULTA"), ("call p()", "PROCEDIMIENTO")])
def test_sin_aviso_si_coincide(sql, tipo):
    assert aviso_tipo(stmt(sql), tipo) is None


# --- Endpoint ---

def test_endpoint_ddl():
    r = analizar({"sql": "create index on clientes (nombre)"})
    assert (r["categoria"], r["explain"]) == ("DDL", False)
    assert "solo análisis estático" in r["motivo"]


def test_endpoint_aviso_del_tipo():
    r = analizar({"sql": "select 1", "tipo": "PROCEDIMIENTO"})
    assert r["avisos"] == ["Has marcado «Procedimiento», pero es una sentencia DQL (SelectStmt): se analiza igual"]


def test_endpoint_con_error_de_sintaxis_no_se_clasifica():
    r = analizar({"sql": "select * form a"})
    assert r["categoria"] is None and r["explain"] is False and r["motivo"] is None


# --- Con el PostgreSQL de Docker: la BBDD objetivo cuenta ---

def _servidor() -> Conexion | None:
    con = Conexion.desde_entorno()
    try:
        con.conectar(con.bd_mantenimiento).close()
        return con
    except psycopg.Error:
        return None


SERVIDOR = _servidor()
postgres = pytest.mark.skipif(SERVIDOR is None, reason="PostgreSQL no está arrancado (docker compose up -d)")


def _sql(bd, orden, *parametros):
    with SERVIDOR.conectar(bd, autocommit=True) as c:
        c.execute(orden, *parametros)


@pytest.fixture
def con_bbdd():
    """Repositorio de pruebas con una BBDD objetivo registrada y existente."""
    repositorio, nombre = f"test_repo_{uuid.uuid4().hex[:8]}", f"test_{uuid.uuid4().hex[:12]}"
    _sql(SERVIDOR.bd_mantenimiento, f"CREATE DATABASE {repositorio}")
    _sql(SERVIDOR.bd_mantenimiento, f"CREATE DATABASE {nombre}")
    _sql(repositorio, _TABLA_REGISTRO)
    _sql(repositorio, """INSERT INTO bbdd_objetivo (nombre, ddl, filas, tablas, total_filas, fichero_dump, bytes_dump)
                         VALUES (%s, 'CREATE TABLE a (id int);', '{"a": 1}', 1, 1, 'x.dump', 1)""", (nombre,))
    yield dataclasses.replace(SERVIDOR, bd_repositorio=repositorio), nombre
    for bd in (repositorio, nombre):
        _sql(SERVIDOR.bd_mantenimiento, f"DROP DATABASE IF EXISTS {bd} WITH (FORCE)")


@postgres
def test_endpoint_select_con_bbdd_admite_explain(con_bbdd):
    con, nombre = con_bbdd
    r = analizar({"sql": "select id from a where id > 3", "bbdd": nombre}, con)
    assert r["valido"] is True and (r["categoria"], r["explain"]) == ("DQL", True)
    assert f"se analizará su plan de ejecución en «{nombre}»" in r["motivo"]


@postgres
def test_endpoint_vacuum_con_bbdd_solo_analisis_estatico(con_bbdd):
    con, nombre = con_bbdd
    r = analizar({"sql": "vacuum a", "bbdd": nombre}, con)
    assert r["valido"] is True and (r["categoria"], r["explain"]) == ("Utilidad", False)
