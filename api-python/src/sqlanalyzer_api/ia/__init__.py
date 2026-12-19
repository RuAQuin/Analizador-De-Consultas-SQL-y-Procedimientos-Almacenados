"""Partes 7.2 y 7.3: Ollama en el proyecto (cliente y cola de tareas asíncronas) y redacción del análisis.

Ollama solo redacta hechos ya obtenidos por pglast, EXPLAIN y el motor de reglas (7.3; la opinión estática, la única
en la que opina, se marca como no confirmada) y propone reescrituras que se verifican antes de mostrarlas (7.4). Sin
Ollama, el resto del análisis funciona igual.
"""

from .ollama import ClienteOllama, EstadoIa, IaNoDisponible, RespuestaInvalida
from .redaccion import Hechos, redactar
from .tareas import ColaTareas, Tarea

__all__ = ["ClienteOllama", "ColaTareas", "EstadoIa", "Hechos", "IaNoDisponible", "RespuestaInvalida", "Tarea",
           "redactar"]
