"""Parte 7.4 del módulo 2: ¿devuelven dos consultas lo mismo?

Sirve para verificar la reescritura que propone la IA: no se muestra si PostgreSQL no demuestra antes que devuelve
exactamente lo mismo que la consulta original. La comparación la hace PostgreSQL:

- **Columnas.** ``SELECT * FROM (consulta) LIMIT 0`` de cada una: mismo número, nombres y tipos, en el mismo orden
  (quien use la consulta depende de ellos).
- **Filas.** ``A EXCEPT ALL B`` y ``B EXCEPT ALL A`` deben estar vacías. Con ``ALL`` cuentan también las filas
  repetidas: ``EXCEPT`` a secas daría por buena una reescritura que pierda duplicados. Cada consulta se ejecuta una
  sola vez (CTE ``MATERIALIZED``).

Todo en una transacción de solo lectura, con tiempo máximo y espera máxima de bloqueos, que siempre se deshace (como
EXPLAIN ANALYZE, parte 6). Solo se comparan consultas de lectura (SELECT).

«Iguales» quiere decir **mismo resultado con los datos actuales**, no equivalentes siempre: ``NOT IN`` y
``NOT EXISTS``, por ejemplo, solo se diferencian cuando hay NULL. EXCEPT no ve el orden: el ORDER BY se comprueba
aparte (en la reescritura, con pglast).
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Iterator

import psycopg

from ..plano_datos.creacion import Conexion, _mensaje, _sin_conexion
from .plan import ESPERA_BLOQUEOS, TIEMPO_MAXIMO


# Una columna del resultado. Dos columnas son iguales si coinciden nombre y tipo.
@dataclass(frozen=True)
class Columna:
    nombre: str
    tipo: str


@dataclass(frozen=True)
class Comparacion:
    """Resultado de comparar la consulta original (A) con la reescrita (B)."""
    # Columnas de cada consulta.
    columnas_original: list[Columna] = field(default_factory=list)
    columnas_reescrita: list[Columna] = field(default_factory=list)
    # Filas que devuelve la original. None si no se ha llegado a contar.
    filas: int | None = None
    # Filas de la original que la reescrita no devuelve (A EXCEPT ALL B) y al revés (B EXCEPT ALL A).
    faltan: int | None = None
    sobran: int | None = None
    # Por qué no se ha podido comparar. None si se ha comparado.
    error: str | None = None
    # El error es de la consulta reescrita (PostgreSQL no la acepta): quien la escribió puede corregirla.
    error_reescrita: bool = False
    # Nota: los contadores valen None mientras no se hayan calculado. Así se distingue «no se ha llegado a contar» de «0».

    # TRUE si la consulta original y la reescritura devuelven exactamente las mismas columnas.
    # El bool sirve para que dos listas vacías, como las que quedan tras un error, no cuenten como iguales.
    @property
    def mismas_columnas(self) -> bool:
        return bool(self.columnas_original) and self.columnas_original == self.columnas_reescrita

    # Exige que no haya error, que las columnas coincidan y que faltan == 0 y sobran == 0.
    # Al comparar con 0, un None se toma como «no iguales».
    @property
    def iguales(self) -> bool:
        return self.error is None and self.mismas_columnas and self.faltan == 0 and self.sobran == 0

    @property
    def motivo(self) -> str | None:
        """Por qué no son iguales, en una frase. None si lo son."""
        # Son iguales --> None.
        if self.iguales:
            return None
        # Comprueba si ha habido algún error.
        if self.error:
            return self.error
        # Columnas distintas
        if not self.mismas_columnas:
            return (f"devuelve otras columnas: {_lista(self.columnas_reescrita)} en lugar de "
                    f"{_lista(self.columnas_original)}")
        # Número de filas que faltan o sobran.
        partes = [f"le faltan {_n(self.faltan)} fila(s) de la original"] if self.faltan else []
        partes += [f"devuelve {_n(self.sobran)} fila(s) que la original no devuelve"] if self.sobran else []
        return " y ".join(partes)

# Escribe un número al estilo español: 1234567 --> 1.234.567
def _n(x: int) -> str:
    return f"{x:,}".replace(",", ".")

# Convierte una lista de columnas en un texto legible.
def _lista(columnas: list[Columna]) -> str:
    return "(" + ", ".join(f"{c.nombre} {c.tipo}" for c in columnas) + ")"


def _cuerpo(sql: str) -> str:
    """La consulta para meterla entre paréntesis: sin «;» final y con salto de línea antes del «)» (por si termina
    en un comentario «--»)."""
    return sql.strip().rstrip(";").rstrip() + "\n"


def _columnas(c: psycopg.Connection, sql: str) -> list[Columna]:
    """Nombres y tipos de las columnas que devuelve la consulta, sin devolver filas (LIMIT 0)."""
    # Planificación de la consulta. Se devuelve la descripción del resultado sin devolver ninguna fila.
    descripcion = c.execute(f"SELECT * FROM ({_cuerpo(sql)}) AS q LIMIT 0").description
    # OID de cada consulta.
    oids = [d.type_code for d in descripcion]
    # Se traduce a un tipo legible.
    tipos = dict(c.execute("SELECT o, format_type(o, NULL) FROM unnest(%s::oid[]) AS o", (oids,)).fetchall())
    # Devuelve una lista de Columna.
    return [Columna(d.name, tipos[d.type_code]) for d in descripcion]


def _error(e: psycopg.Error, que: str) -> str:
    """El error de PostgreSQL en una frase."""
    # Se supera el tiempo máximo.
    if isinstance(e, psycopg.errors.QueryCanceled):
        return f"{que} ha tardado más de {TIEMPO_MAXIMO}: se ha cancelado"
    # Otra sesión tenía bloqueadas las tablas durante más tiempo que lock_timeout.
    if isinstance(e, psycopg.errors.LockNotAvailable):
        return (f"otra sesión tiene bloqueadas las tablas que usa la consulta (más de {ESPERA_BLOQUEOS} "
                "esperando): se ha cancelado")
    # json, xml, point...: sin operador de igualdad EXCEPT no puede comparar las filas.
    if isinstance(e, psycopg.errors.UndefinedFunction) and "equality operator" in str(e):
        return f"no se puede verificar: alguna columna es de un tipo que no se puede comparar ({_mensaje(e)})"
    # Cualquier otro caso --> Mensaje genérico.
    return _mensaje(e)


@contextmanager
def _solo_lectura(conexion: Conexion, bbdd: str) -> Iterator[psycopg.Connection]:
    """Transacción de solo lectura con tiempo máximo y espera máxima de bloqueos que siempre se deshace."""
    # Abrimos la conexión con la BBDD.
    with conexion.conectar(bbdd) as c:
        try:
            c.execute("SET TRANSACTION READ ONLY")  # Debe ser la primera orden de la transacción.
            c.execute(f"SET LOCAL statement_timeout = '{TIEMPO_MAXIMO}'") # Tiempo máximo.
            c.execute(f"SET LOCAL lock_timeout = '{ESPERA_BLOQUEOS}'") # Espera máxima de bloqueos.
            yield c # Entrega la conexión.
        finally:
            # Siempre ROLLBACK: nunca se modifica la BBDD objetivo.
            c.rollback()


def _fallo(e: psycopg.Error, conexion: Conexion, que: str) -> str:
    """Elige qué mensaje dar según el tipo de error."""
    # Se mide antes QueryCanceled y LockNotAvailable porque son subclases de OperationalError
    if isinstance(e, (psycopg.errors.QueryCanceled, psycopg.errors.LockNotAvailable)):
        return _error(e, que)
    if isinstance(e, psycopg.OperationalError):
        return _sin_conexion(conexion, e)
    return _error(e, que)


def columnas(sql: str, bbdd: str, conexion: Conexion) -> tuple[list[Columna], str | None]:
    """Las columnas que devuelve la consulta (sin devolver filas) o el error."""
    try:
        with _solo_lectura(conexion, bbdd) as c:
            return _columnas(c, sql), None
    except psycopg.Error as e:
        return [], _fallo(e, conexion, "La consulta")


def comparar(original: str, reescrita: str, bbdd: str, conexion: Conexion) -> Comparacion:
    """Compara las columnas y las filas de las dos consultas en la BBDD objetivo (solo lectura y ROLLBACK)."""
    try:
        # Todo ocurre dentro de solo_lectura.
        with _solo_lectura(conexion, bbdd) as c:
            # Columnas de la original: si falla, no es culpa de la reescritura.
            try:
                antes = _columnas(c, original)
            except psycopg.OperationalError:
                raise
            except psycopg.Error as e:
                return Comparacion(error=f"la consulta original no se puede ejecutar: {_error(e, 'La consulta')}")
            # Columnas de la reescrita: si PostgreSQL no la acepta, se le puede pedir que la corrija.
            try:
                despues = _columnas(c, reescrita)
            except psycopg.OperationalError:
                raise
            except psycopg.Error as e:
                return Comparacion(columnas_original=antes, error_reescrita=True,
                                   error=f"PostgreSQL no la acepta: {_error(e, 'La consulta reescrita')}")
            # Comparación de las columnas.
            if antes != despues:
                return Comparacion(columnas_original=antes, columnas_reescrita=despues)
            # Filas: cada consulta se ejecuta una vez y se compara en los dos sentidos.
            filas, faltan, sobran = c.execute(
                f"WITH a AS MATERIALIZED ({_cuerpo(original)}), b AS MATERIALIZED ({_cuerpo(reescrita)}) "
                "SELECT (SELECT count(*) FROM a), "
                "(SELECT count(*) FROM (SELECT * FROM a EXCEPT ALL SELECT * FROM b) AS x), "
                "(SELECT count(*) FROM (SELECT * FROM b EXCEPT ALL SELECT * FROM a) AS y)").fetchone()
            return Comparacion(columnas_original=antes, columnas_reescrita=despues, filas=filas, faltan=faltan,
                               sobran=sobran)
    except psycopg.Error as e:
        return Comparacion(error=_fallo(e, conexion, "La comparación"))

    # Nota: se lanzan los errores de OperationalError para que no se tome como fallo de SQL
    # y volver a lanzar los errores de conexión o de tiempo.


__all__ = ["Columna", "Comparacion", "columnas", "comparar"]
