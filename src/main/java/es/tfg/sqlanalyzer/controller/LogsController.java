package es.tfg.sqlanalyzer.controller;

import es.tfg.sqlanalyzer.api.ApiNoDisponibleException;
import es.tfg.sqlanalyzer.api.ApiPythonClient;
import es.tfg.sqlanalyzer.api.AnalisisLog;
import es.tfg.sqlanalyzer.form.AnalisisForm;
import es.tfg.sqlanalyzer.logs.LogCargado;
import es.tfg.sqlanalyzer.service.BbddsObjetivo;
import jakarta.servlet.http.HttpSession;
import org.springframework.stereotype.Controller;
import org.springframework.ui.Model;
import org.springframework.util.StringUtils;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.ModelAttribute;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.multipart.MultipartFile;
import org.springframework.web.servlet.mvc.support.RedirectAttributes;

import java.io.IOException;
import java.util.List;
import java.util.Locale;

/** Módulo 3: carga y análisis de logs JPA/Hibernate (.txt). */
@Controller
@RequestMapping("/logs")
public class LogsController {

    // Punto 3.1: el log cargado por el usuario, en su sesión, hasta que se analiza o se quita.
    static final String SESION_LOG = "logCargado";

    // Puntos 3.2 y 3.3: las consultas distintas del log cargado y su análisis, en la sesión junto a él.
    static final String SESION_CONSULTAS = "consultasLog";

    private final ApiPythonClient api; // Cliente de la API Python que busca y analiza las consultas del log cargado.
    private final BbddsObjetivo bbddsObjetivo; // Servicio que devuelve las BBDD objetivo del usuario (módulo 1).

    // Constructor que inyecta el cliente de la API y el servicio de BBDD objetivo.
    public LogsController(ApiPythonClient api, BbddsObjetivo bbddsObjetivo) {
        this.api = api;
        this.bbddsObjetivo = bbddsObjetivo;
    }

    @ModelAttribute("activePage")
    // Atributo de modelo que indica la página activa en la navegación.
    public String activePage() {
        return "logs";
    }

    @GetMapping
    // Muestra el formulario de carga con las BBDD objetivo del usuario y, si hay uno, el log cargado.
    public String formulario(Model model, HttpSession sesion) {
        model.addAttribute("bbdds", bbddsObjetivo(model));
        model.addAttribute("log", sesion.getAttribute(SESION_LOG));
        model.addAttribute("extraccion", sesion.getAttribute(SESION_CONSULTAS));
        return "logs";
    }

    @PostMapping
    // Punto 3.1: carga el fichero de logs con la BBDD objetivo y los análisis estático y dinámico elegidos. Si no es válido,
    // redirige con el error; si lo es, lo guarda en la sesión y redirige con el resumen.
    public String subir(@RequestParam("fichero") MultipartFile fichero,
                        @RequestParam(name = "bbdd", required = false) String bbdd,
                        @RequestParam(name = "estatico", defaultValue = "false") boolean estatico,
                        @RequestParam(name = "analyze", defaultValue = "false") boolean analyze,
                        Model model, HttpSession sesion, RedirectAttributes ra) throws IOException {
        String nombre = StringUtils.cleanPath(
                fichero.getOriginalFilename() == null ? "" : fichero.getOriginalFilename());

        // Validaciones: fichero no vacío, extensión .txt, BBDD objetivo válida (si se ha elegido).
        if (fichero.isEmpty()) {
            ra.addFlashAttribute("error", "Selecciona un fichero de logs.");
            return "redirect:/logs";
        }
        // Solo se admiten ficheros .txt (el formulario permite elegir otros, pero se puede manipular).
        if (!nombre.toLowerCase(Locale.ROOT).endsWith(".txt")) {
            ra.addFlashAttribute("error", "Solo se admiten ficheros .txt.");
            return "redirect:/logs";
        }
        // Vacía: solo análisis estático. Si no, debe ser una de las del desplegable (el formulario se puede manipular).
        String destino = StringUtils.hasText(bbdd) ? bbdd : null;
        if (destino != null && !bbddsObjetivo(model).contains(destino)) {
            ra.addFlashAttribute("error", "Elige una de tus BBDD objetivo del módulo 1.");
            return "redirect:/logs";
        }
        LogCargado log;
        // Lee el fichero y lo guarda en la sesión. IllegalArgumentException si no es un fichero de texto.
        try {
            log = LogCargado.leer(nombre, fichero.getBytes(), destino, estatico, analyze);
        } catch (IllegalArgumentException e) {
            ra.addFlashAttribute("error", "«" + nombre + "» no es un fichero de texto.");
            return "redirect:/logs";
        }
        sesion.setAttribute(SESION_LOG, log);
        sesion.removeAttribute(SESION_CONSULTAS);
        String cargado = "Fichero «" + nombre + "» cargado (" + log.tamano() + ", " + log.lineas()
                + (log.lineas() == 1 ? " línea)" : " líneas)");
        // Puntos 3.2 y 3.3: la API busca sus consultas y analiza cada consulta distinta como en el módulo 2.
        // Si no responde, el fichero queda cargado, sin consultas.
        try {
            AnalisisLog analisis = api.analizarLog(log.texto(), destino, estatico, analyze);
            sesion.setAttribute(SESION_CONSULTAS, analisis);
            ra.addFlashAttribute("aviso", cargado + ": " + encontradas(analisis));
        } catch (ApiNoDisponibleException e) {
            ra.addFlashAttribute("aviso", cargado + ".");
            ra.addFlashAttribute("error", "No se han podido analizar sus consultas: " + e.getMessage());
        }
        return "redirect:/logs";
    }

    @PostMapping("/consultas/{n}")
    // Lleva la consulta distinta n (desde 1) al módulo 2 para su análisis individual: el formulario queda relleno con
    // la consulta analizada y las opciones del log (BBDD objetivo y casillas), sin enviarlo.
    public String analizarEnModulo2(@PathVariable int n, HttpSession sesion, RedirectAttributes ra) {
        LogCargado log = (LogCargado) sesion.getAttribute(SESION_LOG);
        AnalisisLog analisis = (AnalisisLog) sesion.getAttribute(SESION_CONSULTAS);
        if (log == null || analisis == null || n < 1 || n > analisis.grupos().size()) {
            ra.addFlashAttribute("error", "Esa consulta ya no está: vuelve a cargar el fichero.");
            return "redirect:/logs";
        }
        AnalisisForm form = new AnalisisForm();
        form.setSql(analisis.grupos().get(n - 1).consulta().analizable());
        form.setBbddDestino(log.bbdd());
        form.setAnalisisEstatico(log.estatico());
        form.setPermitirAnalyze(log.analyze());
        ra.addFlashAttribute("form", form);
        return "redirect:/analisis";
    }

    @PostMapping("/quitar")
    // Quita el log cargado de la sesión.
    public String quitar(HttpSession sesion, RedirectAttributes ra) {
        sesion.removeAttribute(SESION_LOG);
        sesion.removeAttribute(SESION_CONSULTAS);
        ra.addFlashAttribute("aviso", "Se ha quitado el fichero cargado.");
        return "redirect:/logs";
    }

    // Resumen de la búsqueda y el análisis (puntos 3.2 y 3.3): cuántas consultas, cuántas distintas y si se han
    // analizado todas.
    private static String encontradas(AnalisisLog extraccion) {
        // Si no hay ninguna, avisa de que no se ha encontrado ninguna entrada «Hibernate:» (¿spring.jpa.show-sql=true?).
        if (extraccion.total() == 0) {
            return "no tiene ninguna entrada «Hibernate:» (¿spring.jpa.show-sql=true?).";
        }
        // Si hay alguna, indica cuántas y cuántas distintas se han analizado.
        String texto = extraccion.total() + (extraccion.total() == 1 ? " consulta encontrada" : " consultas encontradas")
                + ", " + extraccion.distintas() + (extraccion.distintas() == 1 ? " distinta" : " distintas");
        // La API analiza como máximo un número de consultas distintas: avisa si el log tiene más.
        return extraccion.distintas() > extraccion.grupos().size()
                ? texto + " (se analizan las " + extraccion.grupos().size() + " primeras)."
                : texto + (extraccion.distintas() == 1 ? " analizada." : " analizadas.");
    }

    // BBDD objetivo que puede elegir el usuario. Si la API no responde, ninguna y el error.
    private List<String> bbddsObjetivo(Model model) {
        try {
            return bbddsObjetivo.listar();
        } catch (ApiNoDisponibleException e) {
            model.addAttribute("error", "No se han podido leer las BBDD objetivo: " + e.getMessage());
            return List.of();
        }
    }
}
