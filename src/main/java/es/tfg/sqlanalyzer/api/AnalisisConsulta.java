package es.tfg.sqlanalyzer.api;

import com.fasterxml.jackson.annotation.JsonProperty;

import java.io.Serializable;
import java.util.List;

/**
 * Respuesta de la API al análisis de una consulta o procedimiento (módulo 2).
 * Parte 1: la BBDD objetivo comprobada. Parte 2: el parseo con pglast (error de sintaxis o SQL formateado).
 * Parte 3: el análisis estático (fingerprint, tablas y malas prácticas). Parte 4: ¿SELECT o DML? (si se hará EXPLAIN).
 * Parte 5: si tiene parámetros ($1...), el plan genérico (EXPLAIN (GENERIC_PLAN)).
 * Si no es válida, errores dice por qué (error de sintaxis, BBDD que no es del módulo 1...).
 * Procedimientos, funciones y bloques DO: rutina, con cada sentencia de su cuerpo analizada como consulta.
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
                               // Plan de ejecución (partes 5 y 6); null si no se ha hecho EXPLAIN.
                               PlanEjecucion plan,
                               // Parte 7.1. Recomendaciones del motor de reglas, de más grave a menos.
                               List<Recomendacion> recomendaciones,
                               // Parte 7.3. Tarea de IA que redacta el análisis; null si no se ha pedido.
                               @JsonProperty("tarea_ia") TareaIa tareaIa,
                               // Procedimiento, función o DO: sus sentencias analizadas una a una; null si no lo es.
                               Rutina rutina) implements Serializable {

    /** Sin rutina: la respuesta de las partes 1 a 7.4 para una consulta. */
    public AnalisisConsulta(boolean valido, List<ErrorDdl> errores, String tipo, String bbdd, String version,
                            String marca, String sentencia, String formateado, List<String> avisos, String fingerprint,
                            List<String> tablas, List<Hallazgo> hallazgos, String categoria, boolean explain,
                            String motivo, List<Integer> parametros, PlanEjecucion plan,
                            List<Recomendacion> recomendaciones, TareaIa tareaIa) {
        this(valido, errores, tipo, bbdd, version, marca, sentencia, formateado, avisos, fingerprint, tablas, hallazgos,
                categoria, explain, motivo, parametros, plan, recomendaciones, tareaIa, null);
    }

    /** Sin la parte 5 (sin parámetros ni plan): la respuesta de las partes 1 a 4. */
    public AnalisisConsulta(boolean valido, List<ErrorDdl> errores, String tipo, String bbdd, String version,
                            String marca, String sentencia, String formateado, List<String> avisos, String fingerprint,
                            List<String> tablas, List<Hallazgo> hallazgos, String categoria, boolean explain,
                            String motivo) {
        this(valido, errores, tipo, bbdd, version, marca, sentencia, formateado, avisos, fingerprint, tablas, hallazgos,
                categoria, explain, motivo, List.of(), null);
    }

    /** Sin la parte 7.1 (sin recomendaciones): la respuesta de las partes 1 a 6. */
    public AnalisisConsulta(boolean valido, List<ErrorDdl> errores, String tipo, String bbdd, String version,
                            String marca, String sentencia, String formateado, List<String> avisos, String fingerprint,
                            List<String> tablas, List<Hallazgo> hallazgos, String categoria, boolean explain,
                            String motivo, List<Integer> parametros, PlanEjecucion plan) {
        this(valido, errores, tipo, bbdd, version, marca, sentencia, formateado, avisos, fingerprint, tablas, hallazgos,
                categoria, explain, motivo, parametros, plan, List.of());
    }

    /** Sin la parte 7.3 (sin tarea de IA): la respuesta de las partes 1 a 7.1. */
    public AnalisisConsulta(boolean valido, List<ErrorDdl> errores, String tipo, String bbdd, String version,
                            String marca, String sentencia, String formateado, List<String> avisos, String fingerprint,
                            List<String> tablas, List<Hallazgo> hallazgos, String categoria, boolean explain,
                            String motivo, List<Integer> parametros, PlanEjecucion plan,
                            List<Recomendacion> recomendaciones) {
        this(valido, errores, tipo, bbdd, version, marca, sentencia, formateado, avisos, fingerprint, tablas, hallazgos,
                categoria, explain, motivo, parametros, plan, recomendaciones, null);
    }

    /** Parte 7.1: nodos del plan que tienen alguna recomendación (para marcarlos en la tabla del plan). */
    public java.util.Set<Integer> nodosConRecomendacion() {
        return recomendaciones == null ? java.util.Set.of() : recomendaciones.stream()
                .map(Recomendacion::nodo).filter(java.util.Objects::nonNull)
                .collect(java.util.stream.Collectors.toSet());
    }

    /** Parte 7.1: nombre del nodo n del plan («Seq Scan en pedidos p»), o null si no lo hay. */
    public String nombreNodo(Integer n) {
        // Si no hay plan o n es inválido, no hay nombre.
        if (n == null || plan == null || plan.nodos() == null || n < 0 || n >= plan.nodos().size()) {
            return null;
        }
        // Nodo del plan que se refiere la recomendación.
        NodoPlan nodo = plan.nodos().get(n);
        return nodo.tipo() + (nodo.relacion() != null ? " en " + nodo.relacion() : "");
    }

    /** Parámetros como «$1, $2»; vacío si no tiene. */
    public String listaParametros() {
        return parametros == null ? "" : String.join(", ", parametros.stream().map(n -> "$" + n).toList());
    }
}
