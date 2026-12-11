package es.tfg.sqlanalyzer.api;

import com.fasterxml.jackson.annotation.JsonProperty;

import java.io.Serializable;
import java.util.List;

/**
 * Módulo 2, partes 5 y 6: plan de ejecución obtenido en la BBDD objetivo.
 * Sin nodos: no se ha podido obtener y error dice por qué (con su posición, si PostgreSQL la indica).
 */
public record PlanEjecucion(// GENERIC_PLAN (parte 5), ANALYZE o EXPLAIN (parte 6).
                            String modo,
                            // Parámetros de la consulta ($1, $2...).
                            List<Integer> parametros,
                            // Coste total estimado (el de la raíz).
                            Double coste,
                            // Nodos del plan de ejecución (raíz primero, luego sus hijos).
                            List<NodoPlan> nodos,
                            String error,
                            Integer linea,
                            Integer columna,
                            String marca,
                            // Parte 6: por qué se ha elegido este modo (casilla desmarcada, nextval()...).
                            String motivo,
                            // Parte 6, solo con ANALYZE: ¿en solo lectura?
                            @JsonProperty("solo_lectura") Boolean soloLectura,
                            // Tiempos de planificación y ejecución (ms).
                            @JsonProperty("tiempo_planificacion") Double tiempoPlanificacion,
                            @JsonProperty("tiempo_ejecucion") Double tiempoEjecucion) implements Serializable {

    /** Plan sin los datos de la parte 6 (plan genérico de la parte 5). */
    public PlanEjecucion(String modo, List<Integer> parametros, Double coste, List<NodoPlan> nodos, String error,
                         Integer linea, Integer columna, String marca) {
        this(modo, parametros, coste, nodos, error, linea, columna, marca, null, null, null, null);
    }

    /** Parte 6: ¿se ha ejecutado la consulta con EXPLAIN (ANALYZE, BUFFERS)? */
    public boolean analyze() {
        return "ANALYZE".equals(modo);
    }

    /** Etiqueta del EXPLAIN que se ha hecho. */
    public String etiqueta() {
        return switch (modo) {
            case "GENERIC_PLAN" -> "EXPLAIN (GENERIC_PLAN)";
            case "ANALYZE" -> "EXPLAIN (ANALYZE, BUFFERS)";
            default -> "EXPLAIN";
        };
    }
}
