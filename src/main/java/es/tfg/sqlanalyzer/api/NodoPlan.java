package es.tfg.sqlanalyzer.api;

import com.fasterxml.jackson.annotation.JsonProperty;

import java.io.Serializable;
import java.util.List;

/**
 * Módulo 2, parte 5: un nodo del plan de ejecución (Seq Scan, Index Scan, Hash Join...).
 */
public record NodoPlan(// Profundidad en el árbol: 0 es la raíz.
                       int nivel,
                       // Tipo de nodo según PostgreSQL (Seq Scan, Index Scan, Hash Join...).
                       String tipo,
                       // Tabla (y su alias); null si no hay.
                       String relacion,
                       // El índice sobre el que trabaja; null si no hay.
                       String indice,
                       // Costes estimados (unidades del planificador), filas y anchura media de fila (bytes).
                       @JsonProperty("coste_inicio") double costeInicio,
                       @JsonProperty("coste_total") double costeTotal,
                       long filas,
                       int ancho,
                       // «Filter: (id > $1)», «Join Type: Inner»...
                       List<String> detalles) implements Serializable {

    /** Clase CSS de la sangría según el nivel (plan-nivel-0 a plan-nivel-6): la CSP no deja usar style. */
    public String claseNivel() {
        return "plan-nivel-" + Math.min(nivel, 6);
    }
}
