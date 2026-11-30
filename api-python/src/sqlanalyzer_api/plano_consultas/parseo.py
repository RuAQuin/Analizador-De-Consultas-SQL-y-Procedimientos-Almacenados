"""Parte 2 del módulo 2: ¿parsea con pglast? Si no, error de sintaxis; si sí, el SQL formateado.

Es el primer rombo del diagrama: con un error de sintaxis el análisis se para (ni análisis estático ni EXPLAIN) y
ni siquiera se conecta con la BBDD objetivo.

- Se analiza **una sola sentencia** cada vez: EXPLAIN analiza una sentencia y el módulo 3 analizará las consultas
  de los logs de una en una. Si hay más, se señala dónde empieza la segunda.
- El error lleva línea, columna y una **marca**: la línea del error con «^» debajo de la posición.
- En las funciones, procedimientos y bloques DO, pglast solo valida la cabecera (el cuerpo es un texto): el cuerpo
  se valida aparte, con el parser de PL/pgSQL o con el de SQL según su lenguaje.
- El formato es el de pglast (``prettify``), conservando los comentarios.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from pglast import ast, parse_sql, prettify
from pglast.parser import ParseError, parse_plpgsql_json

from ..plano_datos.ddl import ErrorDdl, linea_columna, posicion_error


@dataclass(frozen=True)
class Parseo:
    # Lista de errores, vacía si todo va bien.
    errores: list[ErrorDdl] = field(default_factory=list)
    # Línea del error con «^» debajo de la posición. None si no se conoce la posición.
    marca: str | None = None
    # La sentencia parseada (RawStmt), para las partes siguientes.
    sentencia: ast.RawStmt | None = None
    # SQL formateado por pglast. None si no se ha pedido o no se ha podido formatear.
    formateado: str | None = None
    # Avisos que no impiden el análisis (por ejemplo, que no se haya podido formatear).
    avisos: list[str] = field(default_factory=list)

    # True si no hay errores.
    @property
    def valido(self) -> bool:
        return not self.errores

    # Sirve para saber qué tipo de consulta es sin tocar el árbol.
    @property
    def tipo(self) -> str | None:
        """Tipo de sentencia según pglast: SelectStmt, UpdateStmt, CreateFunctionStmt..."""
        return type(self.sentencia.stmt).__name__ if self.sentencia else None


def marca_error(texto: str, posicion: int) -> str:
    """La línea donde está «posicion» y, debajo, «^» en su columna (los tabuladores se respetan para que cuadre)."""
    linea, columna = linea_columna(texto, posicion)
    # Se quita \r por si hay saltos de línea de Windows.
    contenido = texto.split("\n")[linea - 1].rstrip("\r") 
    # Se sustituyen todos los caracteres por espacios hasta llegar al error.
    margen = "".join("\t" if c == "\t" else " " for c in contenido[:columna - 1])
    return f"{contenido}\n{margen}^"


def _con_posicion(texto: str, mensaje: str, posicion: int | None) -> Parseo:
    """Error con su línea, columna y marca si se conoce la posición."""
    # Se desconoce su posición --> Solo mensaje.
    if posicion is None:
        return Parseo(errores=[ErrorDdl(mensaje)])
    linea, columna = linea_columna(texto, posicion)
    # Se conoce la posición --> Se añade línea, columna y marca.
    return Parseo(errores=[ErrorDdl(mensaje, linea, columna)], marca=marca_error(texto, posicion))


def _opcion(opciones, nombre: str):
    """Valor de una opción (DefElem) de CREATE FUNCTION o DO: «language», «as»..."""
    for o in opciones or ():
        # Busca la opción y devuelve su valor.
        if o.defname == nombre:
            return o.arg
    return None


# 'syntax error at or near "UPDTE"' → UPDTE.
_CERCA_DE = re.compile(r'at or near "(.+)"$')


def _posicion_en_cuerpo(sql: str, cuerpo: str | None, mensaje: str) -> int | None:
    """Posición de un error del cuerpo PL/pgSQL, que su parser no da: donde está la palabra del mensaje, si aparece
    una sola vez en el cuerpo (si aparece más, no se sabe cuál es y se deja sin posición)."""
    # Se saca la palabra problemática del mensaje.
    cerca = _CERCA_DE.search(mensaje)
    # Dónde empieza el cuerpo del SQL.
    inicio = sql.find(cuerpo) if cuerpo else -1
    if not cerca or inicio < 0:
        return None
    # Evita encontrar la palabra dentro de otra palabra: «a» no debe encontrarse dentro de «tabla».
    apariciones = [m.start() for m in re.finditer(rf"(?<!\w){re.escape(cerca.group(1))}(?!\w)", cuerpo)]
    # Solo devuelve su posición absoluta si aparece una vez (se evitan errores de que aparezca más de una vez o ninguna).
    return inicio + apariciones[0] if len(apariciones) == 1 else None


def _errores_cuerpo(sql: str, stmt: ast.Node) -> Parseo | None:
    """Valida el cuerpo de una función, procedimiento o bloque DO (pglast no lo valida). 
    None si no hay nada que validar o es correcto."""
    if isinstance(stmt, ast.CreateFunctionStmt): # Función o Procedimiento.
        que = "del procedimiento" if stmt.is_procedure else "de la función" # ¿Mensaje del procedimiento o de la función?
        nombre = ".".join(n.sval for n in stmt.funcname)
        lenguaje = _opcion(stmt.options, "language")
        lenguaje = lenguaje.sval.lower() if lenguaje is not None else "sql" # SQL de base.
        cuerpo = _opcion(stmt.options, "as")
        # Cuerpo entre $$: una tupla con un String (las funciones en C llevan dos: fichero y símbolo).
        cuerpo = cuerpo[0].sval if isinstance(cuerpo, tuple) and len(cuerpo) == 1 else None
        donde = f"en el cuerpo {que} «{nombre}»"
    elif isinstance(stmt, ast.DoStmt): # DO
        lenguaje = _opcion(stmt.args, "language")
        lenguaje = lenguaje.sval.lower() if lenguaje is not None else "plpgsql" # plpgsql por defecto.
        cuerpo = _opcion(stmt.args, "as")
        cuerpo = cuerpo.sval if isinstance(cuerpo, ast.String) else None
        donde = "en el cuerpo del bloque DO"
    else: # Cualquier otra sentencia no tiene cuerpo qué validar.
        return None

    if lenguaje == "plpgsql":
        try:
            parse_plpgsql_json(sql)
        except ParseError as e:
            # El parser de PL/pgSQL no da la posición: se busca en el cuerpo la palabra del mensaje.
            return _con_posicion(sql, f"Error de sintaxis {donde} (PL/pgSQL): {e.args[0]}",
                                 _posicion_en_cuerpo(sql, cuerpo, e.args[0]))
    elif lenguaje == "sql" and cuerpo is not None:
        # SQL dentro de $$...$$ (CREATE FUNCTION ... BEGIN ATOMIC ... END ya lo valida pglast).
        try:
            parse_sql(cuerpo)
        except ParseError as e:
            posicion = posicion_error(cuerpo, e)
            inicio = sql.find(cuerpo) # Dónde empieza el cuerpo.
            return _con_posicion(sql, f"Error de sintaxis {donde} (SQL): {e.args[0]}",
                                 None if posicion is None or inicio < 0 else inicio + posicion)
    return None


def parsear(sql: str, formatear: bool = True) -> Parseo:
    """Parte 2: parsea con pglast una sola sentencia y, si se pide, la formatea."""
    # Nota: siempre se devuelve un Parseo aunque haya un error. El Parseo puede venir de otra función.
    # Comprueba si hay sentencia SQL.
    if not sql or not sql.strip():
        return Parseo(errores=[ErrorDdl("No hay ninguna sentencia SQL")])
    try:
        sentencias = parse_sql(sql)
    except ParseError as e:
        # Posición del error.
        posicion = posicion_error(sql, e)
        # «syntax error at end of input»: pglast no da la posición; es justo después del último carácter.
        if posicion is None and "end of input" in e.args[0]:
            posicion = len(sql.rstrip())
        return _con_posicion(sql, f"Error de sintaxis: {e.args[0]}", posicion)

    # Solo comentarios o «;».
    if not sentencias:
        return Parseo(errores=[ErrorDdl("No hay ninguna sentencia SQL (solo hay comentarios o «;»)")])
    # Error que apunta al inicio de la segunda sentencia (hay más de una).
    if len(sentencias) > 1:
        return _con_posicion(sql, f"Escribe una sola sentencia: hay {len(sentencias)}. Analiza cada una por"
                                  " separado (aquí empieza la segunda)", sentencias[1].stmt_location)

    # Cuerpo de una función, procedimiento o DO.
    sentencia = sentencias[0]
    error_cuerpo = _errores_cuerpo(sql, sentencia.stmt)
    if error_cuerpo is not None:
        return error_cuerpo # Devuelve el parseo de la función, procedimiento o DO.

    formateado, avisos = None, []
    # Se formatea el SQL con prettify.
    if formatear:
        try:
            formateado = prettify(sql, preserve_comments=True)
        # El formateador de pglast no admite alguna construcción: no es un error de sintaxis.
        except Exception as e:  # noqa: BLE001
            avisos.append(f"No se ha podido formatear el SQL ({type(e).__name__}): se muestra tal cual")
    return Parseo(sentencia=sentencia, formateado=formateado, avisos=avisos)


__all__ = ["Parseo", "marca_error", "parsear"]
