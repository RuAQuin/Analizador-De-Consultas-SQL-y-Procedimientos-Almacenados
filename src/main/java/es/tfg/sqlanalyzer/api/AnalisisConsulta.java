package es.tfg.sqlanalyzer.api;

import java.io.Serializable;
import java.util.List;

/**
 * Respuesta de la API al análisis de una consulta o procedimiento (módulo 2).
 * Parte 1: la BBDD objetivo comprobada. Parte 2: el parseo con pglast (error de sintaxis o SQL formateado).
 * Parte 3: el análisis estático (fingerprint, tablas y malas prácticas). Parte 4: ¿SELECT o DML? (si se hará EXPLAIN).
 * Parte 5: si tiene parámetros ($1...), el plan genérico (EXPLAIN (GENERIC_PLAN)).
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
                               String motivo,
                               // Parte 5. Parámetros de la consulta ($1, $2...).
                               List<Integer> parametros,
                               // Plan de ejecución; null si no se ha hecho EXPLAIN (o no tiene parámetros: parte 6).
                               PlanEjecucion plan) implements Serializable {

    /** Sin la parte 5 (sin parámetros ni plan): la respuesta de las partes 1 a 4. */
    public AnalisisConsulta(boolean valido, List<ErrorDdl> errores, String tipo, String bbdd, String version,
                            String marca, String sentencia, String formateado, List<String> avisos, String fingerprint,
                            List<String> tablas, List<Hallazgo> hallazgos, String categoria, boolean explain,
                            String motivo) {
        this(valido, errores, tipo, bbdd, version, marca, sentencia, formateado, avisos, fingerprint, tablas, hallazgos,
                categoria, explain, motivo, List.of(), null);
    }

    /** Parámetros como «$1, $2»; vacío si no tiene. */
    public String listaParametros() {
        return parametros == null ? "" : String.join(", ", parametros.stream().map(n -> "$" + n).toList());
    }
}
