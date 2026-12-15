"""Partes 5 y 6 del módulo 2: el plan de ejecución de la consulta en la BBDD objetivo.

**Parte 5, parámetros (``ParamRef``) → ``EXPLAIN (GENERIC_PLAN)``.** Si la consulta (DQL o DML con BBDD objetivo,
parte 4) tiene parámetros ``$1``, ``$2``... no se puede ejecutar: no hay valores. ``EXPLAIN (GENERIC_PLAN)``
(PostgreSQL 16 o posterior) obtiene el plan genérico, el que serviría para cualquier valor de los parámetros,
**sin ejecutarla**.

**Parte 6, valores (``A_Const``) → ``EXPLAIN (ANALYZE, BUFFERS)``.** Sin parámetros, la consulta tiene sus valores
y se puede ejecutar para obtener el plan **real**: tiempos, filas reales, bucles y bloques leídos de memoria o de
disco. EXPLAIN ANALYZE ejecuta de verdad la consulta (también un DELETE), así que:

- siempre dentro de una transacción que termina en ROLLBACK, con un tiempo máximo y una espera máxima de bloqueos;
- un DQL sin escrituras se ejecuta además en solo lectura (si una función intenta escribir, PostgreSQL da error);
- lo que el ROLLBACK **no** deshace se detecta antes y entonces no se ejecuta: funciones como ``nextval()``
  (las secuencias no son transaccionales), bloqueos de sesión, ``dblink``... y los INSERT en tablas con columnas
  ``serial``/``identity`` (su valor por defecto llama a ``nextval()``);
- si el usuario no lo permite (casilla «Permitir EXPLAIN ANALYZE»), solo el plan estimado: ``EXPLAIN``.

En todos los casos el plan se pide en JSON y se aplana en una lista de nodos (con su nivel en el árbol).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import psycopg
from pglast import ast
from pglast.visitors import Visitor

from ..plano_datos.creacion import Conexion, _mensaje, _sin_conexion

# Prefijos de las órdenes: la posición de los errores de PostgreSQL se cuenta desde aquí. Todos piden el resultado en JSON.
_GENERIC_PLAN = "EXPLAIN (GENERIC_PLAN, FORMAT JSON) "
_ANALYZE = "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) "
_EXPLAIN = "EXPLAIN (FORMAT JSON) "
# Tiempo máximo de la planificación o de la ejecución (EXPLAIN ANALYZE).
TIEMPO_MAXIMO = "10s"
# Espera máxima de un bloqueo de otra sesión (un UPDATE sobre filas que otro está modificando).
ESPERA_BLOQUEOS = "5s"
# Versión mínima de PostgreSQL con GENERIC_PLAN.
_VERSION_GENERIC_PLAN = 16

# Modos (qué EXPLAIN se ha hecho).
GENERIC_PLAN, ANALYZE, EXPLAIN = "GENERIC_PLAN", "ANALYZE", "EXPLAIN"

# Datos de cada nodo que se muestran como detalle (condiciones, tipo de join...), en este orden.
_DETALLES = ["Join Type", "Strategy", "Operation", "Index Cond", "Recheck Cond", "Hash Cond", "Merge Cond",
             "Join Filter", "Filter", "Sort Key", "Group Key", "Subplan Name", "CTE Name"]

# Parte 6: funciones cuyos efectos no deshace el ROLLBACK. Con alguna, no se ejecuta EXPLAIN ANALYZE.
_EFECTOS = {
    # Las secuencias no son transaccionales: el contador avanza aunque se deshaga la transacción.
    "nextval": "las secuencias no vuelven atrás", "setval": "las secuencias no vuelven atrás",
    # Bloqueos consultivos de sesión (los de transacción, pg_advisory_xact_lock, sí se liberan).
    "pg_advisory_lock": "el bloqueo es de sesión", "pg_advisory_lock_shared": "el bloqueo es de sesión",
    "pg_try_advisory_lock": "el bloqueo es de sesión", "pg_try_advisory_lock_shared": "el bloqueo es de sesión",
    # Otra conexión (otra BBDD): lo que haga allí no se deshace aquí.
    "dblink": "ejecuta en otra conexión", "dblink_exec": "ejecuta en otra conexión",
    "dblink_connect": "ejecuta en otra conexión", "dblink_send_query": "ejecuta en otra conexión",
    # Ficheros del servidor.
    "lo_import": "lee ficheros del servidor", "lo_export": "escribe ficheros del servidor",
    "pg_file_write": "escribe ficheros del servidor",
    # Otras sesiones y el propio servidor.
    "pg_terminate_backend": "termina otras sesiones", "pg_cancel_backend": "cancela otras sesiones",
    "pg_reload_conf": "recarga la configuración del servidor", "pg_rotate_logfile": "rota el log del servidor",
    "pg_stat_reset": "borra estadísticas", "pg_stat_reset_shared": "borra estadísticas",
    "pg_stat_reset_single_table_counters": "borra estadísticas",
}

# Parte 6: consulta al catálogo que devuelve las columnas cuyo valor por defecto usa una secuencia (serial o identity) de una tabla.
_COLUMNAS_SECUENCIA = """
    SELECT a.attname FROM pg_attribute a LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
    WHERE a.attrelid = to_regclass(%s) AND a.attnum > 0 AND NOT a.attisdropped
      AND (a.attidentity <> '' OR pg_get_expr(d.adbin, d.adrelid) LIKE '%%nextval(%%')
    ORDER BY a.attnum"""

# Funciones de esos nombres que son de PostgreSQL (esquema pg_catalog) y no del usuario.
_FUNCIONES_SISTEMA = """
    SELECT DISTINCT proname FROM pg_proc
    WHERE proname = ANY(%s) AND pronamespace = 'pg_catalog'::regnamespace"""


@dataclass(frozen=True)
class NodoPlan:
    """Un nodo del plan de ejecución (Seq Scan, Index Scan, Hash Join...)."""
    # Profundidad en el árbol: 0 es la raíz.
    nivel: int
    # Node Type de PostgreSQL.
    tipo: str
    # Tabla (y su alias, si lo hay).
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
    # Parte 6, solo con EXPLAIN ANALYZE (None en los otros modos). Tiempo real hasta la última fila (ms, por bucle).
    tiempo: float | None = None
    # Filas reales (por bucle) y veces que se ha ejecutado el nodo (0: no se ha llegado a ejecutar).
    filas_reales: float | None = None
    bucles: int | None = None
    # Bloques (8 kB) leídos de la caché de PostgreSQL (memoria) y del disco.
    bloques_memoria: int | None = None
    bloques_disco: int | None = None

    @property
    def desviacion(self) -> float | None:
        """Cuántas veces se equivoca la estimación de filas (≥ 1): 10 es estimar 10 y leer 100, o al revés."""
        # Si no hay datos reales o el bucle == 0 --> None.
        if self.filas_reales is None or not self.bucles:
            return None
        estimadas, reales = max(self.filas, 1), max(self.filas_reales, 1) # Si no hay filas --> 1 para no dividir entre 0.
        # Se devuelve la división del máximo entre el menor.
        return round(max(estimadas, reales) / min(estimadas, reales), 1)


@dataclass(frozen=True)
class Plan:
    """Resultado de las partes 5 y 6. Sin nodos: no se ha podido obtener el plan (``error`` dice por qué)."""
    # GENERIC_PLAN (parte 5), ANALYZE o EXPLAIN (parte 6).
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
    # Parte 6: por qué se ha elegido este modo (casilla desmarcada, efectos que no se deshacen...).
    motivo: str | None = None
    # Parte 6, solo con ANALYZE: si la ejecución se ha hecho en solo lectura (DQL sin escrituras).
    solo_lectura: bool | None = None
    # Funciones de los Function Scan que son de PostgreSQL: no se les puede proponer ALTER FUNCTION (parte 7.1).
    funciones_sistema: list[str] = field(default_factory=list)

    @property
    def coste(self) -> float | None:
        """Coste total estimado: el de la raíz."""
        return self.nodos[0].coste_total if self.nodos else None
    # Nota: si nodos está vacío --> ERROR.

    @property
    def tiempo_planificacion(self) -> float | None:
        """Planning Time (ms), si PostgreSQL lo da (ANALYZE)."""
        return self.json[0].get("Planning Time") if self.json else None

    @property
    def tiempo_ejecucion(self) -> float | None:
        """Execution Time (ms), solo con ANALYZE."""
        return self.json[0].get("Execution Time") if self.json else None


class _Parametros(Visitor):
    """Recoge los números de los parámetros ($1, $2...) de la consulta."""

    def __init__(self):
        super().__init__()
        self.numeros: set[int] = set() # set() no admite valores repetidos --> Solo se guarda cada parámetro 1 vez.

    def visit_ParamRef(self, ancestors, node: ast.ParamRef):
        """Guarda los números de los parametros."""
        self.numeros.add(node.number)


def parametros(stmt: ast.Node) -> list[int]:
    """Números de los parámetros ($1, $2...) de la sentencia, ordenados. Vacía: la consulta tiene sus valores --> EXPLAIN ANALYZE."""
    visitante = _Parametros()
    visitante(stmt)
    return sorted(visitante.numeros)


class _Efectos(Visitor):
    """Parte 6: lo que importa para ejecutar la consulta con EXPLAIN ANALYZE sin dejar rastro."""

    def __init__(self):
        super().__init__()
        # Funciones con efectos que no deshace el ROLLBACK (nombre → por qué), en orden de aparición.
        self.funciones: dict[str, str] = {}
        # ¿Escribe? (INSERT, UPDATE, DELETE o MERGE, también dentro de una CTE) o ¿bloquea filas? (FOR UPDATE...).
        self.escribe = False
        # Tablas donde inserta (INSERT o MERGE): sus columnas serial/identity usarían nextval().
        self.inserciones: list[str] = []

    def visit_FuncCall(self, ancestors, node: ast.FuncCall):
        """Toma el último trozo del nombre de la función y si esta en _EFECTOS lo anota con su motivo."""
        nombre = node.funcname[-1].sval.lower() # pg_catalog.nextval → nextval.
        if nombre in _EFECTOS:
            self.funciones.setdefault(nombre, _EFECTOS[nombre])

    def _insercion(self, relacion: ast.RangeVar):
        """Se añaden los nombres de la tabla a inserciones sin repetirlos."""
        self.escribe = True
        nombre = f"{relacion.schemaname}.{relacion.relname}" if relacion.schemaname else relacion.relname
        if nombre not in self.inserciones:
            self.inserciones.append(nombre)

    def visit_InsertStmt(self, ancestors, node: ast.InsertStmt):
        self._insercion(node.relation)

    # Merge se trata como inserción por precaución
    def visit_MergeStmt(self, ancestors, node: ast.MergeStmt):
        self._insercion(node.relation)

    def visit_UpdateStmt(self, ancestors, node):
        self.escribe = True

    def visit_DeleteStmt(self, ancestors, node):
        self.escribe = True

    def visit_SelectStmt(self, ancestors, node: ast.SelectStmt):
        # SELECT ... FOR UPDATE bloquea filas: no se permite en solo lectura.
        if node.lockingClause:
            self.escribe = True


def _version_mayor(version: str | None) -> int:
    """«17.11» → 17."""
    try:
        return int((version or "0").split(".")[0])
    except ValueError:
        return 0


def _miles(x: float) -> str:
    """12345 → «12.345»."""
    return f"{round(x):,}".replace(",", ".")


def _detalles_disco(plan: dict[str, Any]) -> list[str]:
    """Método de ordenación (en memoria o en disco) y bloques de ficheros temporales del nodo. Los temporales son
    aparte de los bloques de tablas: se usan cuando una ordenación o un hash no caben en work_mem."""
    detalles = []
    if plan.get("Sort Method"):
        donde = "disco" if plan.get("Sort Space Type") == "Disk" else "memoria"
        detalles.append(f"Sort Method: {plan['Sort Method']}, {_miles(plan.get('Sort Space Used') or 0)} kB en {donde}")

    def propios(clave: str) -> int:
        # PostgreSQL suma a cada nodo los bloques de sus hijos: se restan para dejar solo los suyos.
        return max((plan.get(clave) or 0) - sum(h.get(clave) or 0 for h in plan.get("Plans", [])), 0)

    leidos, escritos = propios("Temp Read Blocks"), propios("Temp Written Blocks")
    if leidos or escritos:
        detalles.append(f"Bloques temporales (disco): {_miles(leidos)} leídos / {_miles(escritos)} escritos")
    return detalles


def _funciones(plan: dict[str, Any]) -> set[str]:
    """Nombres de las funciones de los Function Scan del plan."""
    nombres = {plan["Function Name"]} if plan.get("Function Name") else set()
    return nombres.union(*(_funciones(h) for h in plan.get("Plans", [])))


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
    detalles += _detalles_disco(plan)
    # Creación del NodoPlan. Los datos reales solo están con ANALYZE (y los bloques, con BUFFERS).
    nodo = NodoPlan(nivel=nivel, tipo=plan["Node Type"], relacion=relacion, indice=plan.get("Index Name"),
                    coste_inicio=plan["Startup Cost"], coste_total=plan["Total Cost"], filas=plan["Plan Rows"],
                    ancho=plan["Plan Width"], detalles=detalles, tiempo=plan.get("Actual Total Time"),
                    filas_reales=plan.get("Actual Rows"), bucles=plan.get("Actual Loops"),
                    bloques_memoria=plan.get("Shared Hit Blocks"), bloques_disco=plan.get("Shared Read Blocks"))
    # Devuelve el nodo seguido de todos sus descendientes (aplanado).
    return [nodo] + [n for hijo in plan.get("Plans", []) for n in _nodos(hijo, nivel + 1)]


def _explain(prefijo: str, plan: Plan, sql: str, bbdd: str, conexion: Conexion, solo_lectura: bool,
             inserciones: list[str] | None = None) -> Plan:
    """Ejecuta «prefijo + consulta» en la BBDD objetivo dentro de una transacción que siempre se deshace, y
    devuelve ``plan`` con sus nodos o con el error. Con ``inserciones`` (parte 6, ANALYZE), antes comprueba que
    esas tablas no tengan columnas serial/identity: si las tienen, hace solo EXPLAIN (sin ejecutar)."""
    # Preparación de la consulta.
    consulta = sql.strip().rstrip(";") # Quita el ; del final, si es que existe.
    ejecuta = prefijo == _ANALYZE
    try:
        with conexion.conectar(bbdd) as c:
            try:
                # Solo lectura.
                if solo_lectura:
                    c.execute("SET TRANSACTION READ ONLY") # Debe ser la primera orden de la transacción.
                # Tiempo máximo y espera máxima de bloqueos.
                c.execute(f"SET LOCAL statement_timeout = '{TIEMPO_MAXIMO}'")
                c.execute(f"SET LOCAL lock_timeout = '{ESPERA_BLOQUEOS}'")
                # Se comprueba si la tabla tiene columnas secuenciales.
                for tabla in inserciones or []:
                    columnas = [f[0] for f in c.execute(_COLUMNAS_SECUENCIA, (tabla,)).fetchall()]
                    if columnas:
                        # INSERT en una tabla con serial/identity: su nextval() no se deshace --> sin ejecutar.
                        prefijo, ejecuta = _EXPLAIN, False
                        plan = Plan(EXPLAIN, plan.parametros,
                                    motivo=f"No se ejecuta: inserta en «{tabla}», cuya columna {', '.join(columnas)} "
                                           "usa una secuencia (serial/identity) que no vuelve atrás con ROLLBACK. "
                                           "Plan estimado, la consulta no se ha ejecutado.")
                        break
                # Sin parámetros en execute: psycopg no interpreta «%» y envía «$1» tal cual a PostgreSQL.
                resultado = c.execute(prefijo + consulta).fetchone()[0]
                # ¿Alguna función del plan es de PostgreSQL? (el plan no dice su esquema)
                funciones = sorted(_funciones(resultado[0]["Plan"]))
                sistema = ([f[0] for f in c.execute(_FUNCIONES_SISTEMA, (funciones,)).fetchall()]
                           if funciones else [])
            finally:
                # Al salir, ROLLBACK: nunca se modifica la BBDD objetivo (también lo que haya hecho ANALYZE).
                c.rollback()
    except psycopg.OperationalError as e:
        # Se ha superado el tiempo máximo.
        if isinstance(e, psycopg.errors.QueryCanceled):
            que = "La ejecución" if ejecuta else "La planificación"
            return _con(plan, error=f"{que} ha tardado más de {TIEMPO_MAXIMO}: se ha cancelado"
                                    + (" y deshecho" if ejecuta else ""))
        # Otra sesión tiene bloqueadas las filas o tablas.
        if isinstance(e, psycopg.errors.LockNotAvailable):
            return _con(plan, error=f"Otra sesión tiene bloqueadas las filas o tablas que usa la consulta (más de "
                                    f"{ESPERA_BLOQUEOS} esperando): se ha cancelado")
        # Problemas de conexión.
        return _con(plan, error=_sin_conexion(conexion, e))
    except psycopg.Error as e:
        # Error de PostgreSQL al planificar o ejecutar (tabla o columna que no existe, tipos, división por cero...).
        # Su posición se cuenta desde el principio de la orden: se pasa a la del SQL del usuario.
        posicion = e.diag.statement_position
        inicio = len(sql) - len(sql.lstrip())
        posicion = int(posicion) - 1 - len(prefijo) + inicio if posicion else None # Se resta 1 para empezar en 0.
        if isinstance(e, psycopg.errors.ReadOnlySqlTransaction):
            mensaje = ("La consulta intenta modificar datos (por ejemplo, desde una función) y se ejecuta en solo "
                       f"lectura: no se ha modificado nada ({_mensaje(e)})")
        else:
            mensaje = f"PostgreSQL no ha podido {'ejecutar' if ejecuta else 'planificar'} la consulta: {_mensaje(e)}"
        # Error en la ejecución o planificación.
        return _con(plan, error=mensaje, posicion=posicion if posicion is not None and 0 <= posicion < len(sql) else None)
    # Si todo va bien, se devuelve el plan con los nodos aplanados.
    return _con(plan, nodos=_nodos(resultado[0]["Plan"]), json=resultado, funciones_sistema=sistema)


def _con(plan: Plan, **cambios) -> Plan:
    """Copia del Plan (inmutable) con los campos recibidos por parámetro cambiados."""
    return Plan(**{**vars(plan), **cambios})


def plan_generico(sql: str, numeros: list[int], bbdd: str, version: str | None, conexion: Conexion) -> Plan:
    """Parte 5: EXPLAIN (GENERIC_PLAN, FORMAT JSON) de la consulta en la BBDD objetivo, sin ejecutarla."""
    plan = Plan(GENERIC_PLAN, numeros) # Números de los parámetros
    # Comprobación de la versión
    if _version_mayor(version) < _VERSION_GENERIC_PLAN:
        return _con(plan, error=f"EXPLAIN (GENERIC_PLAN) necesita PostgreSQL {_VERSION_GENERIC_PLAN} o"
                                f" posterior, y el servidor tiene la {version}")
    # Aunque no se ejecuta, se planifica en solo lectura.
    return _explain(_GENERIC_PLAN, plan, sql, bbdd, conexion, solo_lectura=True)


def plan_real(sql: str, stmt: ast.Node, categoria: str, permitir_analyze: bool, bbdd: str,
              conexion: Conexion) -> Plan:
    """Parte 6: sin parámetros, EXPLAIN (ANALYZE, BUFFERS) de la consulta en la BBDD objetivo: se ejecuta y se
    deshace. Sin permiso del usuario o con efectos que el ROLLBACK no deshace, solo EXPLAIN (sin ejecutarla)."""
    # Sin permiso del usuario --> plan estimado.
    if not permitir_analyze:
        return _explain(_EXPLAIN, Plan(EXPLAIN, motivo="«Permitir EXPLAIN ANALYZE» está desmarcado: plan estimado, "
                                                       "la consulta no se ha ejecutado."),
                        sql, bbdd, conexion, solo_lectura=True)
    efectos = _Efectos()
    efectos(stmt)
    # Funciones cuyos efectos no se deshacen --> plan estimado.
    if efectos.funciones:
        lista = "; ".join(f"{f}() ({por_que})" for f, por_que in efectos.funciones.items())
        return _explain(_EXPLAIN, Plan(EXPLAIN, motivo=f"No se ejecuta: usa {lista}, y ROLLBACK no lo deshace. "
                                                       "Plan estimado, la consulta no se ha ejecutado."),
                        sql, bbdd, conexion, solo_lectura=True)
    # Un DQL que no escribe ni bloquea filas, en solo lectura; el resto (DML, CTE con DELETE...), con ROLLBACK.
    lectura = categoria == "DQL" and not efectos.escribe
    return _explain(_ANALYZE, Plan(ANALYZE, solo_lectura=lectura), sql, bbdd, conexion, solo_lectura=lectura,
                    inserciones=efectos.inserciones)


__all__ = ["ANALYZE", "ESPERA_BLOQUEOS", "EXPLAIN", "GENERIC_PLAN", "NodoPlan", "Plan", "TIEMPO_MAXIMO",
           "parametros", "plan_generico", "plan_real"]
