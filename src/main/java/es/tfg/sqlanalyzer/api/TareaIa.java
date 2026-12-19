package es.tfg.sqlanalyzer.api;

import java.io.Serializable;
import java.util.Map;

/**
 * Partes 7.2 y 7.3 del módulo 2: tarea de IA (Ollama) que hace la API en segundo plano. La página del análisis se
 * muestra sin esperarla; ia.js pregunta cómo va y pinta cada sección en cuanto está redactada.
 */
public record TareaIa(String id, // null si no se ha llegado a crear (Ollama no disponible).
                      String tipo, // 7.3: "analisis" (redacción del análisis).
                      String estado, // "pendiente", "en_curso", "hecha" o "error".
                      Integer posicion, // Tareas por delante en la cola (solo si está pendiente).
                      // Lo que lleva redactado (también en curso): modelo, procesador y secciones (legibilidad, plan,
                      // recomendaciones y opinión). Lo lee ia.js tal cual; la WebApp solo lo reenvía.
                      Map<String, Object> resultado,
                      String error, // Por qué no se ha podido hacer.
                      double segundos) implements Serializable { // Desde que se creó.

    // Si ya ha terminado (bien o mal): no hay que seguir preguntando.
    public boolean terminada() {
        return "hecha".equals(estado) || "error".equals(estado);
    }
}
