"""Procedimientos, funciones y bloques DO: las sentencias de su cuerpo, para analizarlas una a una.

pglast solo analiza la cabecera de ``CREATE PROCEDURE/FUNCTION`` (el cuerpo entre ``$$`` es un texto) y CALL no tiene
plan de ejecución. Pero una rutina es un conjunto de consultas, y esas sí se saben analizar. Aquí se sacan del cuerpo:

- ``LANGUAGE sql``: cada sentencia del cuerpo (``pglast.split``);
- ``LANGUAGE plpgsql`` (y DO): las sentencias SQL completas del árbol de ``parse_plpgsql_json`` (``parseMode`` 0:
  SELECT, OPEN ... FOR, FOR ... IN SELECT, RETURN QUERY, INSERT/UPDATE/DELETE...), con su línea y ya sin el
  ``INTO variable``. Las expresiones (``IF v > 0``, asignaciones) y el SQL dinámico (EXECUTE) no son sentencias.

Si llega con su llamada (``CALL consultar_tabla(5, ...)``), los parámetros se cambian por los valores de la llamada
(``WHERE id = 5``) y cada sentencia queda como una consulta normal. Los que no tienen valor (no hay llamada, variables
internas como ``v_total`` o el campo ``r.id`` de un ``record``, argumentos que no son constantes) se cambian por
``$1``, ``$2``... en el árbol de pglast: la sentencia queda como una consulta parametrizada (plan genérico, parte 5).
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field

from pglast import ast, parse_sql, split
from pglast.enums import FunctionParameterMode
from pglast.parser import ParseError, parse_plpgsql_json
from pglast.stream import RawStream
from pglast.visitors import Visitor

from .parseo import _opcion

# Sentencias que se analizan como mucho (cada una es un análisis y un EXPLAIN).
MAX_SENTENCIAS = 20

# Variables que PL/pgSQL declara solo.
_IMPLICITAS = {"found"}


# Guarda una sentencia extraída del cuerpo.
@dataclass(frozen=True)
class SentenciaRutina:
    # Línea en el texto completo (empieza en 1). None si no se sabe.
    linea: int | None
    # Tal como está en el cuerpo.
    sql: str
    # La que se analiza: con los valores de la llamada (WHERE id = 5) y las variables sin valor cambiadas por $1...
    analizada: str
    # variables[i] es la variable sin valor que se ha cambiado por $(i+1). Ej: v_total, v_fecha.
    variables: list[str] = field(default_factory=list)
    # Los valores de la llamada que se han puesto («p_id = 5»).
    valores: list[str] = field(default_factory=list)


# Resulta global.
@dataclass(frozen=True)
class Rutina:
    # PROCEDIMIENTO, FUNCION o DO.
    tipo: str
    # Nombre.
    nombre: str | None
    # Lenguaje.
    lenguaje: str
    # Lista de sentencias.
    sentencias: list[SentenciaRutina] = field(default_factory=list)
    # Sentencias que no se analizan por pasar de MAX_SENTENCIAS.
    omitidas: int = 0
    # Por qué no se han podido sacar las sentencias (otro lenguaje...). None si se han sacado.
    motivo: str | None = None


class _Variables(Visitor):
    """Cambia las variables de la rutina por $1, $2... (en el orden en que aparecen). Los $k que ya hubiera son el
    parámetro k de la rutina: el mismo $n que su nombre."""

    def __init__(self, nombres: set[str], registros: set[str], posicionales: dict[int, str],
                 valores: dict[str, ast.Node] | None = None):
        super().__init__()
        self.nombres, self.registros, self.posicionales = nombres, registros, posicionales # Variables, registros y parámetros por posición.
        self.valores = valores or {} # Valores de la llamada.
        self.usadas: list[str] = [] # Variables sin valor. Ej: v_total, v_fecha.
        self.puestos: list[str] = [] # Parámetros cambiados por su valor de la llamada.

    def _parametro(self, variable: str) -> ast.Node:
        """Si la variable tiene valor, devuelve una copia de la constante; si no, devuelve un $n"""
        # Con el valor de la llamada, si se conoce: la constante en lugar del parámetro.
        if variable in self.valores:
            if variable not in self.puestos:
                self.puestos.append(variable)
            return copy.deepcopy(self.valores[variable])
        # Una variable repetida recibe siempre el mismo número.
        if variable not in self.usadas:
            self.usadas.append(variable)
        # $n empieza en 1 y la lista en 0.
        return ast.ParamRef(number=self.usadas.index(variable) + 1)

    def visit_ColumnRef(self, ancestors, node: ast.ColumnRef):
        """Cambia un nombre (``p_id``, ``r.id``) si es una variable de la rutina. Si es una columna, lo deja igual."""
        if not all(isinstance(f, ast.String) for f in node.fields):  # t.* o *: no es una variable.
            return None
        # «r.id» → ["r", "id"].
        partes = [f.sval.lower() for f in node.fields]
        # En PL/pgSQL un nombre que coincide con una variable es la variable (o PostgreSQL da error de ambigüedad).
        if (len(partes) == 1 and partes[0] in self.nombres) or (len(partes) == 2 and partes[0] in self.registros):
            return self._parametro(".".join(partes))
        # Una columna: None --> La deja como está.
        return None

    def visit_ParamRef(self, ancestors, node: ast.ParamRef):
        """Cambia un $1, $2... escrito en el cuerpo, igual que si se hubiera usado el nombre del parámetro."""
        return self._parametro(self.posicionales.get(node.number, f"${node.number}"))


def _parametrizar(sql: str, nombres: set[str], registros: set[str], posicionales: dict[int, str],
                  valores: dict[str, ast.Node] | None = None) -> tuple[str, list[str], list[str]] | None:
    """La sentencia con las variables cambiadas por $n (o por su valor, si está en ``valores``), qué variable es
    cada $n y cuáles se han cambiado por su valor. None si pglast no la parsea."""
    # Parseamos la sentencia.
    try:
        sentencias = parse_sql(sql)
    # No se puede parsear --> None.
    except ParseError:
        return None
    # Hay más de una sentencia --> None.
    if len(sentencias) != 1:
        return None
    visitante = _Variables(nombres, registros, posicionales, valores) # Se aplica _Varariables a la sentencia.
    stmt = visitante(sentencias[0].stmt) or sentencias[0].stmt # Se convierte de nuevo en texto.
    # Devuelve el SQL resultante, las variables sin valor y las sustituidas por su valor
    return RawStream()(stmt), visitante.usadas, visitante.puestos


def _linea(sql: str, posicion: int) -> int:
    """Convierte una posición del texto en número de línea, contando los saltos anteriores."""
    return sql.count("\n", 0, posicion) + 1


def _plpgsql(sql: str, linea_cuerpo: int) -> tuple[list[tuple[int | None, str]], set[str], set[str]]:
    """Sentencias SQL del árbol de PL/pgSQL (con su línea), variables y registros."""
    # El árbol de la rutina, como diccionario.
    arbol = json.loads(parse_plpgsql_json(sql))
    funcion = arbol[0]["PLpgSQL_function"]
    # Todo lo declarado, también los parámetros.
    nombres, registros = set(), set()
    for datum in funcion.get("datums", []):
        # Variable simple. Ej: v_total.
        if "PLpgSQL_var" in datum:
            nombres.add(datum["PLpgSQL_var"]["refname"].lower())
        # Registro, con campos. Ej: r (r.id).
        elif "PLpgSQL_rec" in datum:
            registros.add(datum["PLpgSQL_rec"]["refname"].lower())
    # Sin las que PL/pgSQL declara solo (FOUND).
    nombres -= _IMPLICITAS
    # (línea, sentencia). Las rellena recorrer().
    encontradas: list[tuple[int | None, str]] = []

    def recorrer(nodo, linea):
        """Recorre todo el árbol y guarda en 'encontradas' cada sentencia SQL con su línea."""
        if isinstance(nodo, dict):
            for clave, valor in nodo.items():
                # La línea de la sentencia PL/pgSQL más cercana (cuenta desde el principio del cuerpo).
                if clave.startswith("PLpgSQL_stmt_") and isinstance(valor, dict) and "lineno" in valor:
                    linea = linea_cuerpo + valor["lineno"] - 1
                # parseMode 0: sentencia SQL completa (2 y siguientes: expresiones y asignaciones).
                if clave == "PLpgSQL_expr" and valor.get("parseMode") == 0 and valor.get("query"):
                    encontradas.append((linea, valor["query"]))
                # Sigue por lo que hay dentro.
                recorrer(valor, linea)
        elif isinstance(nodo, list):
            for x in nodo:
                recorrer(x, linea)
    # Empieza por el BEGIN...END principal, aún sin línea.
    recorrer(funcion.get("action"), None)
    return encontradas, nombres, registros


def constante(nodo) -> bool:
    """¿Es un valor fijo? 5, 'texto', -3, NULL, '2024-01-01'::date. Las expresiones (1+1) y variables no."""
    # Si es una conversión --> Mira lo que hay dentro.
    if isinstance(nodo, ast.TypeCast):
        return constante(nodo.arg)
    return isinstance(nodo, ast.A_Const)


def _cambiadas(funcion: dict) -> set[int]:
    """Las variables (y parámetros) a las que el cuerpo da otro valor: ``v := ...`` o ``INTO v``. Van por su número:
    la posición en "datums" del árbol de PL/pgSQL."""
    cambiadas = set()

    def recorrer(nodo):
        """Recorre el cuerpo y anota en 'cambiadas' cada variable que recibe otro valor."""
        if isinstance(nodo, dict):
            # Asignación: v := ... ("varno" es la variable; si es la 0, el JSON no lo escribe).
            cambiadas.update([nodo["PLpgSQL_stmt_assign"].get("varno", 0)] if "PLpgSQL_stmt_assign" in nodo else [])
            # Destino de un INTO (SELECT ... INTO v, FETCH ... INTO v): una fila con las variables que recibe.
            cambiadas.update(f.get("varno", 0) for f in nodo.get("PLpgSQL_row", {}).get("fields", []))
            # Sigue por lo que hay dentro.
            nodo = list(nodo.values())
        for x in nodo if isinstance(nodo, list) else []:
            recorrer(x)
    # Empieza por el BEGIN...END principal.
    recorrer(funcion.get("action"))
    return cambiadas


def _iniciales(sql: str) -> dict[str, ast.Node]:
    """Valores iniciales constantes del DECLARE de un DO: ``v_id INTEGER := 5`` → ``{"v_id": 5}``.

    Si el bloque le da otro valor a la variable (``v_id := 7`` o ``SELECT ... INTO v_id``), su valor inicial no
    es el que tendrá al ejecutarse la sentencia: no se usa y la variable queda como $n (con su aviso)."""
    iniciales = {}
    # El árbol del bloque, como diccionario.
    funcion = json.loads(parse_plpgsql_json(sql))[0]["PLpgSQL_function"]
    # Las variables a las que el bloque da otro valor (por su número).
    cambiadas = _cambiadas(funcion)
    # Los "datums" son las variables que declara el bloque; su posición es el número que usa "varno".
    for numero, datum in enumerate(funcion.get("datums", [])):
        variable = datum.get("PLpgSQL_var", {})
        # Texto SQL del valor inicial.
        inicial = variable.get("default_val", {}).get("PLpgSQL_expr", {}).get("query")
        # Sin valor inicial, o el bloque le da otro valor.
        if inicial is None or numero in cambiadas:
            continue
        try:
            # Se envuelve en un SELECT para obtener su nodo AST.
            valor = parse_sql(f"SELECT {inicial}")[0].stmt.targetList[0].val
        except (ParseError, IndexError, AttributeError):
            # No se puede analizar: se ignora.
            continue
        if constante(valor):
            # En minúsculas para buscar sin distinguir mayúsculas.
            iniciales[variable["refname"].lower()] = valor
    return iniciales


def _texto(nodo: ast.Node) -> str:
    """Convierte un nodo del árbol en texto SQL. Se usa para mostrar los valores."""
    return RawStream()(nodo)


def entrada(stmt: ast.CreateFunctionStmt) -> list:
    """Los parámetros de entrada: los que se usan en el cuerpo, por su nombre o su posición ($1...). Los OUT no."""
    return [p for p in stmt.parameters or ()
            if p.mode not in (FunctionParameterMode.FUNC_PARAM_OUT, FunctionParameterMode.FUNC_PARAM_TABLE)]


def clave(parametro, posicion: int) -> str:
    """Cómo se llama el parámetro en las sentencias: su nombre o, si no tiene, $posición."""
    return parametro.name.lower() if parametro.name else f"${posicion}"


def rutina(sql: str, stmt: ast.Node, valores: dict[str, ast.Node] | None = None) -> Rutina | None:
    """Las sentencias de la rutina que define ``sql`` (CREATE PROCEDURE/FUNCTION o DO). None si no es una rutina.

    ``valores``: los de la llamada (``CALL consultar_tabla(5, ...)`` → ``{"p_id": 5}``), que se ponen en lugar de sus
    parámetros. Una sentencia con todos sus valores es una consulta normal, que se analiza con EXPLAIN ANALYZE."""
    # Identificamos si es PROCEDIMIENTO o FUNCION.
    if isinstance(stmt, ast.CreateFunctionStmt):
        # Obtención del nombre, lenguaje, cuerpo y parámetros.
        tipo = "PROCEDIMIENTO" if stmt.is_procedure else "FUNCION"
        nombre = ".".join(n.sval for n in stmt.funcname)
        lenguaje = _opcion(stmt.options, "language")
        lenguaje = lenguaje.sval.lower() if lenguaje is not None else "sql"
        cuerpo = _opcion(stmt.options, "as")
        cuerpo = cuerpo[0].sval if isinstance(cuerpo, tuple) and len(cuerpo) == 1 else None
        # Los parámetros de entrada se usan en el cuerpo por su nombre o por su posición ($1...); los OUT no.
        de_entrada = entrada(stmt)
        parametros = {p.name.lower() for p in de_entrada if p.name}
        posicionales = {i: p.name.lower() for i, p in enumerate(de_entrada, 1) if p.name}
    # Identificamos si es un DO.
    elif isinstance(stmt, ast.DoStmt):
        # Obtención del nombre, lenguaje, cuerpo y parámetros.
        tipo, nombre, parametros, posicionales = "DO", None, set(), {}
        lenguaje = _opcion(stmt.args, "language")
        lenguaje = lenguaje.sval.lower() if lenguaje is not None else "plpgsql"
        cuerpo = _opcion(stmt.args, "as")
        cuerpo = cuerpo.sval if isinstance(cuerpo, ast.String) else None
    # No es ni PROCEDIMIENTO, ni FUNCION, ni DO.
    else:
        return None

    # Si no hay cuerpo entre $$ --> No se analiza. Devuelve una rutina con el motivo.
    if cuerpo is None:
        return Rutina(tipo, nombre, lenguaje, motivo="No tiene cuerpo entre $$...$$ (BEGIN ATOMIC o función en C): no "
                                                     "se analizan sus sentencias.")
    # Extracción de las sentencias.
    inicio = sql.find(cuerpo)
    linea_cuerpo = _linea(sql, inicio) if inicio >= 0 else None
    # Extracción con _plpgsql.
    if lenguaje == "plpgsql":
        encontradas, nombres, registros = _plpgsql(sql, linea_cuerpo or 1)
        if linea_cuerpo is None:
            encontradas = [(None, q) for _, q in encontradas]
        # Un parámetro que el cuerpo modifica (p_id := p_id + 1) ya no vale lo que dio la llamada: queda como $n.
        if valores:
            funcion = json.loads(parse_plpgsql_json(sql))[0]["PLpgSQL_function"]
            datums = funcion.get("datums", [])
            modificados = {datums[n]["PLpgSQL_var"]["refname"].lower() for n in _cambiadas(funcion)
                           if n < len(datums) and "PLpgSQL_var" in datums[n]}
            valores = {k: v for k, v in valores.items() if k not in modificados}
        # Un DO no tiene llamada: sus variables toman el valor inicial del DECLARE.
        if tipo == "DO":
            valores = _iniciales(sql)
    # Extracción en LANGUAGE sql, con split.
    elif lenguaje == "sql":
        nombres, registros, encontradas, desde = parametros, set(), [], 0
        for trozo in split(cuerpo, with_parser=True):
            posicion = cuerpo.find(trozo, desde)
            desde = posicion + len(trozo) if posicion >= 0 else desde
            encontradas.append((linea_cuerpo + _linea(cuerpo, posicion) - 1
                                if posicion >= 0 and linea_cuerpo else None, trozo))
    # Otro lenguaje --> Devuelve el motivo.
    else:
        return Rutina(tipo, nombre, lenguaje, motivo=f"Está escrita en {lenguaje}: solo se analizan las sentencias de "
                                                     "las rutinas en SQL o PL/pgSQL.")

    # Ordenación y parametrización.
    sentencias = []
    # En el orden del cuerpo (en el árbol de PL/pgSQL, el cuerpo de un FOR va antes que su consulta).
    for linea, texto in sorted(encontradas, key=lambda e: e[0] if e[0] is not None else 0):
        # Los parámetros sin nombre también: «$1» es la clave del primero.
        parametrizada = _parametrizar(texto, nombres, registros, posicionales, valores)
        if parametrizada is None:
            continue
        analizada, variables, puestos = parametrizada
        sentencias.append(SentenciaRutina(linea, re.sub(r"\s+", " ", texto).strip(), analizada, variables,
                                          [f"{v} = {_texto(valores[v])}" for v in puestos]))
    # Construcción del resultado: omo mucho MAX_SENTENCIAS.
    return Rutina(tipo, nombre, lenguaje, sentencias[:MAX_SENTENCIAS], omitidas=max(0, len(sentencias) - MAX_SENTENCIAS))


__all__ = ["MAX_SENTENCIAS", "Rutina", "SentenciaRutina", "clave", "constante", "entrada", "rutina"]
