package es.tfg.sqlanalyzer.controller;

import es.tfg.sqlanalyzer.api.ApiNoDisponibleException;
import es.tfg.sqlanalyzer.api.ApiPythonClient;
import es.tfg.sqlanalyzer.api.AnalisisLog;
import es.tfg.sqlanalyzer.form.AnalisisForm;
import es.tfg.sqlanalyzer.logs.LogCargado;
import es.tfg.sqlanalyzer.model.AnalisisLogGuardado;
import es.tfg.sqlanalyzer.service.AnalisisLogsGuardados;
import es.tfg.sqlanalyzer.service.BbddsObjetivo;
import jakarta.servlet.http.HttpSession;
import org.springframework.http.ContentDisposition;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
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

    private static final String NO_EXISTE = "Ese análisis guardado no existe (o no es tuyo).";

    private final ApiPythonClient api; // Cliente de la API Python que busca y analiza las consultas del log cargado.
    private final BbddsObjetivo bbddsObjetivo; // Servicio que devuelve las BBDD objetivo del usuario (módulo 1).
    private final AnalisisLogsGuardados guardados; // Punto 3.4: los análisis guardados en H2.

    // Constructor que inyecta el cliente de la API, el servicio de BBDD objetivo y los análisis guardados.
    public LogsController(ApiPythonClient api, BbddsObjetivo bbddsObjetivo, AnalisisLogsGuardados guardados) {
        this.api = api;
        this.bbddsObjetivo = bbddsObjetivo;
        this.guardados = guardados;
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
        modeloGuardados(model);
        return "logs";
    }

    @GetMapping("/guardados/{id}")
    // Punto 3.4: muestra un análisis guardado con la misma tabla que el análisis recién hecho.
    public String verGuardado(@PathVariable Long id, Model model, HttpSession sesion, RedirectAttributes ra) {
        // El análisis guardado «id» si existe y lo ha guardado el usuario conectado (sea cual sea su rol).
        AnalisisLogGuardado guardado = guardados.buscar(id).orElse(null);
        if (guardado == null) { // No existe o no es suyo.
            ra.addFlashAttribute("error", NO_EXISTE);
            return "redirect:/logs";
        }
        model.addAttribute("bbdds", bbddsObjetivo(model)); // Las BBDD objetivo del usuario (módulo 1) para el formulario de análisis del módulo 2.
        model.addAttribute("log", sesion.getAttribute(SESION_LOG)); // El log cargado en la sesión, si hay alguno.
        model.addAttribute("extraccion", guardados.resultado(guardado)); // El análisis guardado «id» (punto 3.4) para mostrarlo como el análisis recién hecho (puntos 3.2 y 3.3).
        model.addAttribute("guardado", guardado); // El análisis guardado «id» para mostrar su fecha, usuario y fichero.
        modeloGuardados(model);
        return "logs";
    }

    @GetMapping("/guardados/{id}/descargar")
    // Punto 3.4: descarga el análisis guardado en JSON (con el fichero, el usuario, la fecha y las opciones).
    public ResponseEntity<byte[]> descargarGuardado(@PathVariable Long id) {
        // El análisis guardado «id» si existe y lo ha guardado el usuario conectado (sea cual sea su rol).
        return guardados.buscar(id)
                .map(g -> ResponseEntity.ok()
                        .header(HttpHeaders.CONTENT_DISPOSITION, ContentDisposition.attachment()
                                .filename("analisis-log-" + g.getId() + ".json").build().toString())
                        .contentType(MediaType.APPLICATION_JSON)
                        .body(guardados.descarga(g)))
                .orElseGet(() -> ResponseEntity.notFound().build());
    }

    @PostMapping("/guardados/{id}/borrar")
    // Punto 3.4: borra el análisis guardado (USUARIO: solo los suyos).
    public String borrarGuardado(@PathVariable Long id, RedirectAttributes ra) {
        // Borra el análisis «id» si lo ha guardado el usuario conectado.
        if (guardados.borrar(id)) {
            ra.addFlashAttribute("aviso", "Se ha borrado el análisis guardado.");
        // No existe o no es suyo.
        } else {
            ra.addFlashAttribute("error", NO_EXISTE);
        }
        return "redirect:/logs";
    }

    @PostMapping("/guardados/{id}/consultas/{n}")
    // Lleva la consulta distinta n de un análisis guardado al módulo 2, con las opciones con que se analizó.
    public String analizarGuardadoEnModulo2(@PathVariable Long id, @PathVariable int n, RedirectAttributes ra) {
        AnalisisLogGuardado guardado = guardados.buscar(id).orElse(null);
        AnalisisLog analisis = guardado == null ? null : guardados.resultado(guardado);
        if (analisis == null || n < 1 || n > analisis.grupos().size()) {
            ra.addFlashAttribute("error", NO_EXISTE);
            return "redirect:/logs";
        }
        return alModulo2(analisis.grupos().get(n - 1).consulta().analizable(), guardado.getBbdd(),
                guardado.isEstatico(), guardado.isAnalyze(), ra);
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
        String texto;
        // Lee el fichero como texto. IllegalArgumentException si no es un fichero de texto.
        try {
            texto = LogCargado.texto(fichero.getBytes());
        } catch (IllegalArgumentException e) {
            ra.addFlashAttribute("error", "«" + nombre + "» no es un fichero de texto.");
            return "redirect:/logs";
        }
        // En la sesión, el fichero sin su texto (solo la vista previa).
        LogCargado log = LogCargado.leer(nombre, fichero.getSize(), texto, destino, estatico, analyze);
        sesion.setAttribute(SESION_LOG, log);
        sesion.removeAttribute(SESION_CONSULTAS);
        String cargado = "Fichero «" + nombre + "» cargado (" + log.tamano() + ", " + log.lineas()
                + (log.lineas() == 1 ? " línea)" : " líneas)");
        // Puntos 3.2 y 3.3: la API busca sus consultas y analiza cada consulta distinta como en el módulo 2.
        // Si no responde, el fichero queda cargado, sin consultas.
        try {
            AnalisisLog analisis = api.analizarLog(texto, destino, estatico, analyze);
            sesion.setAttribute(SESION_CONSULTAS, analisis);
            // Punto 3.4: si tiene consultas, el análisis se guarda.
            String guardado = "";
            if (analisis.total() > 0) {
                guardados.guardar(log, analisis);
                guardado = " Se ha guardado en «Análisis guardados».";
            }
            ra.addFlashAttribute("aviso", cargado + ": " + encontradas(analisis) + guardado);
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
        return alModulo2(analisis.grupos().get(n - 1).consulta().analizable(), log.bbdd(), log.estatico(),
                log.analyze(), ra);
    }

    // El formulario del módulo 2 relleno con la consulta y las opciones, sin enviarlo.
    private static String alModulo2(String sql, String bbdd, boolean estatico, boolean analyze, RedirectAttributes ra) {
        AnalisisForm form = new AnalisisForm();
        form.setSql(sql);
        form.setBbddDestino(bbdd);
        form.setAnalisisEstatico(estatico);
        form.setPermitirAnalyze(analyze);
        ra.addFlashAttribute("form", form);
        return "redirect:/analisis";
    }

    // Punto 3.4: los análisis guardados de la lista, si ve los de todos (columna Usuario) y quién es (de los ajenos solo
    // se muestran el fichero y el usuario).
    private void modeloGuardados(Model model) {
        model.addAttribute("guardados", guardados.listar());
        model.addAttribute("veTodos", guardados.veTodos());
        model.addAttribute("yo", guardados.usuario());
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
