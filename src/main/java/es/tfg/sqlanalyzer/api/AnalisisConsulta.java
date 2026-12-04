package es.tfg.sqlanalyzer.api;

import java.io.Serializable;
import java.util.List;

/**
 * Respuesta de la API al análisis de una consulta o procedimiento (módulo 2).
 * Parte 1: la BBDD objetivo comprobada. Parte 2: el parseo con pglast (error de sintaxis o SQL formateado).
 * Parte 3: el análisis estático (fingerprint, tablas y malas prácticas). Parte 4: ¿SELECT o DML? (si se hará EXPLAIN).
 * Si no es válida, errores dice por qué (error de sintaxis, BBDD que no es del módulo 1...).
 */
public record AnalisisConsulta(boolean valido,
                               List<ErrorDdl> errores,
                               // CONSULTA o PROCEDIMIENTO.
                               String tipo,
                               // BBDD objetivo; null si no se ha elegido (solo análisis estático).
                               String bbdd,
                               // Versión de PostgreSQL del servidor de la BBDD objetivo.
                               String version,
                               // Error de sintaxis: su línea con «^» debajo de la posición. Null si no se conoce.
                               String marca,
                               // Tipo de sentencia según pglast (SelectStmt, UpdateStmt...).
                               String sentencia,
                               // SQL formateado por pglast; null si no se ha pedido o no se ha podido formatear.
                               String formateado,
                               // Avisos que no impiden el análisis (por ejemplo, que no se haya podido formatear).
                               List<String> avisos,
                               // Huella de la forma de la consulta: igual aunque cambien los valores.
                               String fingerprint,
                               // Tablas que usa la consulta.
                               List<String> tablas,
                               // Malas prácticas, de más grave a menos; null si no se ha pedido el análisis estático.
                               List<Hallazgo> hallazgos,
                               // Parte 4. ¿SELECT o DML? Categoría (DQL, DML, DDL, DCL, TCL o Utilidad).
                               String categoria,
                               // Si se hará EXPLAIN (DQL o DML con BBDD objetivo) y por qué.
                               boolean explain,
                               String motivo) implements Serializable {
}
