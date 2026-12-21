"""Parte 7.3. Ollama redacta el análisis: legibilidad, explicación del plan, recomendaciones y opiniones estática y
dinámica.

Esquema funcional: «cada actor decide solo sobre lo que sabe con certeza». Ollama no descubre nada en las tres
primeras secciones: recibe los hechos ya obtenidos (hallazgos de pglast, plan de EXPLAIN, recomendaciones del motor
de reglas) y los pone en palabras. En las dos últimas el modelo opina por su cuenta y se marcan como no confirmadas:
la opinión estática (sobre el SQL) y la dinámica (sobre el plan de EXPLAIN ANALYZE). La dinámica puede proponer cosas
distintas del motor de reglas, pero nunca contradecirlo.

Cada sección es una llamada al modelo (un modelo pequeño redacta mejor una tarea concreta que todo a la vez) y se
publica en cuanto está (resultado parcial de la tarea). Lo que escribe el modelo se comprueba antes de mostrarlo:
- solo puede citar hallazgos (H1...), recomendaciones (R1...) y nodos del plan que existan;
- las cifras de su texto deben estar en los hechos (si inventa una, ese texto se descarta);
- al explicar recomendaciones no puede escribir SQL distinto del que propone el motor de reglas (reescribir SQL es
  de la parte 7.4, que lo verifica);
- en la opinión estática, el fragmento que señala debe estar literalmente en el SQL y no repetir un hallazgo de pglast;
- en la opinión dinámica, el nodo y el dato en que se basa deben existir, y no puede repetir ni contradecir una
  recomendación del motor de reglas.

La sexta sección, la reescritura de la consulta, es de la parte 7.4 (``reescritura.py``): la única en la que el modelo
escribe SQL, que PostgreSQL verifica antes de mostrarlo.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable

from ..plano_consultas import Hallazgo, Plan, Recomendacion
from ..plano_datos import Conexion
from . import reescritura
from .ollama import ClienteOllama, IaNoDisponible, RespuestaInvalida

# Límites de lo que se envía al modelo (su contexto es de 8192 tokens) y de lo que se le pide.
# Límites de entrada.
MAX_SQL = 4000
MAX_HALLAZGOS = 10
MAX_RECOMENDACIONES = 10
MAX_NODOS = 15
MAX_DETALLES = 4
# Límites de salida.
MAX_PASOS = 6
MAX_PRACTICAS = 4
MAX_OBSERVACIONES = 3
# Opinión dinámica: cuándo un dato del plan es una anomalía de la que se puede opinar. Son más bajos que los del motor
# de reglas (que avisa desde ×10) para que la IA pueda señalar lo que él no avisa.
# Umbrales de anomalía
DESVIACION_NOTABLE = 3       # filas estimadas frente a reales: ×3 o más
TIEMPO_PROPIO_NOTABLE = 0.3  # el nodo se lleva el 30 % o más del tiempo y el doble de su parte (ver _anomalo)

# Secciones, en el orden en que se redactan y se muestran.
LEGIBILIDAD = "legibilidad"
PLAN = "plan"
RECOMENDACIONES = "recomendaciones"
OPINION = "opinion"
OPINION_DINAMICA = "opinion_dinamica"
REESCRITURA = "reescritura"
# Las secciones en las que el modelo opina por su cuenta (no confirmadas).
_OPINIONES = (OPINION, OPINION_DINAMICA)

# Título de cada sección.
_TITULOS = {
    LEGIBILIDAD: "Explicación de las malas prácticas",
    PLAN: "Qué hace el plan de ejecución",
    RECOMENDACIONES: "Recomendaciones explicadas",
    OPINION: "Opinión estática de la IA",
    OPINION_DINAMICA: "Opinión dinámica de la IA",
    REESCRITURA: "Consulta reescrita por la IA",
}
# De dónde salen los datos.
_FUENTES = {
    LEGIBILIDAD: "Redacta los hallazgos del análisis estático (pglast)",
    RECOMENDACIONES: "Redacta las recomendaciones del motor de reglas (EXPLAIN + pglast)",
    OPINION: "Opinión del modelo sobre el SQL: no la confirma pglast",
    OPINION_DINAMICA: "Opinión del modelo sobre el plan de EXPLAIN ANALYZE: no la confirma el motor de reglas, "
                      "pero nunca lo contradice",
    REESCRITURA: "La escribe el modelo y la verifica PostgreSQL: mismas columnas y mismas filas que la original "
                 "con los datos actuales (no se muestra si no)",
}
# Qué significa cada modo de EXPLAIN.
_MODOS = {
    "ANALYZE": "EXPLAIN ANALYZE: la consulta se ha ejecutado (y deshecho); tiempos y filas reales",
    "GENERIC_PLAN": "EXPLAIN (GENERIC_PLAN): plan genérico para cualquier valor de los parámetros; no se ha "
                    "ejecutado, solo estimaciones",
    "EXPLAIN": "EXPLAIN: plan estimado; no se ha ejecutado, solo estimaciones",
}

# System Prompts.
_SISTEMA = ("Eres un experto en PostgreSQL que explica a un desarrollador el análisis de su consulta. Respondes "
            "siempre en español, con frases claras y concretas. Usa SOLO los hechos del JSON que te dan: no inventes "
            "cifras, tablas, columnas, índices ni problemas que no aparezcan en ellos. No escribas SQL nuevo.")

_SISTEMA_OPINION = ("Eres un revisor experto de SQL para PostgreSQL. Respondes siempre en español, con frases "
                    "claras y concretas. Solo señalas problemas que se ven en el propio SQL; si no ves ninguno, "
                    "lo dices. No inventas problemas para llenar la lista.")

_SISTEMA_DINAMICA = ("Eres un experto en rendimiento de PostgreSQL que revisa planes de ejecución reales. Respondes "
                     "siempre en español, con frases claras y concretas. Solo señalas lo que se ve en los datos del "
                     "plan; si no ves nada, lo dices. No inventas problemas para llenar la lista. No escribes SQL.")


@dataclass(frozen=True)
class Hechos:
    """Lo que ya se sabe de la consulta: es todo lo que puede usar el modelo."""
    # Consulta.
    sql: str
    # Hallazgos de pglast (parte 3). None: no se ha pedido el análisis estático.
    hallazgos: list[Hallazgo] | None
    # Plan de EXPLAIN (partes 5 y 6). None o con error: no hay plan.
    plan: Plan | None
    # Recomendaciones del motor de reglas (parte 7.1).
    recomendaciones: list[Recomendacion]
    # Parte 7.4. BBDD objetivo y conexión: para verificar la reescritura (el modelo no las recibe).
    bbdd: str | None = None
    conexion: Conexion | None = field(default=None, repr=False, compare=False)

    # Dice si un plan es utilizable.
    @property
    def hay_plan(self) -> bool:
        return self.plan is not None and bool(self.plan.nodos) and self.plan.error is None


# --- Tarea de IA del análisis ---

def secciones(hechos: Hechos) -> list[dict[str, Any]]:
    """Las seis secciones: «pendiente» las que tienen hechos que redactar y «omitida» (con el motivo) las demás."""
    # Nota: SECCION = None --> No hay motivo para omitir esta sección. None --> Estado «pendiente».
    if hechos.hallazgos is None:
        sin_hallazgos = "No se ha pedido el análisis estático."
    else:
        sin_hallazgos = None if hechos.hallazgos else "pglast no ha detectado malas prácticas que explicar."
    motivos = {
        LEGIBILIDAD: sin_hallazgos, # Se omite si no se pidio pglast o si no se encontró nada (if-else anterior).
        PLAN: None if hechos.hay_plan else "No hay plan de ejecución que explicar.", # Se omite si no hay plan.
        RECOMENDACIONES: None if hechos.recomendaciones else "El motor de reglas no ha hecho recomendaciones.", # Se omite si el motor no hizo ninguna.
        OPINION: None if len(hechos.sql) <= MAX_SQL else 
                 f"El SQL es demasiado largo para el modelo (más de {MAX_SQL:,} caracteres).".replace(",", "."), # Se omite si el SQL supera MAX_SQL.
        OPINION_DINAMICA: "No hay plan de ejecución sobre el que opinar." if not hechos.hay_plan else
                          None if hechos.plan.modo == "ANALYZE" else
                          "Solo se opina sobre el plan con EXPLAIN ANALYZE (datos reales); este plan es de "
                          "estimaciones.", # Solo se hace con un plan de EXPLAIN ANALYZE
        REESCRITURA: (f"El SQL es demasiado largo para el modelo (más de {MAX_SQL:,} caracteres).".replace(",", ".")
                      if len(hechos.sql) > MAX_SQL else reescritura.motivo(hechos)), # Parte 7.4.
    }
    modo = hechos.plan.modo if hechos.hay_plan else "EXPLAIN"
    # Texto de fuente de la sección del plan según el modo.
    fuente_plan = "Redacta el plan de " + {"ANALYZE": "EXPLAIN ANALYZE (datos reales)",
                                           "GENERIC_PLAN": "EXPLAIN (GENERIC_PLAN) (estimaciones)"}.get(
                                               modo, "EXPLAIN (estimaciones)")
    return [{"seccion": s, "titulo": _TITULOS[s], "fuente": _FUENTES.get(s, fuente_plan),
             "confirmada": s not in _OPINIONES, "estado": "omitida" if motivos[s] else "pendiente",
             "motivo": motivos[s], "resumen": None, "items": [], "descartados": 0, "error": None}
            for s in (LEGIBILIDAD, PLAN, RECOMENDACIONES, OPINION, OPINION_DINAMICA, REESCRITURA)]


def redactar(cliente: ClienteOllama, hechos: Hechos,
             avance: Callable[[dict[str, Any]], None] = lambda parcial: None) -> dict[str, Any]:
    """Redacta las secciones una a una y publica cada una en cuanto esta («avance»). Si el modelo escribe algo que no
    sirve, esa sección acaba en error y se sigue con las demás; si Ollama deja de responder, las que faltan también
    acaban en error (con el mismo motivo) sin volver a esperarlo."""
    # Creación del resultado.
    resultado: dict[str, Any] = {"modelo": cliente.modelo, "procesador": None, "secciones": secciones(hechos)}
    avance(resultado)
    caido = None
    # Recorre las secciones:
    for s in resultado["secciones"]:
        # Si no está pendiente saldrá del bucle.
        if s["estado"] != "pendiente":
            continue
        # Si Ollama deja de responder, saldrá del bucle dando ERROR.
        if caido:
            s.update(estado="error", error=caido)
            continue
        # Las secciones pendientes pasarán a estar en curso.
        s["estado"] = "en_curso"
        avance(resultado)
        try:
            # Llamada al redactor.
            resumen, items, descartados = _REDACTORES[s["seccion"]](cliente, hechos)
            # Sección hecha.
            s.update(estado="hecha", resumen=resumen, items=items, descartados=descartados)
        # El modelo escribió algo que no cuadra.
        except RespuestaInvalida as e:
            s.update(estado="error", error=str(e))
        # Ollama caido.
        except IaNoDisponible as e:
            s.update(estado="error", error=str(e))
            caido = str(e)
        avance(resultado)
    try:
        # Se busca el procesador en el que se ha ejecutado el modelo.
        resultado["procesador"] = cliente.procesador()
    except IaNoDisponible:
        pass
    return resultado


# --- Secciones ---

# Las secciones de referencias devuelven una lista de pares {ref, texto}.
_ESQUEMA_REFS = {"type": "object", "required": ["explicaciones"], "properties": {"explicaciones": {
    "type": "array", "items": {"type": "object", "required": ["ref", "texto"],
                               "properties": {"ref": {"type": "string"}, "texto": {"type": "string"}}}}}}

# El plan devuelve {resumen, pasos[{nodo, texto}]}.
_ESQUEMA_PLAN = {"type": "object", "required": ["resumen", "pasos"], "properties": {
    "resumen": {"type": "string"},
    "pasos": {"type": "array", "items": {"type": "object", "required": ["nodo", "texto"],
                                         "properties": {"nodo": {"type": "integer"}, "texto": {"type": "string"}}}}}}

# La opinión estática devuelve {fragmento, problema, sugerencia} por cada práctica.
_ESQUEMA_OPINION = {"type": "object", "required": ["practicas"], "properties": {"practicas": {
    "type": "array", "items": {"type": "object", "required": ["fragmento", "problema", "sugerencia"],
                               "properties": {"fragmento": {"type": "string"}, "problema": {"type": "string"},
                                              "sugerencia": {"type": "string"}}}}}}

# Nota: todos los redactores de sección devuelven la tupla (resumen, items, descartados).

def _legibilidad(cliente: ClienteOllama, hechos: Hechos):
    """Legibilidad: explica cada hallazgo de pglast (no descubre nada)."""
    datos = hechos_hallazgos(hechos.hallazgos or [])
    # SQL y malas prácticas que se le envían al prompt.
    contexto = {"sql": _sql_corto(hechos.sql), "malas_practicas": datos}
    respuesta = cliente.generar(_mensajes(_SISTEMA, (
        "Para cada mala práctica detectada por el análisis estático (ref H1, H2...), explica en 2 o 3 frases qué "
        "significa en esta consulta, por qué perjudica y qué conviene hacer. Básate en su mensaje y su recomendación: "
        "no añadas efectos que no se deduzcan de ellos. Escribe para alguien que no conoce el código de la regla. "
        "Devuelve una explicación por cada ref."), contexto), _ESQUEMA_REFS)
    # Validación de la respuesta.
    items, descartados = _por_referencia(respuesta, datos, Cifras(contexto))
    return None, items, descartados


def _plan(cliente: ClienteOllama, hechos: Hechos):
    """Explicar planes: resume el plan y sus pasos importantes."""
    # Plan que se le envía al prompt.
    datos = hechos_plan(hechos.plan, hechos.recomendaciones)
    respuesta = cliente.generar(_mensajes(_SISTEMA, (
        "Explica este plan de ejecución de PostgreSQL. En «resumen», 2 o 3 frases: qué hace la consulta en conjunto "
        "y dónde se va la mayor parte del tiempo (o del coste, si no se ha ejecutado), que es el nodo de "
        "«nodo_mas_lento» o «nodo_mas_costoso». En «pasos», los pasos más importantes (como mucho 6), del primero "
        "que se ejecuta (las hojas, el nivel más alto) al último (la raíz, nivel 0): para cada uno, su número de "
        "«nodo» y una frase. Si el modo dice que no se ha ejecutado, habla de estimaciones, no de datos reales."),
        datos), _ESQUEMA_PLAN)
    cifras = Cifras(datos)
    nodos = {n["nodo"]: n for n in datos["nodos"]}
    descartados = 0
    # resumen: ¿Qué hace la consulta?
    resumen = _texto(respuesta.get("resumen"))
    # El resumen se decarta si contiene cifras inventadas.
    if resumen and cifras.inventadas(resumen):
        resumen, descartados = None, descartados + 1
    items, vistos = [], set()
    # Para cada paso en la lista:
    for paso in _lista(respuesta, "pasos"):
        paso = paso if isinstance(paso, dict) else {}
        nodo, texto = paso.get("nodo"), _texto(paso.get("texto"))
        # Cada paso debe referirse a un nodo que exista, no estar repetido, tener texto, no inventar cifras y no superar MAX_PASOS.
        # Si no, ese nodo se descarta.
        if not isinstance(nodo, int) or nodo not in nodos or nodo in vistos or not texto or cifras.inventadas(texto) \
                or len(items) >= MAX_PASOS:
            descartados += 1
            continue
        vistos.add(nodo)
        n = nodos[nodo]
        # El título de cada paso se forma con el tipo de nodo y la tabla. Ej: "Seq Scan en pedidos".
        items.append({"ref": f"Nodo {nodo}", "titulo": n["tipo"] + (f" en {n['tabla']}" if n.get("tabla") else ""),
                      "texto": texto, "nodo": nodo})
    # Si no queda ni resumen ni pasos, lanza RespuestaInvalida.
    if not resumen and not items:
        raise RespuestaInvalida(_NO_CUADRA)
    return resumen, items, descartados


def _recomendaciones(cliente: ClienteOllama, hechos: Hechos):
    """Redactar recomendaciones: explica cada recomendación del motor de reglas sin cambiarla."""
    datos = hechos_recomendaciones(hechos.recomendaciones, hechos.plan)
    # Recomendaciones que se envían al prompt.
    contexto = {"recomendaciones": datos}
    respuesta = cliente.generar(_mensajes(_SISTEMA, (
        "Para cada recomendación del motor de reglas (ref R1, R2...), explica en 2 o 3 frases cuál es el problema, "
        "qué dato de la evidencia lo demuestra y por qué la mejora propuesta lo resuelve. El motor de reglas es la "
        "herramienta de análisis que ha escrito la recomendación; quien elige el plan es el planificador de "
        "PostgreSQL: no los confundas. No cambies la recomendación ni propongas otra distinta; si tiene SQL, "
        "menciónalo sin reescribirlo. Devuelve una explicación por cada ref."), contexto), _ESQUEMA_REFS)
    sql_propuesto = {d["ref"]: (d.get("sql") or "").lower() for d in datos}
    # Validación de la respuesta.
    # Nota: se rechaza cualquier recomendación distinta a la que propone el motor.
    items, descartados = _por_referencia(respuesta, datos, Cifras(contexto),
                                         lambda ref, texto: _sql_nuevo(texto, sql_propuesto[ref]))
    return None, items, descartados


def _opinion(cliente: ClienteOllama, hechos: Hechos):
    """Opinión estática: malas prácticas que ve el modelo en el SQL y que pglast no ha señalado (no confirmadas)."""
    # Malas prácticas ya detectadas (para no repetir).
    ya = [{"mala_practica": h.mensaje} for h in (hechos.hallazgos or [])[:MAX_HALLAZGOS]]
    # SQL y malas prácticas que se le envían al prompt.
    contexto = {"sql": hechos.sql, "ya_detectadas": ya}
    # Sin ejemplo de respuesta: el modelo lo copia literalmente. La lista de qué mirar a veces también la copia como
    # «fragmento», pero entonces no está en el SQL y se descarta.
    # Se sugiere fijarse en JOIN implícito, NOT IN, DISTINCT, OR/AND sin paréntesis, etc.
    respuesta = cliente.generar(_mensajes(_SISTEMA_OPINION, (
        f"Revisa la sintaxis de esta consulta y señala como mucho {MAX_PRACTICAS} malas prácticas que NO estén ya "
        "en «ya_detectadas» (no repitas esas ni las digas con otras palabras). Fíjate, por ejemplo, en: JOIN "
        "implícito con comas en el FROM; IN o NOT IN con subconsulta (NOT IN falla con NULL; EXISTS suele ser "
        "mejor); DISTINCT que oculta un JOIN que duplica filas; OR y AND mezclados sin paréntesis; comparaciones con "
        "NULL usando = o <>; LIKE sin comodines; conversiones de tipo implícitas; subconsultas repetidas. Para cada "
        "una: «fragmento», copiado literalmente del SQL, de 1 a 8 palabras (solo la parte afectada, nunca la "
        "consulta entera); «problema», en una frase; y «sugerencia», en una frase, sin escribir la consulta "
        "completa. Si no ves ninguna, devuelve «practicas» vacía: es mejor no decir nada que inventar."),
        contexto), _ESQUEMA_OPINION)
    cifras = Cifras(contexto)
    pglast = hechos.hallazgos or []
    posiciones = [h.posicion for h in pglast if h.posicion is not None]
    items, vistos, descartados = [], set(), 0
    # Para cada mala práctica en la lista:
    for p in _lista(respuesta, "practicas"):
        p = p if isinstance(p, dict) else {}
        problema, sugerencia = _texto(p.get("problema")), _texto(p.get("sugerencia"))
        # El fragmento está literalmente en el SQL.
        tramo = _buscar(hechos.sql, _texto(p.get("fragmento")) or "")
        # Si el tramo no tiene problema, se supera el máximo de prácticas o se inventa cifras --> Se descarta.
        if tramo is None or not problema or len(items) >= MAX_PRACTICAS or cifras.inventadas(f"{problema} {sugerencia}"):
            descartados += 1
            continue
        inicio, fin = tramo
        fragmento = hechos.sql[inicio:fin]
        # Demasiado general (casi toda la consulta), repite un hallazgo de pglast (empieza dentro del fragmento o
        # dice lo mismo con otras palabras) o ya lo ha dicho.
        # Además no debe coincidir con un hallazgo de pglast o repetir un fragmento ya aceptado.
        if (len(hechos.sql) > 40 and fin - inicio > 0.6 * len(hechos.sql)) \
                or any(inicio <= pos < fin for pos in posiciones) \
                or any(_parecido(problema, h.mensaje) for h in pglast) or fragmento.lower() in vistos:
            descartados += 1
            continue
        # Se registran los fragmentos para no repetirse posteriormente.
        vistos.add(fragmento.lower())
        items.append({"ref": None, "titulo": fragmento, "texto": problema, "sugerencia": sugerencia or None,
                      "codigo": True})
    # Se distingue entre "No ve nada" y "Dijo cosas que no se podían comprobar".
    resumen = None if items else ("La IA no ve otras malas prácticas en la sintaxis." if not descartados else
                                  "La IA no ha señalado nada nuevo que se pueda comprobar en el SQL.")
    return resumen, items, descartados


# La opinión dinámica devuelve {nodo, dato, observacion, sugerencia} por cada observación.
_ESQUEMA_DINAMICA = {"type": "object", "required": ["observaciones"], "properties": {"observaciones": {
    "type": "array", "items": {"type": "object", "required": ["nodo", "dato", "observacion", "sugerencia"],
                               "properties": {"nodo": {"type": "integer"}, "dato": {"type": "string"},
                                              "observacion": {"type": "string"}, "sugerencia": {"type": "string"}}}}}}

# Datos de un nodo que no sirven de base a una observación (identifican el nodo, no miden nada).
_NO_DATOS = {"nodo", "nivel", "tipo", "tabla", "indice"}


def _anomalo(plan: dict[str, Any], n: dict[str, Any], dato: str) -> bool:
    """¿Muestra el dato algo fuera de lo normal? Si no, no hay de qué opinar: una observación sobre un nodo con un solo
    bucle o sin lecturas de disco es relleno. Es decir, decide si el dato en que se basa una observación es realmente anómalo"""
    # Bucles debe ser mayor que 1.
    if dato == "bucles":
        return n.get("bucles", 0) > 1
    # Bloques disco debe ser mayor que 0.
    if dato == "bloques_disco":
        return n.get("bloques_disco", 0) > 0
    # Las filas estimadas o reales necesitan una estimación de xDESVIACION_NOTABLE o más.
    if dato in ("filas_estimadas", "filas_reales", "desviacion_estimacion"):
        return (n.get("desviacion_estimacion") or 0) >= DESVIACION_NOTABLE
    if dato in ("tiempo_ms", "tiempo_propio_ms"):
        # Que un nodo se lleve mucho tiempo solo es anomalía si hay otros con los que repartirlo: con un solo nodo se
        # lleva el 100 % y siempre hay un nodo más lento. Por eso se compara con su parte si se repartiera por igual
        # (1/n): debe llevarse el doble y nunca menos de TIEMPO_PROPIO_NOTABLE. Con 1 o 2 nodos no lo es nunca.
        ejecutados = [x for x in plan["nodos"] if "tiempo_propio_ms" in x]
        cuantos = len(ejecutados) + plan.get("nodos_no_incluidos", 0)
        total = plan.get("tiempo_ejecucion_ms") or sum(x["tiempo_propio_ms"] for x in ejecutados)
        umbral = max(TIEMPO_PROPIO_NOTABLE, 2 / cuantos) if cuantos else 1
        return bool(total) and n.get("tiempo_propio_ms", 0) >= umbral * total
    # El coste es una estimación y leer de caché es lo deseable --> No cuentan.
    if dato in ("coste_total", "bloques_cache"): 
        return False  
    return True  # Los detalles (Sort Method, Rows Removed by Filter...) y los nodos no ejecutados.


def _opinion_dinamica(cliente: ClienteOllama, hechos: Hechos):
    """Opinión dinámica: lo que ve el modelo en el plan de EXPLAIN ANALYZE además de las recomendaciones del motor de
    reglas (no confirmada). Puede ser distinto de ellas, pero nunca contradecirlas."""
    # Plan de ejecución
    plan = hechos_plan(hechos.plan, hechos.recomendaciones)
    # Recomendaciones del motor de reglas ya confirmadas.
    motor = [{"nodo": r.nodo, "codigo": r.codigo, "mensaje": r.mensaje, "recomendacion": r.recomendacion}
             for r in hechos.recomendaciones[:MAX_RECOMENDACIONES]]
    # SQL, plan de ejecución y recomendaciones del motor que se le envían al prompt.
    contexto = {"sql": _sql_corto(hechos.sql), "plan": plan, "recomendaciones_del_motor": motor}
    respuesta = cliente.generar(_mensajes(_SISTEMA_DINAMICA, (
        f"Revisa este plan de EXPLAIN ANALYZE (datos reales) y señala como mucho {MAX_OBSERVACIONES} observaciones "
        "de rendimiento que NO estén ya en «recomendaciones_del_motor». Esas recomendaciones son hechos confirmados: "
        "puedes añadir observaciones distintas, pero nunca contradecirlas, desaconsejarlas ni proponer lo contrario "
        "o algo «en lugar de» ellas. Señala solo anomalías concretas que se ven en los datos (por ejemplo: muchos "
        "bucles, filas leídas que luego se descartan, lecturas de disco, ordenaciones o hashes en disco, casi todo el "
        "tiempo propio («tiempo_propio_ms») concentrado en un nodo cuando "
        "hay varios); no describas datos normales (un solo bucle, "
        "cero bloques de disco o una estimación acertada no son anomalías) ni repitas el mismo "
        "consejo en varias observaciones. Para cada observación: «nodo», su número; «dato», el nombre exacto del dato "
        "del nodo en que te basas; «observacion», en una frase; y «sugerencia», en una frase, sin escribir SQL. Si no "
        "ves ninguna anomalía más, devuelve «observaciones» vacía: es mejor no decir nada que inventar."),
        contexto), _ESQUEMA_DINAMICA)
    cifras = Cifras(contexto)
    nodos = {n["nodo"]: n for n in plan["nodos"]}
    items, vistos, descartados = [], set(), 0
    # Para cada observación en la lista:
    for o in _lista(respuesta, "observaciones"):
        o = o if isinstance(o, dict) else {}
        nodo = o.get("nodo")
        observacion, sugerencia = _texto(o.get("observacion")), _texto(o.get("sugerencia"))
        texto = f"{observacion} {sugerencia or ''}"
        dato, valor = _dato(nodos.get(nodo) if isinstance(nodo, int) else None, _texto(o.get("dato")))
        # Se descarta si: el nodo o el dato no existen o no son anómalos, falta la observación, ya hay el máximo, se repite,
        # inventa cifras, escribe SQL, repite o contradice al motor, o su sugerencia ya la ha dado otra observación.
        if dato is None or not _anomalo(plan, nodos[nodo], dato) or not observacion \
                or len(items) >= MAX_OBSERVACIONES or (nodo, dato, valor) in vistos \
                or cifras.inventadas(texto) or _sql_nuevo(texto, "") \
                or choca_con_el_motor(texto, nodo, hechos.recomendaciones, dato, valor) \
                or any(sugerencia and _parecido(sugerencia, i["sugerencia"] or "") for i in items):
            descartados += 1
            continue
        vistos.add((nodo, dato, valor))
        n = nodos[nodo]
        items.append({"ref": f"Nodo {nodo}", "nodo": nodo, "dato": dato,
                      "titulo": n["tipo"] + (f" en {n['tabla']}" if n.get("tabla") else "")
                                + f" · {dato}: {str(valor)[:80]}",
                      "texto": observacion, "sugerencia": sugerencia})
    # Se distingue entre "No ve nada" y "Dijo cosas que no se podían comprobar o que contradecían al motor de reglas".
    resumen = None if items else (
        "La IA no ve en el plan nada más que destacar." if not descartados else
        "La IA no ha señalado nada nuevo en el plan que se apoye en un dato anómalo sin repetir ni contradecir "
        "al motor de reglas.")
    return resumen, items, descartados

# Asocia cada sección a su función.
_REDACTORES = {LEGIBILIDAD: _legibilidad, PLAN: _plan, RECOMENDACIONES: _recomendaciones, OPINION: _opinion,
               OPINION_DINAMICA: _opinion_dinamica, REESCRITURA: reescritura.reescribir}

# Mensaje de error que se usa cuando no se salva nada de la respuesta.
_NO_CUADRA = "Lo que ha escrito la IA no cuadra con los hechos del análisis: no se muestra"


# --- Hechos que recibe el modelo ---

def hechos_hallazgos(hallazgos: list[Hallazgo]) -> list[dict[str, Any]]:
    """Convierte los hallazgos de pglast en diccionarios. Se queda con los MAX_HALLAZGOS primeros."""
    return [{"ref": f"H{i}", "codigo": h.codigo, "gravedad": h.gravedad, "mensaje": h.mensaje,
             "recomendacion": h.recomendacion} for i, h in enumerate(hallazgos[:MAX_HALLAZGOS], 1)]


def hechos_recomendaciones(recomendaciones: list[Recomendacion], plan: Plan | None) -> list[dict[str, Any]]:
    """Convierte las recomendaciones en diccionarios y se queda con los MAX_RECOMENDACIONES primeros."""
    datos = []
    for i, r in enumerate(recomendaciones[:MAX_RECOMENDACIONES], 1):
        # Se añade la evidencia, el SQL y si se ha ejecutado con datos reales (ANALYZE)
        d = {"ref": f"R{i}", "codigo": r.codigo, "gravedad": r.gravedad, "mensaje": r.mensaje,
             "recomendacion": r.recomendacion, "evidencia": r.evidencia, "sql": r.sql,
             "con_datos_reales": r.confirmada}
        # Descripción legible del nodo
        if r.nodo is not None and plan is not None and 0 <= r.nodo < len(plan.nodos):
            n = plan.nodos[r.nodo]
            d["nodo_del_plan"] = n.tipo + (f" en {n.relacion}" if n.relacion else "")
        # Quita las claves con valor None.
        datos.append({k: v for k, v in d.items() if v is not None})
    return datos


def hechos_plan(plan: Plan, recomendaciones: list[Recomendacion] = ()) -> dict[str, Any]:
    """El plan para el modelo: modo, tiempos, el nodo donde se va el tiempo (o el coste) y los nodos (como mucho
    MAX_NODOS: los primeros, los que tienen recomendación y el más lento)."""
    real = plan.modo == "ANALYZE"
    # Selección de nodos
    propios = tiempos_propios(plan)
    lento = max(range(len(propios)), key=lambda i: propios[i]) if propios else None # Índice del más lento.
    elegidos = set(range(min(MAX_NODOS, len(plan.nodos)))) # Se eligen los MAX_NODOS primeros.
    elegidos |= {r.nodo for r in recomendaciones if r.nodo is not None and 0 <= r.nodo < len(plan.nodos)} # También se eligen los recomendados.
    if lento is not None:
        elegidos.add(lento) # El nodo más lento (costoso).
    nodos = []
    # Para cada nodo elegido:
    for i in sorted(elegidos):
        n = plan.nodos[i]
        # Diccionario con los datos básicos de cada nodo.
        d = {"nodo": i, "nivel": n.nivel, "tipo": n.tipo, "tabla": n.relacion, "indice": n.indice,
             "filas_estimadas": n.filas, "coste_total": round(n.coste_total, 2),
             "detalles": [x[:200] for x in n.detalles[:MAX_DETALLES]]}
        # Datos de ANALYZE
        if real and n.bucles == 0:
            d["no_ejecutado"] = True # El nodo nunca llego a ejecutarse (bucles = 0)
        elif real:
            # tiempo_ms incluye a sus hijos (por bucle); tiempo_propio_ms es solo lo suyo (todos los bucles).
            d.update(filas_reales=_numero(n.filas_reales), bucles=n.bucles, tiempo_ms=_numero(n.tiempo, 3),
                     tiempo_propio_ms=_numero(propios[i], 3),
                     bloques_cache=n.bloques_memoria, bloques_disco=n.bloques_disco,
                     desviacion_estimacion=_numero(n.desviacion, 1))
        nodos.append({k: v for k, v in d.items() if v not in (None, [])})
    # Modos y coste del plan.
    datos: dict[str, Any] = {"modo": _MODOS.get(plan.modo, plan.modo), "coste_total": _numero(plan.coste, 2)}
    # Tiempo de ejecución.
    if plan.tiempo_ejecucion is not None:
        datos["tiempo_ejecucion_ms"] = _numero(plan.tiempo_ejecucion, 3)
    # Nodo más lento (más costoso).
    if lento is not None:
        clave, unidad = ("nodo_mas_lento", "tiempo_propio_ms") if real else ("nodo_mas_costoso", "coste_propio")
        datos[clave] = {"nodo": lento, unidad: _numero(propios[lento], 3)} 
    datos["nodos"] = nodos
    # Cuántos nodos se han quedado fuera.
    if len(nodos) < len(plan.nodos):
        datos["nodos_no_incluidos"] = len(plan.nodos) - len(nodos)
    return datos


def tiempos_propios(plan: Plan) -> list[float]:
    """Lo que pone cada nodo de su parte, sin sus hijos: tiempo real total (ms × bucles) con ANALYZE, coste estimado
    sin él. Los nodos están en preorden: los hijos de i son los siguientes con nivel + 1 hasta volver a su nivel."""
    real = plan.modo == "ANALYZE"
    nodos = plan.nodos
    # Con ANALYZE, el total de un nodo es tiempo x bucles.
    # Sin ANALYZE, se usa el coste estimado.
    totales = [(n.tiempo or 0) * (n.bucles or 0) if real else n.coste_total for n in nodos]
    propios = []
    for i, n in enumerate(nodos):
        # Suma los hijos directos (los siguientes nodos con un nivel más), hasta salir del subárbol.
        hijos = 0.0
        for j in range(i + 1, len(nodos)):
            if nodos[j].nivel <= n.nivel:
                break
            if nodos[j].nivel == n.nivel + 1:
                hijos += totales[j]
        # El valor propio es el total menos el de los hijos directos.
        propios.append(max(0.0, totales[i] - hijos)) # Nunca negativo.
    return propios


# --- Comprobaciones de lo que escribe el modelo ---

# Una cifra suelta: no forma parte de un identificador (ej8, H1), de un parámetro ($1) ni de otra cifra.
_CIFRA = re.compile(r"(?<![\w$.,])\d+(?:[.,]\d+)*")


# Nota: _valores confirma cuál de los dos resultados es correcto al compararlo con los hechos.
def _valores(cifra: str) -> set[float]:
    """Una cifra leída a la española (1.000,5) y a la inglesa (1,000.5)."""
    valores = set()
    for miles, decimal in ((".", ","), (",", ".")):
        try:
            valores.add(float(cifra.replace(miles, "").replace(decimal, ".")))
        except ValueError:
            pass
    return valores


class Cifras:
    """Las cifras de los hechos: el modelo solo puede usar esas (redondeadas) o cuentas pequeñas (hasta 10)."""

    def __init__(self, hechos: Any):
        texto = hechos if isinstance(hechos, str) else json.dumps(hechos, ensure_ascii=False)
        self.permitidas = {v for c in _CIFRA.findall(texto) for v in _valores(c)} # Guarda todas las cifras que aparecen.

    def inventadas(self, texto: str) -> list[str]:
        """Las cifras del texto que no están en los hechos."""
        return [c for c in _CIFRA.findall(texto)
                # Se aceptan los enteros hasta 10 (para cuentas como "dos tablas" o "3 pasos") 
                # o los valores cercanos a una cifra permitida.
                if not any((v <= 10 and v == int(v)) or any(_cerca(v, p) for p in self.permitidas)
                           for v in _valores(c))]


def _cerca(v: float, p: float) -> bool:
    """Comprueba si v puede ser p redondeado (2,47 o 2,5 para 2,468; 100 para 99,9)."""
    return abs(v - p) <= max(0.51 if abs(p) >= 1 else 0.0051, 0.02 * abs(p))


# Sentencias SQL que el modelo no puede proponer por su cuenta al explicar una recomendación.
# Nota: solo se comprueba en _opinion_dinamica y en _recomendaciones a través de _sql_nuevo.
_SENTENCIA = re.compile(r"\b(create|alter|drop|delete|insert|update|truncate|vacuum|reindex|cluster|grant|revoke)"
                        r"\s+\w+", re.IGNORECASE)


def _sql_nuevo(texto: str, sql_propuesto: str) -> bool:
    """¿Escribe el texto una sentencia que no está en el SQL que propone el motor de reglas?"""
    return any(m.group(0).lower() not in sql_propuesto for m in _SENTENCIA.finditer(texto))


def _buscar(sql: str, fragmento: str) -> tuple[int, int] | None:
    """Dónde está el fragmento en el SQL (sin distinguir mayúsculas ni espacios). None si no está o es trivial."""
    palabras = fragmento.split()
    # Si el fragmento tiene menos de 3 caracteres --> None.
    if not palabras or len(fragmento.strip()) < 3:
        return None
    m = re.search(r"\s+".join(re.escape(p) for p in palabras), sql, re.IGNORECASE)
    # Devuelve la posición de inicio y de fin o None si no lo encuentra.
    return (m.start(), m.end()) if m else None


def _dato(nodo: dict | None, dato: str | None) -> tuple[str | None, Any]:
    """El dato del nodo en que se basa una observación y su valor. Vale el nombre de un dato («filas_reales») o el de
    una línea de los detalles («Sort Method»: el modelo los cita así). (None, None) si el nodo o el dato no existen."""
    # Las claves que solo identifican el nodo (_NO_DATOS) --> No valen como base de una observación.
    if nodo is None or not dato or dato in _NO_DATOS:
        return None, None
    # Si es una clave del nodo --> Devuelve esa clave y su valor.
    if dato in nodo:
        valor = nodo[dato]
        return dato, "; ".join(valor) if isinstance(valor, list) else valor
    # Si es el principio de una línea de detalle --> Devuelve ("detalles", línea).
    for linea in nodo.get("detalles", []):
        if linea.lower().startswith(dato.lower().rstrip(":").strip() + ":"):
            return "detalles", linea
    return None, None


# Temas de las recomendaciones del motor de reglas (qué acción proponen).
_TEMAS = {
    "índice": re.compile(r"\b[ií]ndices?\b|\bindex\b|\bcreate index\b", re.IGNORECASE),
    "work_mem": re.compile(r"\bwork_mem\b", re.IGNORECASE),
    "estadísticas": re.compile(r"\banalyze\b|\bestad[ií]sticas?\b|\bcreate statistics\b|\bestimaci[oó]n|"
                               r"\bestimad[oa]s?\b", re.IGNORECASE),
    "vacuum": re.compile(r"\bvacuum\b", re.IGNORECASE),
    "materialización": re.compile(r"materializ", re.IGNORECASE),
    "filas de la función": re.compile(r"\balter function\b|\brows\b", re.IGNORECASE),
    "trigramas": re.compile(r"trigram|pg_trgm", re.IGNORECASE),
}

# Negar, desaconsejar o proponer otra cosa en su lugar: contradecir.
_CONTRADICE = re.compile(r"\b(no|ni|nunca|tampoco|innecesari[oa]s?|sobra|sobran|evit[ae]r?|desaconsej\w*|"
                         r"contraproducente|in[uú]til(es)?|perjudica\w*|en lugar de|en vez de|mejor que|"
                         r"no hace falta|no es necesari[oa])\b", re.IGNORECASE)


def _temas(texto: str) -> set[str]:
    """Devuelve los temas que aparecen en un texto."""
    return {t for t, patron in _TEMAS.items() if patron.search(texto)}


_DISCO = re.compile(r"external|disk:|batches", re.IGNORECASE)


def _temas_del_dato(dato: str | None, valor: Any) -> set[str]:
    """El tema del que habla una observación por el dato en que se basa, aunque el texto no lo nombre: las filas
    estimadas frente a las reales (o los bucles) son cosa de las estadísticas, y una ordenación o un hash en disco, de
    work_mem."""
    if dato in ("filas_estimadas", "filas_reales", "desviacion_estimacion", "bucles"):
        return {"estadísticas"}
    if dato == "detalles" and _DISCO.search(str(valor)):
        return {"work_mem"}
    return set()


def choca_con_el_motor(texto: str, nodo: int, recomendaciones: list[Recomendacion], dato: str | None = None,
                       valor: Any = None) -> bool:
    """¿Repite o contradice el texto alguna recomendación del motor de reglas? Contradice si habla del mismo tema (el
    índice, work_mem, ANALYZE...) y lo niega, lo desaconseja o propone otra cosa en su lugar; repite si habla del mismo
    tema en el mismo nodo (también por el dato en que se basa, aunque no lo nombre) o lo dice con otras palabras. Es
    conservador: ante la duda, descarta."""
    temas = _temas(texto)
    for r in recomendaciones:
        de_la_recomendacion = _temas(f"{r.mensaje} {r.recomendacion} {r.sql or ''}")
        comunes = temas & de_la_recomendacion
        # Comparten tema y el texto contiene una negación o una alternativa --> Lo contradice.
        if comunes and _CONTRADICE.search(texto):
            return True
        # Comparten tema y el nodo es el mismo --> Lo repite.
        if (comunes or _temas_del_dato(dato, valor) & de_la_recomendacion) and r.nodo == nodo:
            return True
        # El texto se parece a la recomendación --> Lo repite con otras palabras.
        if _parecido(texto, f"{r.mensaje} {r.recomendacion}"):
            return True
    # Ante la duda lo descarta.
    return False


def _palabras(texto: str) -> set[str]:
    """Extrae las palabras de 4 letras o más."""
    return {p for p in re.findall(r"\w+", texto.lower()) if len(p) >= 4}


def _parecido(texto: str, otro: str) -> bool:
    """¿Dice texto lo mismo que otro? (al menos el 60 % de sus palabras con significado están en el otro)."""
    palabras = _palabras(texto)
    return bool(palabras) and len(palabras & _palabras(otro)) >= 0.6 * len(palabras)


def _por_referencia(respuesta: dict, datos: list[dict], cifras: Cifras,
                    rechazar: Callable[[str, str], bool] = lambda ref, texto: False):
    """Una explicación por referencia (H1, R2...) existente, sin repetir, sin cifras inventadas y que no rechace
    «rechazar». En el orden de los hechos. Si no queda ninguna, la sección no cuadra con los hechos."""
    # Hechos por referencia.
    por_ref = {d["ref"]: d for d in datos}
    validas, descartados = {}, 0
    for e in _lista(respuesta, "explicaciones"):
        e = e if isinstance(e, dict) else {}
        # Ref en mayúsculas para aceptar «h1» como «H1».
        ref, texto = (_texto(e.get("ref")) or "").upper(), _texto(e.get("texto"))
        # Se descarta si la ref no existe o ya tiene explicación, no hay texto, inventa cifras o la rechaza «rechazar».
        if ref not in por_ref or ref in validas or not texto or cifras.inventadas(texto) or rechazar(ref, texto):
            descartados += 1
            continue
        validas[ref] = texto
    # Ninguna explicación válida --> Error.
    if not validas:
        raise RespuestaInvalida(_NO_CUADRA)
    # Items en el orden de los hechos, no en el del modelo. El título y la gravedad salen de los hechos, no del modelo.
    items = [{"ref": ref, "titulo": por_ref[ref]["mensaje"], "texto": validas[ref], "gravedad": por_ref[ref]["gravedad"]}
             for ref in por_ref if ref in validas]
    return items, descartados


# --- Utilidades ---
# Monta los mensajes del chat, el de sistema y el de usuario, con la instrucción seguida de los hechos en JSON.
def _mensajes(sistema: str, instruccion: str, hechos: Any) -> list[dict[str, str]]:
    return [{"role": "system", "content": sistema},
            {"role": "user", "content": f"{instruccion}\n\nHECHOS (JSON):\n{json.dumps(hechos, ensure_ascii=False)}"}]

# Recorta el SQL a MAX_SQL caracteres y añade "…" si lo corta.
def _sql_corto(sql: str) -> str:
    return sql if len(sql) <= MAX_SQL else sql[:MAX_SQL] + " …"

# Devuelve respuesta[clave] solo si es una lista; si no, una lista vacía. Protege de respuestas mal formadas.
def _lista(respuesta: dict, clave: str) -> list:
    valor = respuesta.get(clave)
    return valor if isinstance(valor, list) else []

# Devuelve la cadena sin espacios al principio y al final, o None si está vacía o no es una cadena.
def _texto(valor: Any) -> str | None:
    return valor.strip() or None if isinstance(valor, str) else None

# Redondea, o devuelve None si el valor es None.
def _numero(valor: float | None, decimales: int = 0) -> float | int | None:
    if valor is None:
        return None
    return round(valor) if decimales == 0 else round(valor, decimales)
