// Partes 7.2 y 7.3 del módulo 2: panel «Análisis con IA (Ollama)».
// La API redacta el análisis en segundo plano; la página del análisis ya se ha mostrado. Cada CADA ms se pregunta
// a la WebApp cómo va (pendiente en la cola, en curso, hecha o error) hasta que termina, como el reloj de la carga.
// 7.3: el resultado trae las secciones (legibilidad, plan, recomendaciones y opiniones estática y dinámica); cada
// una se pinta en cuanto está redactada, sin esperar a las demás. 7.4: la reescritura trae además el SQL, la lista de
// cambios y las malas prácticas que resuelve. Todo se escribe con textContent: el texto del modelo nunca se
// interpreta como HTML.
(function () {
    "use strict";

    const CADA = 1000;          // ms entre consultas.
    const LIMITE = 5 * 60000;   // ms máximos preguntando (la API corta antes: OLLAMA_TIMEOUT por sección).

    // Vigila la tarea de IA de un panel. En un procedimiento hay uno por cada sentencia del cuerpo.
    function vigilar(panel) {
        const estado = panel.querySelector(".ia-estado");
        const contenedor = panel.querySelector(".ia-secciones");
        const fuente = panel.querySelector(".ia-fuente");
        const inicio = Date.now();
        let temporizador = null;

        // 75 s → «1:15».
        function minutos(segundos) {
            const s = Math.floor(segundos);
            return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
        }

        // Crea un elemento con su clase y su texto (nunca HTML).
        function elemento(etiqueta, clase, texto) {
            const e = document.createElement(etiqueta);
            if (clase) {
                e.className = clase;
            }
            if (texto) {
                e.textContent = texto;
            }
            return e;
        }

        // Etiqueta de gravedad, como en los paneles de malas prácticas y recomendaciones.
        function gravedad(g) {
            const nombre = g === "GRAVE" ? "Grave" : (g === "AVISO" ? "Aviso" : "Info");
            return elemento("span", "etiqueta etiqueta-" + String(g).toLowerCase(), nombre);
        }

        // Un texto redactado: título (con su gravedad o como código), el texto y la sugerencia si la hay.
        function item(i) {
            const div = elemento("div", "hallazgo");
            const titulo = elemento("p", "hallazgo-titulo");
            if (i.gravedad) {
                titulo.appendChild(gravedad(i.gravedad));
            }
            titulo.appendChild(elemento(i.codigo ? "span" : "strong", i.codigo ? "code" : null, i.titulo));
            div.appendChild(titulo);
            // 7.4: consulta reescrita (verificada) y sus cambios.
            if (i.sql) {
                div.appendChild(elemento("pre", "code-block", i.sql));
            }
            if (i.cambios && i.cambios.length) {
                const lista = elemento("ul");
                i.cambios.forEach(function (c) {
                    lista.appendChild(elemento("li", null, c));
                });
                div.appendChild(lista);
            }
            div.appendChild(elemento("p", null, i.texto));
            if (i.resueltos && i.resueltos.length) {
                div.appendChild(elemento("p", "muted", "Ya no tiene: " + i.resueltos.join("; ") + "."));
            }
            if (i.sugerencia) {
                div.appendChild(elemento("p", "muted", "→ " + i.sugerencia));
            }
            return div;
        }

        // Hechos confirmados, opinión de la IA o (7.4) reescritura verificada por PostgreSQL.
        function etiqueta(s) {
            if (s.seccion === "reescritura") {
                return elemento("span", "etiqueta etiqueta-info", "Solo se muestra si PostgreSQL la verifica");
            }
            return elemento("span", "etiqueta " + (s.confirmada ? "etiqueta-info" : "etiqueta-aviso"),
                s.confirmada ? "Redacta hechos confirmados" : "No confirmada");
        }

        // Una sección: título, si son hechos confirmados o la opinión de la IA, de dónde salen y su contenido o su estado.
        function seccion(s) {
            const div = elemento("div", "ia-seccion");
            const titulo = elemento("p", "panel-subtitle", s.titulo + " ");
            titulo.appendChild(etiqueta(s));
            div.appendChild(titulo);
            div.appendChild(elemento("p", "muted", s.fuente));
            if (s.estado === "pendiente") {
                div.appendChild(elemento("p", "muted", "Pendiente…"));
            } else if (s.estado === "en_curso") {
                div.appendChild(elemento("p", "muted", "Redactando…"));
            } else if (s.estado === "omitida") {
                div.appendChild(elemento("p", "muted", s.motivo));
            } else if (s.estado === "error") {
                div.appendChild(elemento("p", "muted", "No se ha podido redactar: " + s.error + "."));
            } else {
                if (s.resumen) {
                    div.appendChild(elemento("p", null, s.resumen));
                }
                (s.items || []).forEach(function (i) {
                    div.appendChild(item(i));
                });
                if (s.descartados > 0) {
                    div.appendChild(elemento("p", "muted", "Se han descartado " + s.descartados
                        + (s.seccion === "reescritura"
                        ? " propuesta(s) de la IA que no devolvían lo mismo que la original."
                        : " texto(s) de la IA que no cuadraban con los hechos.")));
                }
            }
            return div;
        }

        // Vuelve a pintar las secciones con lo que lleve redactado la tarea.
        function pintar(resultado) {
            const secciones = (resultado && resultado.secciones) || [];
            contenedor.replaceChildren.apply(contenedor, secciones.map(seccion));
        }

        // Termina el temporizador y muestra el mensaje final.
        function terminar(mensaje) {
            clearInterval(temporizador);
            estado.textContent = mensaje;
        }

        // Muestra el estado de la tarea de IA: pendiente, en curso, hecha o error.
        function mostrar(t) {
            const tiempo = minutos((Date.now() - inicio) / 1000);
            pintar(t.resultado);
            if (t.estado === "pendiente") {
                estado.textContent = (t.posicion > 0 ? "En cola: " + t.posicion + " tarea(s) por delante" : "En cola")
                    + " · " + tiempo;
            } else if (t.estado === "en_curso") {
                estado.textContent = "Ollama está redactando… " + tiempo
                    + " (la primera vez tarda más: carga el modelo en la GPU)";
            } else if (t.estado === "hecha") {
                const r = t.resultado || {};
                fuente.textContent = "Generado por IA (" + r.modelo + (r.procesador ? ", " + r.procesador : "")
                    + ") en " + String(t.segundos).replace(".", ",") + " s · Texto generado por IA: puede equivocarse.";
                fuente.hidden = false;
                terminar("");
                estado.hidden = true;
            } else {
                terminar("La IA no ha podido responder: " + t.error + ". El resto del análisis no depende de ella.");
            }
        }

        // Pregunta a la WebApp cómo va la tarea de IA; si no responde, se mantiene lo último que se ha mostrado.
        async function actualizar() {
            if (Date.now() - inicio > LIMITE) {
                terminar("La IA no ha respondido a tiempo.");
                return;
            }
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
    }

    document.querySelectorAll("[data-tarea-ia]").forEach(vigilar);
})();
