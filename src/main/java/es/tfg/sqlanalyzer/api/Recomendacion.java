package es.tfg.sqlanalyzer.api;

import java.io.Serializable;
import java.util.List;

/**
 * Módulo 2, parte 7.1: recomendación del motor de reglas, con la evidencia del plan que la justifica.
 * El SQL propuesto solo se muestra: la decisión es del usuario.
 */
public record Recomendacion(// Identificador de la regla: SEQ_SCAN_SIN_INDICE, INDICE_EXPRESION, ESTIMACION_FILAS...
                            String codigo,
                            // GRAVE, AVISO o INFO.
                            String gravedad,
                            // Mensaje de la recomendación, con el nodo del plan si lo hay.
                            String mensaje,
                            // Texto de la recomendación, sin el nodo del plan.
                            String recomendacion,
                            // Datos del plan que lo prueban; null si no es de un nodo.
                            String evidencia,
                            // SQL propuesto (CREATE INDEX, ANALYZE...); null si no hay.
                            String sql,
                            // pglast, EXPLAIN o pglast + EXPLAIN.
                            String origen,
                            // True: con datos reales (EXPLAIN ANALYZE); false: con estimaciones.
                            boolean confirmada,
                            // Nodo del plan (posición en plan.nodos) al que se refiere; null si no es de un nodo.
                            Integer nodo,
                            // Códigos de los hallazgos estáticos (parte 3) que confirma.
                            List<String> relacionados) implements Serializable {

    /** Texto de la etiqueta de gravedad. */
    public String etiquetaGravedad() {
        return etiqueta(gravedad);
    }

    /** «Grave», «Aviso» o «Info» (también para los hallazgos estáticos en las incidencias de los logs). */
    public static String etiqueta(String gravedad) {
        return switch (gravedad) {
            case "GRAVE" -> "Grave";
            case "AVISO" -> "Aviso";
            default -> "Info";
        };
    }

    /** De dónde sale y con qué datos: «pglast + EXPLAIN · con datos reales». */
    public String fuente() {
        // Si es solo pglast, no hay datos reales ni estimaciones.
        if ("pglast".equals(origen)) {
            return "pglast";
        }
        // Si es EXPLAIN, sí hay datos reales o estimaciones.
        return origen + (confirmada ? " · con datos reales (EXPLAIN ANALYZE)" : " · con estimaciones (sin ejecutar)");
    }
}
