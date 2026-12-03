"""Plano de consultas: análisis de consultas y procedimientos (módulo 2).

Separado del plano de datos (módulo 1), como en el esquema funcional: este plano lee las BBDD objetivo, pero no
las crea ni las modifica.
"""

from .entrada import MAX_SQL, Destino, revisar_destino
from .parseo import Parseo, marca_error, parsear
from .estatico import Estatico, Hallazgo, analizar_estatico

__all__ = ["MAX_SQL", "Destino", "Estatico", "Hallazgo", "Parseo", "analizar_estatico", "marca_error", "parsear",
           "revisar_destino"]
