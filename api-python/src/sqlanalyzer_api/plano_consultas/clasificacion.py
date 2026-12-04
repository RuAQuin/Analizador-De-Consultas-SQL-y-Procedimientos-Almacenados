"""Parte 4 del módulo 2: ¿SELECT o DML? Si no, solo análisis estático.

Se clasifica la sentencia por su categoría a partir del nodo de pglast (parte 2):

- **DQL** (SELECT, VALUES, WITH ... SELECT) y **DML** (INSERT, UPDATE, DELETE, MERGE) tienen plan de ejecución:
  admiten EXPLAIN (partes 5 y 6), si hay BBDD objetivo donde ejecutarlo.
- **DDL**, **DCL**, **TCL** y las sentencias de **utilidad** (VACUUM, CALL, DO, SET...) no lo tienen: solo
  análisis estático. Como dice el esquema: «una consulta DDL o un VACUUM».

``SELECT ... INTO tabla`` es un SelectStmt, pero crea una tabla: es DDL.

Esta clasificación dice si una sentencia **admite** EXPLAIN, no si es seguro ejecutarla con EXPLAIN ANALYZE (una
CTE con DELETE o una función como nextval() tienen efectos): eso se resuelve en la parte 6.
"""

from __future__ import annotations

from dataclasses import dataclass

from pglast import ast

DQL, DML, DDL, DCL, TCL, UTILIDAD = "DQL", "DML", "DDL", "DCL", "TCL", "Utilidad"

# Manipulación de datos.
_DML = {"InsertStmt", "UpdateStmt", "DeleteStmt", "MergeStmt"}
# Permisos y roles (antes que el DDL: CREATE ROLE empieza por Create pero es DCL).
_DCL = {"GrantStmt", "GrantRoleStmt", "AlterDefaultPrivilegesStmt", "CreateRoleStmt", "AlterRoleStmt",
        "AlterRoleSetStmt", "DropRoleStmt", "ReassignOwnedStmt", "DropOwnedStmt"}
# DDL que no empieza por Create, Alter o Drop.
_DDL = {"IndexStmt", "TruncateStmt", "ViewStmt", "CommentStmt", "RenameStmt", "DefineStmt", "RuleStmt",
        "CompositeTypeStmt", "SecLabelStmt"}

# Qué es cada categoría, para el motivo. No es posible EXPLAIN.
_QUE_ES = {DDL: "las sentencias de definición (CREATE, ALTER, DROP...)",
           DCL: "las sentencias de permisos (GRANT, REVOKE...)",
           TCL: "las sentencias de control de transacciones (BEGIN, COMMIT...)"}


# Sentencias que son procedimientos (o su llamada), para avisar si no coinciden con el tipo elegido.
_PROCEDIMIENTOS = {"CreateFunctionStmt", "CallStmt", "DoStmt"}


# Resultado de la clasificación.
@dataclass(frozen=True)
class Clasificacion:
    # DQL, DML, DDL, DCL, TCL o Utilidad.
    categoria: str
    # TRUE Si se hará EXPLAIN (partes 5 y 6): DQL o DML y con BBDD objetivo.
    explain: bool
    # Por qué, para mostrarlo.
    motivo: str


def categoria(stmt: ast.Node) -> str:
    """Categoría de la sentencia según su nodo de pglast."""
    nombre = type(stmt).__name__
    if isinstance(stmt, ast.SelectStmt):
        # SELECT ... INTO tabla crea la tabla.
        return DDL if stmt.intoClause else DQL
    if nombre in _DML:
        return DML
    if nombre in _DCL:
        return DCL
    if nombre in _DDL or nombre.startswith(("Create", "Alter", "Drop")):
        return DDL
    if nombre == "TransactionStmt":
        return TCL
    return UTILIDAD


def clasificar(stmt: ast.Node, bbdd: str | None) -> Clasificacion:
    """Parte 4: ¿SELECT o DML? Si lo es y hay BBDD objetivo, se hará EXPLAIN; si no, solo análisis estático."""
    # Nota: admitir EXPLAIN no significa que este sea seguro.
    cat = categoria(stmt)
    nombre = type(stmt).__name__

    # Si es DQL o DML --> Posible EXPLAIN.
    if cat in (DQL, DML):
        # No hay base de datos objetivo --> No EXPLAIN.
        if bbdd is None:
            return Clasificacion(cat, False, f"{cat}: admitiría EXPLAIN, pero no hay BBDD objetivo donde ejecutarlo:"
                                             " solo análisis estático")
        # Con BBDD --> Ejecución de EXPLAIN en esa BBDD.
        return Clasificacion(cat, True, f"{cat}: admite EXPLAIN; se analizará su plan de ejecución en «{bbdd}»")

    # DQL transformado en DDL (SELECT ... INTO) --> No EXPLAIN.
    if isinstance(stmt, ast.SelectStmt):
        motivo = "DDL: SELECT ... INTO crea una tabla y no tiene plan de ejecución: solo análisis estático"
    # Si no es DQL o DML --> No EXPLAIN.
    elif cat in _QUE_ES:
        motivo = f"{cat}: {_QUE_ES[cat]} no tienen plan de ejecución: solo análisis estático"
    # Si el usuario escribe EXPLAIN --> Se pide que se escriba la consulta sin EXPLAIN.
    elif nombre == "ExplainStmt":
        motivo = ("Utilidad: escribe la consulta sin EXPLAIN; el sistema decide qué EXPLAIN ejecutar: solo análisis"
                  " estático")
    # CALL no tiene plan de ejecución.
    elif nombre == "CallStmt":
        motivo = ("Utilidad: CALL no tiene plan de ejecución; para analizar el procedimiento, analiza las consultas"
                  " de su cuerpo una a una: solo análisis estático")
    # Mensaje genérico.
    else:
        motivo = f"Utilidad: {nombre} no tiene plan de ejecución: solo análisis estático"
    return Clasificacion(cat, False, motivo)


def aviso_tipo(stmt: ast.Node, tipo: str) -> str | None:
    """Aviso si el tipo elegido en el formulario (CONSULTA o PROCEDIMIENTO) no coincide con la sentencia.
    Se devuelve un aviso indicando que el tipo elegido es incorrecto."""
    es_procedimiento = type(stmt).__name__ in _PROCEDIMIENTOS
    # PROCEDIMIENTO es Consulta.
    if tipo == "PROCEDIMIENTO" and not es_procedimiento:
        return (f"Has marcado «Procedimiento», pero es una sentencia {categoria(stmt)} ({type(stmt).__name__}):"
                " se analiza igual")
    # CONSULTA es Procedimiento.
    if tipo == "CONSULTA" and es_procedimiento:
        return (f"Has marcado «Consulta», pero es un procedimiento o su llamada ({type(stmt).__name__}):"
                " se analiza igual")
    return None


__all__ = ["DCL", "DDL", "DML", "DQL", "TCL", "UTILIDAD", "Clasificacion", "aviso_tipo", "categoria", "clasificar"]
