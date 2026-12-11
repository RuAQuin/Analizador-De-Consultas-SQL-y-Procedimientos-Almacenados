package es.tfg.sqlanalyzer.api;

import com.fasterxml.jackson.annotation.JsonProperty;

import java.io.Serializable;
import java.util.List;

/**
 * Módulo 2, partes 5 y 6: un nodo del plan de ejecución (Seq Scan, Index Scan, Hash Join...).
 * Los datos reales (parte 6) solo llegan con EXPLAIN ANALYZE; en los otros modos son null.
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
                       List<String> detalles,
                       // Parte 6: tiempo real (ms, por bucle).
                       Double tiempo,
                       // Filas reales (por bucle)
                       @JsonProperty("filas_reales") Double filasReales,
                       // Veces que se ha ejecutado.
                       Long bucles,
                       // Bloques (8 kB) leídos de la caché de PostgreSQL (memoria) y del disco.
                       @JsonProperty("bloques_memoria") Long bloquesMemoria,
                       @JsonProperty("bloques_disco") Long bloquesDisco,
                       // Cuántas veces se equivoca la estimación de filas (≥ 1).
                       Double desviacion) implements Serializable {

    /** Desde esta desviación (×10) se avisa de que la estimación de filas es mala. */
    public static final double DESVIACION_ALTA = 10;

    /** Nodo sin datos reales (partes 5 y EXPLAIN sin ANALYZE). */
    public NodoPlan(int nivel, String tipo, String relacion, String indice, double costeInicio, double costeTotal,
                    long filas, int ancho, List<String> detalles) {
        this(nivel, tipo, relacion, indice, costeInicio, costeTotal, filas, ancho, detalles, null, null, null, null,
                null, null);
    }

    /** Clase CSS de la sangría según el nivel (plan-nivel-0 a plan-nivel-6): la CSP no deja usar style. */
    public String claseNivel() {
        return "plan-nivel-" + Math.min(nivel, 6);
    }

    /** Parte 6: ¿la estimación de filas se ha equivocado ×10 o más? */
    public boolean desviado() {
        return desviacion != null && desviacion >= DESVIACION_ALTA;
    }

    /** Parte 6: ¿PostgreSQL no ha llegado a ejecutar este nodo? (never executed) */
    public boolean noEjecutado() {
        return bucles != null && bucles == 0;
    }
}
