"""Parte 3 del módulo 2: análisis estático con pglast.

Según el esquema, pglast actúa siempre primero y sin tocar la BBDD: con el árbol y el fingerprint de la consulta
decide su forma y averigua **malas prácticas estructurales**. No sabe si la consulta es lenta, cuántas filas toca
ni si faltan índices: eso lo confirmará EXPLAIN (partes 5 y 6). Por eso cada hallazgo es una sospecha razonada con
su recomendación, y la decisión final es del usuario.

- **Fingerprint**: huella de la forma de la consulta, igual aunque cambien los valores (``id = 1``, ``id = 99`` e
  ``id = $1`` dan la misma). Servirá para agrupar las consultas repetidas (módulo 3) y en el repositorio.
- **Tablas** que usa la consulta (sin los nombres de las CTE de su WITH).
- **Hallazgos**: cada regla recorre el árbol de pglast y apunta la posición del nodo que la dispara.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from pglast import ast, enums
from pglast.parser import fingerprint
from pglast.visitors import Visitor

from ..plano_datos.ddl import nombre_tabla

GRAVE, AVISO, INFO = "GRAVE", "AVISO", "INFO" # Los tres niveles de gravedad.
_ORDEN = {GRAVE: 0, AVISO: 1, INFO: 2} # Da un número a cada nivel para poder ordenar de mayor a menor importancia.

# Funciones que, aplicadas a una columna en una condición, impiden usar un índice normal sobre ella.
# Cada grupo recibe un mensaje y una recomendación distintas.
_MAYUSCULAS = {"upper", "lower"}
_FECHAS = {"date", "date_trunc", "date_part", "extract", "to_char", "to_date", "to_timestamp"}
# A partir de este OFFSET se recomienda paginar por clave --> AVISO.
OFFSET_GRANDE = 1_000


# Problema detectado
@dataclass(frozen=True)
class Hallazgo:
    # Identificador estable de la regla (para tests, el repositorio y el motor de reglas de la parte 7).
    codigo: str
    gravedad: str
    mensaje: str
    recomendacion: str
    # Posición (0-based, en caracteres) del nodo que la dispara. None si no tiene (p. ej., la sentencia entera).
    posicion: int | None = None


# Resultado completo del análisis
@dataclass(frozen=True)
class Estatico:
    fingerprint: str
    tablas: list[str] = field(default_factory=list)
    hallazgos: list[Hallazgo] = field(default_factory=list)


def _miembros(ancestros) -> set:
    """Nombres de los campos por los que se ha bajado hasta el nodo (whereClause, targetList, lexpr...)."""
    miembros = set()
    # Recorre el bucle de abajo a arriba.
    while ancestros is not None: 
        miembros.add(ancestros.member)
        ancestros = ancestros.parent
    return miembros


def _en_condicion(ancestros) -> bool:
    """El nodo está en una condición: WHERE, ON de un JOIN o HAVING. --> TRUE."""
    return bool(_miembros(ancestros) & {"whereClause", "quals", "havingClause"})


def _nombre_funcion(f: ast.FuncCall) -> str:
    """Nombre de la función en minúsculas."""
    return f.funcname[-1].sval.lower()


def _texto(nodo) -> str | None:
    """Valor de una constante de texto ('%x'), o None si el nodo no lo es."""
    if isinstance(nodo, ast.A_Const) and isinstance(nodo.val, ast.String):
        return nodo.val.sval
    return None


# El patrón llega de los métodos de visit_X
def _buscar(sql: str, patron: str) -> int | None:
    """Posición de «patron» (sin distinguir mayúsculas) si aparece una sola vez en el SQL. Para los nodos sin
    posición: pglast no la guarda en las constantes (A_Const) de ORDER BY 2 u OFFSET 5000."""
    apariciones = [m.start() for m in re.finditer(patron, sql, re.IGNORECASE)]
    return apariciones[0] if len(apariciones) == 1 else None


def _entero(nodo) -> int | None:
    """Valor para constantes enteras, o None si el nodo no lo es."""
    if isinstance(nodo, ast.A_Const) and isinstance(nodo.val, ast.Integer):
        return nodo.val.ival
    return None


class _Reglas(Visitor):
    """Recorre el árbol de pglast y apunta los hallazgos."""

    def __init__(self, sql: str):
        super().__init__()
        self.sql = sql
        self.hallazgos: list[Hallazgo] = []
        self.tablas: list[str] = []
        self.ctes: set[str] = set()

    def _apuntar(self, codigo, gravedad, mensaje, recomendacion, posicion=None):
        """Añade un hallazgo en la lista."""
        self.hallazgos.append(Hallazgo(codigo, gravedad, mensaje, recomendacion, posicion))

    # --- Tablas ---

    # Cada referencia a una tabla se añade a tablas.
    def visit_RangeVar(self, ancestros, nodo):
        tabla = nombre_tabla(nodo)
        if tabla not in self.tablas:
            self.tablas.append(tabla)

    # Apunta el nombre de cada CTE (para quitarlas luego de la lista de tablas).
    def visit_CommonTableExpr(self, ancestros, nodo):
        self.ctes.add(nodo.ctename)

    # --- Reglas ---

    def visit_ColumnRef(self, ancestros, nodo):
        # SELECT * (o t.*) en la lista de columnas. count(*) no es un ColumnRef: no cuenta.
        if isinstance(nodo.fields[-1], ast.A_Star) and "targetList" in _miembros(ancestros):
            self._apuntar("SELECT_ASTERISCO", AVISO,
                          "SELECT *: se leen todas las columnas, también las que no se usan",
                          "Escribe solo las columnas que necesitas: se transfieren menos datos y PostgreSQL puede "
                          "resolver la consulta solo con un índice (Index Only Scan)", nodo.location)

    def visit_UpdateStmt(self, ancestros, nodo):
        # UPDATE sin WHERE.
        if nodo.whereClause is None:
            self._apuntar("SIN_WHERE", GRAVE, "UPDATE sin WHERE: modifica todas las filas de la tabla",
                          "Si no es lo que quieres, añade un WHERE que limite las filas")

    def visit_DeleteStmt(self, ancestros, nodo):
        # DELETE sin WHERE. Propone TRUNCATE si se quiere borrar la tabla entera.
        if nodo.whereClause is None:
            self._apuntar("SIN_WHERE", GRAVE, "DELETE sin WHERE: borra todas las filas de la tabla",
                          "Si no es lo que quieres, añade un WHERE; para vaciar la tabla entera, TRUNCATE es más rápido")

    def visit_FuncCall(self, ancestros, nodo):
        # Función sobre una columna dentro de una comparación de una condición: upper(nombre) = 'X'.
        if not (_en_condicion(ancestros) and ancestros.member in ("lexpr", "rexpr")):
            return
        if not any(isinstance(a, ast.ColumnRef) for a in nodo.args or ()):
            return
        nombre = _nombre_funcion(nodo)
        # Nombre en mayúsculas --> No sirve el índice.
        if nombre in _MAYUSCULAS:
            self._apuntar("FUNCION_EN_COLUMNA", AVISO,
                          f"{nombre}() sobre una columna en la condición: un índice normal sobre la columna no sirve",
                          f"Crea el índice sobre la expresión, CREATE INDEX ... ON tabla ({nombre}(columna)), o guarda "
                          "el texto ya normalizado", nodo.location)
        # Fechas --> Mejor usar un rango
        elif nombre in _FECHAS:
            self._apuntar("FUNCION_EN_FECHA", AVISO,
                          f"{nombre}() sobre una columna de fecha en la condición: el planificador no puede usar su "
                          "índice ni estimar bien las filas",
                          "Compara la columna directamente con un rango: columna >= '2024-01-01' AND "
                          "columna < '2024-02-01'", nodo.location)
        else:
            # Cualquier otra función en columna.
            self._apuntar("FUNCION_EN_COLUMNA", INFO,
                          f"{nombre}() sobre una columna en la condición: un índice normal sobre la columna no sirve",
                          "Si la consulta es frecuente, valora un índice sobre la expresión o reescribir la "
                          "condición sobre la columna sola", nodo.location)

    def visit_TypeCast(self, ancestros, nodo):
        # Conversión de una columna (no un dato) en una comparación de una condición: fecha::date = '2024-01-01'.
        # Avisa porque se pierde el índice.
        if (_en_condicion(ancestros) and ancestros.member in ("lexpr", "rexpr")
                and isinstance(nodo.arg, ast.ColumnRef)):
            tipo = nodo.typeName.names[-1].sval
            self._apuntar("CONVERSION_EN_COLUMNA", AVISO,
                          f"Conversión de una columna a {tipo} en la condición: el índice de la columna no sirve",
                          "Convierte el valor y no la columna; para fechas, compara con un rango: "
                          "columna >= '2024-01-01' AND columna < '2024-01-02'", nodo.location)

    def visit_BoolExpr(self, ancestros, nodo):
        # x NOT IN (SELECT ...). Recomienda NOT EXISTS para evitar NULL en las restas cartesianas.
        if (nodo.boolop == enums.BoolExprType.NOT_EXPR and isinstance(nodo.args[0], ast.SubLink)
                and nodo.args[0].subLinkType == enums.SubLinkType.ANY_SUBLINK):
            self._apuntar("NOT_IN_SUBCONSULTA", AVISO,
                          "NOT IN con subconsulta: si la subconsulta devuelve algún NULL, el resultado es vacío, y "
                          "PostgreSQL no puede resolverlo como un anti-join",
                          "Usa NOT EXISTS (SELECT 1 FROM ... WHERE ... = ...): no tiene el problema de los NULL y "
                          "se resuelve como un anti-join", nodo.location)

    def visit_A_Expr(self, ancestros, nodo):
        # LIKE '%...' / ILIKE: el comodín al principio impide usar un índice B-tree.
        # Se recomienda índice GIN.
        if nodo.kind in (enums.A_Expr_Kind.AEXPR_LIKE, enums.A_Expr_Kind.AEXPR_ILIKE):
            patron = _texto(nodo.rexpr)
            if patron and patron[0] in "%_":
                operador = "ILIKE" if nodo.kind == enums.A_Expr_Kind.AEXPR_ILIKE else "LIKE"
                self._apuntar("LIKE_COMODIN_INICIAL", AVISO,
                              f"{operador} '{patron}' empieza por comodín: un índice normal sobre la columna no sirve "
                              "y se recorre la tabla entera",
                              "Si es una búsqueda frecuente, crea un índice GIN con la extensión pg_trgm "
                              "(gin_trgm_ops) o busca por el principio del texto", nodo.location)

    def visit_SelectStmt(self, ancestros, nodo):
        # FROM a, b sin WHERE: producto cartesiano.
        if nodo.fromClause and len(nodo.fromClause) > 1 and nodo.whereClause is None:
            self._apuntar("PRODUCTO_CARTESIANO", GRAVE,
                          f"FROM con {len(nodo.fromClause)} tablas separadas por comas y sin WHERE: se combina cada "
                          "fila de una con todas las de las otras (producto cartesiano)",
                          "Une las tablas con JOIN ... ON y su condición; si de verdad quieres todas las "
                          "combinaciones, escríbelo como CROSS JOIN para que quede claro",
                          getattr(nodo.fromClause[1], "location", None))
        # OFFSET grande: PostgreSQL lee y descarta todas esas filas. Se buscan muchas filas para luego descartarlas.
        desplazamiento = _entero(nodo.limitOffset)
        if desplazamiento is not None and desplazamiento >= OFFSET_GRANDE:
            self._apuntar("OFFSET_GRANDE", AVISO,
                          f"OFFSET {desplazamiento}: PostgreSQL lee y descarta esas {desplazamiento} filas cada vez",
                          "Pagina por clave: WHERE id > (último id de la página anterior) ORDER BY id LIMIT n",
                          _buscar(self.sql, rf"\boffset\s+{desplazamiento}\b"))

    def visit_SortBy(self, ancestros, nodo):
        # ORDER BY 2: depende del orden de las columnas del SELECT. Mejor ORDER BY X.
        if _entero(nodo.node) is not None:
            self._apuntar("ORDER_BY_POSICION", INFO,
                          f"ORDER BY {_entero(nodo.node)}: ordena por la posición de la columna en el SELECT",
                          "Ordena por el nombre o el alias de la columna: si cambian las columnas del SELECT, el "
                          "orden no cambia sin querer", _buscar(self.sql, r"\border\s+by\b"))

    def visit_InsertStmt(self, ancestros, nodo):
        # INSERT sin columnas: falta VALUES(..., ...).
        if not nodo.cols:
            self._apuntar("INSERT_SIN_COLUMNAS", INFO,
                          "INSERT sin lista de columnas: depende del orden de las columnas de la tabla",
                          "Escribe las columnas: INSERT INTO tabla (col1, col2) VALUES (...); si se añade o "
                          "reordena una columna, la sentencia sigue funcionando",
                          nodo.relation.location)


def analizar_estatico(sql: str, sentencia: ast.RawStmt) -> Estatico:
    """Parte 3: fingerprint, tablas y malas prácticas estructurales de una sentencia ya parseada (parte 2)."""
    # Creación de las reglas.
    reglas = _Reglas(sql)
    reglas(sentencia) # Se recorre la sentencia.
    # Sin repetir (quita duplicados).
    vistos, hallazgos = set(), []
    for h in reglas.hallazgos:
        if (h.codigo, h.posicion) not in vistos:
            vistos.add((h.codigo, h.posicion))
            hallazgos.append(h)
    # Ordena de más grave a menos, en el orden del texto.
    hallazgos.sort(key=lambda h: (_ORDEN[h.gravedad], h.posicion if h.posicion is not None else -1))
    # Se quitan de las tablas los CTE.
    tablas = [t for t in reglas.tablas if t not in reglas.ctes]
    # Se devuelver el análisis estático con el fingerprint --> No se devuelven.
    return Estatico(fingerprint=fingerprint(sql), tablas=tablas, hallazgos=hallazgos)


__all__ = ["AVISO", "GRAVE", "INFO", "OFFSET_GRANDE", "Estatico", "Hallazgo", "analizar_estatico"]
