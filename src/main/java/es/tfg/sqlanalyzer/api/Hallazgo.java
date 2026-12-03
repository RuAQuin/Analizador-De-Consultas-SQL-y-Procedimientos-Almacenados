package es.tfg.sqlanalyzer.api;

import java.io.Serializable;

/**
 * Mala práctica estructural detectada por el análisis estático con pglast (módulo 2, parte 3).
 * Es una sospecha razonada: EXPLAIN la confirmará, y la decisión final es del usuario.
 */
public record Hallazgo(// Identificador de la regla: SELECT_ASTERISCO, SIN_WHERE, FUNCION_EN_COLUMNA...
                       String codigo,
                       // GRAVE, AVISO o INFO.
                       String gravedad, 
                       String mensaje,
                       String recomendacion,
                       // Dónde está, si se sabe: línea, columna y la línea con «^» debajo.
                       Integer linea,
                       Integer columna,
                       String marca) implements Serializable {

    /** «Línea 3, columna 7», o null si no se sabe dónde está (por ejemplo, la sentencia entera). */
    public String posicion() {
        if (linea == null) {
            return null;
        }
        return "Línea " + linea + (columna != null ? ", columna " + columna : "");
    }
}
