"""Parte 7.2: Ollama en el proyecto (cliente, cola de tareas y endpoints /ia).

Casi todos los tests usan un Ollama falso (httpx.MockTransport): no hace falta Ollama ni GPU. Los últimos usan el
Ollama de verdad (docker compose up -d ollama ollama-modelo) y se saltan si no está arrancado o no tiene el modelo.
"""

import json
import threading
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from sqlanalyzer_api.app import app, cola, ollama
from sqlanalyzer_api.ia import ClienteOllama, ColaTareas, IaNoDisponible, resumir
from sqlanalyzer_api.ia.ollama import _procesador

MODELO = "qwen2.5-coder:3b"


def falso(chat=None, modelos=(MODELO,), cargado=(2000, 2000), peticiones=None):
    """Ollama falso. «chat»: contenido (str) que devuelve /api/chat, o una excepción que lanza. «cargado»: (size,
    size_vram) del modelo en /api/ps, o None si no está cargado. «peticiones»: lista donde se guardan las de /api/chat."""
    def responder(peticion: httpx.Request) -> httpx.Response:
        if peticion.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": m} for m in modelos]})
        if peticion.url.path == "/api/ps":
            m = [] if cargado is None else [{"name": MODELO, "size": cargado[0], "size_vram": cargado[1]}]
            return httpx.Response(200, json={"models": m})
        if peticion.url.path == "/api/chat":
            if peticiones is not None:
                peticiones.append(json.loads(peticion.content))
            if isinstance(chat, Exception):
                raise chat
            return httpx.Response(200, json={"message": {"role": "assistant", "content": chat}})
        return httpx.Response(404)
    return ClienteOllama(url="http://ollama-falso", modelo=MODELO, timeout=5, transporte=httpx.MockTransport(responder))


def sin_ollama():
    """Ollama apagado: no se puede conectar."""
    def responder(peticion):
        raise httpx.ConnectError("Connection refused", request=peticion)
    return ClienteOllama(url="http://ollama-falso", modelo=MODELO, transporte=httpx.MockTransport(responder))


def esperar(tareas, id, limite=5.0):
    """Espera a que la tarea termine (hecha o error) y la devuelve."""
    fin = time.monotonic() + limite
    while time.monotonic() < fin:
        t = tareas.consultar(id)
        if t.estado in ("hecha", "error"):
            return t
        time.sleep(0.01)
    raise AssertionError("La tarea no ha terminado a tiempo")


# --- Cliente: estado ---

def test_estado_disponible_y_en_gpu():
    e = falso().estado()
    assert (e.disponible, e.descargado, e.procesador, e.error) == (True, True, "GPU", None)


def test_estado_sin_ollama_no_lanza_excepcion():
    e = sin_ollama().estado()
    assert not e.disponible and "no se puede conectar" in e.error


def test_estado_sin_el_modelo():
    e = falso(modelos=("llama3.2:latest",)).estado()
    assert not e.disponible and not e.descargado
    assert "no tiene el modelo «qwen2.5-coder:3b»" in e.error and "ollama-modelo" in e.error


def test_modelo_sin_etiqueta_es_latest():
    c = ClienteOllama(modelo="llama3.2", transporte=falso(modelos=("llama3.2:latest",)).transporte)
    assert c.estado().disponible


def test_modelo_no_cargado_todavia():
    assert falso(cargado=None).estado().procesador is None


@pytest.mark.parametrize("total, vram, esperado", [
    (2000, 2000, "GPU"), (2000, 0, "CPU"), (1000, 600, "GPU 60 % / CPU 40 %"), (0, 0, "GPU")])
def test_procesador(total, vram, esperado):
    assert _procesador(total, vram) == esperado


def test_configuracion_desde_el_entorno(monkeypatch):
    monkeypatch.setenv("OLLAMA_URL", "http://ollama:11434/")
    monkeypatch.setenv("OLLAMA_MODELO", "llama3.2:3b")
    monkeypatch.setenv("OLLAMA_TIMEOUT", "30")
    c = ClienteOllama.desde_entorno()
    assert (c.url, c.modelo, c.timeout) == ("http://ollama:11434", "llama3.2:3b", 30.0)


# --- Cliente: generar ---

ESQUEMA = {"type": "object", "properties": {"resumen": {"type": "string"}}, "required": ["resumen"]}


def test_generar_pide_json_con_esquema_y_temperatura_cero():
    peticiones = []
    r = falso('{"resumen": "Lista los clientes"}', peticiones=peticiones).generar(
        [{"role": "user", "content": "hola"}], ESQUEMA)
    assert r == {"resumen": "Lista los clientes"}
    p = peticiones[0]
    assert (p["model"], p["stream"], p["format"], p["options"]["temperature"]) == (MODELO, False, ESQUEMA, 0)


def test_generar_json_invalido():
    with pytest.raises(IaNoDisponible, match="JSON válido"):
        falso("esto no es JSON").generar([], ESQUEMA)


def test_generar_faltan_campos():
    with pytest.raises(IaNoDisponible, match="faltan campos: resumen"):
        falso('{"otro": 1}').generar([], ESQUEMA)


def test_generar_tarda_demasiado():
    with pytest.raises(IaNoDisponible, match="más de 5 s"):
        falso(httpx.ReadTimeout("lento")).generar([], ESQUEMA)


def test_generar_sin_ollama():
    with pytest.raises(IaNoDisponible, match="no se puede conectar"):
        sin_ollama().generar([], ESQUEMA)


# --- Tarea de prueba: resumen ---

def test_resumir_devuelve_el_resumen_el_modelo_y_el_procesador():
    peticiones = []
    r = resumir(falso('{"resumen": " Cuenta los pedidos. "}', peticiones=peticiones), "select count(*) from pedidos")
    assert r == {"resumen": "Cuenta los pedidos.", "modelo": MODELO, "procesador": "GPU"}
    assert "select count(*) from pedidos" in peticiones[0]["messages"][1]["content"]
    assert "español" in peticiones[0]["messages"][0]["content"]


def test_resumir_vacio_es_error():
    with pytest.raises(IaNoDisponible, match="vacío"):
        resumir(falso('{"resumen": "  "}'), "select 1")


# --- Cola de tareas ---

def test_tarea_pendiente_en_curso_y_hecha():
    tareas = ColaTareas()
    puede = threading.Event()
    t = tareas.crear("resumen", lambda: (puede.wait(5), {"resumen": "x"})[1])
    time.sleep(0.05)
    assert tareas.consultar(t.id).estado == "en_curso"
    puede.set()
    hecha = esperar(tareas, t.id)
    assert (hecha.estado, hecha.resultado, hecha.error) == ("hecha", {"resumen": "x"}, None)


def test_un_solo_worker_las_demas_esperan_en_orden():
    tareas = ColaTareas()
    puede = threading.Event()
    primera = tareas.crear("resumen", lambda: (puede.wait(5), {})[1])
    segunda = tareas.crear("resumen", lambda: {})
    tercera = tareas.crear("resumen", lambda: {})
    time.sleep(0.05)
    assert tareas.consultar(primera.id).estado == "en_curso"
    assert (tareas.consultar(segunda.id).estado, tareas.consultar(segunda.id).posicion) == ("pendiente", 0)
    assert tareas.consultar(tercera.id).posicion == 1
    puede.set()
    assert esperar(tareas, tercera.id).estado == "hecha"


def test_error_de_ollama_en_la_tarea():
    tareas = ColaTareas()
    def falla():
        raise IaNoDisponible("Ollama ha tardado más de 120 s en responder")
    t = esperar(tareas, tareas.crear("resumen", falla).id)
    assert (t.estado, t.error, t.resultado) == ("error", "Ollama ha tardado más de 120 s en responder", None)


def test_error_inesperado_no_deja_la_tarea_en_curso():
    tareas = ColaTareas()
    t = esperar(tareas, tareas.crear("resumen", lambda: 1 / 0).id)
    assert t.estado == "error" and "inesperado" in t.error


def test_cola_llena():
    tareas = ColaTareas(max_en_cola=1)
    puede = threading.Event()
    tareas.crear("resumen", lambda: (puede.wait(5), {})[1])
    time.sleep(0.05) # La primera ya está en curso: no cuenta en la cola.
    tareas.crear("resumen", lambda: {})
    llena = tareas.crear("resumen", lambda: {})
    assert llena.estado == "error" and "demasiadas" in llena.error
    puede.set()


def test_las_tareas_terminadas_caducan():
    tareas = ColaTareas(caducidad=0.05)
    t = esperar(tareas, tareas.crear("resumen", lambda: {}).id)
    time.sleep(0.1)
    assert tareas.consultar(t.id) is None


# --- Endpoints ---

cliente = TestClient(app)


def con(ollama_falso, tareas=None):
    app.dependency_overrides[ollama] = lambda: ollama_falso
    app.dependency_overrides[cola] = lambda: tareas or ColaTareas()


@pytest.fixture(autouse=True)
def limpiar():
    yield
    app.dependency_overrides.clear()


def test_get_estado():
    con(falso())
    assert cliente.get("/ia/estado").json() == {"disponible": True, "modelo": MODELO, "descargado": True,
                                                "procesador": "GPU", "error": None}


def test_get_estado_sin_ollama_responde_200():
    con(sin_ollama())
    r = cliente.get("/ia/estado")
    assert r.status_code == 200 and r.json()["disponible"] is False


def test_crear_y_consultar_tarea():
    tareas = ColaTareas()
    con(falso('{"resumen": "Lista los clientes de Madrid"}'), tareas)
    creada = cliente.post("/ia/tareas", json={"tipo": "resumen", "sql": "select * from clientes"}).json()
    assert creada["id"] and creada["estado"] in ("pendiente", "en_curso", "hecha")
    esperar(tareas, creada["id"])
    r = cliente.get(f"/ia/tareas/{creada['id']}").json()
    assert r["estado"] == "hecha" and r["error"] is None
    assert r["resultado"] == {"resumen": "Lista los clientes de Madrid", "modelo": MODELO, "procesador": "GPU"}


def test_crear_tarea_sin_ollama_no_la_encola():
    tareas = ColaTareas()
    con(sin_ollama(), tareas)
    r = cliente.post("/ia/tareas", json={"sql": "select 1"}).json()
    assert (r["id"], r["estado"]) == (None, "error") and "no se puede conectar" in r["error"]


def test_tarea_que_no_existe():
    con(falso())
    assert cliente.get("/ia/tareas/no-existe").status_code == 404


def test_tipo_de_tarea_desconocido():
    con(falso())
    assert cliente.post("/ia/tareas", json={"tipo": "borrar", "sql": "select 1"}).status_code == 422


# --- Con el Ollama de verdad (se salta si no está arrancado o no tiene el modelo) ---

def real():
    c = ClienteOllama.desde_entorno()
    e = c.estado()
    if not e.disponible:
        pytest.skip(f"Ollama no disponible: {e.error}")
    return c


def test_ollama_real_resume_una_consulta():
    r = resumir(real(), "SELECT nombre FROM clientes WHERE ciudad = 'Burgos' ORDER BY nombre")
    assert r["resumen"] and r["modelo"] and r["procesador"]
