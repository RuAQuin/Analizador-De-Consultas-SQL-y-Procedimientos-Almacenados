"""Módulo 3, punto 3.3: agrupación de las consultas del log en consultas distintas.

Una aplicación JPA repite las mismas consultas con distintos valores (findById con 5, con 7...). Se agrupan por su
fingerprint de pglast (la forma de la consulta, igual aunque cambien los valores o el número de elementos de un IN) y
solo se analiza una de cada grupo con el análisis del módulo 2: la primera que trae los valores del log (EXPLAIN ANALYZE
con datos reales) o, si ninguna los trae, la primera (plan genérico con $1, $2...).
"""

from __future__ import annotations

from dataclasses import dataclass

from pglast.parser import ParseError, fingerprint

from .extraccion import ConsultaLog

# Máximo de consultas distintas que se analizan de un log (cada una puede ejecutar un EXPLAIN ANALYZE).
MAX_GRUPOS = 50


# Una consulta distinta del log.
@dataclass(frozen=True)
class GrupoLog:
    # Fingerprint de pglast; None si la consulta no parsea (se agrupa por su texto).
    fingerprint: str | None
    # La consulta que se analiza.
    representante: ConsultaLog
    # Líneas del log donde aparece (todas sus repeticiones).
    lineas: list[int]

    # ¿Cuántas veces aparece la consulta?
    @property
    def veces(self) -> int:
        return len(self.lineas)


def agrupar(consultas: list[ConsultaLog]) -> list[GrupoLog]:
    """Punto 3.3: las consultas distintas, en el orden en que aparecen por primera vez en el log."""
    grupos: dict[str, tuple[str | None, list[ConsultaLog]]] = {} # fingerprint --> miembros.
    for c in consultas:
        try:
            # Si parsea --> La clave es el fingerprint.
            huella = fingerprint(c.analizable)
            clave = huella
        # No parsea: se agrupa por su texto (el análisis dirá el error de sintaxis).
        except ParseError:
            huella, clave = None, "texto:" + " ".join(c.sql.lower().split())
        # Se añade la consulta en su grupo.
        grupos.setdefault(clave, (huella, []))[1].append(c)
    # Devuelve los grupos según su fingerprint.
    return [GrupoLog(fingerprint=huella, representante=_representante(miembros),
                     lineas=[m.linea for m in miembros]) for huella, miembros in grupos.values()]


def _representante(miembros: list[ConsultaLog]) -> ConsultaLog:
    """La primera con los valores del log (o sin «?»); si ninguna los tiene, la primera."""
    # Si el log incluía valores (TRACE) --> m.valores; sino --> m.parametros == 0.
    return next((m for m in miembros if m.valores or m.parametros == 0), miembros[0])
