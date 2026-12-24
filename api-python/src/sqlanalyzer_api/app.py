"""API REST que consume la WebApp Spring Boot."""

from __future__ import annotations

import os
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Literal

import psycopg
from pglast import ast
from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .plano_datos import (FICHERO_DUMP, Conexion, analizar_bbdd, analizar_dependencias, crear_bbdd,
                          directorio_dumps, directorio_dumps_servidor, exportar_bbdd,
                          formar_arboles, generar_prototipo, insertar_datos,
                          listar_registro, ordenar_arboles, parsear_ddl, probar_servidor, progreso_insercion,
                          restaurar_bbdd)
from .plano_consultas import (MAX_SQL, analizar_estatico, aviso_tipo, clasificar, marca_error, parametros,
                              parsear, plan_generico, plan_real, recomendar, revisar_destino)
from .plano_datos.ddl import linea_columna
from .plano_consultas.rutinas import Rutina, rutina
from .plano_consultas.guion import separar, valores_llamada
from .plano_logs import MAX_GRUPOS, agrupar, extraer
from .plano_datos.ddl import ErrorDdl
from .ia import ClienteOllama, ColaTareas, Hechos, Tarea, redactar

app = FastAPI(title="SQL Analyzer API", version="0.1.0")

# DTOs
# Los DTOs de peticiones son lo que manda Java.

class PeticionDdl(BaseModel):
    ddl: str = Field(max_length=100_000)

# Error con su fila y columna
class ErrorDdlDto(BaseModel):
    mensaje: str
    linea: int | None = None
    columna: int | None = None

# FK con su tabla padre y sus columnas.
class ClaveForaneaDto(BaseModel):
    tabla: str
    columnas: list[str]
    tabla_padre: str
    # Vacío si el DDL no las indica: referencia la PK de la tabla padre.
    columnas_padre: list[str]

# Nivel de Kahn de la Tabla.
class TablaOrdenadaDto(BaseModel):
    tabla: str
    nivel: int


class NodoArbolDto(BaseModel):
    tabla: str
    # Tabla de la que cuelga (None en la raíz).
    padre: str | None
    nivel: int
    fk_agrupacion: ClaveForaneaDto | None


class ArbolDto(BaseModel):
    raiz: str
    # Preorden: cada tabla aparece antes que las que cuelgan de ella.
    nodos: list[NodoArbolDto]

# Orden de carga de los árboles.
class ArbolOrdenadoDto(BaseModel):
    # Raíz del árbol.
    raiz: str
    nivel: int
    # Raíces de los árboles que deben cargarse antes.
    depende_de: list[str]
    # FK que crean esas dependencias.
    referencias: list[ClaveForaneaDto]

# ValidaciónDdl.
class RespuestaDdl(BaseModel):
    valido: bool
    tablas: list[str]
    errores: list[ErrorDdlDto]
    claves_foraneas: list[ClaveForaneaDto] = []
    # Orden topológico de Kahn (paso 2.1): los padres siempre antes que sus hijas.
    orden: list[TablaOrdenadaDto] = []
    # Paso 2.2: árboles de agrupación (cada tabla cuelga de su FK de agrupación).
    arboles: list[ArbolDto] = []
    # Paso 2.3: orden de carga de los árboles (Kahn entre árboles).
    orden_carga: list[ArbolOrdenadoDto] = []


class PeticionPrototipo(BaseModel):
    ddl: str = Field(max_length=100_000)
    # Número de filas de cada tabla (el único dato que indica el usuario).
    filas: dict[str, int]

# Información de las columnas
class ColumnaPrototipoDto(BaseModel):
    nombre: str
    tipo: str
    # "tipo" (valor según su tipo), "fk" (valor de la tabla padre) o "auto" (lo rellena PostgreSQL).
    origen: str

# Información de las tablas.
class TablaPrototipoDto(BaseModel):
    tabla: str
    filas: int
    columnas: list[ColumnaPrototipoDto]
    # Primeras filas del prototipo, ya formateadas.
    muestra: list[list[str]]

# PrototipoDatos.
class RespuestaPrototipo(BaseModel):
    valido: bool
    errores: list[ErrorDdlDto]
    # En el orden de Kahn de las tablas (paso 2.1).
    tablas: list[TablaPrototipoDto] = []


# PostgreSQL de otro equipo de la red (paso 9: restaurar la BBDD en él).
class ServidorDto(BaseModel):
    host: str = Field(min_length=1, max_length=255)
    puerto: int = Field(default=5432, ge=1, le=65535)
    usuario: str = Field(min_length=1, max_length=63)
    contrasena: str = Field(default="", max_length=200)


class PeticionCreacion(PeticionPrototipo):
    # Nombre de la base de datos que se va a crear.
    nombre: str = Field(max_length=63)


class TablaCreadaDto(BaseModel):
    tabla: str
    # CREATE TABLE ejecutado.
    sentencia: str

# CreacionBbdd.
class RespuestaCreacion(BaseModel):
    valido: bool
    errores: list[ErrorDdlDto]
    bbdd: str | None = None
    # Esquemas creados (CREATE SCHEMA) antes de las tablas.
    esquemas: list[str] = []
    # En el orden en que se han creado (Kahn).
    tablas: list[TablaCreadaDto] = []


class TablaInsertadaDto(BaseModel):
    tabla: str
    filas: int


# InsercionDatos.
class RespuestaInsercion(BaseModel):
    valido: bool
    errores: list[ErrorDdlDto]
    bbdd: str | None = None
    # En el orden en que se han escrito (Kahn).
    tablas: list[TablaInsertadaDto] = []
    # Tiempo de la generación y la escritura.
    segundos: float = 0.0


# Lo que sabe PostgreSQL de una tabla antes y después del ANALYZE.
class TablaAnalizadaDto(BaseModel):
    tabla: str
    # Filas pedidas en el prototipo.
    filas: int
    # pg_class.reltuples antes (-1: nunca analizada) y después del ANALYZE.
    estimadas_antes: int
    estimadas: int
    # pg_class.relpages.
    paginas: int
    # Columnas con estadísticas en pg_stats.
    columnas: int


# AnalisisBbdd.
class RespuestaAnalisis(BaseModel):
    valido: bool
    errores: list[ErrorDdlDto]
    bbdd: str | None = None
    # En el orden en que se han analizado (Kahn).
    tablas: list[TablaAnalizadaDto] = []
    segundos: float = 0.0


# ExportacionBbdd.
class RespuestaExportacion(BaseModel):
    valido: bool
    errores: list[ErrorDdlDto]
    bbdd: str | None = None
    # Fichero del dump (se descarga con GET /bbdd/dumps/{fichero}) y su tamaño en bytes.
    fichero: str | None = None
    bytes: int = 0
    # Momento del registro en el repositorio.
    registrada: datetime | None = None
    segundos: float = 0.0


# Una BBDD registrada.
class BbddRegistradaDto(BaseModel):
    # «host:puerto» del PostgreSQL de otro equipo donde se ha restaurado (paso 9); vacío = la aplicación.
    servidor: str = ""
    nombre: str
    tablas: int
    total_filas: int
    fichero: str
    bytes: int
    registrada: datetime
    # Si la BBDD sigue existiendo en el servidor. None en los servidores de otros equipos (no se comprueba).
    existe: bool | None = None


def conexion() -> Conexion:
    """Conexión con PostgreSQL (los tests la sustituyen)."""
    return Conexion.desde_entorno()


# Nombres que, para el usuario, son «mi propio equipo». Dentro de Docker significan el contenedor de la API:
# si HOST_LOCAL está definida (docker-compose.yml: host.docker.internal), se cambian por ella.
_LOCALES = {"localhost", "127.0.0.1", "::1"}


def _destino(servidor: ServidorDto, con: Conexion) -> Conexion:
    """Conexión con el PostgreSQL de otro equipo de la red. Se mantienen las BBDD reservadas de la aplicación
    (repositorio) para no usarlas nunca. Siempre cifrada (sslmode=require): quien escuche la red no puede leer la BBDD."""
    host = servidor.host.strip()
    if host.lower() in _LOCALES and os.environ.get("HOST_LOCAL"):
        host = os.environ["HOST_LOCAL"] # Traducción de localhost.
    return replace(con, host=host, puerto=servidor.puerto, usuario=servidor.usuario,
                   contrasena=servidor.contrasena, bd_mantenimiento="postgres", sslmode="require")


def dumps() -> Path:
    """Directorio donde la API lee los dumps para descargarlos (los tests lo sustituyen)."""
    return directorio_dumps()


def dumps_servidor() -> str:
    """Directorio donde PostgreSQL escribe los dumps, ruta del servidor (los tests lo sustituyen)."""
    return directorio_dumps_servidor()


@app.get("/salud")
def salud() -> dict[str, str]:
    """Para saber si la API está levantada."""
    return {"estado": "ok"}


@app.post("/bbdd/ddl", response_model=RespuestaDdl)
def validar_ddl(peticion: PeticionDdl) -> RespuestaDdl:
    """Paso 1: pglast parsea el DDL. Paso 2.1: se leen sus FK y se ordenan las tablas con Kahn.
    Paso 2.2: se elige la FK de agrupación de cada tabla y se forman los árboles.
    Paso 2.3: se ordenan los árboles con Kahn para decidir cuál se carga primero.

    Los ciclos (entre tablas o entre árboles) no se resuelven: se devuelven como error.
    """
    respuesta, *_ = _analizar_ddl(peticion.ddl)
    return respuesta


@app.post("/bbdd/prototipo", response_model=RespuestaPrototipo)
def definir_prototipo(peticion: PeticionPrototipo) -> RespuestaPrototipo:
    """Paso 3: el usuario indica el número de filas de cada tabla y se devuelve una muestra.

    La API no guarda nada entre peticiones: el DDL se vuelve a analizar (pasos 1 y 2).
    """
    respuesta, resultado, dependencias, *_ = _analizar_ddl(peticion.ddl)
    if not respuesta.valido:
        return RespuestaPrototipo(valido=False, errores=respuesta.errores)
    prototipo = generar_prototipo(resultado.sentencias, dependencias, peticion.filas)
    return RespuestaPrototipo(
        valido=prototipo.valido,
        errores=_errores(prototipo.errores),
        tablas=[TablaPrototipoDto(
            tabla=t.tabla, filas=t.filas,
            columnas=[ColumnaPrototipoDto(nombre=c.nombre, tipo=c.tipo, origen=o) for c, o in zip(t.columnas, t.origenes)],
            muestra=t.muestra) for t in prototipo.tablas],
    )


@app.post("/bbdd/crear", response_model=RespuestaCreacion)
def crear(peticion: PeticionCreacion, con: Conexion = Depends(conexion)) -> RespuestaCreacion:
    """Paso 4: el usuario confirma y se revisa el nombre de la BBDD contra el servidor.
    Paso 5: CREATE DATABASE y CREATE TABLE en el orden de Kahn.

    Antes se vuelven a comprobar el DDL (pasos 1 y 2) y el prototipo (paso 3): la API no guarda nada.
    """
    respuesta, resultado, dependencias, *_ = _analizar_ddl(peticion.ddl)
    if not respuesta.valido:
        return RespuestaCreacion(valido=False, errores=respuesta.errores)
    prototipo = generar_prototipo(resultado.sentencias, dependencias, peticion.filas)
    if not prototipo.valido:
        return RespuestaCreacion(valido=False, errores=_errores(prototipo.errores))
    creacion = crear_bbdd(peticion.nombre, resultado.sentencias, dependencias, con)
    return RespuestaCreacion(
        valido=creacion.valido,
        errores=_errores(creacion.errores),
        bbdd=creacion.bbdd,
        esquemas=creacion.esquemas,
        tablas=[TablaCreadaDto(tabla=t.tabla, sentencia=t.sentencia) for t in creacion.tablas],
    )


@app.post("/bbdd/insertar", response_model=RespuestaInsercion)
def insertar(peticion: PeticionCreacion, con: Conexion = Depends(conexion)) -> RespuestaInsercion:
    """Paso 6: genera las tuplas siguiendo el diagrama (árbol a árbol y en profundidad) y las escribe
    tabla a tabla en el orden de Kahn en la BBDD creada en el paso 5.

    Recibe lo mismo que /bbdd/crear. Antes se vuelven a comprobar el DDL y el prototipo.
    """
    respuesta, resultado, dependencias, arboles, orden_carga = _analizar_ddl(peticion.ddl)
    if not respuesta.valido:
        return RespuestaInsercion(valido=False, errores=respuesta.errores)
    insercion = insertar_datos(peticion.nombre, resultado.sentencias, dependencias, arboles, orden_carga,
                               peticion.filas, con)
    return RespuestaInsercion(
        valido=insercion.valido,
        errores=_errores(insercion.errores),
        bbdd=insercion.bbdd,
        tablas=[TablaInsertadaDto(tabla=t.tabla, filas=t.filas) for t in insercion.tablas],
        segundos=insercion.segundos,
    )


# Progreso de una inserción en marcha (reloj de la carga en la WebApp).
class ProgresoInsercionDto(BaseModel):
    # «generando» (tuplas) o «escribiendo» (COPY tabla a tabla).
    fase: str
    # Tabla que se está escribiendo (None mientras se generan las tuplas).
    tabla: str | None = None
    # Filas hechas en la fase actual, de total (las filas de todas las tablas).
    hechas: int
    total: int


@app.get("/bbdd/insertar/progreso/{nombre}", response_model=ProgresoInsercionDto)
def progreso(nombre: str) -> ProgresoInsercionDto:
    """Paso 6: cómo va la inserción en marcha en «nombre». 404 si no hay ninguna (no ha empezado o ya ha
    terminado). Se puede consultar mientras dura POST /bbdd/insertar: FastAPI atiende cada petición en un hilo."""
    p = progreso_insercion(nombre)
    if p is None:
        raise HTTPException(404, f"No hay ninguna inserción en marcha en «{nombre}»")
    return ProgresoInsercionDto(fase=p.fase, tabla=p.tabla, hechas=p.hechas, total=p.total)


@app.post("/bbdd/analizar", response_model=RespuestaAnalisis)
def analizar(peticion: PeticionCreacion, con: Conexion = Depends(conexion)) -> RespuestaAnalisis:
    """Paso 7: ANALYZE de cada tabla en el orden de Kahn para cerrar la carga, de modo que el planificador
    tenga estadísticas reales de los datos insertados en el paso 6.

    Recibe lo mismo que /bbdd/insertar: el DDL da las tablas y las filas, las que debería tener cada una.
    """
    respuesta, _, dependencias, *_ = _analizar_ddl(peticion.ddl)
    if not respuesta.valido:
        return RespuestaAnalisis(valido=False, errores=respuesta.errores)
    analisis = analizar_bbdd(peticion.nombre, dependencias, peticion.filas, con)
    return RespuestaAnalisis(
        valido=analisis.valido,
        errores=_errores(analisis.errores),
        bbdd=analisis.bbdd,
        tablas=[TablaAnalizadaDto(tabla=t.tabla, filas=t.filas, estimadas_antes=t.estimadas_antes,
                                  estimadas=t.estimadas, paginas=t.paginas, columnas=t.columnas)
                for t in analisis.tablas],
        segundos=analisis.segundos,
    )


@app.post("/bbdd/exportar", response_model=RespuestaExportacion)
def exportar(peticion: PeticionCreacion, con: Conexion = Depends(conexion),
             directorio: str = Depends(dumps_servidor)) -> RespuestaExportacion:
    """Paso 8: respaldo con COPY (SELECT 1) TO PROGRAM 'pg_dump ... -F c' desde el servidor (8.1) y registro
    como BBDD objetivo en el repositorio (8.2). La carga debe estar cerrada (paso 7). Llega a Windows al
    descargarlo con GET /bbdd/dumps/{fichero}.

    Recibe lo mismo que /bbdd/analizar: el DDL y las filas se guardan en el registro.
    """
    respuesta, _, dependencias, *_ = _analizar_ddl(peticion.ddl)
    if not respuesta.valido:
        return RespuestaExportacion(valido=False, errores=respuesta.errores)
    exportacion = exportar_bbdd(peticion.nombre, peticion.ddl, dependencias, peticion.filas, con, directorio)
    return RespuestaExportacion(valido=exportacion.valido, errores=_errores(exportacion.errores),
                                bbdd=exportacion.bbdd, fichero=exportacion.fichero, bytes=exportacion.bytes,
                                registrada=exportacion.registrada, segundos=exportacion.segundos)


@app.get("/bbdd/registro", response_model=list[BbddRegistradaDto])
def registro(con: Conexion = Depends(conexion)) -> list[BbddRegistradaDto]:
    """Paso 8.2: BBDD objetivo registradas, la última primero (las podrá elegir el módulo 2)."""
    try:
        registradas = listar_registro(con)
    except psycopg.Error as e:
        raise HTTPException(503, f"No se ha podido leer el registro: {str(e).strip().splitlines()[-1]}") from e
    return [BbddRegistradaDto(servidor=r.servidor, nombre=r.nombre, tablas=r.tablas, total_filas=r.total_filas,
                              fichero=r.fichero, bytes=r.bytes, registrada=r.registrada, existe=r.existe)
            for r in registradas]


# Resultado de «Probar conexión» con el PostgreSQL de otro equipo.
class RespuestaServidor(BaseModel):
    valido: bool
    errores: list[ErrorDdlDto]
    # «host:puerto» con el que se ha conectado la API.
    servidor: str
    # Versión de PostgreSQL del servidor.
    version: str | None = None


@app.post("/bbdd/servidor/probar", response_model=RespuestaServidor)
def probar(servidor: ServidorDto, con: Conexion = Depends(conexion)) -> RespuestaServidor:
    """Paso 9: comprueba que la API llega al PostgreSQL de otro equipo y que el usuario puede crear BBDD."""
    prueba = probar_servidor(_destino(servidor, con))
    return RespuestaServidor(valido=prueba.valido, errores=_errores(prueba.errores), servidor=prueba.servidor,
                             version=prueba.version)


# Paso 9: restaurar la BBDD en el PostgreSQL de otro equipo.
class PeticionRestauracion(BaseModel):
    # BBDD exportada en el paso 8 y su respaldo (<bbdd>_<AAAAMMDD>_<HHMMSS>.dump).
    nombre: str = Field(max_length=63)
    fichero: str = Field(max_length=100)
    servidor: ServidorDto


class TablaRestauradaDto(BaseModel):
    tabla: str
    filas: int


class RespuestaRestauracion(BaseModel):
    valido: bool
    errores: list[ErrorDdlDto]
    bbdd: str | None = None
    # «host:puerto» del otro servidor y su versión de PostgreSQL.
    servidor: str | None = None
    version: str | None = None
    fichero: str | None = None
    # Filas de cada tabla tras el ANALYZE en el otro servidor.
    tablas: list[TablaRestauradaDto] = []
    segundos: float = 0.0


@app.post("/bbdd/restaurar", response_model=RespuestaRestauracion)
def restaurar(peticion: PeticionRestauracion, con: Conexion = Depends(conexion),
              directorio: Path = Depends(dumps)) -> RespuestaRestauracion:
    """Paso 9: pg_restore --create del respaldo del paso 8 en el PostgreSQL de otro equipo, ANALYZE y registro
    de la copia como BBDD objetivo de ese servidor."""
    # Errores relacionados con el fichero.
    if not FICHERO_DUMP.match(peticion.fichero) or not peticion.fichero.endswith(".dump"):
        return RespuestaRestauracion(valido=False, errores=[ErrorDdlDto(
            mensaje=f"«{peticion.fichero}» no es un respaldo del paso 8 (.dump)")])
    # Restauración de la BBDD.
    r = restaurar_bbdd(peticion.nombre, directorio / peticion.fichero, _destino(peticion.servidor, con), con)
    return RespuestaRestauracion(valido=r.valido, errores=_errores(r.errores), bbdd=r.bbdd, servidor=r.servidor,
                                 version=r.version, fichero=r.fichero,
                                 tablas=[TablaRestauradaDto(tabla=t.tabla, filas=t.filas) for t in r.tablas],
                                 segundos=r.segundos)


@app.get("/bbdd/dumps/{fichero}")
def descargar_dump(fichero: str, directorio: Path = Depends(dumps)) -> FileResponse:
    """Paso 8.1: descarga un dump (formato custom de pg_dump). Solo nombres de dump (nada de rutas)."""
    ruta = directorio / fichero # Dada por el directorio del docker-compose.yml
    if not FICHERO_DUMP.match(fichero) or not ruta.is_file():
        raise HTTPException(404, f"No existe el dump «{fichero}»")
    if not os.access(ruta, os.R_OK):
        raise HTTPException(500, f"La API no tiene permiso para leer el dump «{fichero}»")
    tipo = "application/sql" if fichero.endswith(".sql") else "application/octet-stream"
    return FileResponse(ruta, media_type=tipo, filename=fichero)


# --- Módulo 2: plano de consultas ---

# Formulario de la consulta
class PeticionConsulta(BaseModel):
    sql: str = Field(min_length=1, max_length=MAX_SQL)
    # Lo que el usuario dice que es: una consulta o un procedimiento.
    tipo: Literal["CONSULTA", "PROCEDIMIENTO"] = "CONSULTA"
    # BBDD objetivo del módulo 1. None: solo análisis estático.
    bbdd: str | None = Field(default=None, max_length=63)
    # Devolver el SQL formateado con pglast.
    formatear: bool = True
    # Hacer el análisis estático con pglast (parte 3).
    estatico: bool = True
    # Análisis dinámico (partes 5 y 6): EXPLAIN ANALYZE, que ejecuta la consulta y la deshace, o el plan genérico si
    # tiene parámetros. False: ningún plan, solo el análisis estático.
    analyze: bool = True
    # Parte 7.3: que la IA local (Ollama) redacte el análisis en segundo plano (tarea_ia en la respuesta).
    ia: bool = False


# Mala práctica estructural detectada por el análisis estático (parte 3).
class HallazgoDto(BaseModel):
    codigo: str
    # GRAVE, AVISO o INFO.
    gravedad: str
    mensaje: str
    recomendacion: str
    # Dónde está, si se sabe: línea, columna y la línea con «^» debajo.
    linea: int | None = None
    columna: int | None = None
    marca: str | None = None

# Parte 5. Un nodo del plan de ejecución (Seq Scan, Index Scan, Hash Join...).
class NodoPlanDto(BaseModel):
    # Profundidad en el árbol: 0 es la raíz.
    nivel: int
    tipo: str
    relacion: str | None = None
    indice: str | None = None
    coste_inicio: float
    coste_total: float
    filas: int
    ancho: int
    detalles: list[str] = []
    # Parte 6, solo con EXPLAIN ANALYZE: tiempo real (ms, por bucle)
    tiempo: float | None = None
    # Filas reales (por bucle)
    filas_reales: float | None = None
    # Bucles
    bucles: int | None = None
    # Bloques leídos de memoria y de disco
    bloques_memoria: int | None = None
    bloques_disco: int | None = None
    # Cuántas veces se equivoca la estimación de filas (≥ 1)
    desviacion: float | None = None


# Partes 5 y 6. Plan de ejecución obtenido con EXPLAIN.
class PlanDto(BaseModel):
    # GENERIC_PLAN (parte 5), ANALYZE o EXPLAIN (parte 6).
    modo: str
    # Parte 6: por qué se ha elegido este modo (casilla desmarcada, efectos que no se deshacen...).
    motivo: str | None = None
    # Parte 6, solo con ANALYZE: si se ha ejecutado en solo lectura.
    solo_lectura: bool | None = None
    # Tiempos de planificación y ejecución (ms).
    tiempo_planificacion: float | None = None
    tiempo_ejecucion: float | None = None
    # Parámetros de la consulta ($1, $2...).
    parametros: list[int] = []
    # Coste total estimado (el de la raíz).
    coste: float | None = None
    nodos: list[NodoPlanDto] = []
    # Si no se ha podido obtener: por qué y, si PostgreSQL lo indica, dónde (línea, columna y marca «^»).
    error: str | None = None
    linea: int | None = None
    columna: int | None = None
    marca: str | None = None


# Parte 7.1. Recomendación del motor de reglas, con la evidencia que la justifica.
class RecomendacionDto(BaseModel):
    codigo: str
    # GRAVE, AVISO o INFO.
    gravedad: str
    mensaje: str
    recomendacion: str
    # Datos del plan que lo prueban.
    evidencia: str | None = None
    # SQL propuesto (CREATE INDEX, ANALYZE...): solo se muestra, nunca se ejecuta.
    sql: str | None = None
    # pglast, EXPLAIN o pglast + EXPLAIN.
    origen: str
    # True: con datos reales (EXPLAIN ANALYZE); False: con estimaciones.
    confirmada: bool
    # Nodo del plan (posición en plan.nodos) al que se refiere, si es de un nodo.
    nodo: int | None = None
    # Códigos de los hallazgos estáticos (parte 3) que confirma.
    relacionados: list[str] = []


# --- Partes 7.2 y 7.3: IA local (Ollama) ---

# Cola de tareas de IA de la API (un worker: la GPU no genera dos respuestas a la vez).
_COLA = ColaTareas()


def ollama() -> ClienteOllama:
    """Cliente de Ollama (los tests lo sustituyen por uno con un Ollama falso)."""
    return ClienteOllama.desde_entorno()


def cola() -> ColaTareas:
    """Cola de tareas de IA (los tests la sustituyen)."""
    return _COLA


# ¿Se puede usar la IA?
class EstadoIaDto(BaseModel):
    disponible: bool
    modelo: str
    # Si el modelo está descargado en Ollama.
    descargado: bool = False
    # Dónde está cargado el modelo: GPU, CPU o repartido. None si no está cargado (se carga en la primera tarea).
    procesador: str | None = None
    error: str | None = None


# Tarea de IA y cómo va.
class TareaIaDto(BaseModel):
    # None si no se ha llegado a crear (Ollama no disponible).
    id: str | None = None
    # 7.3: «analisis» (redacción del análisis).
    tipo: str
    # pendiente, en_curso, hecha o error.
    estado: str
    # Tareas por delante en la cola (solo si está pendiente).
    posicion: int | None = None
    # Lo que lleva generado (también mientras está en curso). En «analisis»: modelo, procesador y las secciones
    # (legibilidad, plan, recomendaciones y opinión), cada una con su estado, su fuente y sus textos.
    resultado: dict | None = None
    error: str | None = None
    # Desde que se creó.
    segundos: float = 0


# Resultado del análisis.
class RespuestaConsulta(BaseModel):
    valido: bool
    errores: list[ErrorDdlDto]
    tipo: str
    bbdd: str | None = None
    # Versión de PostgreSQL del servidor de la BBDD objetivo.
    version: str | None = None
    # Parte 2. Error de sintaxis: su línea con «^» debajo de la posición.
    marca: str | None = None
    # Tipo de sentencia según pglast (SelectStmt, UpdateStmt...).
    sentencia: str | None = None
    # SQL formateado.
    formateado: str | None = None
    # Avisos que no impiden el análisis (por ejemplo, que no se haya podido formatear).
    avisos: list[str] = []
    # Parte 3. Huella de la forma de la consulta (igual aunque cambien los valores).
    fingerprint: str | None = None
    # Tablas que usa.
    tablas: list[str] = []
    # Malas prácticas, de más grave a menos. None si no se ha pedido el análisis estático.
    hallazgos: list[HallazgoDto] | None = None
    # Parte 4. ¿SELECT o DML? Categoría (DQL, DML, DDL, DCL, TCL o Utilidad).
    categoria: str | None = None
    # Si se hará EXPLAIN
    explain: bool = False
    # Por qué.
    motivo: str | None = None
    # Parte 5. Parámetros de la consulta ($1, $2...): con ellos se usa EXPLAIN (GENERIC_PLAN).
    parametros: list[int] = []
    # Plan de ejecución. None si no se ha hecho EXPLAIN (o la consulta no tiene parámetros: parte 6).
    plan: PlanDto | None = None
    # Parte 7.1. Recomendaciones del motor de reglas, de más grave a menos.
    recomendaciones: list[RecomendacionDto] = []
    # Parte 7.3. Tarea de IA que redacta el análisis (se consulta en GET /ia/tareas/{id}). None si no se ha pedido.
    tarea_ia: TareaIaDto | None = None
    # Procedimientos, funciones y bloques DO: sus sentencias, analizadas una a una. None si no es una rutina.
    rutina: RutinaDto | None = None


# Una sentencia del cuerpo de la rutina y su análisis (como consulta parametrizada, sin ejecutarla).
class SentenciaRutinaDto(BaseModel):
    # Línea en el SQL enviado (empieza en 1).
    linea: int | None = None
    # Tal como está en el cuerpo.
    sql: str
    # La que se analiza: con los valores de la llamada (WHERE id = 5) y las variables sin valor cambiadas por $1...
    analizada: str
    # variables[i] es la variable sin valor que se ha cambiado por $(i+1).
    variables: list[str] = []
    # Los valores de la llamada que se han puesto («p_id = 5»).
    valores: list[str] = []
    # Si se analiza con parámetros ($1...) por no tener sus valores: por qué. None si tiene todos sus valores.
    aviso: str | None = None
    # Su análisis: el mismo que el de una consulta (estático, plan, motor de reglas e IA si se pide).
    analisis: RespuestaConsulta


class RutinaDto(BaseModel):
    # PROCEDIMIENTO, FUNCION o DO.
    tipo: str
    nombre: str | None = None
    lenguaje: str
    sentencias: list[SentenciaRutinaDto] = []
    # Sentencias que no se han analizado por ser demasiadas.
    omitidas: int = 0
    # Por qué no se han sacado sus sentencias (otro lenguaje, sin cuerpo...).
    motivo: str | None = None


RespuestaConsulta.model_rebuild()


@app.post("/analisis", response_model=RespuestaConsulta)
def analizar_consulta(peticion: PeticionConsulta, con: Conexion = Depends(conexion),
                      cliente_ia: ClienteOllama = Depends(ollama),
                      tareas: ColaTareas = Depends(cola)) -> RespuestaConsulta:
    """Módulo 2. Parte 2: ¿parsea con pglast? Si no, error de sintaxis (y no se conecta con la BBDD); si sí, el
    SQL formateado. Parte 3: análisis estático (fingerprint, tablas y malas prácticas), sin tocar la BBDD.
    Parte 1: comprueba la BBDD objetivo (registrada en el módulo 1 y existente). Parte 4: ¿SELECT o DML? Si lo es
    y hay BBDD objetivo, se hará EXPLAIN; si no, solo análisis estático. Parte 5: si tiene parámetros ($1...),
    EXPLAIN (GENERIC_PLAN) en la BBDD objetivo, sin ejecutarla. Parte 6: sin parámetros, EXPLAIN (ANALYZE, BUFFERS),
    que la ejecuta y siempre la deshace (o solo EXPLAIN si tiene efectos que no se deshacen).
    Sin análisis dinámico (analyze=false), ningún plan: solo análisis estático.

    Parte 7.1: el motor de reglas cruza los hallazgos estáticos con el plan y devuelve las recomendaciones (sin
    conectarse a la BBDD ni cambiar nada: el usuario decide).

    Parte 7.3: si se pide (ia), crea la tarea de IA que redacta el análisis con estos hechos y devuelve su id sin
    esperarla. Los hechos no salen de la API: nadie puede pasarle a la IA otros distintos."""
    # Guion de una rutina (CREATE PROCEDURE/FUNCTION y sus llamadas): se analiza la definición con los valores que
    # le da la primera llamada.
    guion = separar(peticion.sql)
    if guion is not None and guion.error:
        return RespuestaConsulta(valido=False, errores=_errores([ErrorDdl(guion.error)]), tipo=peticion.tipo)
    if guion is not None:
        peticion = peticion.model_copy(update={"sql": guion.definicion})
    # Parseo de la petición
    parseo = parsear(peticion.sql, peticion.formatear)
    if not parseo.valido:
        return RespuestaConsulta(valido=False, errores=_errores(parseo.errores), tipo=peticion.tipo,
                                 marca=parseo.marca)
    # Análisis estático.
    estatico = analizar_estatico(peticion.sql, parseo.sentencia)
    # Hallazgos encontrados.
    hallazgos = [_hallazgo(peticion.sql, h) for h in estatico.hallazgos] if peticion.estatico else None
    # BBDD objetivo.
    destino = revisar_destino(peticion.bbdd, con)
    # ¿SELECT o DML? Con la BBDD comprobada: si no es válida, no hay dónde ejecutar EXPLAIN.
    clasificacion = clasificar(parseo.sentencia.stmt, destino.bbdd)
    # Sin análisis dinámico: ni EXPLAIN ANALYZE ni plan genérico, solo el análisis estático.
    if clasificacion.explain and not peticion.analyze:
        clasificacion = replace(clasificacion, explain=False,
                                motivo=f"{clasificacion.categoria}: «Análisis dinámico (EXPLAIN)» está desmarcado: "
                                       "solo análisis estático")
    # Aviso si el tipo elegido (consulta o procedimiento) no coincide con la sentencia.
    aviso = aviso_tipo(parseo.sentencia.stmt, peticion.tipo)
    # Se añade el aviso de error de tipo.
    avisos = parseo.avisos + ([aviso] if aviso else [])
    # Parte 5. ¿Tiene parámetros ($1...)? Si se hace EXPLAIN, plan genérico sin ejecutar la consulta.
    numeros = parametros(parseo.sentencia.stmt)
    obtenido = None
    if clasificacion.explain and numeros:
        obtenido = plan_generico(peticion.sql, numeros, destino.bbdd, destino.version, con)
    # Parte 6. Sin parámetros, tiene sus valores: EXPLAIN (ANALYZE, BUFFERS), que la ejecuta y la deshace (o solo
    # EXPLAIN si tiene efectos que el ROLLBACK no deshace).
    elif clasificacion.explain:
        obtenido = plan_real(peticion.sql, parseo.sentencia.stmt, clasificacion.categoria, destino.bbdd, con)
    plan = _plan(peticion.sql, obtenido) if obtenido else None
    # Parte 7.1. Motor de reglas: plan + parámetros + hallazgos estáticos (si se ha pedido el análisis estático).
    reglas = recomendar(obtenido, numeros, clasificacion.categoria,
                        estatico.hallazgos if peticion.estatico else None) if destino.valido else []
    recomendaciones = [RecomendacionDto(**vars(r)) for r in reglas]
    # Procedimientos, funciones y DO: cada sentencia de su cuerpo se analiza como una consulta, con los valores que
    # le da la llamada (guion); las que no los tienen, con parámetros ($1...).
    valores = (valores_llamada(guion, parseo.sentencia.stmt)
               if guion is not None and isinstance(parseo.sentencia.stmt, ast.CreateFunctionStmt) else {})
    rutina_ = rutina(peticion.sql, parseo.sentencia.stmt, valores) if destino.valido else None
    motivo = clasificacion.motivo
    if rutina_ is not None and rutina_.sentencias:
        n = len(rutina_.sentencias)
        cuales = ("se analiza su única sentencia como una consulta" if n == 1 else
                  f"se analizan las {n} sentencias de su cuerpo una a una como consultas")
        motivo = (f"{clasificacion.categoria}: {type(parseo.sentencia.stmt).__name__} no tiene plan de ejecución; "
                  f"{cuales}")
    # Parte 7.3. La IA redacta en segundo plano: el análisis se devuelve ya. En una rutina, la de cada sentencia.
    # Parte 7.4: con la BBDD objetivo y la conexión, para verificar la reescritura.
    tarea_ia = _tarea_ia(Hechos(sql=peticion.sql, hallazgos=estatico.hallazgos if peticion.estatico else None,
                                plan=obtenido, recomendaciones=reglas, bbdd=destino.bbdd, conexion=con),
                         cliente_ia, tareas) \
        if peticion.ia and destino.valido and not (rutina_ is not None and rutina_.sentencias) else None
    # Resultado del análisis.
    return RespuestaConsulta(valido=destino.valido, errores=_errores(destino.errores), tipo=peticion.tipo,
                             bbdd=destino.bbdd, version=destino.version, sentencia=parseo.tipo,
                             formateado=parseo.formateado, avisos=avisos, fingerprint=estatico.fingerprint,
                             tablas=estatico.tablas, hallazgos=hallazgos, categoria=clasificacion.categoria,
                             explain=clasificacion.explain, motivo=motivo, parametros=numeros,
                             plan=plan, recomendaciones=recomendaciones, tarea_ia=tarea_ia,
                             rutina=_rutina(rutina_, peticion, con, cliente_ia, tareas, bool(valores))
                             if rutina_ is not None else None)


def _rutina(r: Rutina, peticion: PeticionConsulta, con: Conexion, cliente_ia: ClienteOllama, tareas: ColaTareas,
            con_valores: bool) -> RutinaDto:
    """Analiza cada sentencia de la rutina igual que una consulta, con las mismas opciones (estático, EXPLAIN ANALYZE
    si se permite, motor de reglas e IA si se pide). Con los valores de la llamada es una consulta normal; si le
    falta alguno, se analiza con parámetros ($1...) y plan genérico, y se avisa de por qué."""
    sentencias = []
    for s in r.sentencias:
        sub = peticion.model_copy(update={"sql": s.analizada, "tipo": "CONSULTA"})
        aviso = None
        if s.variables:
            cuales = ", ".join(f"${i} = {v}" for i, v in enumerate(s.variables, 1))
            aviso = (f"No hay ninguna llamada (CALL) que dé valores a sus parámetros: se analiza como consulta "
                     f"parametrizada ({cuales}), con su plan genérico y sin ejecutarla." if not con_valores else
                     f"La llamada no da valor a {', '.join(s.variables)} (variable de la rutina, argumento que no "
                     f"es constante o parámetro que la rutina modifica): se analiza como consulta parametrizada "
                     f"({cuales}), con su plan genérico y sin ejecutarla.")
        sentencias.append(SentenciaRutinaDto(linea=s.linea, sql=s.sql, analizada=s.analizada, variables=s.variables,
                                             valores=s.valores, aviso=aviso,
                                             # Se usa el analizar_consulta de las consultas normales.
                                             analisis=analizar_consulta(sub, con, cliente_ia, tareas)))
    return RutinaDto(tipo=r.tipo, nombre=r.nombre, lenguaje=r.lenguaje, sentencias=sentencias, omitidas=r.omitidas,
                     motivo=r.motivo)


def _plan(sql: str, p) -> PlanDto:
    """Plan de las partes 5 y 6 para la respuesta, con la línea, la columna y la marca del error si se conoce."""
    linea = columna = marca = None
    # Existe error y se conoce su ubicación.
    if p.posicion is not None:
        linea, columna = linea_columna(sql, p.posicion)
        marca = marca_error(sql, p.posicion)
    return PlanDto(modo=p.modo, motivo=p.motivo, solo_lectura=p.solo_lectura,
                   tiempo_planificacion=p.tiempo_planificacion, tiempo_ejecucion=p.tiempo_ejecucion,
                   parametros=p.parametros, coste=p.coste,
                   nodos=[NodoPlanDto(**vars(n), desviacion=n.desviacion) for n in p.nodos], error=p.error,
                   linea=linea, columna=columna, marca=marca)


def _hallazgo(sql: str, h) -> HallazgoDto:
    """Hallazgo con su línea, columna y marca si se conoce la posición."""
    # No se sabe dónde está la mala práctica.
    if h.posicion is None:
        return HallazgoDto(codigo=h.codigo, gravedad=h.gravedad, mensaje=h.mensaje, recomendacion=h.recomendacion)
    # Se sabe dónde está la mala práctica.
    linea, columna = linea_columna(sql, h.posicion)
    return HallazgoDto(codigo=h.codigo, gravedad=h.gravedad, mensaje=h.mensaje, recomendacion=h.recomendacion,
                       linea=linea, columna=columna, marca=marca_error(sql, h.posicion))


def _analizar_ddl(ddl: str):
    """Pasos 1 y 2. Devuelve la respuesta y, si el DDL es válido, el parseo, las dependencias, los árboles y su
    orden de carga (si no, None)."""
    # Validamos el DDL
    resultado = parsear_ddl(ddl)
    if not resultado.valido:
        return RespuestaDdl(valido=False, tablas=resultado.tablas, errores=_errores(resultado.errores)), None, None, None, None

    # Comprobamos que las dependencias sean correctas (FK a tablas definidas y sin ciclos).
    dependencias = analizar_dependencias(resultado.sentencias, ddl)
    if not dependencias.valido:
        return RespuestaDdl(valido=False, tablas=resultado.tablas, errores=_errores(dependencias.errores),
                            claves_foraneas=_fks(dependencias.claves_foraneas)), None, None, None, None

    # Formamos los árboles y ordenamos cómo debe ser su carga (sin ciclos entre árboles).
    arboles = formar_arboles(dependencias)
    orden_carga = ordenar_arboles(dependencias, arboles, ddl)
    respuesta = RespuestaDdl(
        valido=orden_carga.valido,
        tablas=resultado.tablas,
        errores=_errores(orden_carga.errores),
        claves_foraneas=_fks(dependencias.claves_foraneas),
        orden=[TablaOrdenadaDto(tabla=o.tabla, nivel=o.nivel) for o in dependencias.orden],
        arboles=_arboles(arboles),
        orden_carga=[ArbolOrdenadoDto(raiz=a.raiz, nivel=a.nivel, depende_de=a.depende_de,
                                      referencias=_fks(a.referencias)) for a in orden_carga.orden],
    )
    return respuesta, resultado, dependencias, arboles, orden_carga

# Conversión de objetos internos en en listas de DTOs.

def _arboles(arboles) -> list[ArbolDto]:
    return [ArbolDto(raiz=a.raiz, nodos=[
        NodoArbolDto(tabla=n.tabla, padre=n.padre, nivel=n.nivel,
                     fk_agrupacion=_fks([n.fk_agrupacion])[0] if n.fk_agrupacion else None) # Si el nodo es la raíz --> None.
        for n in a.nodos]) for a in arboles]


def _fks(fks) -> list[ClaveForaneaDto]:
    return [ClaveForaneaDto(tabla=fk.tabla, columnas=list(fk.columnas), tabla_padre=fk.tabla_padre,
                            columnas_padre=list(fk.columnas_padre)) for fk in fks]


# --- Módulo 3: logs JPA/Hibernate ---

# Máximo del texto del log: el tamaño máximo del fichero que admite la WebApp (20 MB).
MAX_LOG = 20 * 1024 * 1024


class PeticionLog(BaseModel):
    texto: str = Field(max_length=MAX_LOG)


# Punto 3.2. Una consulta encontrada en el log.
class ConsultaLogDto(BaseModel):
    # Línea del log donde está «Hibernate:».
    linea: int
    # Tal como está en el log (con «?»).
    sql: str
    # La que se analizará: con los valores del log o con $1, $2... en lugar de «?».
    analizable: str
    # Valores del log como literales SQL; vacía si el log no los trae todos.
    valores: list[str]
    # Número de «?».
    parametros: int

# Resultado completo de la extracción.
class ExtraccionLogDto(BaseModel):
    # Lista de consultas (máximo de MAX_CONSULTAS).
    consultas: list[ConsultaLogDto]
    # Consultas encontradas; si pasa de las devueltas, el resto no se ha devuelto (límite de consultas).
    total: int


@app.post("/logs/extraer", response_model=ExtraccionLogDto)
def extraer_log(peticion: PeticionLog) -> ExtraccionLogDto:
    """Módulo 3, punto 3.2: las consultas de las entradas «Hibernate:» del log, con su línea. Los «?» se cambian por
    los valores del log si los trae todos o, si no, por $1, $2... No toca ninguna BBDD."""
    extraccion = extraer(peticion.texto)
    return ExtraccionLogDto(total=extraccion.total, consultas=[
        ConsultaLogDto(linea=c.linea, sql=c.sql, analizable=c.analizable, valores=list(c.valores),
                       parametros=c.parametros) for c in extraccion.consultas])


# Punto 3.3. El log y con qué se analizan sus consultas (como en el módulo 2, sin IA).
class PeticionAnalisisLog(PeticionLog):
    # BBDD objetivo del módulo 1. None: solo análisis estático.
    bbdd: str | None = Field(default=None, max_length=63)
    estatico: bool = True
    analyze: bool = True


# Una consulta distinta del log y su análisis.
class GrupoLogDto(BaseModel):
    # Fingerprint de pglast; None si no parsea.
    fingerprint: str | None = None
    # Veces que aparece en el log y en qué líneas.
    veces: int
    lineas: list[int]
    # La que se ha analizado (con los valores del log si los trae alguna de sus repeticiones).
    consulta: ConsultaLogDto
    # El análisis del módulo 2.
    analisis: RespuestaConsulta


class AnalisisLogDto(BaseModel):
    # Consultas encontradas en el log (punto 3.2).
    total: int
    # Consultas distintas; si pasa de las analizadas, el resto no se ha analizado (límite de grupos).
    distintas: int
    grupos: list[GrupoLogDto]


@app.post("/logs/analizar", response_model=AnalisisLogDto)
def analizar_log(peticion: PeticionAnalisisLog, con: Conexion = Depends(conexion),
                 cliente_ia: ClienteOllama = Depends(ollama),
                 tareas: ColaTareas = Depends(cola)) -> AnalisisLogDto:
    """Módulo 3, punto 3.3: busca las consultas del log (3.2), las agrupa por fingerprint y analiza una de cada grupo
    con el analizar_consulta del módulo 2 (estático, plan y motor de reglas; sin IA). Como máximo MAX_GRUPOS."""
    extraccion = extraer(peticion.texto) # Extracción de las consultas.
    grupos = agrupar(extraccion.consultas) # Agrupación por fingerprint.
    resultado = []
    for g in grupos[:MAX_GRUPOS]: # Máximo de consultas distintas (distinto fingerprint).
        c = g.representante
        # Formulario de la consulta
        sub = PeticionConsulta(sql=c.analizable, bbdd=peticion.bbdd, estatico=peticion.estatico,
                               analyze=peticion.analyze, ia=False)
        # Grupos de las consultas con el mismo fingerprint.
        resultado.append(GrupoLogDto(
            fingerprint=g.fingerprint, veces=g.veces, lineas=g.lineas,
            consulta=ConsultaLogDto(linea=c.linea, sql=c.sql, analizable=c.analizable, valores=list(c.valores),
                                    parametros=c.parametros),
            analisis=analizar_consulta(sub, con, cliente_ia, tareas)))
    # DTO de las consultas para realizar el análisis.
    return AnalisisLogDto(total=extraccion.total, distintas=len(grupos), grupos=resultado)


def _errores(errores) -> list[ErrorDdlDto]:
    return [ErrorDdlDto(mensaje=e.mensaje, linea=e.linea, columna=e.columna) for e in errores]


@app.get("/ia/estado", response_model=EstadoIaDto)
def estado_ia(cliente: ClienteOllama = Depends(ollama)) -> EstadoIaDto:
    """Parte 7.2. ¿Está Ollama arrancado y tiene el modelo? Nunca falla: si no, disponible=False y el motivo."""
    return EstadoIaDto(**vars(cliente.estado()))


@app.get("/ia/tareas/{id}", response_model=TareaIaDto)
def consultar_tarea_ia(id: str, tareas: ColaTareas = Depends(cola)) -> TareaIaDto:
    """Partes 7.2 y 7.3. Cómo va la tarea y lo que lleva redactado. 404 si no existe o ha caducado (se olvida unos
    minutos después de terminar). Las tareas solo se crean desde POST /analisis (con los hechos del análisis)."""
    tarea = tareas.consultar(id)
    if tarea is None:
        raise HTTPException(404, "No existe la tarea de IA (o ha caducado)")
    return _tarea(tarea)


def _tarea_ia(hechos: Hechos, cliente: ClienteOllama, tareas: ColaTareas) -> TareaIaDto:
    """Parte 7.3. Encola la redacción del análisis. Si Ollama no está disponible, no se crea: error con el motivo."""
    estado = cliente.estado()
    if not estado.disponible:
        return TareaIaDto(tipo="analisis", estado="error", error=estado.error)
    return _tarea(tareas.crear("analisis", lambda avance: redactar(cliente, hechos, avance)))


def _tarea(t: Tarea) -> TareaIaDto:
    return TareaIaDto(id=t.id, tipo=t.tipo, estado=t.estado, posicion=t.posicion, resultado=t.resultado,
                      error=t.error, segundos=t.segundos)
