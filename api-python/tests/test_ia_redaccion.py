"""Parte 7.3: Ollama redacta el análisis (legibilidad, plan, recomendaciones y opinión estática).

Con un Ollama falso que responde según la sección que se le pide: no hace falta Ollama ni GPU. Se comprueba sobre
todo lo que NO debe pasar: que se muestre algo que no cuadra con los hechos. El último test usa el Ollama de verdad
y se salta si no está arrancado o no tiene el modelo.
"""

import json
import threading
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from sqlanalyzer_api.app import app, cola, conexion, ollama
from sqlanalyzer_api.ia import ClienteOllama, ColaTareas, Hechos, redactar
from sqlanalyzer_api.ia.redaccion import (Cifras, MAX_NODOS, choca_con_el_motor, hechos_plan, secciones,
                                           tiempos_propios)
from sqlanalyzer_api.plano_consultas import Hallazgo, NodoPlan, Plan, Recomendacion
from sqlanalyzer_api.plano_datos import Conexion

MODELO = "qwen2.5-coder:3b"

SQL = "select * from pedidos p, clientes c where p.id_cliente = c.id_cliente and lower(p.estado) = 'enviado'"

HALLAZGOS = [
    Hallazgo("SELECT_ASTERISCO", "AVISO", "SELECT *: se leen todas las columnas, también las que no se usan",
             "Escribe solo las columnas que necesitas", posicion=7),
    Hallazgo("FUNCION_EN_COLUMNA", "AVISO", "lower() sobre una columna en la condición: un índice normal no sirve",
             "Crea un índice sobre la expresión", posicion=79),
]


def nodo(nivel, tipo, relacion=None, coste=100.0, filas=10, tiempo=None, filas_reales=None, bucles=None, detalles=()):
    return NodoPlan(nivel, tipo, relacion, None, 0.0, coste, filas, 40, list(detalles), tiempo, filas_reales, bucles,
                    5 if bucles else None, 0 if bucles else None)


PLAN = Plan("ANALYZE", nodos=[
    nodo(0, "Hash Join", coste=2500.0, filas=500, tiempo=30.0, filas_reales=480, bucles=1),
    nodo(1, "Seq Scan", "pedidos p", coste=2000.0, filas=500, tiempo=25.0, filas_reales=480, bucles=1,
         detalles=["Filter: (lower((estado)::text) = 'enviado'::text)", "Rows Removed by Filter: 99520"]),
    nodo(1, "Hash", coste=300.0, filas=1000, tiempo=2.5, filas_reales=1000, bucles=1),
    nodo(2, "Seq Scan", "clientes c", coste=280.0, filas=1000, tiempo=1.5, filas_reales=1000, bucles=1),
])

RECOMENDACIONES = [
    Recomendacion("INDICE_EXPRESION", "AVISO", "lower(estado) en el filtro impide usar un índice sobre estado",
                  "Crea el índice sobre la expresión lower(estado)",
                  evidencia="Seq Scan en pedidos p: lee 100.000 filas y se queda con 480",
                  sql="CREATE INDEX ON pedidos (lower(estado));", origen="pglast + EXPLAIN", confirmada=True, nodo=1,
                  relacionados=["FUNCION_EN_COLUMNA"]),
]

HECHOS = Hechos(sql=SQL, hallazgos=HALLAZGOS, plan=PLAN, recomendaciones=RECOMENDACIONES)

# Respuestas correctas del modelo para cada sección.
BIEN = {
    "legibilidad": {"explicaciones": [
        {"ref": "H1", "texto": "SELECT * trae todas las columnas de pedidos y clientes aunque no se usen."},
        {"ref": "H2", "texto": "Al aplicar lower() a estado, un índice normal sobre estado no sirve."}]},
    "plan": {"resumen": "Une pedidos y clientes con un Hash Join; casi todo el tiempo (25 ms) se va en leer pedidos.",
             "pasos": [{"nodo": 1, "texto": "Recorre pedidos entera y descarta 99.520 filas."},
                       {"nodo": 0, "texto": "Une las 480 filas con los clientes."}]},
    "recomendaciones": {"explicaciones": [
        {"ref": "R1", "texto": "Se leen 100.000 filas para quedarse con 480; el CREATE INDEX ON pedidos (lower(estado)) "
                               "propuesto permite buscar directamente."}]},
    "opinion": {"practicas": [
        {"fragmento": "from pedidos p, clientes c", "problema": "JOIN implícito con comas en el FROM",
         "sugerencia": "Escribe la unión con JOIN ... ON"}]},
    "opinion_dinamica": {"observaciones": [
        {"nodo": 1, "dato": "Rows Removed by Filter", "observacion": "Lee pedidos entera y tira 99.520 filas.",
         "sugerencia": "Comprueba si el filtro puede ser más selectivo."}]},
}


def seccion_pedida(cuerpo: dict) -> str:
    texto = cuerpo["messages"][1]["content"]
    if "Revisa este plan de EXPLAIN ANALYZE" in texto:
        return "opinion_dinamica"
    if "análisis estático (ref H1" in texto:
        return "legibilidad"
    if "Explica este plan" in texto:
        return "plan"
    if "motor de reglas (ref R1" in texto:
        return "recomendaciones"
    if "Revisa la sintaxis" in texto:
        return "opinion"
    raise AssertionError(texto)


def falso(respuestas=None, llamadas=None):
    """Ollama falso: responde a cada sección con respuestas[seccion] (dict, str sin JSON o excepción que lanza)."""
    respuestas = {**BIEN, **(respuestas or {})}

    def responder(peticion: httpx.Request) -> httpx.Response:
        if peticion.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": MODELO}]})
        if peticion.url.path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": MODELO, "size": 10, "size_vram": 10}]})
        cuerpo = json.loads(peticion.content)
        seccion = seccion_pedida(cuerpo)
        if llamadas is not None:
            llamadas.append((seccion, cuerpo))
        r = respuestas[seccion]
        if isinstance(r, Exception):
            raise r
        return httpx.Response(200, json={"message": {"content": r if isinstance(r, str) else json.dumps(r)}})
    return ClienteOllama(url="http://ollama-falso", modelo=MODELO, timeout=5, transporte=httpx.MockTransport(responder))


def por_seccion(resultado):
    return {s["seccion"]: s for s in resultado["secciones"]}


# --- Qué secciones se redactan ---

def test_secciones_con_todos_los_hechos():
    assert [(s["seccion"], s["estado"], s["confirmada"]) for s in secciones(HECHOS)] == [
        ("legibilidad", "pendiente", True), ("plan", "pendiente", True), ("recomendaciones", "pendiente", True),
        ("opinion", "pendiente", False), ("opinion_dinamica", "pendiente", False),
        # Sin BBDD objetivo ni conexión no se puede verificar una reescritura (parte 7.4, test_ia_reescritura.py).
        ("reescritura", "omitida", True)]


def test_secciones_sin_hechos_se_omiten_con_el_motivo():
    s = por_seccion({"secciones": secciones(Hechos(sql="select 1", hallazgos=None, plan=None, recomendaciones=[]))})
    assert s["legibilidad"]["motivo"] == "No se ha pedido el análisis estático."
    assert s["plan"]["motivo"] == "No hay plan de ejecución que explicar."
    assert s["recomendaciones"]["motivo"] == "El motor de reglas no ha hecho recomendaciones."
    assert s["opinion"]["estado"] == "pendiente"
    sin_hallazgos = Hechos(sql="select 1", hallazgos=[], plan=Plan("ANALYZE", error="falla"), recomendaciones=[])
    s = por_seccion({"secciones": secciones(sin_hallazgos)})
    assert s["legibilidad"]["motivo"] == "pglast no ha detectado malas prácticas que explicar."
    assert s["plan"]["estado"] == "omitida" # Plan con error.
    assert s["opinion_dinamica"]["motivo"] == "No hay plan de ejecución sobre el que opinar."


@pytest.mark.parametrize("modo", ["GENERIC_PLAN", "EXPLAIN"])
def test_la_opinion_dinamica_solo_con_explain_analyze(modo):
    estimado = Hechos(sql=SQL, hallazgos=[], plan=Plan(modo, nodos=PLAN.nodos), recomendaciones=[])
    s = por_seccion({"secciones": secciones(estimado)})["opinion_dinamica"]
    assert s["estado"] == "omitida" and "EXPLAIN ANALYZE" in s["motivo"]


def test_sql_demasiado_largo_para_la_opinion():
    s = por_seccion({"secciones": secciones(Hechos(sql="select 1" + " " * 5000, hallazgos=[], plan=None,
                                                    recomendaciones=[]))})
    assert s["opinion"]["estado"] == "omitida" and "4.000 caracteres" in s["opinion"]["motivo"]


def test_fuente_del_plan_segun_el_modo():
    assert secciones(HECHOS)[1]["fuente"] == "Redacta el plan de EXPLAIN ANALYZE (datos reales)"
    generico = Hechos(sql=SQL, hallazgos=[], plan=Plan("GENERIC_PLAN", nodos=PLAN.nodos), recomendaciones=[])
    assert secciones(generico)[1]["fuente"] == "Redacta el plan de EXPLAIN (GENERIC_PLAN) (estimaciones)"


# --- Redacción completa ---

def test_redacta_las_cinco_secciones():
    llamadas = []
    r = redactar(falso(llamadas=llamadas), HECHOS)
    s = por_seccion(r)
    assert [x[0] for x in llamadas] == ["legibilidad", "plan", "recomendaciones", "opinion", "opinion_dinamica"]
    assert (r["modelo"], r["procesador"]) == (MODELO, "GPU")
    assert all(x["estado"] == "hecha" and x["descartados"] == 0 for x in r["secciones"][:5])
    assert s["reescritura"]["estado"] == "omitida"
    assert [(i["ref"], i["titulo"], i["gravedad"]) for i in s["legibilidad"]["items"]] == [
        ("H1", HALLAZGOS[0].mensaje, "AVISO"), ("H2", HALLAZGOS[1].mensaje, "AVISO")]
    assert s["plan"]["resumen"].startswith("Une pedidos y clientes")
    assert [(i["ref"], i["titulo"]) for i in s["plan"]["items"]] == [("Nodo 1", "Seq Scan en pedidos p"),
                                                                     ("Nodo 0", "Hash Join")]
    assert s["recomendaciones"]["items"][0]["ref"] == "R1"
    assert s["opinion"]["items"] == [{"ref": None, "titulo": "from pedidos p, clientes c",
                                      "texto": "JOIN implícito con comas en el FROM",
                                      "sugerencia": "Escribe la unión con JOIN ... ON", "codigo": True}]
    assert s["opinion_dinamica"]["items"] == [{
        "ref": "Nodo 1", "nodo": 1, "dato": "detalles",
        "titulo": "Seq Scan en pedidos p · detalles: Rows Removed by Filter: 99520",
        "texto": "Lee pedidos entera y tira 99.520 filas.", "sugerencia": "Comprueba si el filtro puede ser más selectivo."}]


def test_el_modelo_recibe_los_hechos_y_no_otra_cosa():
    llamadas = []
    redactar(falso(llamadas=llamadas), HECHOS)
    cuerpos = dict(llamadas)
    plan = cuerpos["plan"]["messages"][1]["content"]
    assert '"nodo_mas_lento": {"nodo": 1, "tiempo_propio_ms": 25.0}' in plan
    assert "Rows Removed by Filter: 99520" in plan
    assert '"evidencia": "Seq Scan en pedidos p: lee 100.000 filas y se queda con 480"' in \
        cuerpos["recomendaciones"]["messages"][1]["content"]
    # La opinión recibe lo que ya ha dicho pglast para no repetirlo.
    assert "SELECT *: se leen todas las columnas" in cuerpos["opinion"]["messages"][1]["content"]
    # La opinión dinámica recibe las recomendaciones del motor para no repetirlas ni contradecirlas.
    dinamica = cuerpos["opinion_dinamica"]["messages"][1]["content"]
    assert '"recomendaciones_del_motor": [{"nodo": 1, "codigo": "INDICE_EXPRESION"' in dinamica
    assert '"tiempo_propio_ms": 25.0' in dinamica
    assert all(c["options"]["temperature"] == 0 for c in cuerpos.values())


def test_publica_cada_seccion_en_cuanto_esta():
    estados = []
    redactar(falso(), HECHOS, lambda parcial: estados.append([s["estado"] for s in parcial["secciones"]]))
    assert estados[0] == ["pendiente"] * 5 + ["omitida"]
    assert ["hecha", "en_curso", "pendiente", "pendiente", "pendiente", "omitida"] in estados
    assert estados[-1] == ["hecha"] * 5 + ["omitida"]


def test_respuesta_invalida_en_una_seccion_y_se_sigue_con_las_demas():
    s = por_seccion(redactar(falso({"plan": "no es JSON"}), HECHOS))
    assert (s["plan"]["estado"], s["plan"]["error"]) == ("error", "El modelo no ha devuelto JSON válido")
    assert s["recomendaciones"]["estado"] == "hecha" and s["opinion"]["estado"] == "hecha"


def test_si_ollama_se_cae_no_se_le_vuelve_a_esperar():
    llamadas = []
    caido = httpx.ConnectError("Connection refused")
    s = por_seccion(redactar(falso({"plan": caido}, llamadas), HECHOS))
    assert s["legibilidad"]["estado"] == "hecha"
    assert [x[0] for x in llamadas] == ["legibilidad", "plan"]
    for clave in ("plan", "recomendaciones", "opinion", "opinion_dinamica"):
        assert s[clave]["estado"] == "error" and "no se puede conectar" in s[clave]["error"]


# --- Lo que escribe el modelo se comprueba con los hechos ---

def test_legibilidad_descarta_referencias_inexistentes_repetidas_y_cifras_inventadas():
    s = por_seccion(redactar(falso({"legibilidad": {"explicaciones": [
        {"ref": "H7", "texto": "No existe."},
        {"ref": "h1", "texto": "SELECT * trae todas las columnas."},
        {"ref": "H1", "texto": "Repetida."},
        {"ref": "H2", "texto": "Con lower() la consulta tarda 350 ms."}]}}), HECHOS))["legibilidad"]
    assert [i["ref"] for i in s["items"]] == ["H1"] and s["descartados"] == 3


def test_si_no_queda_nada_que_cuadre_la_seccion_acaba_en_error():
    s = por_seccion(redactar(falso({"legibilidad": {"explicaciones": [{"ref": "H9", "texto": "x"}]}}), HECHOS))
    assert s["legibilidad"]["estado"] == "error" and "no cuadra con los hechos" in s["legibilidad"]["error"]


def test_plan_descarta_nodos_inexistentes_y_resumen_con_cifras_inventadas():
    s = por_seccion(redactar(falso({"plan": {"resumen": "Tarda 812 ms en total.", "pasos": [
        {"nodo": 1, "texto": "Recorre pedidos."}, {"nodo": 42, "texto": "No existe."},
        {"nodo": 1, "texto": "Repetido."}]}}), HECHOS))["plan"]
    assert s["resumen"] is None and [i["nodo"] for i in s["items"]] == [1] and s["descartados"] == 3


def test_recomendaciones_no_pueden_proponer_otro_sql():
    s = por_seccion(redactar(falso({"recomendaciones": {"explicaciones": [
        {"ref": "R1", "texto": "Mejor ejecuta CREATE INDEX ON clientes (email) y DROP TABLE pedidos."}]}}),
        HECHOS))["recomendaciones"]
    assert s["estado"] == "error"


def test_recomendaciones_pueden_mencionar_el_sql_propuesto():
    s = por_seccion(redactar(falso(), HECHOS))["recomendaciones"]
    assert "CREATE INDEX ON pedidos (lower(estado))" in s["items"][0]["texto"]


@pytest.mark.parametrize("practica", [
    # No está en el SQL (copia la lista de qué buscar).
    {"fragmento": "LIKE sin comodines", "problema": "LIKE sin comodines", "sugerencia": "x"},
    # Es (casi) toda la consulta.
    {"fragmento": SQL, "problema": "La consulta entera", "sugerencia": "x"},
    # Repite un hallazgo de pglast: empieza dentro del fragmento (SELECT * en la posición 7).
    {"fragmento": "select *", "problema": "Trae columnas de más", "sugerencia": "x"},
    # Repite un hallazgo de pglast con otras palabras y otro fragmento.
    {"fragmento": "'enviado'", "problema": "lower() sobre una columna en la condición", "sugerencia": "x"},
    # Cifra inventada.
    {"fragmento": "p.id_cliente = c.id_cliente", "problema": "Tarda 812 ms", "sugerencia": "x"},
])
def test_opinion_descarta_lo_que_no_se_puede_comprobar(practica):
    s = por_seccion(redactar(falso({"opinion": {"practicas": [practica]}}), HECHOS))["opinion"]
    assert s["items"] == [] and s["descartados"] == 1
    assert s["resumen"] == "La IA no ha señalado nada nuevo que se pueda comprobar en el SQL."


def test_opinion_sin_nada_que_decir():
    s = por_seccion(redactar(falso({"opinion": {"practicas": []}}), HECHOS))["opinion"]
    assert (s["estado"], s["resumen"], s["items"]) == ("hecha", "La IA no ve otras malas prácticas en la sintaxis.", [])


def test_opinion_toma_el_fragmento_tal_como_esta_en_el_sql():
    s = por_seccion(redactar(falso({"opinion": {"practicas": [
        {"fragmento": "FROM   PEDIDOS P,\nclientes c", "problema": "JOIN implícito", "sugerencia": "Usa JOIN"}]}}),
        HECHOS))["opinion"]
    assert s["items"][0]["titulo"] == "from pedidos p, clientes c"


def dinamica(*observaciones, hechos=HECHOS):
    return por_seccion(redactar(falso({"opinion_dinamica": {"observaciones": list(observaciones)}}),
                                hechos))["opinion_dinamica"]


def observacion(nodo=1, dato="Rows Removed by Filter", texto="Tira casi todas las filas.", sugerencia="Revisa el filtro."):
    return {"nodo": nodo, "dato": dato, "observacion": texto, "sugerencia": sugerencia}


@pytest.mark.parametrize("o", [
    observacion(nodo=42),                                               # El nodo no existe.
    observacion(dato="memoria_usada"),                                  # El nodo no tiene ese dato.
    observacion(dato="tabla"),                                          # Identifica el nodo, no mide nada.
    observacion(dato="bucles", texto="Hace un bucle."),                 # Dato normal: un solo bucle.
    observacion(dato="bloques_disco", texto="No lee de disco."),        # Dato normal: cero bloques de disco.
    observacion(nodo=3, dato="tiempo_ms", texto="Tarda 1,5 ms."),       # No es el nodo lento.
    observacion(texto="Tira 812 filas."),                               # Cifra inventada.
    observacion(sugerencia="Ejecuta VACUUM FULL pedidos."),             # Escribe SQL.
    # Contradice al motor (que recomienda un índice en el nodo 1), aunque lo diga de otro nodo.
    observacion(nodo=0, dato="tiempo_ms", texto="El Hash Join es lo más lento.",
                sugerencia="En lugar de crear un índice, sube work_mem."),
    observacion(texto="Tira casi todas las filas.", sugerencia="Un índice no serviría de nada aquí."),
    # Repite al motor: el mismo tema en el mismo nodo.
    observacion(sugerencia="Crea un índice para que no tenga que leer la tabla entera."),
])
def test_opinion_dinamica_descarta_lo_que_no_se_puede_comprobar(o):
    s = dinamica(o)
    assert s["items"] == [] and s["descartados"] == 1
    assert s["resumen"] == ("La IA no ha señalado nada nuevo en el plan que se apoye en un dato anómalo sin repetir "
                            "ni contradecir al motor de reglas.")


def test_opinion_dinamica_puede_proponer_algo_distinto_del_motor():
    # Otro tema (work_mem) y un índice que complementa (no sustituye) al del motor, en otro nodo.
    s = dinamica(observacion(dato="tiempo_propio_ms", texto="Se lleva 25 ms de los 30.",
                             sugerencia="Si se repite a menudo, revisa también work_mem."),
                 observacion(nodo=2, dato="Filter", texto="x", sugerencia="y"),
                 hechos=HECHOS)
    assert [i["dato"] for i in s["items"]] == ["tiempo_propio_ms"] and s["descartados"] == 1


@pytest.mark.parametrize("nodos, anomalo", [
    # Un solo nodo: se lleva el 100 % del tiempo por fuerza.
    ([nodo(0, "Seq Scan", "pedidos", tiempo=25.0, filas_reales=480, bucles=1)], False),
    # Dos nodos: siempre hay uno con la mitad o más.
    ([nodo(0, "Sort", tiempo=30.0, filas_reales=480, bucles=1),
      nodo(1, "Seq Scan", "pedidos", tiempo=25.0, filas_reales=480, bucles=1)], False),
    # Cuatro nodos (umbral: el 50 %): el Seq Scan de pedidos se lleva 25 de 30 ms.
    (PLAN.nodos, True),
])
def test_el_tiempo_solo_es_anomalia_si_hay_con_quien_repartirlo(nodos, anomalo):
    hechos = Hechos(sql=SQL, hallazgos=[], plan=Plan("ANALYZE", nodos=nodos), recomendaciones=[])
    o = observacion(nodo=len(nodos) - 1 if len(nodos) < 4 else 1, dato="tiempo_propio_ms",
                    texto="Casi todo el tiempo se va en leer pedidos.")
    s = dinamica(o, hechos=hechos)
    assert (len(s["items"]), s["descartados"]) == ((1, 0) if anomalo else (0, 1))


def test_opinion_dinamica_no_repite_el_mismo_dato_ni_el_mismo_consejo():
    s = dinamica(observacion(), observacion(texto="Otra vez."),
                 observacion(dato="tiempo_propio_ms", texto="Se lleva 25 ms.", sugerencia="Revisa el filtro."))
    assert len(s["items"]) == 1 and s["descartados"] == 2


def test_opinion_dinamica_sin_nada_que_decir():
    s = dinamica()
    assert (s["estado"], s["resumen"], s["items"]) == ("hecha", "La IA no ve en el plan nada más que destacar.", [])


@pytest.mark.parametrize("texto, nodo, choca", [
    ("Sube work_mem para que el Hash quepa en memoria.", 2, False),        # Distinto: otro tema.
    ("Además del índice que propone el motor, pide menos columnas.", 0, False),  # Complementa, en otro nodo.
    ("No hace falta ningún índice.", 0, True),                              # Contradice.
    ("Es mejor que un índice reescribir la condición.", 3, True),           # Propone otra cosa en su lugar.
    ("Crea un índice sobre lower(estado).", 1, True),                       # Repite: mismo tema y nodo.
    ("lower(estado) en el filtro impide usar el índice sobre estado", 3, True),  # Repite con otras palabras.
])
def test_choca_con_el_motor(texto, nodo, choca):
    assert choca_con_el_motor(texto, nodo, RECOMENDACIONES) is choca


ESTIMACION = Recomendacion("ESTIMACION_FILAS", "AVISO", "La estimación de filas se equivoca ×500: las estadísticas "
                           "pueden estar desactualizadas", "Ejecuta ANALYZE sobre la tabla", nodo=0)
ORDENACION = Recomendacion("ORDENACION_EN_DISCO", "AVISO", "La ordenación no cabe en work_mem y se hace en disco",
                           "Aumenta work_mem", nodo=0)


@pytest.mark.parametrize("nodo, dato, valor, recomendacion, choca", [
    # El texto no nombra el tema, pero el dato en que se basa es el de la recomendación, en el mismo nodo: repite.
    (0, "filas_reales", 0, ESTIMACION, True),
    (0, "bucles", 2000, ESTIMACION, True),
    (0, "detalles", "Sort Method: external merge  Disk: 3000kB", ORDENACION, True),
    # En otro nodo, o con un dato de otro tema, es distinto.
    (2, "filas_reales", 0, ESTIMACION, False),
    (0, "tiempo_propio_ms", 31.0, ESTIMACION, False),
    (0, "detalles", "Sort Method: quicksort  Memory: 25kB", ORDENACION, False),
])
def test_repite_al_motor_por_el_dato_en_que_se_basa(nodo, dato, valor, recomendacion, choca):
    texto = "La consulta no devuelve ninguna fila: revisa el filtro."
    assert choca_con_el_motor(texto, nodo, [recomendacion], dato, valor) is choca


@pytest.mark.parametrize("texto, inventadas", [
    ("Tarda 25 ms y descarta 99.520 filas", []),        # Cifras de los hechos (también con separador de miles).
    ("Tarda unos 25,0 ms", []),                          # Redondeada.
    ("Hay 3 pasos y usa $1 en ej8", []),                 # Cuentas pequeñas, parámetros e identificadores.
    ("Tarda 812 ms y lee 7.000.000 filas", ["812", "7.000.000"]),
])
def test_cifras(texto, inventadas):
    assert Cifras({"tiempo": 25.0, "descartadas": "Rows Removed by Filter: 99520"}).inventadas(texto) == inventadas


# --- Hechos del plan ---

def test_tiempo_propio_de_cada_nodo_sin_sus_hijos():
    assert tiempos_propios(PLAN) == [2.5, 25.0, 1.0, 1.5]


def test_sin_analyze_el_nodo_mas_costoso():
    datos = hechos_plan(Plan("EXPLAIN", nodos=PLAN.nodos))
    assert datos["nodo_mas_costoso"] == {"nodo": 1, "coste_propio": 2000.0} and "nodo_mas_lento" not in datos
    assert "filas_reales" not in datos["nodos"][1]


def test_plan_grande_se_recorta_sin_perder_los_nodos_importantes():
    nodos = [nodo(i, "Nested Loop", coste=1000.0 - i) for i in range(30)]
    recomendado = Recomendacion("X", "AVISO", "m", "r", nodo=25)
    datos = hechos_plan(Plan("EXPLAIN", nodos=nodos), [recomendado])
    incluidos = [n["nodo"] for n in datos["nodos"]]
    # Los MAX_NODOS primeros, el de la recomendación (25) y el más costoso (29, la hoja: coste propio 971).
    assert incluidos == list(range(MAX_NODOS)) + [25, 29] and datos["nodo_mas_costoso"]["nodo"] == 29
    assert datos["nodos_no_incluidos"] == 30 - MAX_NODOS - 2


# --- Cola: resultado parcial ---

def test_la_cola_publica_el_resultado_parcial():
    tareas = ColaTareas()
    sigue = threading.Event()

    def trabajo(avance):
        avance({"secciones": ["primera"]})
        sigue.wait(5)
        return {"secciones": ["primera", "segunda"]}
    t = tareas.crear("analisis", trabajo)
    time.sleep(0.05)
    en_curso = tareas.consultar(t.id)
    assert (en_curso.estado, en_curso.resultado) == ("en_curso", {"secciones": ["primera"]})
    sigue.set()
    for _ in range(200):
        if tareas.consultar(t.id).estado == "hecha":
            break
        time.sleep(0.01)
    assert tareas.consultar(t.id).resultado == {"secciones": ["primera", "segunda"]}


def test_si_el_trabajo_falla_se_conserva_el_ultimo_parcial():
    tareas = ColaTareas()

    def trabajo(avance):
        avance({"secciones": ["primera"]})
        raise RuntimeError("fallo")
    t = tareas.crear("analisis", trabajo)
    for _ in range(200):
        if tareas.consultar(t.id).estado == "error":
            break
        time.sleep(0.01)
    assert tareas.consultar(t.id).resultado == {"secciones": ["primera"]}


# --- POST /analisis con ia ---

cliente = TestClient(app)


def analizar(cuerpo, ollama_falso, tareas):
    app.dependency_overrides[conexion] = lambda: Conexion(host="127.0.0.1", puerto=1)
    app.dependency_overrides[ollama] = lambda: ollama_falso
    app.dependency_overrides[cola] = lambda: tareas
    try:
        return cliente.post("/analisis", json=cuerpo).json()
    finally:
        app.dependency_overrides.clear()


def esperar(tareas, id):
    for _ in range(500):
        t = tareas.consultar(id)
        if t.estado in ("hecha", "error"):
            return t
        time.sleep(0.01)
    raise AssertionError("La tarea no ha terminado")


def test_analisis_con_ia_crea_la_tarea_con_los_hechos():
    tareas, llamadas = ColaTareas(), []
    r = analizar({"sql": "SELECT * FROM pedidos", "ia": True}, falso({"legibilidad": {"explicaciones": [
        {"ref": "H1", "texto": "Trae todas las columnas de pedidos."}]}, "opinion": {"practicas": []}}, llamadas),
        tareas)
    assert r["tarea_ia"]["tipo"] == "analisis" and r["tarea_ia"]["id"]
    s = por_seccion(esperar(tareas, r["tarea_ia"]["id"]).resultado)
    # Sin BBDD objetivo: no hay plan ni recomendaciones.
    assert [(k, v["estado"]) for k, v in s.items()] == [("legibilidad", "hecha"), ("plan", "omitida"),
                                                         ("recomendaciones", "omitida"), ("opinion", "hecha"),
                                                         ("opinion_dinamica", "omitida"), ("reescritura", "omitida")]
    assert "SELECT *" in llamadas[0][1]["messages"][1]["content"]


def test_analisis_sin_ia_no_crea_tarea():
    r = analizar({"sql": "SELECT 1"}, falso(), ColaTareas())
    assert r["tarea_ia"] is None


def test_analisis_con_error_de_sintaxis_no_crea_tarea():
    r = analizar({"sql": "SELECT * FORM pedidos", "ia": True}, falso(), ColaTareas())
    assert r["valido"] is False and r["tarea_ia"] is None


def test_analisis_sin_ollama_devuelve_el_motivo_y_el_analisis_entero():
    def responder(peticion):
        raise httpx.ConnectError("Connection refused", request=peticion)
    apagado = ClienteOllama(url="http://ollama-falso", transporte=httpx.MockTransport(responder))
    r = analizar({"sql": "SELECT * FROM pedidos", "ia": True}, apagado, ColaTareas())
    assert r["valido"] and r["hallazgos"]
    assert (r["tarea_ia"]["id"], r["tarea_ia"]["estado"]) == (None, "error")
    assert "no se puede conectar" in r["tarea_ia"]["error"]


# --- Con el Ollama de verdad (se salta si no está arrancado o no tiene el modelo) ---

def test_ollama_real_redacta_el_analisis():
    c = ClienteOllama.desde_entorno()
    if not c.estado().disponible:
        pytest.skip("Ollama no disponible")
    r = redactar(c, HECHOS)
    s = por_seccion(r)
    # El modelo puede equivocarse (entonces la sección acaba en error), pero nunca debe romper la tarea.
    assert all(x["estado"] in ("hecha", "error") for x in r["secciones"][:5])
    assert any(x["estado"] == "hecha" for x in r["secciones"])
    for item in s["legibilidad"]["items"]:
        assert item["ref"] in ("H1", "H2")
