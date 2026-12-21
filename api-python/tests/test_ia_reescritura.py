"""Parte 7.4: Ollama reescribe la consulta y PostgreSQL verifica que devuelve lo mismo.

Los tests sin BBDD usan un Ollama falso y, para el flujo, una comparación falsa. Los de la comparación de verdad
necesitan PostgreSQL (se saltan si no está arrancado): usan la BBDD de pruebas de la parte 5 (tabla «a» con 10.000
filas), que se borra al terminar, y comprueban que la comparación nunca modifica nada.
"""

import json

import httpx
import pytest

from sqlanalyzer_api.ia import ClienteOllama, Hechos
from sqlanalyzer_api.ia import reescritura
from sqlanalyzer_api.ia.reescritura import _SIN_CAMBIOS, _Original, _revisar, motivo, reescribir
from sqlanalyzer_api.plano_consultas import Columna, Comparacion, NodoPlan, Plan, comparar, parsear, plan_real
from test_analisis_plan import _sql, analizar, con_bbdd, postgres  # noqa: F401 (fixture)

MODELO = "qwen2.5-coder:3b"
SQL = "select * from a order by id"
COLUMNAS = [Columna("id", "integer"), Columna("nombre", "text")]


def plan(modo="ANALYZE", solo_lectura=True, tiempo=40.0):
    nodo = NodoPlan(0, "Seq Scan", "a", None, 0.0, 100.0, 10, 40, [], tiempo, 10, 1, 5, 0)
    return Plan(modo, nodos=[nodo], solo_lectura=solo_lectura, json=[{"Execution Time": tiempo}])


def hechos(sql=SQL, p=None, bbdd="bd", conexion="con"):
    return Hechos(sql=sql, hallazgos=None, plan=p if p is not None else plan(), recomendaciones=[], bbdd=bbdd,
                  conexion=conexion)


# Respuesta válida (vacía) para las secciones de la 7.3, que aquí no importan.
_OTRAS = {"explicaciones": [], "resumen": "", "pasos": [], "practicas": [], "observaciones": []}


def ollama_falso(propuestas, llamadas=None):
    """Ollama falso: a cada petición de reescritura responde con la siguiente propuesta."""
    propuestas = list(propuestas)

    def responder(peticion: httpx.Request) -> httpx.Response:
        if peticion.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": MODELO}]})
        if peticion.url.path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": MODELO, "size": 10, "size_vram": 10}]})
        cuerpo = json.loads(peticion.content)
        respuesta = _OTRAS
        if "Reescribe esta consulta" in cuerpo["messages"][1]["content"]:
            if llamadas is not None:
                llamadas.append(cuerpo)
            respuesta = propuestas.pop(0)
        return httpx.Response(200, json={"message": {"content": json.dumps(respuesta)}})
    return ClienteOllama(url="http://ollama-falso", modelo=MODELO, timeout=5, transporte=httpx.MockTransport(responder))


def propuesta(sql="select id, nombre from a order by id", cambios=("Escribe las columnas en lugar de SELECT *",)):
    return {"sql": sql, "cambios": list(cambios)}


# --- ¿Se puede reescribir? ---

@pytest.mark.parametrize("h, esperado", [
    (hechos(bbdd=None, conexion=None), "No hay plan de la BBDD objetivo"),
    (hechos(p=Plan("ANALYZE", error="falla")), "No hay plan de la BBDD objetivo"),
    (hechos(p=plan("EXPLAIN")), "«Permitir EXPLAIN ANALYZE»"),
    (hechos(p=plan(solo_lectura=False)), "Solo se reescriben consultas de lectura"),
    (hechos("select random(), id from a"), "Usa random()"),
    (hechos("select * from a limit 5"), "LIMIT u OFFSET sin ORDER BY"),
    (hechos("select * from a order by id limit 5"), None),
    (hechos("select now(), id from a"), None),     # now() vale lo mismo en toda la transacción.
])
def test_cuando_se_puede_reescribir(h, esperado):
    m = motivo(h)
    assert m is None if esperado is None else esperado in m


# --- Revisión con pglast (sin BBDD) ---

@pytest.mark.parametrize("nuevo, esperado", [
    (None, "no ha devuelto ninguna consulta"),
    ("select * form a", "no es SQL válido"),
    ("select 1; select 2", "no es SQL válido"),
    ("delete from a", "no es una consulta de lectura"),
    ("select * into b from a", "no es una consulta de lectura"),
    ("select id, nombre from a order by id for update", "escribe, bloquea filas"),
    ("select nextval('s'), id, nombre from a order by id", "escribe, bloquea filas"),
    ("select random(), id, nombre from a order by id", "usa random()"),
    ("SELECT *\n  FROM a ORDER BY id;", _SIN_CAMBIOS),            # La misma consulta escrita de otra forma.
    ("select id, nombre from a", "no conserva el ORDER BY"),
    ("select id, nombre from a order by nombre", "no conserva el ORDER BY"),
    ("select x.id, x.nombre from a x order by x.id", None),        # Otro alias: mismo orden.
])
def test_revisar_la_propuesta(nuevo, esperado):
    motivo_, _ = _revisar(nuevo, _Original(SQL))
    assert motivo_ is None if esperado is None else esperado in motivo_


def test_no_puede_anadir_malas_practicas():
    motivo_, _ = _revisar("select * from a order by id", _Original("select id, nombre from a order by id"))
    assert motivo_.startswith("añade malas prácticas: SELECT *")


# --- Flujo (comparación falsa) ---

@pytest.fixture
def bbdd_falsa(monkeypatch):
    """Sustituye la BBDD: columnas de la original, comparaciones (en orden) y tiempo de la reescrita."""
    estado = {"comparaciones": [], "columnas": (COLUMNAS, None), "tiempo": 10.0, "comparadas": []}

    def comparar_falso(original, nueva, bbdd, conexion):
        estado["comparadas"].append(nueva)
        return estado["comparaciones"].pop(0)
    monkeypatch.setattr(reescritura, "comparar", comparar_falso)
    monkeypatch.setattr(reescritura, "columnas", lambda sql, bbdd, conexion: estado["columnas"])
    monkeypatch.setattr(reescritura, "plan_real", lambda *a: plan(tiempo=estado["tiempo"]))
    return estado


def iguales(filas=10):
    return Comparacion(COLUMNAS, COLUMNAS, filas=filas, faltan=0, sobran=0)


def test_reescritura_verificada(bbdd_falsa):
    bbdd_falsa["comparaciones"] = [iguales()]
    llamadas = []
    cambios = ("Escribe las columnas en lugar de SELECT *", "Crea un índice sobre id", "No hay cambios necesarios")
    resumen, items, descartados = reescribir(ollama_falso([propuesta(cambios=cambios)], llamadas), hechos())
    assert (resumen, descartados) == (None, 0)
    i = items[0]
    assert i["sql"] == "SELECT id\n     , nombre\nFROM a\nORDER BY id"     # Formateado por pglast.
    # Crear índices no se hace reescribiendo: no es un cambio del SQL.
    assert i["cambios"] == ["Escribe las columnas en lugar de SELECT *"]
    assert i["resueltos"][0].startswith("SELECT *")
    assert i["texto"].startswith("Verificada: devuelve lo mismo que la original con los datos actuales (10 fila(s), "
                                 "2 columna(s)")
    assert i["sugerencia"] == ("Tiempo de ejecución: 40,000 ms la original y 10,000 ms la reescrita (una ejecución de "
                               "cada una: orientativo).")
    assert i["verificacion"] == {"filas": 10, "columnas": 2, "tiempo_original_ms": 40.0, "tiempo_reescrita_ms": 10.0}
    # El modelo recibe las columnas de la original y sus malas prácticas.
    contenido = llamadas[0]["messages"][1]["content"]
    assert '"columnas": ["id", "nombre"]' in contenido and "SELECT *" in contenido


def test_si_no_devuelve_lo_mismo_se_le_dice_por_que_y_lo_corrige(bbdd_falsa):
    bbdd_falsa["comparaciones"] = [Comparacion(COLUMNAS, COLUMNAS, filas=10, faltan=1, sobran=0), iguales()]
    llamadas = []
    resumen, items, descartados = reescribir(ollama_falso([propuesta("select distinct id, nombre from a order by id"),
                                                           propuesta()], llamadas), hechos())
    assert len(items) == 1 and descartados == 1
    correccion = llamadas[1]["messages"]
    assert correccion[2]["role"] == "assistant" and "select distinct" in correccion[2]["content"]
    assert correccion[3]["content"].startswith("Esa consulta no vale: le faltan 1 fila(s) de la original.")


def test_tras_dos_intentos_no_se_muestra_nada(bbdd_falsa):
    bbdd_falsa["comparaciones"] = [Comparacion(COLUMNAS, [COLUMNAS[0]])]
    resumen, items, descartados = reescribir(ollama_falso([propuesta("select id from a order by id"),
                                                           propuesta("select id, nombre from a")]), hechos())
    assert items == [] and descartados == 2
    assert resumen.startswith("La IA no ha conseguido una reescritura que devuelva lo mismo que la original "
                              "(2 intentos; el último no conserva el ORDER BY")
    # La segunda ni llega a PostgreSQL: pglast ya ve que pierde el orden.
    assert bbdd_falsa["comparadas"] == ["select id from a order by id"]


def test_lo_que_el_modelo_no_puede_arreglar_no_se_reintenta(bbdd_falsa):
    bbdd_falsa["comparaciones"] = [Comparacion(COLUMNAS, COLUMNAS, error="La comparación ha tardado más de 10s")]
    llamadas = []
    resumen, items, descartados = reescribir(ollama_falso([propuesta()], llamadas), hechos())
    assert resumen == "No se ha podido verificar la reescritura: La comparación ha tardado más de 10s."
    assert (items, descartados, len(llamadas)) == ([], 1, 1)


def test_el_error_de_postgresql_si_se_le_pasa_al_modelo(bbdd_falsa):
    bbdd_falsa["comparaciones"] = [Comparacion(COLUMNAS, error="PostgreSQL no la acepta: column \"idd\" does not exist",
                                               error_reescrita=True), iguales()]
    llamadas = []
    _, items, descartados = reescribir(ollama_falso([propuesta("select idd, nombre from a order by id"),
                                                     propuesta()], llamadas), hechos())
    assert len(items) == 1 and descartados == 1
    assert 'column "idd" does not exist' in llamadas[1]["messages"][3]["content"]


def test_sin_cambios(bbdd_falsa):
    resumen, items, _ = reescribir(ollama_falso([propuesta(SQL, ())]), hechos())
    assert items == [] and resumen.startswith("La IA no propone ninguna reescritura")


def test_sin_las_columnas_de_la_original_no_se_pide_nada(bbdd_falsa):
    bbdd_falsa["columnas"] = ([], "no se puede conectar")
    llamadas = []
    resumen, items, _ = reescribir(ollama_falso([], llamadas), hechos())
    assert resumen == "No se ha podido preparar la reescritura: no se puede conectar." and llamadas == []


def test_avisa_si_es_mas_lenta_o_si_no_hay_filas(bbdd_falsa):
    bbdd_falsa["comparaciones"], bbdd_falsa["tiempo"] = [iguales(filas=0)], 90.0
    _, items, _ = reescribir(ollama_falso([propuesta()]), hechos())
    assert "ninguna de las dos devuelve filas" in items[0]["texto"]
    assert items[0]["sugerencia"].endswith("La reescrita es más lenta: mejora la legibilidad, no el tiempo.")


# --- Con el PostgreSQL de Docker ---

@pytest.fixture
def con_b(con_bbdd):
    """La BBDD de pruebas con otra tabla «b» con una fila repetida, un NULL y una columna json, y una función que
    borra filas de «a»."""
    con, nombre = con_bbdd
    _sql(nombre, "CREATE FUNCTION borra() RETURNS int LANGUAGE sql VOLATILE AS 'DELETE FROM a RETURNING 1'")
    _sql(nombre, "CREATE TABLE b (id int, x int, j json)")
    _sql(nombre, "INSERT INTO b VALUES (1, 1, '{}'), (2, 1, '{}'), (2, 1, '{}'), (3, NULL, '{}')")
    return con, nombre


@postgres
@pytest.mark.parametrize("original, nueva, iguales_, motivo_, corregible", [
    ("select id from b", "select id from b -- comentario al final", True, None, False),
    ("select id from b", "select distinct id from b", False, "le faltan 1 fila(s) de la original", False),
    ("select id, x from b", "select id from b", False, "devuelve otras columnas: (id integer) en lugar de", False),
    ("select id, x from b", "select id, x::bigint as x from b", False, "(id integer, x bigint)", False),
    ("select id from b", "select idd from b", False, 'PostgreSQL no la acepta: column "idd" does not exist', True),
    # NOT IN y NOT EXISTS solo se diferencian con NULL: aquí lo hay.
    ("select id from b where x not in (select 2)", "select id from b where not exists (select 1 where x = 2)",
     False, "devuelve 1 fila(s) que la original no devuelve", False),
    ("select j from b", "select j from b where true", False, "no se puede verificar", False),
])
def test_comparar(con_b, original, nueva, iguales_, motivo_, corregible):
    con, nombre = con_b
    r = comparar(original, nueva, nombre, con)
    assert r.iguales is iguales_
    assert r.motivo is None if motivo_ is None else motivo_ in r.motivo
    assert r.error_reescrita is corregible


@postgres
def test_comparar_nunca_modifica_nada(con_b):
    con, nombre = con_b
    # PostgreSQL ni la acepta dentro de la comparación.
    r = comparar("select * from a", "with x as (delete from a returning *) select * from x", nombre, con)
    assert not r.iguales and "data-modifying statement" in r.motivo
    # Una función que borra: la transacción es de solo lectura.
    r = comparar("select 1 as id", "select borra() as id", nombre, con)
    assert not r.iguales and "read-only transaction" in r.motivo
    assert _sql(nombre, "SELECT count(*) FROM a") == [(10000,)]


@postgres
def test_reescritura_verificada_de_verdad(con_bbdd):
    con, nombre = con_bbdd
    sql = "select * from a where id < 100"
    p = plan_real(sql, parsear(sql, False).sentencia.stmt, "DQL", True, nombre, con)
    h = Hechos(sql=sql, hallazgos=None, plan=p, recomendaciones=[], bbdd=nombre, conexion=con)
    resumen, items, descartados = reescribir(
        ollama_falso([propuesta("select id, nombre from a where id < 50"),         # Faltan filas.
                      propuesta("select id, nombre from a where id < 100")]), h)
    assert descartados == 1 and items[0]["verificacion"]["filas"] == 99
    assert items[0]["verificacion"]["tiempo_reescrita_ms"] >= 0


@postgres
def test_analisis_con_ia_reescribe_con_la_bbdd_objetivo(con_bbdd):
    from sqlanalyzer_api.app import cola, ollama
    from sqlanalyzer_api.app import app
    from sqlanalyzer_api.ia import ColaTareas
    from test_ia_redaccion import esperar, por_seccion
    con, nombre = con_bbdd
    tareas = ColaTareas()
    app.dependency_overrides[ollama] = lambda: ollama_falso([propuesta("select id, nombre from a where id < 100")])
    app.dependency_overrides[cola] = lambda: tareas
    r = analizar({"sql": "select * from a where id < 100", "bbdd": nombre, "ia": True}, con)
    s = por_seccion(esperar(tareas, r["tarea_ia"]["id"]).resultado)["reescritura"]
    assert s["estado"] == "hecha" and s["items"][0]["verificacion"]["filas"] == 99
    assert s["confirmada"] is True


# --- Con el Ollama de verdad (se salta si no está arrancado o no tiene el modelo) ---

@postgres
def test_ollama_real_reescribe(con_bbdd):
    c = ClienteOllama.desde_entorno()
    if not c.estado().disponible:
        pytest.skip("Ollama no disponible")
    con, nombre = con_bbdd
    sql = "select * from a where id < 100"
    p = plan_real(sql, parsear(sql, False).sentencia.stmt, "DQL", True, nombre, con)
    resumen, items, _ = reescribir(c, Hechos(sql=sql, hallazgos=None, plan=p, recomendaciones=[], bbdd=nombre,
                                             conexion=con))
    # El modelo puede no acertar; lo que se muestra, siempre verificado.
    for i in items:
        assert i["verificacion"]["filas"] == 99
    assert items or resumen
