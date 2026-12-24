package es.tfg.sqlanalyzer.service;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import es.tfg.sqlanalyzer.api.AnalisisLog;
import es.tfg.sqlanalyzer.logs.LogCargado;
import es.tfg.sqlanalyzer.model.AnalisisLogGuardado;
import es.tfg.sqlanalyzer.repository.AnalisisLogGuardadoRepository;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;

/**
 * Módulo 3, punto 3.4: los análisis de logs guardados en H2.
 * Como las BBDD del módulo 1: USUARIO solo ve los suyos; ADMIN y ANALYST ven todos en la lista, pero de los ajenos
 * solo el fichero y el usuario. Ver, descargar y borrar, cada uno solo los suyos (como los dumps, sea cual sea su rol).
 */
@Service
public class AnalisisLogsGuardados {

    private final AnalisisLogGuardadoRepository repo;
    private final PermisosBbdd permisos;
    private final ObjectMapper json;

    // Constructor con inyección de dependencias.
    public AnalisisLogsGuardados(AnalisisLogGuardadoRepository repo, PermisosBbdd permisos, ObjectMapper json) {
        this.repo = repo;
        this.permisos = permisos;
        this.json = json;
    }

    /** Guarda el análisis del log cargado a nombre del usuario conectado. Devuelve su id. */
    @Transactional
    public Long guardar(LogCargado log, AnalisisLog analisis) {
        AnalisisLogGuardado a = new AnalisisLogGuardado();
        a.setUsername(usuario()); // Usuario conectado.
        a.setFecha(LocalDateTime.now()); // Fecha y hora del análisis.
        a.setFichero(log.nombre()); // Nombre del fichero de logs.
        a.setBbdd(log.bbdd()); // BBDD objetivo; null si solo análisis estático.
        a.setEstatico(log.estatico()); // Casilla «Análisis estático».
        a.setAnalyze(log.analyze()); // Casilla «Análisis dinámico».
        a.setTotal(analisis.total()); // Consultas encontradas en el log (punto 3.2).
        a.setDistintas(analisis.distintas()); // Consultas distintas en el log (punto 3.2).
        try {
            // El AnalisisLog de la API en JSON.
            a.setResultado(json.writeValueAsString(analisis));
        } catch (JsonProcessingException e) {
            throw new IllegalStateException("No se ha podido guardar el análisis", e);
        }
        return repo.save(a).getId();
    }

    /** Los de la lista del usuario conectado, el más reciente primero (ADMIN y ANALYST: también los ajenos). */
    @Transactional(readOnly = true)
    public List<AnalisisLogGuardado> listar() {
        return permisos.veTodas() ? repo.findAllByOrderByFechaDescIdDesc()
                : repo.findByUsernameOrderByFechaDescIdDesc(usuario());
    }

    /** ADMIN o ANALYST: ve los análisis de todos los usuarios. */
    public boolean veTodos() {
        return permisos.veTodas();
    }

    /** El análisis «id» si existe y lo ha guardado el usuario conectado (sea cual sea su rol). */
    @Transactional(readOnly = true)
    public Optional<AnalisisLogGuardado> buscar(Long id) {
        return repo.findById(id).filter(a -> a.getUsername().equals(usuario()));
    }

    /** Borra el análisis «id» si lo ha guardado el usuario conectado. False si no existe o no es suyo. */
    @Transactional
    public boolean borrar(Long id) {
        Optional<AnalisisLogGuardado> a = buscar(id);
        a.ifPresent(repo::delete);
        return a.isPresent();
    }

    /** El resultado guardado, para mostrarlo con la misma tabla que el análisis recién hecho. */
    public AnalisisLog resultado(AnalisisLogGuardado a) {
        try {
            return json.readValue(a.getResultado(), AnalisisLog.class);
        } catch (JsonProcessingException e) {
            throw new IllegalStateException("No se ha podido leer el análisis guardado", e);
        }
    }

    /** El fichero que se descarga: los datos del análisis y su resultado, en JSON legible. */
    public byte[] descarga(AnalisisLogGuardado a) {
        Map<String, Object> datos = new LinkedHashMap<>();
        datos.put("fichero", a.getFichero()); // Nombre del fichero de logs.
        datos.put("usuario", a.getUsername()); // Usuario de la aplicación que lo ha analizado.
        datos.put("fecha", a.getFecha().toString()); // Fecha y hora del análisis.
        datos.put("bbdd", a.getBbdd()); // BBDD objetivo; null si solo análisis estático.
        datos.put("estatico", a.isEstatico()); // Casilla «Análisis estático».
        datos.put("analyze", a.isAnalyze()); // Casilla «Análisis dinámico».
        try {
            // El AnalisisLog de la API en JSON, con el resultado del análisis (punto 3.3).
            datos.put("analisis", json.readTree(a.getResultado()));
            return json.writerWithDefaultPrettyPrinter().writeValueAsBytes(datos);
        } catch (JsonProcessingException e) {
            throw new IllegalStateException("No se ha podido leer el análisis guardado", e);
        }
    }

    /** Usuario conectado: en la lista, sus análisis se muestran enteros y con sus acciones. */
    public String usuario() {
        return SecurityContextHolder.getContext().getAuthentication().getName();
    }
}
