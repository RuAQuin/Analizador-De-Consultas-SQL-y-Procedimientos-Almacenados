package es.tfg.sqlanalyzer.api;

import java.io.Serializable;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/**
 * Módulo 3, punto 3.3: las consultas del log agrupadas por fingerprint y el análisis del módulo 2 de cada una.
 * «distintas» puede ser mayor que los grupos devueltos si el log pasa del límite de la API.
 */
public record AnalisisLog(// Consultas encontradas en el log (punto 3.2).
                          int total,
                          // Consultas distintas.
                          int distintas,
                          // Grupos de consultas distintas con su análisis (punto 3.3).
                          List<GrupoLog> grupos) implements Serializable {

    /** Punto 3.2: una consulta del log. */
    public record ConsultaLog(// Línea del log donde está «Hibernate:».
                              int linea,
                              // Tal como está en el log (con «?»).
                              String sql,
                              // La que se analiza: con los valores del log o con $1, $2... en lugar de «?».
                              String analizable,
                              // Valores del log como literales SQL; vacía si el log no los trae todos.
                              List<String> valores,
                              // Número de «?».
                              int parametros) implements Serializable {
    }

    /** Una consulta distinta del log y su análisis. */
    public record GrupoLog(// Fingerprint de pglast; null si no parsea.
                           String fingerprint,
                           // Veces que aparece en el log y en qué líneas.
                           int veces,
                           // Líneas del log donde aparece (1-based, ordenadas ascendentemente).
                           List<Integer> lineas,
                           // La que se ha analizado (con los valores del log si los trae alguna repetición).
                           ConsultaLog consulta,
                           // El análisis del módulo 2.
                           AnalisisConsulta analisis) implements Serializable {

        /** Líneas como «1, 2, 5», con «…» si son más de 10. */
        public String listaLineas() {
            String texto = String.join(", ", lineas.stream().limit(10).map(String::valueOf).toList());
            return lineas.size() > 10 ? texto + "…" : texto;
        }

        /** Errores, recomendaciones del motor de reglas y hallazgos estáticos que estas no confirman ya. */
        public List<String> incidencias() {
            // Devuelve una lista de strings con las incidencias del análisis: errores, recomendaciones y hallazgos no confirmados por estas.
            List<String> resultado = new ArrayList<>();
            if (analisis.errores() != null) {
                analisis.errores().forEach(e -> resultado.add("Error: " + e.mensaje()));
            }
            if (analisis.plan() != null && analisis.plan().error() != null) {
                resultado.add("Error del plan: " + analisis.plan().error());
            }
            // Recomendaciones.
            Set<String> confirmados = new HashSet<>();
            if (analisis.recomendaciones() != null) {
                for (Recomendacion r : analisis.recomendaciones()) {
                    resultado.add(r.etiquetaGravedad() + ": " + r.mensaje() + " (" + r.origen() + ")");
                    if (r.relacionados() != null) {
                        confirmados.addAll(r.relacionados());
                    }
                }
            }
            // Hallazgos no confirmados por las recomendaciones.
            if (analisis.hallazgos() != null) {
                analisis.hallazgos().stream().filter(h -> !confirmados.contains(h.codigo()))
                        .forEach(h -> resultado.add(Recomendacion.etiqueta(h.gravedad()) + ": " + h.mensaje()
                                + " (pglast)"));
            }
            return resultado;
        }
    }
}
