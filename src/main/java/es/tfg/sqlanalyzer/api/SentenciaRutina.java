package es.tfg.sqlanalyzer.api;

import java.io.Serializable;
import java.util.List;

/**
 * Una sentencia del cuerpo de una rutina y su análisis, el mismo que el de una consulta. Con los valores de la
 * llamada (CALL consultar_tabla(5, ...) → WHERE id = 5) es una consulta normal; las variables sin valor se cambian
 * por $1, $2... y entonces se avisa de por qué se analiza con parámetros.
 */
public record SentenciaRutina(// Línea en el SQL enviado; null si no se sabe.
                              Integer linea,
                              // Tal como está en el cuerpo.
                              String sql,
                              // La que se analiza: con los valores de la llamada y las variables sin valor como $n.
                              String analizada,
                              // variables.get(i) es la variable sin valor que se ha cambiado por $(i+1).
                              List<String> variables,
                              // Los valores de la llamada que se han puesto («p_id = 5»).
                              List<String> valores,
                              // Por qué se analiza con parámetros ($1...); null si tiene todos sus valores.
                              String aviso,
                              AnalisisConsulta analisis) implements Serializable {

    /** Sin llamada: parametrizada, sin valores ni aviso. */
    public SentenciaRutina(Integer linea, String sql, String analizada, List<String> variables,
                           AnalisisConsulta analisis) {
        this(linea, sql, analizada, variables, List.of(), null, analisis);
    }

    /** «p_id = 5, resultado = 'mi_cursor'». */
    public String listaValores() {
        return valores == null ? "" : String.join(", ", valores);
    }
}
