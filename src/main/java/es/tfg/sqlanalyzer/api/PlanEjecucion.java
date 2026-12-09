package es.tfg.sqlanalyzer.api;

import java.io.Serializable;
import java.util.List;

/**
 * Módulo 2, parte 5: plan de ejecución obtenido con EXPLAIN (GENERIC_PLAN) en la BBDD objetivo.
 * Sin nodos: no se ha podido obtener y error dice por qué (con su posición, si PostgreSQL la indica).
 */
public record PlanEjecucion(// GENERIC_PLAN (parte 5).
                            String modo,
                            // Parámetros de la consulta ($1, $2...).
                            List<Integer> parametros,
                            // Coste total estimado (el de la raíz).
                            Double coste,
                            // Nodos del plan de ejecución (raíz primero, luego sus hijos).
                            List<NodoPlan> nodos,
                            String error,
                            Integer linea,
                            Integer columna,
                            String marca) implements Serializable {
}
