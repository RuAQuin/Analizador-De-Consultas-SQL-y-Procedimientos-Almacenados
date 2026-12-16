"""Parte 7.2: Ollama en el proyecto (cliente, cola de tareas asíncronas y tarea de prueba).

Ollama solo redacta hechos ya obtenidos por pglast, EXPLAIN y el motor de reglas (7.3) y propone reescrituras que
se verifican antes de mostrarlas (7.4). Sin Ollama, el resto del análisis funciona igual.
"""

from .ollama import ClienteOllama, EstadoIa, IaNoDisponible
from .prueba import resumir
from .tareas import ColaTareas, Tarea

__all__ = ["ClienteOllama", "ColaTareas", "EstadoIa", "IaNoDisponible", "Tarea", "resumir"]
