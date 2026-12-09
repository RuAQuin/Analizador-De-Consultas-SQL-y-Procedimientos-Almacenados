"""Parte 5 del módulo 2: parámetros (``ParamRef``) → ``EXPLAIN (GENERIC_PLAN)``.

Si la consulta (DQL o DML con BBDD objetivo, parte 4) tiene parámetros ``$1``, ``$2``... no se puede ejecutar: no
hay valores. ``EXPLAIN (GENERIC_PLAN)`` (PostgreSQL 16 o posterior) obtiene el plan genérico, el que serviría para
cualquier valor de los parámetros, **sin ejecutarla**. Sin parámetros, la consulta tiene sus valores (``A_Const``)
y se analizará con ``EXPLAIN (ANALYZE, BUFFERS)`` en la parte 6.

Aunque no se ejecuta, se planifica dentro de una transacción de solo lectura, con un tiempo máximo y que siempre
termina en ROLLBACK: la API nunca modifica la BBDD objetivo.

El plan se pide en JSON y se aplana en una lista de nodos (con su nivel en el árbol) para mostrarlo. La parte 6
reutiliza esta misma lectura del plan, añadiendo los datos reales de ANALYZE.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import psycopg
from pglast import ast
from pglast.visitors import Visitor

from ..plano_datos.creacion import Conexion, _mensaje, _sin_conexion

# Prefijo de la orden: la posición de los errores de PostgreSQL se cuenta desde aquí.
_GENERIC_PLAN = "EXPLAIN (GENERIC_PLAN, FORMAT JSON) "
# Tiempo máximo de la planificación (una consulta con muchas tablas puede tardar en planificarse).
TIEMPO_MAXIMO = "10s"
# Versión mínima de PostgreSQL con GENERIC_PLAN.
_VERSION_GENERIC_PLAN = 16

# Datos de cada nodo que se muestran como detalle (condiciones, tipo de join...), en este orden.
_DETALLES = ["Join Type", "Strategy", "Operation", "Index Cond", "Recheck Cond", "Hash Cond", "Merge Cond",
             "Join Filter", "Filter", "Sort Key", "Group Key", "Subplan Name", "CTE Name"]


@dataclass(frozen=True)
class NodoPlan:
    """Un nodo del plan de ejecución (Seq Scan, Index Scan, Hash Join...)."""
    # Profundidad en el árbol: 0 es la raíz.
    nivel: int
    # Node Type de PostgreSQL.
    tipo: str
    # Tabla (y su alias), si lo hay.
    relacion: str | None
    # El índice sobre el que trabaja, si lo hay.
    indice: str | None
    # Costes estimados (unidades del planificador).
    coste_inicio: float
    coste_total: float
    # Filas y anchura media de fila (bytes).
    filas: int
    ancho: int
    # «Filtro: (id > $1)», «Join: Inner»...
    detalles: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Plan:
    """Resultado de la parte 5. Sin nodos: no se ha podido obtener el plan (``error`` dice por qué)."""
    # GENERIC_PLAN (parte 5); la parte 6 añadirá ANALYZE.
    modo: str
    # Parámetros de la consulta ($1, $2...).
    parametros: list[int] = field(default_factory=list)
    # Árbol aplanado.
    nodos: list[NodoPlan] = field(default_factory=list)
    # El plan tal como lo devuelve PostgreSQL (para el motor de reglas, parte 7).
    json: list[dict[str, Any]] | None = None
    # Motivo del error.
    error: str | None = None
    # Posición del error en el SQL del usuario (desde 0), si PostgreSQL la indica.
    posicion: int | None = None

    @property
    def coste(self) -> float | None:
        """Coste total estimado: el de la raíz."""
        return self.nodos[0].coste_total if self.nodos else None
    # Nota: si nodos está vacío --> ERROR.


class _Parametros(Visitor):
    """Recoge los números de los parámetros ($1, $2...) de la consulta."""

    def __init__(self):
        super().__init__()
        self.numeros: set[int] = set() # set() no admite valores repetidos.

    def visit_ParamRef(self, ancestors, node: ast.ParamRef):
        """Guarda los números de los parametros."""
        self.numeros.add(node.number)


def parametros(stmt: ast.Node) -> list[int]:
    """Números de los parámetros ($1, $2...) de la sentencia, ordenados. Vacía: la consulta tiene sus valores --> EXPLAIN ANALYZE."""
    visitante = _Parametros()
    visitante(stmt)
    return sorted(visitante.numeros)


def _version_mayor(version: str | None) -> int:
    """«17.11» → 17."""
    try:
        return int((version or "0").split(".")[0])
    except ValueError:
        return 0


def _nodos(plan: dict[str, Any], nivel: int = 0) -> list[NodoPlan]:
    """Aplana el árbol del plan JSON en una lista (cada nodo seguido de sus hijos)."""
    relacion = plan.get("Relation Name")
    alias = plan.get("Alias")
    # Si la relacion y el alias (debe existir) son distintos los junta.
    if relacion and alias and alias != relacion:
        relacion = f"{relacion} {alias}"
    detalles = []
    for clave in _DETALLES:
        # Se añade el valor de cada clave.
        valor = plan.get(clave)
        if valor:
            # Si el valor es una lista (ej: Sort Key), la une con comas.
            detalles.append(f"{clave}: {', '.join(valor) if isinstance(valor, list) else valor}")
    # Creación del NodoPlan.
    nodo = NodoPlan(nivel=nivel, tipo=plan["Node Type"], relacion=relacion, indice=plan.get("Index Name"),
                    coste_inicio=plan["Startup Cost"], coste_total=plan["Total Cost"], filas=plan["Plan Rows"],
                    ancho=plan["Plan Width"], detalles=detalles)
    # Devuelve el nodo seguido de todos sus descendientes (aplanado).
    return [nodo] + [n for hijo in plan.get("Plans", []) for n in _nodos(hijo, nivel + 1)]


def plan_generico(sql: str, numeros: list[int], bbdd: str, version: str | None, conexion: Conexion) -> Plan:
    """Parte 5: EXPLAIN (GENERIC_PLAN, FORMAT JSON) de la consulta en la BBDD objetivo, sin ejecutarla."""
    modo = "GENERIC_PLAN"
    # Comprobación de la versión
    if _version_mayor(version) < _VERSION_GENERIC_PLAN:
        return Plan(modo, numeros, error=f"EXPLAIN (GENERIC_PLAN) necesita PostgreSQL {_VERSION_GENERIC_PLAN} o"
                                         f" posterior, y el servidor tiene la {version}")
    # Preparación de la consulta.
    consulta = sql.strip().rstrip(";") # Quita el ; del final, si es que existe.
    try:
        with conexion.conectar(bbdd) as c:
            try:
                # Solo lectura.
                c.execute("SET TRANSACTION READ ONLY")
                # Tiempo máximo.
                c.execute(f"SET LOCAL statement_timeout = '{TIEMPO_MAXIMO}'")
                # Sin parámetros en execute: psycopg no interpreta «%» y envía «$1» tal cual a PostgreSQL.
                resultado = c.execute(_GENERIC_PLAN + consulta).fetchone()[0]
            finally:
                # Al salir, ROLLBACK: nunca se modifica la BBDD objetivo.
                c.rollback()
    except psycopg.OperationalError as e:
        # Se ha superado el tiempo máximo.
        if isinstance(e, psycopg.errors.QueryCanceled):
            return Plan(modo, numeros, error=f"La planificación ha tardado más de {TIEMPO_MAXIMO}")
        # Problemas de conexión.
        return Plan(modo, numeros, error=_sin_conexion(conexion, e))
    except psycopg.Error as e:
        # Error de PostgreSQL al planificar (tabla o columna que no existe, tipos...). Su posición se cuenta desde
        # el principio de la orden: se pasa a la del SQL del usuario.
        posicion = e.diag.statement_position
        inicio = len(sql) - len(sql.lstrip())
        posicion = int(posicion) - 1 - len(_GENERIC_PLAN) + inicio if posicion else None # Se resta 1 para empezar en 0.
        return Plan(modo, numeros, error=f"PostgreSQL no ha podido planificar la consulta: {_mensaje(e)}",
                    posicion=posicion if posicion is not None and 0 <= posicion < len(sql) else None)
    # Si todo va bien, se devuelve el plan con los nodos aplanados.
    return Plan(modo, numeros, nodos=_nodos(resultado[0]["Plan"]), json=resultado)


__all__ = ["NodoPlan", "Plan", "TIEMPO_MAXIMO", "parametros", "plan_generico"]
