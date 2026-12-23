"""Plano de logs: búsqueda y análisis de las consultas de los logs JPA/Hibernate (módulo 3).

Separado de los planos de datos (módulo 1) y de consultas (módulo 2), como en el esquema funcional. El punto 3.1
(carga del fichero) lo hace la WebApp; aquí empieza el 3.2.
"""

from .extraccion import MAX_CONSULTAS, ConsultaLog, ExtraccionLog, extraer

__all__ = ["MAX_CONSULTAS", "ConsultaLog", "ExtraccionLog", "extraer"]
