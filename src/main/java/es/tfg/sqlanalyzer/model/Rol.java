package es.tfg.sqlanalyzer.model;

/**
 * Roles de acceso a la aplicación.
 *  - ADMIN   : todos los permisos salvo el paso 9 (todas las BBDD, logs y gestión de usuarios); solo descarga los dumps de sus BBDD.
 *  - ANALYST : todas las BBDD y los logs, pero no el paso 9 (restaurar en otro servidor) ni la gestión de usuarios; solo descarga los dumps de sus BBDD.
 *  - USUARIO : solo las BBDD que ha creado él (ver {@link BbddPropietario}), el paso 9, la descarga de sus dumps y los logs; sin gestión de usuarios.
 */
public enum Rol {
    ADMIN,
    ANALYST,
    USUARIO
}
