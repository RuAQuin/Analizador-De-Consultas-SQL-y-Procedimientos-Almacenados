package es.tfg.sqlanalyzer.service;

import es.tfg.sqlanalyzer.api.ApiNoDisponibleException;
import es.tfg.sqlanalyzer.api.ApiPythonClient;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;

import java.util.List;

/**
 * BBDD objetivo que puede elegir el usuario conectado (módulos 2 y 3): las del registro del módulo 1 (paso 8) que
 * están en el servidor de la aplicación (de las restauradas en otro equipo no se guarda la contraseña), que siguen
 * existiendo y que el usuario puede usar (ADMIN y ANALYST, todas; USUARIO, solo las suyas).
 */
@Service
public class BbddsObjetivo {

    private final ApiPythonClient api;
    private final PermisosBbdd permisos;

    public BbddsObjetivo(ApiPythonClient api, PermisosBbdd permisos) {
        this.api = api;
        this.permisos = permisos;
    }

    /** Sus nombres. ApiNoDisponibleException si no se puede leer el registro de la API. */
    public List<String> listar() {
        return api.listarRegistro().stream()
                .filter(r -> !StringUtils.hasText(r.servidor())) // Solo las del servidor de la aplicación.
                .filter(r -> Boolean.TRUE.equals(r.existe())) // Solo las que siguen existiendo.
                .filter(r -> permisos.puedeUsar(r.nombre())) // Solo las que el usuario puede usar.
                .map(r -> r.nombre())
                .toList();
    }
}
