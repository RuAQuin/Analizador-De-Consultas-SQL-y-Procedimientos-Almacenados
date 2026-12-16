// Parte 7.2 del módulo 2: panel «Análisis con IA (Ollama)».
// La API hace la tarea de IA en segundo plano; la página del análisis ya se ha mostrado. Cada CADA ms se pregunta
// a la WebApp cómo va (pendiente en la cola, en curso, hecha o error) hasta que termina, como el reloj de la carga.
(function () {
    "use strict";

    const CADA = 1000;          // ms entre consultas.
    const LIMITE = 5 * 60000;   // ms máximos preguntando (la API corta antes: OLLAMA_TIMEOUT por tarea).

    const panel = document.querySelector("[data-tarea-ia]");
    if (!panel) {
        return;
    }
    const estado = panel.querySelector(".ia-estado");
    const texto = panel.querySelector(".ia-texto");
    const fuente = panel.querySelector(".ia-fuente");
    const inicio = Date.now();
    let temporizador = null;

    // 75 s → «1:15».
    function minutos(segundos) {
        const s = Math.floor(segundos);
        return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
    }

    // Termina el temporizador y muestra el mensaje final; si es vacío, desaparece el panel.
    function terminar(mensaje) {
        clearInterval(temporizador);
        estado.textContent = mensaje;
    }

    // Muestra el estado de la tarea de IA: pendiente, en curso, hecha o error; si no responde, se mantiene lo último que se ha mostrado.
    function mostrar(t) {
        const tiempo = minutos((Date.now() - inicio) / 1000);
        if (t.estado === "pendiente") {
            estado.textContent = (t.posicion > 0 ? "En cola: " + t.posicion + " tarea(s) por delante" : "En cola")
                + " · " + tiempo;
        } else if (t.estado === "en_curso") {
            estado.textContent = "Ollama está redactando… " + tiempo
                + " (la primera vez tarda más: carga el modelo en la GPU)";
        } else if (t.estado === "hecha") {
            const r = t.resultado || {};
            texto.textContent = r.resumen || "";
            texto.hidden = false;
            fuente.textContent = "Generado por IA (" + r.modelo + (r.procesador ? ", " + r.procesador : "")
                + ") en " + String(t.segundos).replace(".", ",") + " s · Texto no verificado: puede equivocarse.";
            fuente.hidden = false;
            terminar("");
            estado.hidden = true;
        } else {
            terminar("La IA no ha podido responder: " + t.error + ". El resto del análisis no depende de ella.");
        }
    }

    // Pregunta a la WebApp cómo va la tarea de IA y muestra el estado; si no responde, se mantiene lo último que se ha mostrado.
    async function actualizar() {
        if (Date.now() - inicio > LIMITE) {
            terminar("La IA no ha respondido a tiempo.");
            return;
        }
        // La API puede tardar en responder; si no responde, se mantiene lo último que se ha mostrado.
        try {
            const r = await fetch(panel.dataset.tareaIa, {headers: {"Accept": "application/json"}});
            if (r.status === 200) {
                mostrar(await r.json());
            } else if (r.status === 404) {
                terminar("La tarea de IA ya no existe (ha caducado): vuelve a analizar la consulta.");
            }
            // 503: la API no responde ahora; se vuelve a preguntar.
        } catch (e) {
            // Sin respuesta de la WebApp: se vuelve a preguntar.
        }
    }

    actualizar();
    temporizador = setInterval(actualizar, CADA);
})();
