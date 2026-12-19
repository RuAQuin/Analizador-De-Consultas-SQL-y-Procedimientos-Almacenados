"""Parte 7.2. Tareas asíncronas: el primer worker del proyecto.

El esquema funcional prevé workers asíncronos para las tareas largas. Una respuesta del modelo tarda de segundos a
un minuto, así que no se espera en la petición del análisis: se crea una tarea (POST /ia/tareas devuelve su id al
momento), la hace un hilo aparte y la WebApp pregunta cómo va (GET /ia/tareas/{id}) hasta que termina.

Parte 7.3: el trabajo recibe la función «avance» para publicar un resultado parcial mientras sigue en curso (cada
sección redactada se ve en la WebApp sin esperar a las demás).

Un solo hilo: la GPU (4 GB) no puede generar dos respuestas a la vez; las demás esperan en la cola por orden.
Las tareas se guardan en memoria (la API no persiste los análisis) y se olvidan CADUCIDAD segundos después de
terminar. Para una aplicación local no hacen falta colas externas (Celery, Redis...).
"""

from __future__ import annotations

import copy
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor # Para generar hilos.
from dataclasses import dataclass, field
from typing import Any, Callable

# Un trabajo recibe «avance» (publica un resultado parcial) y devuelve el resultado final.
Avance = Callable[[dict[str, Any]], None]
Trabajo = Callable[[Avance], dict[str, Any]]

from .ollama import IaNoDisponible

# Segundos que se guarda una tarea terminada (tiempo para que la WebApp recoja el resultado).
CADUCIDAD = 600
# Tareas que pueden esperar en la cola a la vez; más, se rechazan.
MAX_EN_COLA = 10

# Los cuatro estados posibles.
PENDIENTE = "pendiente"
EN_CURSO = "en_curso"
HECHA = "hecha"
ERROR = "error"

# Representa una tarea y su estado. Solo guarda datos, sin lógica.
@dataclass
class Tarea:
    # Identificador único (uuid).
    id: str
    # Qué clase de trabajo es.
    tipo: str
    # pendiente → en_curso → hecha o error.
    estado: str = PENDIENTE
    # Diccionario que devuelve el trabajo si sale bien (parte 7.3: también el parcial mientras está en curso).
    resultado: dict[str, Any] | None = None
    # Mensaje de error si sale mal.
    error: str | None = None
    # Tareas por delante en la cola (solo si está pendiente).
    posicion: int | None = None
    # Momento de creación (tiempo).
    creada: float = field(default_factory=time.monotonic)
    # Cuándo empezó.
    empezada: float | None = None
    # Cuándo acabó.
    terminada: float | None = None

    @property
    def segundos(self) -> float:
        """Lo que lleva (o lo que ha tardado) desde que se creó."""
        return round((self.terminada or time.monotonic()) - self.creada, 1)


class ColaTareas:
    """Cola de tareas de IA con un worker. Cada tarea es una función que recibe «avance» y devuelve un dict."""

    def __init__(self, hilos: int = 1, caducidad: float = CADUCIDAD, max_en_cola: int = MAX_EN_COLA):
        self._ejecutor = ThreadPoolExecutor(max_workers=hilos, thread_name_prefix="ia") # Hilo de la IA (solo 1).
        self._tareas: dict[str, Tarea] = {} # Diccionario {id, Tarea}.
        self._orden: list[str] = [] # Ids pendientes, por orden de llegada. Sirve para calcular la posición en la cola.
        self._cerrojo = threading.Lock() # Lock para que dos hilos no modifiquen o lean los mismos datos a la vez.
        self._caducidad = caducidad # Límite configurable.
        self._max = max_en_cola # Límite configurable.

    def crear(self, tipo: str, trabajo: Trabajo) -> Tarea:
        """Encola el trabajo y devuelve la tarea (pendiente) al momento. Si la cola está llena, la tarea nace con
        error (no se encola)."""
        # Creación de la Tarea con un ID nuevo.
        tarea = Tarea(id=uuid.uuid4().hex, tipo=tipo)
        # Con el cerrojo.
        with self._cerrojo:
            self._limpiar() # Limpiamos tareas caducadas.
            self._tareas[tarea.id] = tarea # Registro de la tarea.
            # Si hay demasiadas tareas encoladas --> Error y se devuelve sin encolar.
            if len(self._orden) >= self._max:
                tarea.estado, tarea.error, tarea.terminada = ERROR, "Hay demasiadas tareas de IA esperando: " \
                    "inténtalo dentro de un rato", time.monotonic()
                return tarea
            # Si hay sitio en la cola, la añade al final.
            self._orden.append(tarea.id)
        # Fuera del cerrojo, devuelve el trabajo al ejecutor.
        self._ejecutor.submit(self._ejecutar, tarea, trabajo)
        return tarea # Devuelve la tarea al instante, todavía pendiente.

    def consultar(self, id: str) -> Tarea | None:
        """La tarea (con su posición en la cola si espera). None si no existe o ya ha caducado."""
        # Con el cerrojo.
        with self._cerrojo:
            self._limpiar() # Limpiamos tareas caducadas.
            tarea = self._tareas.get(id) # Buscamos la tarea.
            # Si la tarea está pendiente --> Calculamos su posición en la cola. Un 0 significa que es la siguiente.
            if tarea is not None and tarea.estado == PENDIENTE:
                tarea.posicion = self._orden.index(id) if id in self._orden else 0
            return tarea # Devuelve la tarea, o None si no existe o ya caducó (se traducirá a un 404).

    def _ejecutar(self, tarea: Tarea, trabajo: Trabajo) -> None:
        """Lo que ejecuta el hilo Worker para cada tarea."""
        # Con el cerrojo.
        with self._cerrojo:
            # Sacamos la tarea del orden y la ponemos en curso.
            if tarea.id in self._orden:
                self._orden.remove(tarea.id)
            tarea.estado, tarea.posicion, tarea.empezada = EN_CURSO, None, time.monotonic()
        def avance(parcial: dict[str, Any]) -> None:
            """Publica el resultado parcial (una copia: el trabajo lo sigue cambiando mientras la API lo lee)."""
            with self._cerrojo:
                tarea.resultado = copy.deepcopy(parcial)

        # Sin el cerrojo, ejecuta trabajo(avance).
        try:
            resultado, error = trabajo(avance), None
        # Error de IaNoDisponible (previsto)
        except IaNoDisponible as e:
            resultado, error = None, str(e)
        except Exception as e: # Un fallo inesperado no debe dejar la tarea «en curso» para siempre.
            resultado, error = None, f"Error inesperado en la tarea de IA: {e}"
        # Con el cerrojo cogido de nuevo:
        with self._cerrojo:
            # Se guarda el resultado y el error (si falla, se conserva el último parcial publicado).
            tarea.resultado, tarea.error = resultado if resultado is not None else tarea.resultado, error
            tarea.estado = ERROR if error else HECHA # Estado en ERROR o HECHA según el resultado.
            tarea.terminada = time.monotonic() # Tiempo en el que ha terminado.

    def _limpiar(self) -> None:
        """Olvida (borra) las tareas terminadas hace más de «caducidad» segundos (con el cerrojo cogido)."""
        ahora = time.monotonic()
        for id in [i for i, t in self._tareas.items() if t.terminada and ahora - t.terminada > self._caducidad]:
            del self._tareas[id]
