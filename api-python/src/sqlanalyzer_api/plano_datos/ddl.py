"""Paso 1 del módulo 1: el usuario escribe el DDL y se comprueba que pglast lo parsea.

Solo se admiten sentencias ``CREATE TABLE``: es el DDL de creación de las tablas
del que saldrán el árbol de agrupación y el prototipo de datos en los pasos siguientes.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pglast import ast, parse_sql
from pglast.parser import ParseError


@dataclass(frozen=True) # Clases inmutables, pero se pueden cambiar los contenidos de las listas, por ejemplo.
class ErrorDdl:
    mensaje: str
    # Posición del error en el texto (empiezan en 1). None si no se conoce.
    linea: int | None = None
    columna: int | None = None


@dataclass(frozen=True)
class ResultadoDdl:
    tablas: list[str] = field(default_factory=list)
    errores: list[ErrorDdl] = field(default_factory=list)
    # Árbol devuelto por pglast; se reutilizará en los pasos siguientes.
    sentencias: tuple[ast.RawStmt, ...] = ()

    # Si hay errores --> valida = false.
    @property
    def valido(self) -> bool:
        return not self.errores


def linea_columna(texto: str, posicion: int) -> tuple[int, int]:
    """Convierte un desplazamiento (0-based) en línea y columna (1-based).
    Devuelva la fila y columna del caracter objetivo."""
    previo = texto[:max(posicion, 0)]
    linea = previo.count("\n") + 1
    columna = posicion - (previo.rfind("\n") + 1) + 1
    return linea, columna


def posicion_error(texto: str, error: ParseError) -> int | None:
    """Posición del error de sintaxis (0-based, en caracteres), o None si pglast no la da.

    pglast la descuadra si antes del error hay caracteres de más de un byte (tildes, ñ, €...): devuelve la
    posición real menos los bytes de más. Se corrige repitiendo el parseo con cada carácter no ASCII cambiado por
    «a» (una letra vale igual en cadenas, comentarios e identificadores): ahí caracteres y bytes coinciden.
    """
    posicion = error.args[1] if len(error.args) > 1 and isinstance(error.args[1], int) else None
    if posicion is None or texto.isascii():
        return posicion
    try:
        parse_sql(_en_ascii(texto))
    except ParseError as otro:
        # Mismo error (con los mismos cambios en el mensaje): su posición es la buena.
        if otro.args[0] == _en_ascii(error.args[0]) and len(otro.args) > 1 and isinstance(otro.args[1], int):
            return otro.args[1]
    # El error estaba en el propio carácter no ASCII (al cambiarlo, desaparece o cambia): sin posición.
    return None


def _en_ascii(texto: str) -> str:
    return "".join(c if c.isascii() else "a" for c in texto)


def nombre_tabla(relacion: ast.RangeVar) -> str:
    """Devuelve el nombre de la tabla. Sin esquema, PostgreSQL la crea en public: «public.clientes» y
    «clientes» son la misma tabla y las dos se nombran «clientes»."""
    if relacion.schemaname and relacion.schemaname != "public": # Si su esquema no es public, "se mantiene".
        return f"{relacion.schemaname}.{relacion.relname}"
    return relacion.relname # Si su esquema es public, "se retira". Es igual a "no tener esquema".


def parsear_ddl(ddl: str) -> ResultadoDdl:
    """Parsea el DDL con pglast. Devuelve las tablas definidas o los errores encontrados."""
    # DDL vacío
    if not ddl or not ddl.strip():
        return ResultadoDdl(errores=[ErrorDdl("El DDL está vacío: escribe al menos un CREATE TABLE")])

    try:
        sentencias = parse_sql(ddl)
    # Monta el mensaje con el texto de PostgreSQL.
    except ParseError as e:
        mensaje = f"Error de sintaxis: {e.args[0]}"
        # pglast devuelve (mensaje, posición del error contada desde 0), descuadrada con tildes o ñ.
        posicion = posicion_error(ddl, e)
        if posicion is not None:
            linea, columna = linea_columna(ddl, posicion)
            return ResultadoDdl(errores=[ErrorDdl(mensaje, linea, columna)])
        return ResultadoDdl(errores=[ErrorDdl(mensaje)])

    # No hay ninguna sentencia
    if not sentencias:
        return ResultadoDdl(errores=[ErrorDdl("El DDL no contiene sentencias: escribe al menos un CREATE TABLE")])

    tablas: list[str] = []
    errores: list[ErrorDdl] = []
    for raw in sentencias:
        # Si es un CREATE TABLE, se añade el nombre de la tabla a tablas.
        if isinstance(raw.stmt, ast.CreateStmt):
            tablas.append(nombre_tabla(raw.stmt.relation))
        # Si no lo es, se añade un error con el tipo de nodo.
        else:
            linea, columna = linea_columna(ddl, raw.stmt_location or 0)
            tipo = type(raw.stmt).__name__
            errores.append(ErrorDdl(
                f"Solo se admiten sentencias CREATE TABLE (se ha encontrado {tipo})", linea, columna))

    return ResultadoDdl(tablas=tablas, errores=errores, sentencias=sentencias)
