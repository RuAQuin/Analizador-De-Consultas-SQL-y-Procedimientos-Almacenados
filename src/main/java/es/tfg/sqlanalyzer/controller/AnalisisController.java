package es.tfg.sqlanalyzer.controller;

import es.tfg.sqlanalyzer.api.AnalisisConsulta;
import es.tfg.sqlanalyzer.api.ApiNoDisponibleException;
import es.tfg.sqlanalyzer.api.ApiPythonClient;
import es.tfg.sqlanalyzer.api.ErrorDdl;
import es.tfg.sqlanalyzer.api.TareaIa;
import es.tfg.sqlanalyzer.form.AnalisisForm;
import es.tfg.sqlanalyzer.service.PermisosBbdd;
import jakarta.servlet.http.HttpSession;
import jakarta.validation.Valid;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.stereotype.Controller;
import org.springframework.ui.Model;
import org.springframework.util.StringUtils;
import org.springframework.validation.BindingResult;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.ModelAttribute;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseBody;

import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;

/**
 * Módulo 2: análisis de consultas y procedimientos (análisis estático con pglast, Explain Plans, formato SQL y
 * recomendaciones). Parte 1: el SQL y la BBDD objetivo, una de las generadas en el módulo 1.
 * El resultado se muestra en la misma respuesta: no se guarda en la sesión.
 */
@Controller
@RequestMapping("/analisis")
// Controlador para el análisis de consultas SQL y procedimientos almacenados.
public class AnalisisController {

    // Parte 7.2: ids de las tareas de IA que ha creado este usuario (en su sesión): solo puede consultar las suyas.
    static final String SESION_TAREAS_IA = "tareasIa";
    private static final int MAX_TAREAS_IA = 20;

    private final ApiPythonClient api;
    // Qué BBDD puede usar el usuario conectado (USUARIO: solo las suyas).
    private final PermisosBbdd permisos;

    // Constructor que inyecta el cliente de la API y el servicio de permisos de BBDD.
    public AnalisisController(ApiPythonClient api, PermisosBbdd permisos) {
        this.api = api;
        this.permisos = permisos;
    }

    @ModelAttribute("activePage")
    // Atributo de modelo que indica la página activa en la navegación.
    public String activePage() {
        return "analisis";
    }

    @ModelAttribute("tipos")
    // Atributo de modelo que proporciona los tipos de SQL disponibles para el análisis.
    public AnalisisForm.TipoSql[] tipos() {
        return AnalisisForm.TipoSql.values();
    }

    @GetMapping
    // Muestra el formulario de análisis SQL con las BBDD objetivo que puede usar el usuario.
    public String formulario(Model model) {
        if (!model.containsAttribute("form")) {
            model.addAttribute("form", new AnalisisForm());
        }
        model.addAttribute("bbdds", bbddsObjetivo(model));
        return "analisis";
    }

    @PostMapping
    // Envía el SQL a la API con la BBDD objetivo elegida y muestra el resultado en la misma página.
    public String analizar(@Valid @ModelAttribute("form") AnalisisForm form,
                           BindingResult result,
                           Model model,
                           HttpSession sesion) {
        List<String> bbdds = bbddsObjetivo(model);
        model.addAttribute("bbdds", bbdds);

        // Vacía: solo análisis estático. Si no, debe ser una de las del desplegable (el formulario se puede manipular:
        // así un USUARIO no puede analizar una BBDD ajena ni una que no sea del módulo 1).
        String bbdd = StringUtils.hasText(form.getBbddDestino()) ? form.getBbddDestino() : null;
        if (bbdd != null && !bbdds.contains(bbdd)) {
            result.rejectValue("bbddDestino", "bbdd.ajena", "Elige una de tus BBDD objetivo del módulo 1");
        }
        if (result.hasErrors()) {
            return "analisis";
        }

        try {
            // Llama a la API para analizar la consulta o procedimiento SQL con la BBDD objetivo elegida.
            AnalisisConsulta analisis = api.analizarConsulta(form.getSql(), form.getTipo().name(), bbdd,
                    form.isAnalisisEstatico(), form.isFormatear(), form.isPermitirAnalyze());
            model.addAttribute("resultado", analisis);
            model.addAttribute("erroresAnalisis", analisis.errores().stream().map(ErrorDdl::descripcion).toList());
            // Parte 7.2: si se ha pedido y el SQL es válido, tarea de IA en segundo plano (no se espera a Ollama).
            if (form.isRedactarIa() && analisis.valido()) {
                model.addAttribute("tareaIa", crearTareaIa(form.getSql(), sesion));
            }
        } catch (ApiNoDisponibleException e) {
            model.addAttribute("error", e.getMessage());
        }
        return "analisis";
    }

    @GetMapping("/ia/{id}")
    @ResponseBody
    // Parte 7.2: cómo va la tarea de IA «id». ia.js pregunta cada poco hasta que termina. 404 si no es una tarea de
    // este usuario o ya ha caducado en la API; 503 si la API no responde.
    public ResponseEntity<TareaIa> tareaIa(@PathVariable String id, HttpSession sesion) {
        // Solo puede consultar las tareas de IA que ha creado este usuario (en su sesión). Si no es una de ellas, devuelve 404.
        if (!tareasIa(sesion).contains(id)) {
            return ResponseEntity.notFound().build();
        }
        try {
            // Llama a la API para obtener el estado de la tarea de IA «id». 404 si ya ha caducado en la API.
            TareaIa tarea = api.tareaIa(id);
            return tarea == null ? ResponseEntity.notFound().build() : ResponseEntity.ok(tarea);
        // Si la API no responde, devuelve 503 (Service Unavailable).
        } catch (ApiNoDisponibleException e) {
            return ResponseEntity.status(HttpStatus.SERVICE_UNAVAILABLE).build();
        }
    }

    // Parte 7.2: pide a la API la tarea de IA (7.2: resumen del SQL, prueba de la integración con Ollama) y guarda su
    // id en la sesión. Si la API no responde, la tarea vuelve con el error: el análisis se muestra igual.
    private TareaIa crearTareaIa(String sql, HttpSession sesion) {
        try {
            // Llama a la API para crear la tarea de IA «resumen» del SQL. Devuelve null si la API no tiene IA disponible.
            TareaIa tarea = api.crearTareaIa("resumen", sql);
            // Si la API devuelve una tarea, guarda su id en la sesión para que el usuario pueda consultarla después.
            if (tarea != null && tarea.id() != null) {
                Set<String> ids = tareasIa(sesion);
                ids.add(tarea.id());
                // Las tareas caducan en la API a los pocos minutos: basta con recordar las últimas.
                if (ids.size() > MAX_TAREAS_IA) {
                    ids.remove(ids.iterator().next());
                }
            }
            return tarea;
        // Si la API no responde, devuelve una tarea con el error para que se muestre en el análisis.
        } catch (ApiNoDisponibleException e) {
            return new TareaIa(null, "resumen", "error", null, null, e.getMessage(), 0);
        }
    }

    // Ids de las tareas de IA del usuario (se crea el conjunto la primera vez).
    @SuppressWarnings("unchecked")
    private static Set<String> tareasIa(HttpSession sesion) {
        Set<String> ids = (Set<String>) sesion.getAttribute(SESION_TAREAS_IA);
        if (ids == null) {
            ids = new LinkedHashSet<>();
            sesion.setAttribute(SESION_TAREAS_IA, ids);
        }
        return ids;
    }

    // BBDD objetivo que puede elegir el usuario: las del registro del módulo 1 (paso 8) que están en el servidor de
    // la aplicación (de las restauradas en otro equipo no se guarda la contraseña), que siguen existiendo y que el
    // usuario puede usar (ADMIN y ANALYST, todas; USUARIO, solo las suyas).
    private List<String> bbddsObjetivo(Model model) {
        try {
            return api.listarRegistro().stream()
                    .filter(r -> !StringUtils.hasText(r.servidor())) // Solo las del servidor de la aplicación (no las restauradas en otro equipo).
                    .filter(r -> Boolean.TRUE.equals(r.existe())) // Solo las que siguen existiendo (no se borró la BBDD del servidor).
                    .filter(r -> permisos.puedeUsar(r.nombre())) // Solo las que el usuario puede usar (ADMIN y ANALYST, todas; USUARIO, solo las suyas).
                    .map(r -> r.nombre()) 
                    .toList(); // Devuelve la lista de nombres de BBDD objetivo que puede elegir el usuario.
        } catch (ApiNoDisponibleException e) {
            model.addAttribute("error", "No se han podido leer las BBDD objetivo: " + e.getMessage());
            return List.of();
        }
    }
}
