"""Parte 7.2. Cliente de Ollama: el modelo de lenguaje local que redacta (7.3) y reescribe SQL (7.4).

Ollama no descubre nada: recibe hechos ya obtenidos (pglast, EXPLAIN, motor de reglas) y los redacta. Solo la API
habla con Ollama (la WebApp nunca), igual que con PostgreSQL. Si Ollama no está arrancado, no tiene el modelo o
tarda demasiado, se lanza IaNoDisponible y el resto del análisis sigue funcionando.

Se usa la API REST de Ollama (https://github.com/ollama/ollama/blob/main/docs/api.md) con httpx:
- GET /api/tags: modelos descargados.
- GET /api/ps: modelos cargados en memoria y cuánto de cada uno está en la GPU.
- POST /api/chat con «format» (esquema JSON): la respuesta es JSON que cumple el esquema, no texto libre.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass

import httpx

# Modelo por defecto: cabe entero en 4 GB de VRAM (~2 GB) y está entrenado con código y SQL.
MODELO = "qwen2.5-coder:3b"
# Dirección por defecto de Ollama en local.
URL = "http://127.0.0.1:11434"
# Segundos máximos de una generación. La primera tarda más: el modelo se carga en la GPU.
TIMEOUT = 120.0
# Segundos para conectar con Ollama: si no está arrancado, se sabe enseguida.
TIMEOUT_CONEXION = 2.0
# Cuánto tiempo sigue el modelo cargado en la GPU tras la última petición (las siguientes no esperan a cargarlo).
MANTENER = "10m"
# Parte 7.3: tokens de contexto (instrucciones + hechos + respuesta). Los 4096 por defecto se quedan cortos con un plan
# grande; 8192 ocupa unos 300 MB más de VRAM (el modelo sigue cabiendo entero en 4 GB).
CONTEXTO = 8192


class IaNoDisponible(Exception):
    """Ollama no está arrancado, no tiene el modelo, tarda demasiado o devuelve algo que no se entiende."""


class RespuestaInvalida(IaNoDisponible):
    """Parte 7.3. Ollama sí responde, pero lo que ha escrito el modelo no sirve (no es el JSON pedido o no cuadra con
    los hechos). A diferencia de IaNoDisponible, tiene sentido seguir con las demás secciones."""


# "Foto" del estado de la IA.
@dataclass(frozen=True)
class EstadoIa:
    # Si se puede usar: Ollama responde y tiene el modelo descargado.
    disponible: bool
    # Nombre del modelo configurado.
    modelo: str
    # Si el modelo está descargado (False: falta «ollama pull»).
    descargado: bool = False
    # Dónde está cargado el modelo ahora: «GPU», «CPU» o «GPU 60 % / CPU 40 %». None si no está cargado.
    procesador: str | None = None
    # Por qué no está disponible.
    error: str | None = None


# Guarda la configuración de Ollama.
@dataclass(frozen=True)
class ClienteOllama:
    url: str = URL
    modelo: str = MODELO
    timeout: float = TIMEOUT
    # Para los tests: un transporte falso (httpx.MockTransport) en vez de la red para no tocarla.
    transporte: httpx.BaseTransport | None = None

    @classmethod
    def desde_entorno(cls) -> ClienteOllama:
        """Crea el cliente a partir de las variables de entorno que define docker-compose.yml.
        Si no existieran, se usarían los valores por defecto."""
        return cls(url=os.environ.get("OLLAMA_URL", URL).rstrip("/"),
                   modelo=os.environ.get("OLLAMA_MODELO", MODELO),
                   timeout=float(os.environ.get("OLLAMA_TIMEOUT", TIMEOUT)))

    def _http(self, timeout: float) -> httpx.Client:
        """Crea un httpx.Client ya configurado con la URL y el transporte base y los dos tiempos de espera (operación y conexión)."""
        return httpx.Client(base_url=self.url, transport=self.transporte,
                            timeout=httpx.Timeout(timeout, connect=TIMEOUT_CONEXION))
    # Nota: _http siempre se ejecutará con 'with' para que la conexión se cierre siempre.

    def _get(self, ruta: str) -> dict:
        """GET a Ollama (consultas rápidas: modelos descargados o cargados)."""
        try:
            # Petición GET de 10 s como máximo y devuelve el JSON.
            with self._http(10.0) as http:
                r = http.get(ruta)
                r.raise_for_status()
                return r.json()
        # Error de red o JSON inválido --> IaNoDisponible.
        except (httpx.HTTPError, ValueError) as e:
            raise IaNoDisponible(f"Ollama no responde en {self.url}: {_motivo(e)}") from e

    def _es_el_modelo(self, nombre: str) -> bool:
        """Modelo sin etiqueta: «llama3.2» es «llama3.2:latest» en Ollama."""
        return nombre == self.modelo or (":" not in self.modelo and nombre == f"{self.modelo}:latest")

    def procesador(self) -> str | None:
        """Dónde está cargado el modelo (GPU, CPU o repartido). None si no está cargado."""
        # Busca en los modelos cargados en memoria.
        for m in self._get("/api/ps").get("models", []):
            # Encuentra mi modelo
            if self._es_el_modelo(m.get("name", "")):
                # Compara el tamaño total del modelo con la parte que ocupa en VRAM.
                return _procesador(m.get("size", 0), m.get("size_vram", 0))
        return None # El modelo no está cargado.

    def estado(self) -> EstadoIa:
        """¿Está Ollama arrancado y tiene el modelo? Nunca lanza excepción: si no, disponible=False y el motivo."""
        try:
            # Se piden los modelos descargados.
            modelos = [m.get("name", "") for m in self._get("/api/tags").get("models", [])]
        # Si falla --> disponible = False.
        except IaNoDisponible as e:
            return EstadoIa(disponible=False, modelo=self.modelo, error=str(e))
        # Si Ollama responde, pero el modelo no está en la lista --> disponible = False y se indica cómo descargarlo.
        if not any(self._es_el_modelo(m) for m in modelos):
            return EstadoIa(disponible=False, modelo=self.modelo,
                            error=f"Ollama está arrancado, pero no tiene el modelo «{self.modelo}»: "
                                  f"descárgalo con «docker compose up -d ollama-modelo»")
        try:
            # Todo va bien --> se busca al procesador (GPU, CPU o ambos).
            procesador = self.procesador()
        # Es información secundaria, por lo que un fallo en lugar de dar error solo devuelve None en el procesador.
        except IaNoDisponible:
            procesador = None
        return EstadoIa(disponible=True, modelo=self.modelo, descargado=True, procesador=procesador)

    def generar(self, mensajes: list[dict[str, str]], esquema: dict) -> dict:
        """Pide al modelo una respuesta JSON que cumpla «esquema» (JSON Schema). «mensajes»: [{"role": "system"|"user",
        "content": ...}]. Temperatura 0: con los mismos hechos, el mismo texto (todo lo reproducible que permite un
        modelo). Lanza IaNoDisponible si Ollama falla, tarda más de «timeout» o la respuesta no es el JSON pedido."""
        # Cuerpo de la petición:
        # Nota: con "stream": False --> La respuesta llega entera, no por trozos.
        cuerpo = {"model": self.modelo, "messages": mensajes, "stream": False, "format": esquema, 
                  "options": {"temperature": 0, "num_ctx": CONTEXTO}, "keep_alive": MANTENER}
        try:
            with self._http(self.timeout) as http:
                r = http.post("/api/chat", json=cuerpo)
                # Modelo no existe en Ollama.
                if r.status_code == 404:
                    raise IaNoDisponible(f"Ollama no tiene el modelo «{self.modelo}»")
                r.raise_for_status()
                contenido = r.json()["message"]["content"]
        # Ha tardado más de 120s en responder.
        except httpx.TimeoutException as e:
            raise IaNoDisponible(f"Ollama ha tardado más de {self.timeout:g} s en responder") from e
        # Error genérico.
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
            raise IaNoDisponible(f"Ollama no ha podido responder: {_motivo(e)}") from e
        try:
            respuesta = json.loads(contenido)
        # JSON no válido.
        except ValueError as e:
            raise RespuestaInvalida("El modelo no ha devuelto JSON válido") from e
        # Ollama ya obliga al esquema; se comprueba igualmente que estén los campos obligatorios (segunda red de seguridad).
        faltan = [c for c in esquema.get("required", []) if not isinstance(respuesta, dict) or c not in respuesta]
        if faltan:
            raise RespuestaInvalida(f"Al JSON del modelo le faltan campos: {', '.join(faltan)}")
        return respuesta


def _procesador(total: int, vram: int) -> str:
    """«GPU», «CPU» o el reparto, como «ollama ps»."""
    # Todo el modelo en VRAM
    if total <= 0 or vram >= total:
        return "GPU"
    # Nada del modelo en VRAM
    if vram <= 0:
        return "CPU"
    # Parte en VRAM, parte no. --> Media en cada sitio.
    gpu = round(100 * vram / total)
    return f"GPU {gpu} % / CPU {100 - gpu} %"


def _motivo(e: Exception) -> str:
    """Motivo legible de un error de httpx."""
    # Error de conexión
    if isinstance(e, httpx.ConnectError):
        return "no se puede conectar (¿está arrancado? docker compose up -d ollama)"
    if isinstance(e, httpx.TimeoutException):
        return "no responde a tiempo"
    # Error HTTP.
    if isinstance(e, httpx.HTTPStatusError):
        return f"HTTP {e.response.status_code}"
    return str(e) or type(e).__name__
