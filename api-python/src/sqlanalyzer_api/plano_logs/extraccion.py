"""Módulo 3, punto 3.2: búsqueda de las consultas de un log JPA/Hibernate.

Con spring.jpa.show-sql=true, Hibernate escribe cada consulta tras «Hibernate:», en una línea o, con
spring.jpa.properties.hibernate.format_sql=true, en las líneas sangradas que la siguen. Los valores de los parámetros
(«?») solo aparecen si el log tiene el logger de bind en TRACE (org.hibernate.orm.jdbc.bind en Hibernate 6,
org.hibernate.type.descriptor.sql en Hibernate 5), en las líneas que siguen a la consulta.

pglast no entiende «?»: si el log trae todos los valores, se ponen en la consulta (id = 5); si no, cada «?» pasa a ser
$1, $2... (consulta parametrizada, como en el módulo 2).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Máximo de consultas que se devuelven de un log.
MAX_CONSULTAS = 10_000

# Se usa para saber dónde empieza y dónde acaba una consulta.
PREFIJO = "Hibernate:"

# Hibernate 6: «binding parameter (1:INTEGER) <- [5]». Hibernate 5 (y 6.0-6.1): «binding parameter [1] as [INTEGER] - [5]».
# Nota: Con _BIND se reconoce cualquiera de los dos formatos. 
# bind.group(1) y bing.group(2) --> "(?:\((\d+)":"(\w+)\)" --> formatos de Hibernate 6. 
# bind.group(3) y bing.group(4) --> |"\[(\d+)\]" as "\[(\w+)\]" - ) --> formatos de Hibernate 5.
# bind.group(5) --> "[(.*)\]\s*$".
_BIND = re.compile(r"binding parameter (?:\((\d+):(\w+)\) <- |\[(\d+)\] as \[(\w+)\] - )\[(.*)\]\s*$")

# Tipos JDBC cuyo valor se escribe sin comillas.
_NUMERICOS = {"TINYINT", "SMALLINT", "INTEGER", "BIGINT", "NUMERIC", "DECIMAL", "REAL", "FLOAT", "DOUBLE"}
_NUMERO = re.compile(r"-?\d+(\.\d+)?([eE][-+]?\d+)?")

# Una consulta encontrada en el log.
@dataclass(frozen=True)
class ConsultaLog:
    # Línea del log donde está «Hibernate:» (empieza en 1).
    linea: int
    # Tal como está en el log (con «?»), en una sola línea.
    sql: str
    # La que se analizará: con los valores del log o con $1, $2... en lugar de «?» (versión para pglast).
    analizable: str
    # Valores del log, ya como literales SQL (5, 'ana', NULL). Vacía si no los trae todos (TRACE).
    valores: tuple[str, ...]
    # Número de «?».
    parametros: int

# Resultado completo
@dataclass(frozen=True)
class ExtraccionLog:
    # Lista de consultas (máximo de MAX_CONSULTAS).
    consultas: list[ConsultaLog]
    # Consultas encontradas en total (más que las devueltas si se pasa de MAX_CONSULTAS).
    total: int


def extraer(texto: str) -> ExtraccionLog:
    """Punto 3.2: las consultas de las entradas «Hibernate:» del log, con su línea y sus valores si los trae."""
    lineas = texto.splitlines() # Entradas que se van a leer.
    consultas: list[ConsultaLog] = [] # Resultado que se va llenando.
    total = 0
    i = 0 # Línea que se está leyendo.
    while i < len(lineas):
        # Busca "Hibernate". Si la línea no lo tiene pasa a la siguiente.
        posicion = lineas[i].find(PREFIJO)
        if posicion < 0:
            i += 1
            continue
        inicio = i # Línea dónde empieza la consulta.
        partes = [lineas[i][posicion + len(PREFIJO):].strip()] # Se quita el "Hibernate" --> Se queda solo con lo de detrás.
        i += 1
        # format_sql: la consulta sigue en las líneas sangradas; acaba en una línea en blanco, sin sangría u otra entrada.
        while i < len(lineas) and lineas[i][:1] in (" ", "\t") and lineas[i].strip() and PREFIJO not in lineas[i]:
            partes.append(lineas[i].strip())
            i += 1
        sql = " ".join(p for p in partes if p) # Une la consulta en una sola línea.
        if not sql: # "Hibernate" sin nada detrás --> Se ignora.
            continue
        # Valores: las líneas de bind (TRACE) que siguen, hasta la siguiente entrada «Hibernate:».
        valores: dict[int, str] = {}
        j = i
        while j < len(lineas) and PREFIJO not in lineas[j]:
            bind = _BIND.search(lineas[j])
            if bind:
                # Diferencias entre Hibernate 6 e Hibernate 5.
                numero = int(bind.group(1) or bind.group(3))
                if numero in valores:  # Otra ejecución de la misma consulta (lote): basta con la primera.
                    break
                valores[numero] = _literal(bind.group(2) or bind.group(4), bind.group(5))
            j += 1
        # Cuenta la consulta y la guarda si no se ha llegado al máximo.
        total += 1
        if len(consultas) < MAX_CONSULTAS:
            consultas.append(_consulta(inicio + 1, sql, valores)) # +1: las consultas se cuentan desde 1.
    return ExtraccionLog(consultas=consultas, total=total)


def _consulta(linea: int, sql: str, valores: dict[int, str]) -> ConsultaLog:
    """Construye el ConsultaLog. Todo o nada: si están todos los valores, los usa; sino, parámetros en todos."""
    n = sum(1 for _ in _huecos(sql))
    # Solo se usan los valores si están todos; si falta alguno, la consulta queda parametrizada.
    completos = n > 0 and all(k in valores for k in range(1, n + 1))
    literales = tuple(valores[k] for k in range(1, n + 1)) if completos else () # Valores reales del log.
    sustitutos = list(literales) if completos else [f"${k}" for k in range(1, n + 1)] # Lo que se escribe (valor real o $x).
    return ConsultaLog(linea=linea, sql=sql, analizable=_sustituir(sql, sustitutos), valores=literales, parametros=n)


def _literal(tipo: str, valor: str) -> str:
    """El valor del log como literal SQL: números sin comillas, BOOLEAN como TRUE/FALSE y el resto entre comillas."""
    tipo = tipo.upper()
    # null --> NULL.
    if valor == "null":
        return "NULL"
    # 5 (INTEGER) --> 5.
    if tipo in _NUMERICOS and _NUMERO.fullmatch(valor):
        return valor
    # true (BOOLEAN o BIT) --> TRUE.
    if tipo in ("BOOLEAN", "BIT") and valor.lower() in ("true", "false"):
        return valor.upper()
    # O'Brien (VARCHAR) --> 'O''Brien'.
    return "'" + valor.replace("'", "''") + "'"


def _sustituir(sql: str, sustitutos: list[str]) -> str:
    """Cambia cada «?» (fuera de cadenas, identificadores entre comillas y comentarios) por su sustituto, en orden."""
    trozos, anterior = [], 0
    for k, posicion in enumerate(_huecos(sql)):
        # Texto anterior al "?" y su sustituto.
        trozos += [sql[anterior:posicion], sustitutos[k]]
        anterior = posicion + 1
    # Se unen los trozos y añade el final de la consulta.
    return "".join(trozos) + sql[anterior:]


def _huecos(sql: str):
    """Posiciones de los «?» que son parámetros: no los que están dentro de '...', "..." o /* ... */."""
    i = 0
    while i < len(sql):
        c = sql[i]
        # Texto entre comillas:
        if c in ("'", '"'):
            # Salta hasta la comilla de cierre.
            fin = sql.find(c, i + 1)
            # '' dentro de una cadena es una comilla escapada: sigue la misma cadena.
            while fin != -1 and fin + 1 < len(sql) and sql[fin + 1] == c:
                fin = sql.find(c, fin + 2)
            i = len(sql) if fin == -1 else fin + 1
        # Comentario:
        elif sql.startswith("/*", i):
            # Salta hasta «*/».
            fin = sql.find("*/", i + 2)
            i = len(sql) if fin == -1 else fin + 2
        # Es un parámetro --> Devuelve su posición.
        elif c == "?":
            yield i
            i += 1
        else:
            i += 1
