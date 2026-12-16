"""Parte 7.2. Tarea de prueba de la integración con Ollama: resumir en una frase qué hace el SQL.

Sirve para comprobar de punta a punta (WebApp → API → cola → Ollama → GPU → WebApp) que todo funciona. Las tareas
reales (legibilidad, explicación del plan, recomendaciones, opinión estática) son de la parte 7.3 y la reescritura
de SQL de la 7.4: usarán el mismo cliente y la misma cola.
"""

from __future__ import annotations

from typing import Any

from .ollama import ClienteOllama, IaNoDisponible

# System PROMPT.
_SISTEMA = ("Eres un experto en PostgreSQL. Respondes siempre en español, en una sola frase clara y sin "
            "inventar nada que no esté en el SQL. No propones cambios: solo describes qué hace.")

# JSON Schema que define la forma de la respuesta.
_ESQUEMA = {"type": "object", "properties": {"resumen": {"type": "string"}}, "required": ["resumen"]}


def resumir(cliente: ClienteOllama, sql: str) -> dict[str, Any]:
    """Resumen en una frase de qué hace «sql», con el modelo usado y dónde se ha ejecutado (GPU o CPU)."""
    # Llamada al modelo.
    respuesta = cliente.generar([
        {"role": "system", "content": _SISTEMA},
        {"role": "user", "content": f"Resume en una frase qué hace este SQL:\n\n{sql}"},
    ], _ESQUEMA) # Generar devuelve el JSON ya convertido en un diccionario de Python.
    # Convertimos el valor a texto (str).
    resumen = str(respuesta["resumen"]).strip()
    if not resumen:
        raise IaNoDisponible("El modelo ha devuelto un resumen vacío")
    try:
        # ¿Dónde se ha ejecutado?
        procesador = cliente.procesador()
    except IaNoDisponible:
        procesador = None
    # Devuelve el resultado.
    return {"resumen": resumen, "modelo": cliente.modelo, "procesador": procesador}
