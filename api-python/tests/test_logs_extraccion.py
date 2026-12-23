"""Módulo 3, punto 3.2: búsqueda de las consultas de un log JPA/Hibernate (POST /logs/extraer). No usa PostgreSQL."""

from fastapi.testclient import TestClient

from sqlanalyzer_api.app import app
from sqlanalyzer_api.plano_logs import extraccion, extraer

cliente = TestClient(app)


def test_show_sql_en_una_linea_sin_valores():
    texto = ("2024-05-01 10:00:00 INFO arrancando\n"
             "Hibernate: select u1_0.id,u1_0.nombre from usuario u1_0 where u1_0.id=? and u1_0.activo=?\n"
             "otra línea\n")
    [c] = extraer(texto).consultas
    assert c.linea == 2
    assert c.sql == "select u1_0.id,u1_0.nombre from usuario u1_0 where u1_0.id=? and u1_0.activo=?"
    assert c.analizable == "select u1_0.id,u1_0.nombre from usuario u1_0 where u1_0.id=$1 and u1_0.activo=$2"
    assert c.valores == () and c.parametros == 2


def test_format_sql_en_varias_lineas():
    texto = ("Hibernate: \n"
             "    select\n"
             "        u1_0.id\n"
             "    from\n"
             "        usuario u1_0\n"
             "\n"
             "    no es parte de la consulta: hay una línea en blanco antes\n"
             "Hibernate: \n"
             "    delete from usuario where id=?\n")
    resultado = extraer(texto)
    assert [(c.linea, c.sql) for c in resultado.consultas] == [
        (1, "select u1_0.id from usuario u1_0"), (8, "delete from usuario where id=?")]
    assert resultado.total == 2


def test_valores_de_hibernate_6():
    texto = ("Hibernate: select * from usuario where id=? and nombre=? and activo=? and baja=? and saldo=?\n"
             "2024-05-01 TRACE o.h.orm.jdbc.bind : binding parameter (1:INTEGER) <- [5]\n"
             "2024-05-01 TRACE o.h.orm.jdbc.bind : binding parameter (2:VARCHAR) <- [O'Brien]\n"
             "2024-05-01 TRACE o.h.orm.jdbc.bind : binding parameter (3:BOOLEAN) <- [true]\n"
             "2024-05-01 TRACE o.h.orm.jdbc.bind : binding parameter (4:TIMESTAMP) <- [null]\n"
             "2024-05-01 TRACE o.h.orm.jdbc.bind : binding parameter (5:NUMERIC) <- [10.50]\n")
    [c] = extraer(texto).consultas
    assert c.valores == ("5", "'O''Brien'", "TRUE", "NULL", "10.50")
    assert c.analizable == ("select * from usuario where id=5 and nombre='O''Brien' and activo=TRUE and baja=NULL "
                            "and saldo=10.50")


def test_valores_de_hibernate_5():
    texto = ("Hibernate: select * from pedido where id=? and fecha>?\n"
             "TRACE BasicBinder - binding parameter [1] as [BIGINT] - [7]\n"
             "TRACE BasicBinder - binding parameter [2] as [DATE] - [2024-01-01]\n")
    [c] = extraer(texto).consultas
    assert c.analizable == "select * from pedido where id=7 and fecha>'2024-01-01'"


def test_si_falta_algun_valor_queda_parametrizada():
    texto = ("Hibernate: select * from t where a=? and b=?\n"
             "binding parameter (1:INTEGER) <- [5]\n"
             "Hibernate: select * from t where c=?\n"
             "binding parameter (1:INTEGER) <- [9]\n")
    primera, segunda = extraer(texto).consultas
    # Los valores de la segunda no se mezclan con la primera.
    assert primera.analizable == "select * from t where a=$1 and b=$2" and primera.valores == ()
    assert segunda.analizable == "select * from t where c=9"


def test_lote_usa_los_valores_de_la_primera_ejecucion():
    texto = ("Hibernate: insert into t (a) values (?)\n"
             "binding parameter (1:INTEGER) <- [1]\n"
             "binding parameter (1:INTEGER) <- [2]\n")
    [c] = extraer(texto).consultas
    assert c.analizable == "insert into t (a) values (1)"


def test_interrogaciones_en_cadenas_y_comentarios_no_son_parametros():
    texto = "Hibernate: /* ¿load? */ select '¿?', \"a?\" from t where x=?\n"
    [c] = extraer(texto).consultas
    assert c.parametros == 1
    assert c.analizable == "/* ¿load? */ select '¿?', \"a?\" from t where x=$1"


def test_consulta_sin_parametros_y_entrada_vacia():
    [c] = extraer("Hibernate: select count(*) from t\nHibernate:\n").consultas
    assert c.analizable == c.sql and c.parametros == 0


def test_log_sin_consultas():
    resultado = extraer("2024-05-01 INFO Started Application\n")
    assert resultado.consultas == [] and resultado.total == 0


def test_limite_de_consultas(monkeypatch):
    monkeypatch.setattr(extraccion, "MAX_CONSULTAS", 2)
    resultado = extraer("Hibernate: select 1\n" * 3)
    assert len(resultado.consultas) == 2 and resultado.total == 3


def test_endpoint():
    respuesta = cliente.post("/logs/extraer", json={"texto": "x\nHibernate: select * from t where id=?\n"})
    assert respuesta.status_code == 200
    assert respuesta.json() == {"total": 1, "consultas": [
        {"linea": 2, "sql": "select * from t where id=?", "analizable": "select * from t where id=$1",
         "valores": [], "parametros": 1}]}
