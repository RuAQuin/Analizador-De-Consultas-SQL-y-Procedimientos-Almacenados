"""Guion de una rutina: su definición y las llamadas que le dan valores.

Un procedimiento o una función llegan así::

    CREATE OR REPLACE PROCEDURE consultar_tabla(IN p_id INTEGER, INOUT resultado REFCURSOR) ... $$;
    BEGIN;
    CALL consultar_tabla(5, 'mi_cursor');
    FETCH ALL FROM mi_cursor;
    COMMIT;

Después de la definición solo se admiten llamadas: CALL, SELECT (``SELECT * FROM consultar_tabla(5)``), FETCH,
CLOSE y BEGIN/COMMIT/ROLLBACK. Las llamadas no se ejecutan: de la primera se toman los valores de los parámetros
(``p_id = 5``), que se ponen en las sentencias del cuerpo (``WHERE id = 5``) para analizarlas como consultas normales.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pglast import ast, parse_sql, split
from pglast.parser import ParseError
from pglast.visitors import Visitor

from .rutinas import clave, entrada

# Tipos de sentencia SQL que se permiten después de la definición de la rutina.
_LLAMADAS = (ast.CallStmt, ast.SelectStmt, ast.FetchStmt, ast.ClosePortalStmt, ast.TransactionStmt)


# Resultado de la separación.
@dataclass(frozen=True)
class Guion:
    # CREATE PROCEDURE/FUNCTION.
    definicion: str
    # Lo que va detrás: CALL, SELECT, FETCH...
    llamadas: list[str] = field(default_factory=list)
    # Si hay algo que no es una llamada: qué.
    error: str | None = None


def separar(sql: str) -> Guion | None:
    """El guion: la definición de la rutina y sus llamadas. None si no es un guion (una sola sentencia, o la primera
    no es CREATE PROCEDURE/FUNCTION): entonces se analiza como siempre."""
    try:
        trozos = split(sql, with_parser=True)
        # Si hay una sola sentencia, si la primera no crea una rutina o si hay un error de sintaxis --> None.
        # En esos casos se sigue el análisis normal.
        if len(trozos) < 2 or not isinstance(parse_sql(trozos[0])[0].stmt, ast.CreateFunctionStmt):
            return None
        # Si detrás aparece algo no admitido, como un DELETE o un SELECT ... INTO --> Guion con error.
        for trozo in trozos[1:]:
            stmt = parse_sql(trozo)[0].stmt
            if not isinstance(stmt, _LLAMADAS) or (isinstance(stmt, ast.SelectStmt) and stmt.intoClause):
                return Guion(trozos[0], error=f"Después de la definición de la rutina solo se admiten sus llamadas "
                                              f"(CALL, SELECT, FETCH, CLOSE, BEGIN/COMMIT): «{trozo[:80]}» no lo es")
    except ParseError:
        return None  # El error de sintaxis lo dará el parseo de siempre.
    # Todo es válido --> Guion completo.
    return Guion(trozos[0], list(trozos[1:]))


# --- Valores de la llamada ---

class _Llamadas(Visitor):
    """Las llamadas a la rutina (en un CALL o en un SELECT)."""

    def __init__(self, nombre: str):
        super().__init__()
        self.nombre, self.encontradas = nombre, [] # Guarda el nombre buscado y crea la lista encontradas.

    def visit_FuncCall(self, ancestors, node: ast.FuncCall):
        """pglast la invoca en cada llamada a función del árbol. Si los nombre coinciden (obviando mayúsculas), añade el nodo a la lista."""
        if node.funcname[-1].sval.lower() == self.nombre:
            self.encontradas.append(node)


def _constante(nodo) -> bool:
    """¿Es un valor fijo? 5, 'texto', -3, NULL, '2024-01-01'::date. Las expresiones (1+1) y variables no."""
    # Si es una conversión --> Mira lo que hay dentro.
    if isinstance(nodo, ast.TypeCast):
        return _constante(nodo.arg)
    return isinstance(nodo, ast.A_Const)


def valores_llamada(guion: Guion, stmt: ast.CreateFunctionStmt) -> dict[str, ast.Node]:
    """Los valores constantes de la primera llamada a la rutina, por parámetro de entrada:
    ``CALL consultar_tabla(5, 'mi_cursor')`` → ``{"p_id": 5, "resultado": 'mi_cursor'}``.

    Los argumentos van por posición o por nombre (``p_id => 5``); los que no se dan toman su DEFAULT si es constante.
    En un CALL también se escriben los OUT (como NULL); en una función, no."""
    # Buscamos la primera llamada a la rutina; si no hay, devuelve {}
    llamadas = _Llamadas(stmt.funcname[-1].sval.lower())
    for sql in guion.llamadas:
        try:
            llamadas(parse_sql(sql)[0].stmt)
        except ParseError:
            continue
        if llamadas.encontradas:
            break
    if not llamadas.encontradas:
        return {}
    funcion = llamadas.encontradas[0]
    de_entrada = entrada(stmt) # Parámetros de entrada
    # A qué parámetros van los argumentos posicionales: en un procedimiento, a todos; en una función, no.
    posiciones = [p for p in stmt.parameters or ()
                  if stmt.is_procedure or p in de_entrada]
    # Separa los argumentos por posición de los argumentos por nombre.
    por_nombre = {}
    posicionales = []
    for arg in funcion.args or ():
        # Por nombre.
        if isinstance(arg, ast.NamedArgExpr): 
            por_nombre[arg.name.lower()] = arg.arg
        # Por posición
        else: 
            posicionales.append(arg)
    # Para cada parámetro de entrada, toma su valor.
    valores = {}
    for i, p in enumerate(de_entrada, 1):
        # Por posición.
        if p in posiciones and posiciones.index(p) < len(posicionales):
            valor = posicionales[posiciones.index(p)]
        # Por nombre.
        elif p.name and p.name.lower() in por_nombre:
            valor = por_nombre[p.name.lower()]
        # Por default.
        else:
            valor = p.defexpr
        # Guarda solo los valores constantes (la clave en el diccionario).
        if valor is not None and _constante(valor):
            valores[clave(p, i)] = valor
    # Devuelve el diccionario de parámetro a valor.
    return valores


__all__ = ["Guion", "separar", "valores_llamada"]
