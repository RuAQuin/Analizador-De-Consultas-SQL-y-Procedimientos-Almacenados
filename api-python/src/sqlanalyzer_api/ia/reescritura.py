"""Parte 7.4. Ollama reescribe la consulta y PostgreSQL verifica que devuelve lo mismo.

Es la única sección en la que el modelo escribe SQL, y la única de la IA que se marca como verificada: no por lo que
diga el modelo, sino porque PostgreSQL ha comparado los resultados. El modelo recibe la consulta, sus columnas y sus
malas prácticas (pglast y motor de reglas) y propone una versión reescrita. Antes de mostrarla:

1. **pglast** (sin tocar la BBDD): una sola consulta de lectura (SELECT), sin escrituras ni funciones con efectos o
   volátiles (``random()``...), que conserve el ORDER BY de la original (EXCEPT no ve el orden), que no añada malas
   prácticas y que no sea la misma consulta (mismo fingerprint).
2. **PostgreSQL** (``plano_consultas.verificacion``): mismas columnas (nombres y tipos) y mismas filas, también las
   repetidas (``EXCEPT ALL`` en los dos sentidos), en solo lectura y con ROLLBACK.
3. Si no cuadra, se le dice al modelo por qué y se le da **una** oportunidad más (``MAX_INTENTOS``).

La verificada se ejecuta con EXPLAIN ANALYZE para comparar el tiempo con el de la original (una ejecución de cada
una: orientativo).

Solo se reescriben consultas que ya se han ejecutado con EXPLAIN ANALYZE en solo lectura: SELECT, con el permiso del
usuario y sin efectos que el ROLLBACK no deshaga. Verificar un DML obligaría a ejecutarlo.
"""

from __future__ import annotations

import json
import re
from typing import Any

from pglast import ast
from pglast.stream import RawStream
from pglast.visitors import Visitor

from ..plano_consultas import analizar_estatico, categoria, columnas, comparar, parsear, plan_real
from ..plano_consultas.plan import _Efectos
from .ollama import ClienteOllama

# Propuestas del modelo: la primera y una corrección.
MAX_INTENTOS = 2
# Lista de frases con las que el modelo explica qué ha modificado (aunque haya más cambios, solo se explican 5).
MAX_CAMBIOS = 5

# Funciones que dan un resultado distinto en cada llamada: con ellas no se puede comparar. now() y similares no
# están: dentro de la misma transacción valen lo mismo.
_VOLATILES = {"random", "setseed", "clock_timestamp", "timeofday", "gen_random_uuid", "uuid_generate_v1",
              "uuid_generate_v1mc", "uuid_generate_v4"}

# «Cambios» que no son cambios del SQL: crear índices, ANALYZE, work_mem... (no se hacen reescribiendo) o «no hay
# cambios». Se quitan de la lista.
_NO_ES_CAMBIO = re.compile(r"[ií]ndice|\bindex\b|\banalyze\b|estad[ií]stic|work_mem|\bvacuum\b|^no hay cambios|"
                           r"^sin cambios", re.IGNORECASE)

# Prompt
_SISTEMA = ("Eres un experto en SQL de PostgreSQL. Reescribes consultas para que sean más claras y eficientes sin "
            "cambiar NUNCA su resultado. Respondes en español; el SQL, en una sola consulta sin comentarios.")

_ESQUEMA = {"type": "object", "required": ["sql", "cambios"], "properties": {
    "sql": {"type": "string"}, "cambios": {"type": "array", "items": {"type": "string"}}}}


# --- ¿Se puede reescribir? ---

# Funciones de las consulta.
class _Funciones(Visitor):
    def __init__(self):
        super().__init__()
        self.nombres: set[str] = set() # Creación del conjuntos 'nombres' vacío.

    # Cada vez que se encuentra una llamada a función ,se guarda su nombre en minúsculas y sin esquema en el conjunto 'nombres'.
    def visit_FuncCall(self, ancestors, node: ast.FuncCall):
        self.nombres.add(node.funcname[-1].sval.lower())


def _funciones(stmt: ast.Node) -> set[str]:
    """Devuelve los nombres de las funciones que aparecen en la consulta."""
    visitante = _Funciones()
    visitante(stmt)
    return visitante.nombres


def _orden(stmt: ast.Node) -> str | None:
    """El ORDER BY de la consulta, normalizado (sin tablas ni alias delante de las columnas, ni espacios ni
    mayúsculas). None si no tiene."""
    # Nota: es necesario porque EXCEPT ALL compara filas, pero no su orden.
    if not isinstance(stmt, ast.SelectStmt) or not stmt.sortClause: 
        return None
    texto = ",".join(RawStream()(s) for s in stmt.sortClause).lower()
    return re.sub(r"\s+", "", re.sub(r"\b\w+\.(?=\w)", "", texto))


def motivo(hechos) -> str | None:
    """Por qué no se puede reescribir (y verificar) la consulta. None si se puede."""
    # No hay plan o conexión con la BBDD.
    if not hechos.hay_plan or not hechos.bbdd or hechos.conexion is None:
        return "No hay plan de la BBDD objetivo: sin ella no se puede verificar una reescritura."
    # No se ejecutó con EXPLAIN ANALYZE. 
    if hechos.plan.modo != "ANALYZE":
        return ("Para verificar una reescritura hay que ejecutar las dos consultas: hace falta «Permitir EXPLAIN "
                "ANALYZE» y que la consulta se pueda ejecutar sin efectos que el ROLLBACK no deshaga.")
    # No es solo de lectura. IMPORTANTE: verificar un DML obligaría a ejecutarlo.
    if not hechos.plan.solo_lectura:
        return "Solo se reescriben consultas de lectura (SELECT): verificar un DML obligaría a ejecutarlo."
    stmt = parsear(hechos.sql, False).sentencia.stmt
    volatiles = sorted(_funciones(stmt) & _VOLATILES)
    # Usa funciones volatiles, como random().
    if volatiles:
        return (f"Usa {', '.join(f + '()' for f in volatiles)}: da un resultado distinto en cada ejecución y no se "
                "puede verificar una reescritura.")
    # Tiene LIMIT u OFFSET sin ORDER BY.
    if isinstance(stmt, ast.SelectStmt) and (stmt.limitCount or stmt.limitOffset) and not stmt.sortClause:
        return ("Tiene LIMIT u OFFSET sin ORDER BY: qué filas devuelve no está determinado y no se puede verificar "
                "una reescritura.")
    return None # La consulta se puede reescribir.


# --- Revisión con pglast ---

_SIN_CAMBIOS = "sin cambios"


def _revisar(nuevo: str | None, original) -> tuple[str | None, Any]:
    """Comprueba la consulta del modelo sin tocar la BBDD. Devuelve (motivo por el que no vale, parseo); motivo
    None si vale y _SIN_CAMBIOS si es la misma consulta."""
    # Rechaza la propuesta si está vacía.
    if not nuevo:
        return "no ha devuelto ninguna consulta", None
    # No es un SQL válido.
    p = parsear(nuevo, True)
    if not p.valido:
        return f"no es SQL válido ({p.errores[0].mensaje})", None
    # No es un SELECT (DQL).
    stmt = p.sentencia.stmt
    if categoria(stmt) != "DQL":
        return "no es una consulta de lectura (SELECT)", None
    # Tiene efectos (cambia algo en la base de datos (DELETE dentro de un WITH) o afecta a otras sesiones (bloquea filas)).
    efectos = _Efectos()
    efectos(stmt)
    if efectos.escribe or efectos.funciones:
        return "escribe, bloquea filas o usa funciones con efectos", None
    # Usa funciones volatiles.
    volatiles = sorted(_funciones(stmt) & _VOLATILES)
    if volatiles:
        return f"usa {', '.join(f + '()' for f in volatiles)}, que da un resultado distinto en cada ejecución", None
    # Mismo fingerptint --> Sin cambios en la consulta.
    estatico = analizar_estatico(nuevo, p.sentencia)
    if estatico.fingerprint == original.fingerprint:
        return _SIN_CAMBIOS, p
    # Cambia el ORDER BY.
    orden = _orden(original.stmt)
    if orden is not None and _orden(stmt) != orden:
        return "no conserva el ORDER BY de la original (el orden de las filas sería otro)", None
    # Añade malas prácticas que la original no tenía.
    ya_tenia = {h.codigo for h in original.hallazgos}
    nuevas = list(dict.fromkeys(h.mensaje for h in estatico.hallazgos if h.codigo not in ya_tenia))
    if nuevas:
        return f"añade malas prácticas: {'; '.join(nuevas)}", None
    # La propuesta es válida.
    return None, p


class _Original:
    """Lo que se necesita de la consulta original para revisar las propuestas."""

    def __init__(self, sql: str):
        p = parsear(sql, False) # Parseo correcto.
        self.stmt = p.sentencia.stmt # Árbol sintáctico.
        estatico = analizar_estatico(sql, p.sentencia) # Análisis estático.
        self.fingerprint = estatico.fingerprint # La huella que identifica la consulta.
        self.hallazgos = estatico.hallazgos # Malas prácticas.


# --- Reescritura ---

def _problemas(hechos, original: _Original) -> list[dict[str, str]]:
    """Malas prácticas de la consulta: hallazgos de pglast y recomendaciones del motor de reglas."""
    # Hallazgos de pglast.
    problemas = [{"origen": "pglast", "problema": h.mensaje, "recomendacion": h.recomendacion}
                 for h in original.hallazgos]
    # Recomendaciones del motor de reglas.
    problemas += [{"origen": "motor de reglas", "problema": r.mensaje, "recomendacion": r.recomendacion}
                  for r in hechos.recomendaciones]
    return problemas[:10] # 10 problemas como máximo.


def _ms(x: float | None) -> str:
    """12345.678 → «12.345,678 ms». Formato español."""
    return "?" if x is None else f"{x:,.3f}".translate(str.maketrans(",.", ".,")) + " ms"


def _numero(x: int) -> str:
    """Pone puntos de millar a un entero."""
    return f"{x:,}".replace(",", ".")


def reescribir(cliente: ClienteOllama, hechos):
    """La sección «reescritura»: (resumen, items, descartados), como las de la parte 7.3."""
    # Obtenemos el SQL original.
    original = _Original(hechos.sql)
    # Las columnas de la original: el modelo las necesita para no cambiarlas (y para quitar un SELECT *).
    de_la_original, error = columnas(hechos.sql, hechos.bbdd, hechos.conexion)
    # Error de reescritura.
    if error:
        return f"No se ha podido preparar la reescritura: {error}.", [], 0
    contexto = {"sql": hechos.sql, "columnas": [c.nombre for c in de_la_original],
                "problemas": _problemas(hechos, original)}
    # Pide al modelo un JSON con sql y cambios, y quita los «cambios» que no son del SQL, como crear índices.
    instruccion = (
        "Reescribe esta consulta de PostgreSQL corrigiendo los «problemas» que se puedan corregir cambiando el SQL "
        "(crear índices, cambiar work_mem o ejecutar ANALYZE no se hace reescribiendo: ignóralos). La consulta "
        "reescrita debe devolver EXACTAMENTE las mismas filas (también las repetidas) y las mismas «columnas», con "
        "los mismos nombres y en el mismo orden; si tiene ORDER BY, conserva el mismo. Usa solo tablas y columnas que "
        "ya aparecen en ella. Devuelve «sql», una sola consulta SELECT sin punto y coma ni comentarios, y «cambios», "
        "una frase por cada cambio que hagas. Si no hay nada que mejorar sin cambiar el resultado, devuelve la misma "
        "consulta y «cambios» vacía.")
    mensajes = [{"role": "system", "content": _SISTEMA},
                {"role": "user", "content": instruccion + "\n\n" + json.dumps(contexto, ensure_ascii=False)}]
    descartados, ultimo = 0, None
    # Máximo de oportunidades para proponer una reescritura válida.
    for _ in range(MAX_INTENTOS):
        respuesta = cliente.generar(mensajes, _ESQUEMA)
        # Sacamos el SQL.
        nuevo = respuesta.get("sql").strip() if isinstance(respuesta.get("sql"), str) else None
        # Sacamos los cambios.
        cambios = [c.strip() for c in respuesta.get("cambios") or []
                   if isinstance(c, str) and c.strip() and not _NO_ES_CAMBIO.search(c.strip())]
        # El nuevo SQL se valida por _revisar.
        no_vale, parseo = _revisar(nuevo, original)
        # Misma consulta --> No hay mejora.
        if no_vale == _SIN_CAMBIOS:
            return ("La IA no propone ninguna reescritura: no ve cómo mejorar la consulta sin cambiar su resultado.",
                    [], descartados)
        # Propuesta con cambios:
        if no_vale is None:
            # Se comparan los resultados.
            comparacion = comparar(hechos.sql, nuevo, hechos.bbdd, hechos.conexion)
            # Si los resultados son iguales --> Devuelve la reescritura. ACIERTO.
            if comparacion.iguales:
                return None, [_item(hechos, original, nuevo, parseo, cambios, comparacion)], descartados
            no_vale = comparacion.motivo
            # Tiempo, bloqueos, conexión o tipos que no se pueden comparar: el modelo no lo puede arreglar.
            if comparacion.error and not comparacion.error_reescrita:
                return f"No se ha podido verificar la reescritura: {no_vale}.", [], descartados + 1
        descartados += 1
        ultimo = no_vale
        # Si falla (hasta que se acaben las oportunidades) devuelve el motivo al modelo.
        mensajes += [{"role": "assistant", "content": json.dumps(respuesta, ensure_ascii=False)},
                     {"role": "user", "content": f"Esa consulta no vale: {no_vale}. Corrígela para que devuelva "
                                                 "exactamente lo mismo que la original y devuelve el JSON otra vez."}]
    # Si sale del bucle, es que no se ha encontrado una consulta mejor.
    return (f"La IA no ha conseguido una reescritura que devuelva lo mismo que la original ({MAX_INTENTOS} intentos; "
            f"el último {ultimo}). No se muestra.", [], descartados)


def _item(hechos, original: _Original, nuevo: str, parseo, cambios: list[str], comparacion) -> dict[str, Any]:
    """La reescritura verificada, con lo que ha comprobado PostgreSQL y el tiempo antes y después."""
    # Malas prácticas de la original que ya no están en la reescrita.
    estatico = analizar_estatico(nuevo, parseo.sentencia)
    quedan = {h.codigo for h in estatico.hallazgos}
    resueltos = list(dict.fromkeys(h.mensaje for h in original.hallazgos if h.codigo not in quedan))

    # Ejecuta la reescrita con EXPLAIN ANALYZE para comparar tiempos (None si falla).
    plan = plan_real(nuevo, parseo.sentencia.stmt, "DQL", True, hechos.bbdd, hechos.conexion)
    antes = hechos.plan.tiempo_ejecucion
    despues = plan.tiempo_ejecucion if plan.error is None else None

    # Resultado de la verificación. Avisa si no hay filas: dos resultados vacíos siempre coinciden.
    filas, n = comparacion.filas, len(comparacion.columnas_original)
    texto = (f"Verificada: devuelve lo mismo que la original con los datos actuales ({_numero(filas)} fila(s), "
             f"{n} columna(s) con los mismos nombres y tipos).")
    if filas == 0:
        texto += " Ojo: ahora ninguna de las dos devuelve filas, así que la comprobación dice poco."

    # Comparación de tiempos. Avisa si la reescrita es más de un 20 % más lenta.
    rendimiento = (f"Tiempo de ejecución: {_ms(antes)} la original y {_ms(despues)} la reescrita (una ejecución de "
                   "cada una: orientativo).") if despues is not None else None
    if despues is not None and antes is not None and despues > antes * 1.2:
        rendimiento += " La reescrita es más lenta: mejora la legibilidad, no el tiempo."

    # Lo que se muestra al usuario (como máximo, MAX_CAMBIOS cambios).
    return {"ref": None, "titulo": "Consulta reescrita", "sql": parseo.formateado or nuevo,
            "cambios": cambios[:MAX_CAMBIOS], "resueltos": resueltos, "texto": texto, "sugerencia": rendimiento,
            "verificacion": {"filas": filas, "columnas": n, "tiempo_original_ms": antes,
                             "tiempo_reescrita_ms": despues}}


__all__ = ["MAX_INTENTOS", "motivo", "reescribir"]
