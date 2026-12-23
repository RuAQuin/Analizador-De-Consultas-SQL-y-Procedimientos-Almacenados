package es.tfg.sqlanalyzer.api;

import java.io.Serializable;
import java.util.List;

/**
 * Módulo 3, punto 3.2: consultas encontradas en un log JPA/Hibernate (entradas «Hibernate:»).
 * «total» puede ser mayor que las consultas devueltas si el log pasa del límite de la API.
 */
public record ExtraccionLog(List<ConsultaLog> consultas, int total) implements Serializable {

    /** Una consulta del log. */
    public record ConsultaLog(// Línea del log donde está «Hibernate:».
                              int linea,
                              // Tal como está en el log (con «?»).
                              String sql,
                              // La que se analizará: con los valores del log o con $1, $2... en lugar de «?».
                              String analizable,
                              // Valores del log como literales SQL; vacía si el log no los trae todos.
                              List<String> valores,
                              // Número de «?».
                              int parametros) implements Serializable {
    }
}
