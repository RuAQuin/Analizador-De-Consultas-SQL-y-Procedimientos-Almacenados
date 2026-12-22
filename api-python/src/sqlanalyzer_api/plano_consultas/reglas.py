"""Parte 7.1 del módulo 2: motor de reglas y recomendaciones.

Es el bloque «Recomendación de mejoras» del esquema: con lo que ya se sabe de la consulta (los hallazgos del análisis
estático de pglast, parte 3, y el plan de EXPLAIN, partes 5 y 6) aplica las reglas de las patologías del esquema
funcional y devuelve recomendaciones con la **evidencia** que las justifica y, cuando se puede, el SQL propuesto.

- pglast **sospecha** (parte 3) y EXPLAIN **confirma**: si un hallazgo estático (``lower(columna)``, ``LIKE '%...'``,
  ``fecha::date``...) aparece además en el filtro de un Seq Scan que lee mucho, la recomendación los une.
- Con EXPLAIN ANALYZE los datos son reales (``confirmada``); con GENERIC_PLAN o EXPLAIN, estimaciones.
- **No se conecta a la BBDD** ni cambia nada: trabaja sobre el plan JSON ya obtenido. El SQL propuesto (CREATE INDEX,
  ANALYZE...) solo se muestra; como dice el esquema, el usuario decide.

Las cantidades del plan (filas, filas descartadas, bloques...) son **por bucle**: el total es el valor por
``Actual Loops`` (también en los planes en paralelo, donde cada proceso es un bucle).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Iterator

from pglast import ast, parse_sql
from pglast.visitors import Visitor

from .estatico import AVISO, GRAVE, INFO, Hallazgo, _FECHAS, _MAYUSCULAS
from .plan import ANALYZE, Plan

# --- Umbrales (por qué cada uno, en su comentario) ---

# «Tabla grande»: desde aquí un Seq Scan que descarta casi todo merece un índice (con menos filas, leer la tabla
# entera cuesta poco y el planificador puede preferirlo aunque haya índice).
TABLA_GRANDE = 10_000
# «Descarta mucho»: el filtro se queda con menos del 10 % de lo que lee (un índice lee solo ese 10 %).
DESCARTE_ALTO = 0.9
# Mínimo de filas descartadas para que importe en Index Scan, CTE Scan y JOIN (menos es ruido).
DESCARTADAS_MINIMO = 1_000
# Desviación de la estimación de filas desde la que se avisa (la misma que marca la WebApp, ×10)...
DESVIACION_ALTA = 10
# ...si además hay filas suficientes para que importe (estimar 1 y leer 12 es ×12, pero no cambia el plan).
FILAS_DESVIACION_MINIMO = 100
# «Loops muy altos» de un nodo interior de un Nested Loop.
BUCLES_ALTOS = 1_000
# Heap Fetches de un Index Only Scan: desde estos y el 10 % de las filas, el visibility map está desactualizado.
HEAP_FETCHES_MINIMO = 100
HEAP_FETCHES_PROPORCION = 0.1
# Filas que PostgreSQL supone que devuelve una función si no se declara ROWS.
FILAS_FUNCION_POR_DEFECTO = 1_000
# Desde estas filas leídas un Seq Scan es «muy grande»: GRAVE.
FILAS_GRAVE = 1_000_000

# Orden de las gravedades (de más grave a menos), como en la parte 3.
_ORDEN = {GRAVE: 0, AVISO: 1, INFO: 2}

# Nodos cuya cuenta de filas no es comparable con la estimación (BitmapAnd/Or y ModifyTable siempre dan 0 filas;
# Gather y Hash repiten la de su hijo) o que tienen su propia regla (Function Scan).
# Nota: con RETURNING --> ModifyTable devuelve una fila por cada fila de verdad que haya modificado.
_SIN_ESTIMACION = {"BitmapAnd", "BitmapOr", "ModifyTable", "Gather", "Gather Merge", "Hash", "Function Scan"}
# Nodos interiores de un Nested Loop que guardan las filas: muchos bucles sobre ellos no cuestan.
_GUARDAN_FILAS = {"Materialize", "Memoize", "Result"}


@dataclass(frozen=True)
class Recomendacion:
    """Una recomendación del motor de reglas."""
    # Identificador estable de la regla. Ej: 'INDICE_EXPRESION'
    codigo: str
    # GRAVE, AVISO o INFO.
    gravedad: str
    # El problema.
    mensaje: str
    # Qué hacer.
    recomendacion: str
    # Los datos que lo prueban («Seq Scan en pedidos: lee 100.000 filas y se queda con 0»).
    evidencia: str | None = None
    # SQL propuesto (CREATE INDEX, ANALYZE...): solo se muestra, nunca se ejecuta.
    sql: str | None = None
    # pglast, EXPLAIN o pglast + EXPLAIN.
    origen: str = "EXPLAIN"
    # True: con datos reales (EXPLAIN ANALYZE) o seguro; False: con estimaciones (GENERIC_PLAN o EXPLAIN).
    confirmada: bool = False
    # Nodo del plan al que se refiere (su posición en la lista aplanada de nodos), si es de un nodo.
    nodo: int | None = None
    # Códigos de los hallazgos estáticos (parte 3) que confirma.
    relacionados: list[str] = field(default_factory=list)


# --- Utilidades ---

def _n(x: float) -> str:
    """12345 → «12.345»."""
    return f"{round(x):,}".replace(",", ".")


def _ident(nombre: str) -> str:
    """Nombre de tabla o columna para el SQL propuesto, entre comillas si hace falta."""
    return nombre if re.fullmatch(r"[a-z_][a-z0-9_$]*", nombre) else '"' + nombre.replace('"', '""') + '"'


def _sql_valido(sql: str) -> str | None:
    """El SQL propuesto si pglast lo parsea (nunca se muestra un SQL incorrecto)."""
    try:
        parse_sql(sql)
        return sql
    except Exception:  # noqa: BLE001 (cualquier error de pglast)
        return None


def _mem(kb: float) -> str:
    """work_mem suficiente para «kb» kB: el doble, en MB, redondeado a una potencia de 2 (mínimo 8MB)."""
    mb = max(8, 2 ** math.ceil(math.log2(max(kb * 2 / 1024, 1))))
    return f"{mb}MB"


@dataclass
class _Condicion:
    """Lo que hay en una condición del plan (Filter, Index Cond...)."""
    # Columnas, en orden de aparición y sin repetir.
    columnas: list[str] = field(default_factory=list)
    # Las mismas con su tabla o alias, si lo lleva (p.t_id → ("p", "t_id")).
    calificadas: list[tuple[str | None, str]] = field(default_factory=list)
    # Columnas comparadas por igualdad con un valor (estado = 'x', id = $1): van primero en un índice compuesto.
    igualdades: set[str] = field(default_factory=set)
    # lower(col) / upper(col): (función, columna).
    mayusculas: list[tuple[str, str]] = field(default_factory=list)
    # Columnas de fecha dentro de una función de fechas o convertidas a otro tipo.
    fechas: list[str] = field(default_factory=list)
    # Columnas comparadas con LIKE/ILIKE '%...' (comodín al principio).
    like: list[str] = field(default_factory=list)


class _LeerCondicion(Visitor):
    @staticmethod
    def _columna(nodo) -> str | None:
        """Nombre de la columna si el nodo es una columna (o una columna con conversión: (estado)::text) --> estado."""
        # TypeCast --> columna con conversión: (estado)::text
        if isinstance(nodo, ast.TypeCast):
            nodo = nodo.arg
        # nodo.fields[-1] coge el último campo
        if isinstance(nodo, ast.ColumnRef) and isinstance(nodo.fields[-1], ast.String):
            return nodo.fields[-1].sval # Último campo.
        return None

    def __init__(self):
        super().__init__()
        self.c = _Condicion()
        # (posición en el texto, tabla, columna): pglast no visita las columnas en el orden del texto.
        self.vistas: list[tuple[int, str | None, str]] = []

    def visit_ColumnRef(self, ancestros, nodo):
        """Anota cada columna con su posición en el texto y su tabla, si la lleva. La columna iría al final."""
        col = self._columna(nodo)
        if col:
            tabla = nodo.fields[-2].sval if len(nodo.fields) > 1 else None
            self.vistas.append((nodo.location or 0, tabla, col))

    def ordenar(self):
        """Columnas en el orden del texto (en un índice compuesto, el orden importa) y sin repetir."""
        for _, tabla, col in sorted(self.vistas, key=lambda v: v[0]):
            if col not in self.c.columnas: # Columna sin nombre de la tabla.
                self.c.columnas.append(col) 
            if (tabla, col) not in self.c.calificadas:
                self.c.calificadas.append((tabla, col)) # Columna con el nombre de la tabla.
        # Nota: con not in no se añadirán columnas repetidas (en tabla y columna).

    def visit_FuncCall(self, ancestros, nodo):
        """Detecta mayúsculas, minúsculas y fechas."""
        nombre = nodo.funcname[-1].sval.lower()
        cols = [c for c in (self._columna(a) for a in nodo.args or ()) if c]
        if nombre in _MAYUSCULAS and len(cols) == 1:
            self.c.mayusculas.append((nombre, cols[0]))
        elif nombre in _FECHAS:
            self.c.fechas.extend(cols)

    def visit_TypeCast(self, ancestros, nodo):
        """Detecta (f)::date: una columna convertida a fecha."""
        if self._columna(nodo.arg) and nodo.typeName.names[-1].sval in ("date", "timestamp", "timestamptz"):
            self.c.fechas.append(self._columna(nodo.arg))

    def visit_A_Expr(self, ancestros, nodo):
        # PostgreSQL escribe LIKE como ~~ e ILIKE como ~~*.
        operador = nodo.name[-1].sval if nodo.name else ""
        patron = nodo.rexpr.arg if isinstance(nodo.rexpr, ast.TypeCast) else nodo.rexpr
        if (operador in ("~~", "~~*") and isinstance(patron, ast.A_Const) and isinstance(patron.val, ast.String)
                and patron.val.sval[:1] in ("%", "_") and self._columna(nodo.lexpr)):
            self.c.like.append(self._columna(nodo.lexpr))
        # columna = valor (si el otro lado también es una columna, es una relación, no un filtro por igualdad).
        if operador == "=":
            izquierda, derecha = self._columna(nodo.lexpr), self._columna(nodo.rexpr)
            if bool(izquierda) != bool(derecha): # Filtro por igualdad.
                self.c.igualdades.add(izquierda or derecha)


def _condicion(texto: str | None) -> _Condicion:
    """Lee una condición del plan con pglast («(lower(txt) = 'x'::text)» → mayusculas=[(lower, txt)])."""
    # Si no hay texto se devuelve una condición vacía
    if not texto:
        return _Condicion()
    try:
        donde = parse_sql(f"SELECT 1 WHERE {texto}")[0].stmt.whereClause
    except Exception:  # noqa: BLE001 (condición que pglast no entiende: sin columnas)
        return _Condicion() # Se devuelve vacía.
    # Se lee la condición y se devuelve un resumen _Condicion.
    lector = _LeerCondicion()
    lector(donde)
    lector.ordenar()
    return lector.c


def _orden_indice(*condiciones: _Condicion) -> list[str]:
    """Columnas de las condiciones en el orden de un índice compuesto: primero las de igualdad y después el resto
    (rangos...). Un B-tree solo acota con las columnas que siguen a un rango si el rango va el último."""
    columnas = list(dict.fromkeys(col for c in condiciones for col in c.columnas)) # Rangos
    igualdades = set().union(*(c.igualdades for c in condiciones)) # Igualdad
    # Se ordenan porque en Python: False < True. A las condiciones de igualdad se les está dando un valor False.
    return sorted(columnas, key=lambda col: col not in igualdades) # sorted es estable: conserva el orden del texto.


@dataclass
class _Nodo:
    """Un nodo del plan JSON con su posición (la misma que en la lista aplanada de la parte 5) y su familia."""
    # Su posición en el recorrido en preorden.
    indice: int
    # Diccionario original del JSON
    datos: dict[str, Any]
    # El nodo de arriba. None es la raíz.
    padre: _Nodo | None
    # Los nodos de abajo (hijos)
    hijos: list[_Nodo] = field(default_factory=list)

    def __getitem__(self, clave):
        return self.datos.get(clave)

    # Tipo del nodo
    @property
    def tipo(self) -> str:
        return self.datos["Node Type"]

    # Bucles (0 si no hay)
    @property
    def bucles(self) -> int:
        return self.datos.get("Actual Loops") or 0

    # nº filas x bucles.
    def total(self, clave: str) -> float:
        """Total de una cantidad por bucle (filas, filas descartadas, heap fetches...)."""
        return (self.datos.get(clave) or 0) * max(self.bucles, 1)

    # Generación de un texto legible para la evidencia.
    @property
    def nombre(self) -> str:
        """«Seq Scan en pedidos p» para la evidencia."""
        rel, alias = self["Relation Name"], self["Alias"]
        donde = rel + (f" {alias}" if alias and alias != rel else "") if rel else None
        donde = donde or (f"función {self['Function Name']}" if self["Function Name"] else None)
        donde = donde or (f"CTE {self['CTE Name']}" if self["CTE Name"] else None)
        return f"{self.tipo} en {donde}" if donde else self.tipo

    def columnas(self, cond: _Condicion) -> list[str]:
        """Columnas de la condición que son de la tabla de este nodo (sin tabla delante, o con su alias)."""
        return [c for t, c in cond.calificadas if t is None or t in (self["Alias"], self["Relation Name"])]

    # Recorre el árbol hacia abajo.
    def descendientes(self) -> Iterator[_Nodo]:
        for h in self.hijos:
            yield h
            yield from h.descendientes()

    # Recorre el árbol hacia arriba.
    def ancestros(self) -> Iterator[_Nodo]:
        p = self.padre
        while p:
            yield p
            p = p.padre


def _arbol(plan: dict[str, Any]) -> list[_Nodo]:
    """Los nodos del plan en preorden (raíz, luego cada hijo con los suyos): la posición coincide con la de
    ``plan.nodos``."""
    nodos: list[_Nodo] = []

    # Recorrido en preorden.
    def recorrer(datos, padre):
        nodo = _Nodo(len(nodos), datos, padre)
        nodos.append(nodo)
        # Se añade el nodo actual (padre).
        if padre:
            padre.hijos.append(nodo)
        # Cada nodo llama recursivamente a sus hijos y se añaden a la lista
        # (de esta forma se termina de visitar una rama antes de pasar a la siguiente.)
        for hijo in datos.get("Plans", []):
            recorrer(hijo, nodo)

    recorrer(plan, None)
    return nodos


def _desviacion(n: _Nodo) -> float | None:
    """Cuántas veces se equivoca la estimación de filas del nodo (como NodoPlan.desviacion), si importa."""
    # No hay nodos reales o el tipo de nodo está en _SIN_ESTIMACION --> None.
    if n["Actual Rows"] is None or not n.bucles or n.tipo in _SIN_ESTIMACION:
        return None
    # Bajo un LIMIT el nodo se detiene antes: lee menos de lo estimado sin que la estimación sea mala --> None.
    if any(a.tipo == "Limit" for a in n.ancestros()):
        return None
    estimadas, reales = max(n["Plan Rows"], 1), max(n["Actual Rows"], 1)
    # Tanto estimadas como reales debajo de 100 filas --> None.
    if max(estimadas, reales) < FILAS_DESVIACION_MINIMO:
        return None
    return max(estimadas, reales) / min(estimadas, reales)


# --- Reglas ---

class _Motor:
    def __init__(self, plan: Plan, codigos: set[str]):
        # Si el plan es ANALYZE.
        self.real = plan.modo == ANALYZE
        # Árbol de nodos.
        self.nodos = _arbol(plan.json[0]["Plan"])
        # Códigos de los hallazgos estáticos (parte 3).
        self.codigos = codigos
        # Funciones del plan que son de PostgreSQL (no se pueden modificar).
        self.sistema = set(plan.funciones_sistema)
        # Lista con el resultado de la recomendaciones.
        self.recomendaciones: list[Recomendacion] = []
        # No se puede repetir la combinación (nodo, regla). (Un set no permite parejas repetidas).
        self.cubiertos: set[int] = set()

    # Crea una recomendación
    def apuntar(self, **datos):
        sql = datos.pop("sql", None)
        # Valida el SQL y fija confirmada a TRUE si se trata de un EXPLAIN ANALYZE.
        self.recomendaciones.append(Recomendacion(confirmada=self.real, sql=_sql_valido(sql) if sql else None,
                                                  **datos))

    # Ejecuta las reglas en orden y devuelve la lista de recomendaciones.
    def aplicar(self) -> list[Recomendacion]:
        for regla in (self.bucles_altos, self.seq_scan, self.indice_con_filtro, self.estimacion, self.heap_fetches,
                      self.bitmap, self.funcion, self.cte, self.join_filtro, self.memoria):
            regla()
        return self.recomendaciones

    # --- Nodo interior con loops muy altos --> revisar la estimación del nodo externo del JOIN ---
    def bucles_altos(self):
        for n in self.nodos:
            padre = n.padre
            # Los nodos que cumplen alguna de las siguientes condiciones se saltan:
            # No EXPLAIN ANALYZE || Se ejecuta menos de BUCLES_ALTOS veces || El tipo está en _GUARDAN_FILAS ||
            # No es hijo de un Nested Loop || Si no es el nodo interno.
            if (not self.real or n.bucles < BUCLES_ALTOS or n.tipo in _GUARDAN_FILAS or padre is None
                    or padre.tipo != "Nested Loop" or n["Parent Relationship"] != "Inner"):
                continue
            # El primer hijo del Nested Loop es su lado externo.
            externo = padre.hijos[0]
            desv = _desviacion(externo) # Cuántas veces se ha equivocado su estimación.
            secuencial = n.tipo == "Seq Scan"
            # Un Index Scan interior con muchos bucles es normal si el planificador esperaba esas filas externas.
            # Solo avisa cuándo la desviación supera al parámetro DESVIACION_ALTA.
            if not secuencial and (desv is None or desv < DESVIACION_ALTA):
                continue
            evidencia = (f"{n.nombre} se ejecuta {_n(n.bucles)} veces (una por cada fila de {externo.nombre}, que "
                         f"estimaba {_n(externo['Plan Rows'])} y dio {_n(externo['Actual Rows'])})")
            # Si es un Seq Scan --> BUCLES_SEQ_SCAN, GRAVE. Propone un índice sobre la columna del JOIN.
            if secuencial:
                self.apuntar(codigo="BUCLES_SEQ_SCAN", gravedad=GRAVE, nodo=n.indice, evidencia=evidencia,
                             mensaje=f"Nested Loop que recorre la tabla {n['Relation Name']} entera "
                                     f"{_n(n.bucles)} veces",
                             recomendacion="Crea un índice sobre la columna del JOIN en esa tabla, o actualiza las "
                                           "estadísticas del lado externo para que PostgreSQL elija un Hash Join",
                             sql=self._indice(n, n.columnas(_condicion(padre["Join Filter"] or n["Filter"]))))
            # Si no --> BUCLES_ALTOS, AVISO. Propone ANALYZE de las tablas del lado externo.
            else:
                self.apuntar(codigo="BUCLES_ALTOS", gravedad=AVISO, nodo=n.indice, evidencia=evidencia,
                             mensaje=f"Nodo interior de un Nested Loop con {_n(n.bucles)} bucles: el planificador "
                                     "esperaba muchas menos filas en el lado externo",
                             recomendacion="Revisa la estimación del nodo externo del JOIN: ANALYZE de sus tablas o "
                                           "CREATE STATISTICS si su filtro usa columnas relacionadas",
                             sql=self._analyze(externo))
            self.cubiertos.add(n.indice)

    # --- Seq Scan en tabla grande con Rows Removed by Filter elevado --> falta un índice
    #     (con sus variantes: UPPER/LOWER, fechas y LIKE '%...', cruzadas con los hallazgos de pglast) ---
    def seq_scan(self):
        for n in self.nodos:
            # Los nodos que cumplen alguna de las siguientes condiciones se saltan:
            # No es un nodo Seq Scan || El nodo no tiene filtro || Si ya tiene un aviso.
            if n.tipo != "Seq Scan" or not n["Filter"] or n.indice in self.cubiertos:
                continue
            cond = _condicion(n["Filter"])
            # Con EXPLAIN ANALYZE 
            if self.real:
                devueltas, descartadas = n.total("Actual Rows"), n.total("Rows Removed by Filter")
                leidas = devueltas + descartadas
                # Entra si lee más de TABLA_GRANDE filas o descarta más de DESCARTE_ALTO %. Si no --> continue.
                if leidas < TABLA_GRANDE or descartadas < DESCARTE_ALTO * leidas:
                    continue
                evidencia = (f"{n.nombre}: lee {_n(leidas)} filas y se queda con {_n(devueltas)} "
                             f"({descartadas / leidas:.0%} descartadas por el filtro {n['Filter']})")
                # Es GRAVE si supera el parámetro, sino AVISO.
                gravedad = GRAVE if leidas >= FILAS_GRAVE else AVISO
            else:
                # Sin datos reales (no ANALYZE) no se sabe cuánto lee: solo si pglast ya sospechaba de ese filtro.
                if not (cond.mayusculas and "FUNCION_EN_COLUMNA" in self.codigos
                        or cond.like and "LIKE_COMODIN_INICIAL" in self.codigos
                        or cond.fechas and self.codigos & {"FUNCION_EN_FECHA", "CONVERSION_EN_COLUMNA"}):
                    continue
                evidencia = f"El plan estimado recorre la tabla entera ({n.nombre}) con el filtro {n['Filter']}"
                gravedad = INFO
            tabla = _ident(n["Relation Name"])
            # Lower / Upper sobre una columna --> INDICE_EXPRESION. Propone un índice sobre la expresión.
            if cond.mayusculas:
                funcion, col = cond.mayusculas[0]
                self.apuntar(codigo="INDICE_EXPRESION", gravedad=gravedad, nodo=n.indice, evidencia=evidencia,
                             mensaje=f"{funcion}({col}) en el filtro impide usar un índice sobre {col}: se recorre "
                                     "la tabla entera",
                             recomendacion=f"Crea el índice sobre la expresión {funcion}({col}): PostgreSQL lo usará "
                                           "y además tendrá estadísticas de esa expresión",
                             sql=f"CREATE INDEX ON {tabla} ({funcion}({_ident(col)}));",
                             **self._origen({"FUNCION_EN_COLUMNA"}))
            # LIKE '%...' --> LIKE_SIN_TRIGRAMAS. Se recomienda la extensión pg_trgm con un índice GIN.
            elif cond.like:
                col = cond.like[0]
                self.apuntar(codigo="LIKE_SIN_TRIGRAMAS", gravedad=gravedad, nodo=n.indice, evidencia=evidencia,
                             mensaje=f"LIKE con comodín al principio sobre {col}: un índice normal no sirve y se "
                                     "recorre la tabla entera",
                             recomendacion="Crea un índice GIN de trigramas (extensión pg_trgm): sirve para LIKE e "
                                           "ILIKE con comodines en cualquier posición",
                             sql=f"CREATE EXTENSION IF NOT EXISTS pg_trgm;\n"
                                 f"CREATE INDEX ON {tabla} USING gin ({_ident(col)} gin_trgm_ops);",
                             **self._origen({"LIKE_COMODIN_INICIAL"}))
            # Fecha transformada --> FECHA_SIN_RANGO. Reescribir la condición como rango y crear el índice sobre la columna.
            elif cond.fechas:
                col = cond.fechas[0]
                self.apuntar(codigo="FECHA_SIN_RANGO", gravedad=gravedad, nodo=n.indice, evidencia=evidencia,
                             mensaje=f"La columna de fecha {col} se transforma en el filtro: el planificador no "
                                     "puede usar su índice ni estimar bien las filas",
                             recomendacion=f"Reescribe la condición como un rango sobre {col} sin transformarla "
                                           f"({col} >= '2026-01-01' AND {col} < '2026-01-02') y crea el índice "
                                           "sobre la columna",
                             sql=f"CREATE INDEX ON {tabla} ({_ident(col)});",
                             **self._origen({"FUNCION_EN_FECHA", "CONVERSION_EN_COLUMNA"}))
            # Ninguno de los anteriores y ANALYZE --> SEQ_SCAN_SIN_INDICE. Se debe crear un índice sobre las columnas del filtro.
            elif self.real:
                self.apuntar(codigo="SEQ_SCAN_SIN_INDICE", gravedad=gravedad, nodo=n.indice, evidencia=evidencia,
                             mensaje=f"Seq Scan en una tabla grande ({n['Relation Name']}) que descarta casi todas "
                                     "las filas: falta un índice para el filtro",
                             recomendacion="Crea un índice sobre las columnas del filtro (primero las que se "
                                           "comparan con =)",
                             sql=self._indice(n, _orden_indice(cond)))
            self.cubiertos.add(n.indice)

    # --- Index Scan con filtro que descarta mucho --> índice compuesto ---
    def indice_con_filtro(self):
        for n in self.nodos:
            # Los nodos que cumplen alguna de las siguientes condiciones se saltan:
            # El plan no es ANALYZE || No es un nodo "Index Scan" o "Index Only Scan" || El nodo no tiene filtro.
            if not self.real or n.tipo not in ("Index Scan", "Index Only Scan") or not n["Filter"]:
                continue
            devueltas, descartadas = n.total("Actual Rows"), n.total("Rows Removed by Filter")
            # Nodos con un Index Scan o Index Only Scan que descarte más de DESCARTADAS_MINIMO filas o más del DESCARTE_ALTO %.
            # Si no --> Continue
            if descartadas < DESCARTADAS_MINIMO or descartadas < DESCARTE_ALTO * (devueltas + descartadas):
                continue
            # Descarte elevado --> INDICE COMPUESTO, AVISO. Propone índice compuesto con las columnas de Index Cond y de Filter.
            columnas = _orden_indice(_condicion(n["Index Cond"]), _condicion(n["Filter"]))
            self.apuntar(codigo="INDICE_COMPUESTO", gravedad=AVISO, nodo=n.indice,
                         mensaje=f"El índice {n['Index Name']} encuentra las filas, pero luego el filtro descarta "
                                 "casi todas: un índice compuesto las encontraría directamente",
                         evidencia=f"{n.nombre} usando {n['Index Name']}: {_n(devueltas + descartadas)} filas por "
                                   f"el índice ({n['Index Cond']}), {_n(descartadas)} descartadas por el filtro "
                                   f"{n['Filter']}",
                         recomendacion="Crea un índice compuesto con las columnas del índice y las del filtro: primero "
                                       "las que se comparan con = y después las de rango",
                         sql=self._indice(n, columnas))
            self.cubiertos.add(n.indice)

    # --- Rows estimados muy distintos del real --> estadísticas desactualizadas (ANALYZE / CREATE STATISTICS) ---
    def estimacion(self):
        # Solo si se ha realizado EXPLAIN ANALYZE.
        # Si no se ha realizado EXPLAIN ANALYZE --> No se muestra este síntoma.
        if not self.real:
            return
        desviados = {n.indice: d for n in self.nodos if (d := _desviacion(n)) and d >= DESVIACION_ALTA}
        for n in self.nodos:
            # Si la estimación del nodo es razonable --> Se pasa al siguiente nodo.
            if n.indice not in desviados:
                continue
            # Solo el origen del error: si un hijo ya se equivoca, el error de este nodo viene de él.
            if any(d.indice in desviados for d in n.descendientes()):
                continue
            cond = _condicion(n["Filter"])
            sql = self._analyze(n)
            consejo = "Actualiza las estadísticas con ANALYZE"
            tabla = n["Relation Name"]
            # Si la causa es una función sobre la columna que pglast ya había señalado, se cruzan.
            origen = (self._origen({"FUNCION_EN_COLUMNA"}) if cond.mayusculas
                      else self._origen({"FUNCION_EN_FECHA", "CONVERSION_EN_COLUMNA"}) if cond.fechas else {})
            # Si el filtro tiene lower() / upper() --> CREATE STATISTICS sobre esa función.
            if tabla and cond.mayusculas:
                funcion, col = cond.mayusculas[0]
                consejo += (f"; PostgreSQL no tiene estadísticas de {funcion}({col}): un índice sobre esa expresión "
                            "o CREATE STATISTICS sobre ella se las da")
                sql = (f"CREATE STATISTICS {_ident(f'{tabla}_{funcion}_{col}')} ON ({funcion}({_ident(col)})) "
                       f"FROM {_ident(tabla)};\n{sql}")
            # Si el filtro usa dos columnas o más --> CREATE STATISTICS (dependencias, ndistinct) para columnas relacionadas.
            elif tabla and len(cond.columnas) >= 2:
                consejo += ("; el filtro usa varias columnas: si están relacionadas entre sí, CREATE STATISTICS "
                            "se lo dice al planificador")
                cols = cond.columnas[:8]
                sql = (f"CREATE STATISTICS {_ident('_'.join([tabla] + cols))} (dependencies, ndistinct) ON "
                       f"{', '.join(_ident(c) for c in cols)} FROM {_ident(tabla)};\n{sql}")
            # Aviso de desbalance en la ESTIMACION_FILAS.
            self.apuntar(codigo="ESTIMACION_FILAS", gravedad=AVISO, nodo=n.indice,
                         mensaje=f"La estimación de filas se equivoca ×{_n(desviados[n.indice])}: las estadísticas "
                                 "pueden estar desactualizadas y el planificador elige mal el plan",
                         evidencia=f"{n.nombre}: se estimaban {_n(n['Plan Rows'])} filas y fueron "
                                   f"{_n(n['Actual Rows'])}" + (f" (por bucle, {_n(n.bucles)} bucles)"
                                                                if n.bucles > 1 else ""),
                         recomendacion=consejo, sql=sql, **origen)

    # --- Index Only Scan con Heap Fetches altos --> falta VACUUM ---
    def heap_fetches(self):
        for n in self.nodos:
            # Si no hay datos reales (EXPLAIN ANALYZE) o el nodo no es un Index Only Scan --> Se pasa al siguiente nodo.
            if not self.real or n.tipo != "Index Only Scan":
                continue
            visitas, filas = n.total("Heap Fetches"), n.total("Actual Rows")
            # Avisa si un Index Only Scan tiene más de HEAP_FETCHES_MINIMO Heap Fetches o si es al menos el HEAP_FETCHES_PROPORCION % de las filas.
            # Si no --> continue.
            if visitas < HEAP_FETCHES_MINIMO or visitas < HEAP_FETCHES_PROPORCION * filas:
                continue
            # Visibility Map está desactualizado --> HEAP_FETCHES, AVISO. Propone VACUUM.
            self.apuntar(codigo="HEAP_FETCHES", gravedad=AVISO, nodo=n.indice,
                         mensaje="Index Only Scan que tiene que ir a la tabla a comprobar las filas: el visibility "
                                 "map está desactualizado",
                         evidencia=f"{n.nombre}: {_n(visitas)} Heap Fetches para {_n(filas)} filas",
                         recomendacion="Ejecuta VACUUM sobre la tabla (o ajusta el autovacuum) para que el índice "
                                       "baste por sí solo",
                         sql=f"VACUUM (ANALYZE) {_ident(n['Relation Name'])};")

    # --- Bitmap Heap Scan con bloques lossy --> work_mem insuficiente; BitmapAnd --> índice compuesto ---
    def bitmap(self):
        for n in self.nodos:
            # Nodo Bitmap Heap Scan con Lossy Heap Blocks mayor que 0 (con ANALYZE) --> BITMAP_LOSSY, AVISO. Falta work_mem.
            if self.real and n.tipo == "Bitmap Heap Scan" and (n["Lossy Heap Blocks"] or 0) > 0:
                self.apuntar(codigo="BITMAP_LOSSY", gravedad=AVISO, nodo=n.indice,
                             mensaje="El bitmap no cabe en work_mem y pasa a ser «lossy»: hay que volver a "
                                     "comprobar cada fila de esos bloques",
                             evidencia=f"{n.nombre}: {_n(n.total('Lossy Heap Blocks'))} bloques lossy, "
                                       f"{_n(n.total('Rows Removed by Index Recheck'))} filas descartadas al "
                                       "recomprobar",
                             recomendacion="Aumenta work_mem (prueba primero en la sesión) o haz la condición más "
                                           "selectiva",
                             sql="SET work_mem = '64MB';")
            # Nodo BitmapAnd que combina índices sobre dos columnas o más --> BITMAP_AND, INFO. Sugiere un índice compuesto.
            # Nota: funciona también sin EXPLAIN ANALYZE.
            if n.tipo == "BitmapAnd":
                tabla = n.padre["Relation Name"] if n.padre else None
                cols = _orden_indice(*(_condicion(h["Index Cond"]) for h in n.hijos))
                if tabla and len(cols) >= 2:
                    self.apuntar(codigo="BITMAP_AND", gravedad=INFO, nodo=n.indice,
                                 mensaje="BitmapAnd: se combinan dos índices de una columna para una condición sobre "
                                         "las dos",
                                 evidencia="Índices combinados: " + ", ".join(
                                     f"{h['Index Name']} ({h['Index Cond']})" for h in n.hijos),
                                 recomendacion="Si la consulta es frecuente, un índice compuesto sobre ambas columnas "
                                               "encuentra las filas de una vez",
                                 sql=f"CREATE INDEX ON {_ident(tabla)} ({', '.join(_ident(c) for c in cols)});")

    # --- Function Scan con rows = 1000 --> declarar las ROWS de la función ---
    def funcion(self):
        for n in self.nodos:
            # Si el nodo no lee de una función, o lee de una pero no se sabe cuál --> Se pasa al siguiente nodo.
            if n.tipo != "Function Scan" or not n["Function Name"]:
                continue
            estimadas = n["Plan Rows"]
            # Con ANALYZE --> Avisa si las filas estimadas y las reales difieren ×10 (DESVIACION_ALTA) o más.
            if self.real:
                reales = n["Actual Rows"] + (n["Rows Removed by Filter"] or 0)
                if max(estimadas, reales, 1) / max(min(estimadas, reales), 1) < DESVIACION_ALTA:
                    continue
                evidencia = (f"{n.nombre}: se estimaban {_n(estimadas)} filas y la función devolvió {_n(reales)}")
                filas = max(round(reales), 1)
            # Sin ANALYZE --> Revisa que la estimación sea igual a FILAS_FUNCION_POR_DEFECTO.
            elif estimadas == FILAS_FUNCION_POR_DEFECTO:
                evidencia = f"{n.nombre}: estimación de {_n(estimadas)} filas, la que PostgreSQL supone por defecto"
                filas = None
            else:
                continue
            funcion = n["Function Name"]
            # Una función de PostgreSQL no se debe modificar: sin ALTER FUNCTION.
            if funcion in self.sistema:
                consejo, filas = ("Es una función de PostgreSQL: no la modifiques. Si la mala estimación afecta al "
                                  "resto del plan, guarda antes su resultado en una tabla temporal y haz ANALYZE", None)
            else:
                consejo = "Declara las filas que devuelve normalmente la función con ROWS"
            # Función --> FUNCIONA_FILAS, INFO. No puede entrar y por tanto no sabe cuántas filas saldrán de la función.
            self.apuntar(codigo="FUNCION_FILAS", gravedad=INFO, nodo=n.indice, evidencia=evidencia,
                         mensaje=f"PostgreSQL no sabe cuántas filas devuelve {funcion}(): supone "
                                 f"{_n(FILAS_FUNCION_POR_DEFECTO)} y puede elegir mal el resto del plan",
                         recomendacion=consejo,
                         # Recomienda ALTER FUNCTION solo si filas tiene valor (debe ser EXPLAIN ANALYZE para cumplir esto)
                         sql=f"ALTER FUNCTION {_ident(funcion)} ROWS {filas};" if filas else None)

    # --- CTE Scan que filtra casi todo --> NOT MATERIALIZED / mover el filtro dentro ---
    def cte(self):
        for n in self.nodos:
            # Si no hay datos reales (EXPLAIN ANALYZE) o el nodo no lee de una CTE --> Se pasa al siguiente nodo.
            if not self.real or n.tipo != "CTE Scan":
                continue
            devueltas, descartadas = n.total("Actual Rows"), n.total("Rows Removed by Filter")
            # Si no descarta casi todo --> continue.
            if descartadas < DESCARTADAS_MINIMO or descartadas < DESCARTE_ALTO * (devueltas + descartadas):
                continue
            cte = n["CTE Name"]
            # Se descarta casi todo --> CTE_FILTRA, AVISO. Se propone usar NOT MATERIALIZED o mover el filtro dentro de la CTE.
            self.apuntar(codigo="CTE_FILTRA", gravedad=AVISO, nodo=n.indice,
                         mensaje=f"La CTE {cte} se calcula entera y luego se descarta casi todo: el filtro no "
                                 "llega dentro de ella",
                         evidencia=f"{n.nombre}: {_n(devueltas + descartadas)} filas de la CTE, {_n(descartadas)} "
                                   f"descartadas por el filtro {n['Filter']}",
                         recomendacion=f"Escribe WITH {cte} AS NOT MATERIALIZED (...) para que PostgreSQL meta el "
                                       "filtro dentro, o pon tú la condición dentro de la CTE")

    # --- JOIN cuya condición se comprueba fila a fila (Rows Removed by Join Filter) ---
    def join_filtro(self):
        for n in self.nodos:
            # Si no hay datos reales, si el nodo no tiene condición de JOIN que comprobar
            # o si ya tiene aviso --> Se pasa al siguiente nodo.
            if not self.real or not n["Join Filter"] or n.indice in self.cubiertos:
                continue
            devueltas, descartadas = n.total("Actual Rows"), n.total("Rows Removed by Join Filter")
            # Busca un nodo cuyo Join Filter descarte más de DESCARTADAS_MINIMO combinaciones o más del DESCARTE_ALTO %.
            # Si no lo encuentra --> continue (se pasa al siguiente nodo).
            if descartadas < DESCARTADAS_MINIMO * 10 or descartadas < DESCARTE_ALTO * (devueltas + descartadas):
                continue
            # Si ya se ha avisado de los bucles de su interior, esto es el mismo problema.
            if any(h.indice in self.cubiertos for h in n.hijos):
                continue
            # Condición se comprueba fila a fila --> JOIN_FILTRO, GRAVE o AVISO.
            # Se debe reescribir la condición como columna = expresión para que pueda usar Hash Join o un índice.
            self.apuntar(codigo="JOIN_FILTRO", gravedad=GRAVE if descartadas >= FILAS_GRAVE else AVISO,
                         nodo=n.indice,
                         mensaje="La condición del JOIN se comprueba combinando cada fila con todas las del otro "
                                 "lado: no es una igualdad entre columnas y no puede usar Hash Join ni un índice",
                         evidencia=f"{n.nombre}: {_n(descartadas)} combinaciones descartadas por {n['Join Filter']} "
                                   f"para quedarse con {_n(devueltas)}",
                         recomendacion="Reescribe la condición como columna = expresión (por ejemplo, "
                                       "t.id = 7 - p.t_id en lugar de p.t_id + t.id = 7), sin operaciones sobre la "
                                       "columna de una de las tablas")

    # --- Ordenaciones y hash que no caben en work_mem y van a disco ---
    def memoria(self):
        for n in self.nodos:
            # Solo si se ha realizado EXPLAIN ANALYZE.
            # Si no se ha realizado EXPLAIN ANALYZE --> No se muestra este síntoma.
            if not self.real:
                return
            # Sort con Sort Space Type == Disk --> ORDENACION_EN_DISCO, AVISO.
            # La ordenación se hace en disco porque no cabe en memoria --> Aumentar work_mem.
            if n.tipo == "Sort" and n["Sort Space Type"] == "Disk":
                usado = n["Sort Space Used"] or 0
                clave = ", ".join(n["Sort Key"] or [])
                self.apuntar(codigo="ORDENACION_EN_DISCO", gravedad=AVISO, nodo=n.indice,
                             mensaje="La ordenación no cabe en work_mem y se hace en disco (external merge)",
                             evidencia=f"{n.nombre} por {clave}: {_n(usado)} kB en disco ({n['Sort Method']})",
                             recomendacion="Aumenta work_mem (prueba primero en la sesión) o crea un índice con el "
                                           "orden de la ORDER BY para no tener que ordenar",
                             sql=f"SET work_mem = '{_mem(usado)}';")
            # Hash con más de un lote batch en disco --> HASH_EN_DISCO, AVISO.
            # La tabla hash se lleva a disco porque no cabe en memoria --> Aumentar work_mem.
            elif n.tipo == "Hash" and (n["Hash Batches"] or 1) > 1:
                lotes, memoria = n["Hash Batches"], n["Peak Memory Usage"] or 0
                self.apuntar(codigo="HASH_EN_DISCO", gravedad=AVISO, nodo=n.indice,
                             mensaje="La tabla hash del JOIN no cabe en work_mem y se reparte en lotes en disco",
                             evidencia=f"{n.nombre}: {_n(lotes)} lotes (batches), {_n(memoria)} kB de memoria en cada uno",
                             recomendacion="Aumenta work_mem (prueba primero en la sesión) para que quepa en un lote",
                             sql=f"SET work_mem = '{_mem(memoria * lotes)}';")

    # --- Ayudas ---

    def _origen(self, codigos: set[str]) -> dict:
        """pglast + EXPLAIN si el hallazgo estático lo sospechaba (y cuáles), o solo EXPLAIN."""
        relacionados = sorted(codigos & self.codigos)
        return {"origen": "pglast + EXPLAIN" if relacionados else "EXPLAIN", "relacionados": relacionados}

    @staticmethod
    def _indice(n: _Nodo, columnas: list[str]) -> str | None:
        """CREATE INDEX sobre esas columnas de la tabla del nodo (si se conocen)."""
        # Si el nodo no tiene tablas o no hay columnas --> None.
        if not n["Relation Name"] or not columnas:
            return None
        cols = list(dict.fromkeys(columnas))[:4]
        return f"CREATE INDEX ON {_ident(n['Relation Name'])} ({', '.join(_ident(c) for c in cols)});"

    @staticmethod
    def _analyze(n: _Nodo) -> str | None:
        """ANALYZE de la tabla del nodo o, si es un JOIN, de las tablas que hay debajo."""
        tablas = [n["Relation Name"]] if n["Relation Name"] else []
        tablas += [d["Relation Name"] for d in n.descendientes() if d["Relation Name"]]
        tablas = list(dict.fromkeys(tablas))
        return "\n".join(f"ANALYZE {_ident(t)};" for t in tablas) or None


def recomendar(plan: Plan | None, numeros: list[int], categoria: str | None,
               hallazgos: list[Hallazgo] | None = None) -> list[Recomendacion]:
    """Parte 7.1: recomendaciones a partir del plan (partes 5 y 6), los parámetros y los hallazgos estáticos (parte 3),
    de más grave a menos y, a igualdad, en el orden del plan."""
    recomendaciones: list[Recomendacion] = []
    # Consulta parametrizada, sin valores --> poner valores para obtener el plan real.
    if numeros and categoria in ("DQL", "DML"):
        lista = ", ".join(f"${n}" for n in numeros)
        # No hay valores --> No se puede ejecutar para obtener el plan real. Vale con y sin análisis dinámico: con él
        # se obtiene el plan genérico; sin él, ningún plan.
        recomendaciones.append(Recomendacion(
            codigo="PARAMETROS_SIN_VALORES", gravedad=INFO, origen="pglast", confirmada=True,
            mensaje=f"La consulta tiene parámetros sin valor ({lista}): no se puede ejecutar para obtener su plan "
                    "real",
            recomendacion="Escribe la consulta con valores reales en lugar de los parámetros para ejecutarla con "
                          "EXPLAIN (ANALYZE, BUFFERS) y comparar la estimación con lo que de verdad ocurre"))
    # Si se ejecuta EXPLAIN ANALYZE. Crea el motor con los hallazgos y aplica todas las reglas..
    if plan and plan.json and not plan.error:
        codigos = {h.codigo for h in hallazgos or []}
        recomendaciones += _Motor(plan, codigos).aplicar()
    # Ordena de más grave a menos y, dentro de cada gravedad, por el nodo del plan.
    recomendaciones.sort(key=lambda r: (_ORDEN[r.gravedad], r.nodo if r.nodo is not None else -1))
    return recomendaciones


__all__ = ["BUCLES_ALTOS", "DESCARTE_ALTO", "DESVIACION_ALTA", "Recomendacion", "TABLA_GRANDE", "recomendar"]
