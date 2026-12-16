package es.tfg.sqlanalyzer.api;

import java.util.Map;

/**
 * Parte 7.2 del módulo 2: tarea de IA (Ollama) que hace la API en segundo plano. La página del análisis se muestra
 * sin esperarla; ia.js pregunta cómo va hasta que termina.
 */
public record TareaIa(String id, // null si no se ha llegado a crear (Ollama no disponible).
                      String tipo, // 7.2: "resumen" (prueba de la integración).
                      String estado, // "pendiente", "en_curso", "hecha" o "error".
                      Integer posicion, // Tareas por delante en la cola (solo si está pendiente).
                      Map<String, Object> resultado, // Lo que ha generado (solo si está hecha).
                      String error, // Por qué no se ha podido hacer.
                      double segundos) { // Desde que se creó.

    // Si ya ha terminado (bien o mal): no hay que seguir preguntando.
    public boolean terminada() {
        return "hecha".equals(estado) || "error".equals(estado);
    }
}
