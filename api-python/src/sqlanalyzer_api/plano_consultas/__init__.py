"""Plano de consultas: análisis de consultas y procedimientos (módulo 2).

Separado del plano de datos (módulo 1), como en el esquema funcional: este plano lee las BBDD objetivo, pero no
las crea ni las modifica.
"""

from .entrada import MAX_SQL, Destino, revisar_destino
from .parseo import Parseo, marca_error, parsear
from .estatico import Estatico, Hallazgo, analizar_estatico
from .clasificacion import Clasificacion, aviso_tipo, categoria, clasificar
from .plan import NodoPlan, Plan, parametros, plan_generico, plan_real
from .reglas import Recomendacion, recomendar
from .verificacion import Columna, Comparacion, columnas, comparar

__all__ = ["MAX_SQL", "Clasificacion", "Columna", "Comparacion", "columnas", "comparar", "Destino", "Estatico", "Hallazgo", "NodoPlan", "Parseo", "Plan", "Recomendacion",
           "analizar_estatico", "aviso_tipo", "categoria", "clasificar", "marca_error", "parametros", "parsear",
           "plan_generico", "plan_real", "recomendar", "revisar_destino"]
