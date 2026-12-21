package es.tfg.sqlanalyzer.api;

import java.io.Serializable;
import java.util.List;

/**
 * Módulo 2: procedimiento, función o bloque DO. Cada sentencia de su cuerpo se analiza como una consulta, con los
 * valores de su llamada (CALL) o, si no los tiene, parametrizada (sus variables, cambiadas por $1, $2...).
 */
public record Rutina(// PROCEDIMIENTO, FUNCION o DO.
                     String tipo,
                     // Null en un bloque DO.
                     String nombre,
                     // sql, plpgsql...
                     String lenguaje,
                     List<SentenciaRutina> sentencias,
                     // Sentencias que no se han analizado por ser demasiadas.
                     int omitidas,
                     // Por qué no se han sacado sus sentencias (otro lenguaje, sin cuerpo...); null si se han sacado.
                     String motivo) implements Serializable {

    /** «Procedimiento consultar_tabla (plpgsql)», «Función f (sql)» o «Bloque DO (plpgsql)». */
    public String titulo() {
        String que = switch (tipo) {
            case "PROCEDIMIENTO" -> "Procedimiento";
            case "FUNCION" -> "Función";
            default -> "Bloque DO";
        };
        return que + (nombre != null ? " " + nombre : "") + " (" + lenguaje + ")";
    }
}
