package es.tfg.sqlanalyzer;

import es.tfg.sqlanalyzer.api.ApiNoDisponibleException;
import es.tfg.sqlanalyzer.api.ApiPythonClient;
import es.tfg.sqlanalyzer.api.AnalisisConsulta;
import es.tfg.sqlanalyzer.api.AnalisisLog;
import es.tfg.sqlanalyzer.api.AnalisisLog.GrupoLog;
import es.tfg.sqlanalyzer.api.AnalisisLog.ConsultaLog;
import es.tfg.sqlanalyzer.api.Hallazgo;
import es.tfg.sqlanalyzer.api.PlanEjecucion;
import es.tfg.sqlanalyzer.api.Recomendacion;
import es.tfg.sqlanalyzer.api.BbddRegistrada;
import es.tfg.sqlanalyzer.form.AnalisisForm;
import es.tfg.sqlanalyzer.logs.LogCargado;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.mock.web.MockHttpSession;
import org.springframework.mock.web.MockMultipartFile;
import org.springframework.security.test.context.support.WithMockUser;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;

import java.nio.charset.Charset;
import java.nio.charset.StandardCharsets;
import java.time.OffsetDateTime;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.hamcrest.Matchers.containsString;
import static org.hamcrest.Matchers.not;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyBoolean;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.multipart;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

/** Módulo 3, puntos 3.1 (carga del fichero de logs), 3.2 (búsqueda de sus consultas) y 3.3 (análisis). */
@SpringBootTest
@AutoConfigureMockMvc
@WithMockUser(roles = "ANALYST")
class LogsTests {

    private static final String LOG = "INFO arrancando\nHibernate: select * from clientes where id_cliente=?\n";

    @Autowired
    MockMvc mvc;

    @MockitoBean
    ApiPythonClient api;

    // Punto 3.3: análisis del módulo 2 simulado, con sus hallazgos, recomendaciones y plan.
    private static AnalisisConsulta analisis(List<Hallazgo> hallazgos, PlanEjecucion plan, List<Recomendacion> recs) {
        return new AnalisisConsulta(true, List.of(), "CONSULTA", null, null, null, "SelectStmt", null, List.of(), "fp",
                List.of("t"), hallazgos, "DQL", plan != null, null, List.of(), plan, recs);
    }

    private static GrupoLog grupo(ConsultaLog c, List<Integer> lineas, AnalisisConsulta a) {
        return new GrupoLog("fp", lineas.size(), lineas, c, a);
    }

    // Lo que devuelve la API simulada al analizar LOG: una consulta, parametrizada, sin incidencias.
    private static final AnalisisLog UNA = new AnalisisLog(1, 1, List.of(grupo(new ConsultaLog(2,
            "select * from clientes where id_cliente=?", "select * from clientes where id_cliente=$1", List.of(), 1),
            List.of(2), analisis(List.of(), null, List.of()))));

    @BeforeEach
    void apiSimulada() {
        when(api.analizarLog(anyString(), any(), anyBoolean(), anyBoolean())).thenReturn(UNA);
    }

    private static MockMultipartFile fichero(byte[] contenido) {
        return new MockMultipartFile("fichero", "app.txt", "text/plain", contenido);
    }

    @Test
    // Se guarda en la sesión con sus opciones y la página muestra el resumen y las primeras líneas.
    void cargaElFicheroYLoMuestra() throws Exception {
        MockHttpSession sesion = new MockHttpSession();
        mvc.perform(multipart("/logs").file(fichero(LOG.getBytes(StandardCharsets.UTF_8)))
                        .param("bbdd", "").param("estatico", "true").param("analyze", "true").session(sesion).with(csrf()))
           .andExpect(redirectedUrl("/logs"))
           .andExpect(flash().attribute("aviso",
                   "Fichero «app.txt» cargado (1 KB, 2 líneas): 1 consulta encontrada, 1 distinta analizada. Se ha guardado en «Análisis guardados»."));
        // Punto 3.3: se analiza con las opciones elegidas.
        verify(api).analizarLog(LOG, null, true, true);

        LogCargado log = (LogCargado) sesion.getAttribute("logCargado");
        // En la sesión, sin el texto: solo la vista previa.
        assertThat(log.vistaPrevia()).isEqualTo(LOG.strip());
        assertThat(log.bbdd()).isNull();
        assertThat(log.estatico()).isTrue();
        assertThat(log.analyze()).isTrue();

        mvc.perform(get("/logs").session(sesion))
           .andExpect(content().string(containsString("Fichero cargado")))
           .andExpect(content().string(containsString("Ninguna (solo análisis estático)")))
           .andExpect(content().string(containsString("Sí (pglast)")))
           .andExpect(content().string(containsString("Sí (EXPLAIN)")))
           .andExpect(content().string(containsString("Hibernate: select * from clientes where id_cliente=?")))
           .andExpect(content().string(containsString("Ninguna</span>")));
    }

    @Test
    // Punto 3.3: cada consulta distinta en la tabla, con sus líneas, veces, incidencias y coste.
    void muestraElAnalisisDeCadaConsultaDistinta() throws Exception {
        Hallazgo asterisco = new Hallazgo("SELECT_ASTERISCO", "AVISO", "SELECT * trae todas las columnas", "r",
                null, null, null);
        Hallazgo funcion = new Hallazgo("FUNCION_EN_COLUMNA", "AVISO", "lower() en la columna", "r", null, null, null);
        Recomendacion seq = new Recomendacion("SEQ_SCAN_SIN_INDICE", "GRAVE", "Seq Scan en t", "r", null, null,
                "pglast + EXPLAIN", true, 0, List.of("FUNCION_EN_COLUMNA"));
        PlanEjecucion plan = new PlanEjecucion("ANALYZE", List.of(), 35.5, List.of(), null, null, null, null);
        when(api.analizarLog(anyString(), any(), anyBoolean(), anyBoolean())).thenReturn(new AnalisisLog(3, 2, List.of(
                grupo(new ConsultaLog(7, "select * from t where id=?", "select * from t where id=5", List.of("5"), 1),
                        List.of(2, 7), analisis(List.of(asterisco, funcion), plan, List.of(seq))),
                grupo(new ConsultaLog(9, "select count(*) from t", "select count(*) from t", List.of(), 0),
                        List.of(9), analisis(List.of(), null, List.of())))));
        MockHttpSession sesion = new MockHttpSession();
        mvc.perform(multipart("/logs").file(fichero(LOG.getBytes(StandardCharsets.UTF_8))).session(sesion).with(csrf()))
           .andExpect(flash().attribute("aviso",
                   "Fichero «app.txt» cargado (1 KB, 2 líneas): 3 consultas encontradas, 2 distintas analizadas. Se ha guardado en «Análisis guardados»."));
        mvc.perform(get("/logs").session(sesion))
           .andExpect(content().string(containsString("<td>2, 7</td>")))
           .andExpect(content().string(containsString("select * from t where id=5")))
           .andExpect(content().string(containsString("Con los valores del log: 5")))
           .andExpect(content().string(containsString("Grave: Seq Scan en t (pglast + EXPLAIN)")))
           .andExpect(content().string(containsString("Aviso: SELECT * trae todas las columnas (pglast)")))
           // Confirmado por la recomendación: no se repite.
           .andExpect(content().string(not(containsString("lower() en la columna"))))
           .andExpect(content().string(containsString("35.50 (EXPLAIN (ANALYZE, BUFFERS))")))
           .andExpect(content().string(containsString("select count(*) from t")))
           .andExpect(content().string(not(containsString("Todavía no se ha analizado"))));
    }

    @Test
    // Si la API analiza menos consultas distintas que las que hay (límite), lo dice.
    void avisaDelLimite() throws Exception {
        when(api.analizarLog(anyString(), any(), anyBoolean(), anyBoolean())).thenReturn(new AnalisisLog(200, 80,
                UNA.grupos()));
        mvc.perform(multipart("/logs").file(fichero(LOG.getBytes(StandardCharsets.UTF_8))).with(csrf()))
           .andExpect(flash().attribute("aviso",
                   "Fichero «app.txt» cargado (1 KB, 2 líneas): 200 consultas encontradas, 80 distintas (se analizan las 1 primeras). Se ha guardado en «Análisis guardados»."));
    }

    @Test
    // Un log sin entradas «Hibernate:».
    void logSinConsultas() throws Exception {
        when(api.analizarLog(anyString(), any(), anyBoolean(), anyBoolean())).thenReturn(new AnalisisLog(0, 0, List.of()));
        mvc.perform(multipart("/logs").file(fichero("INFO arrancando".getBytes(StandardCharsets.UTF_8))).with(csrf()))
           .andExpect(flash().attribute("aviso",
                   "Fichero «app.txt» cargado (1 KB, 1 línea): no tiene ninguna entrada «Hibernate:» (¿spring.jpa.show-sql=true?)."));
    }

    @Test
    // Sin la API Python: el fichero queda cargado, sin consultas, y se dice por qué.
    void sinApi() throws Exception {
        when(api.analizarLog(anyString(), any(), anyBoolean(), anyBoolean()))
                .thenThrow(new ApiNoDisponibleException("La API Python no responde", null));
        MockHttpSession sesion = new MockHttpSession();
        mvc.perform(multipart("/logs").file(fichero(LOG.getBytes(StandardCharsets.UTF_8))).session(sesion).with(csrf()))
           .andExpect(flash().attribute("aviso", "Fichero «app.txt» cargado (1 KB, 2 líneas)."))
           .andExpect(flash().attribute("error", "No se han podido analizar sus consultas: La API Python no responde"));
        assertThat(sesion.getAttribute("logCargado")).isNotNull();
        assertThat(sesion.getAttribute("consultasLog")).isNull();
    }

    @Test
    // Con una BBDD objetivo del usuario y las dos casillas desmarcadas.
    void cargaConBbddObjetivo() throws Exception {
        when(api.listarRegistro()).thenReturn(List.of(
                new BbddRegistrada("cuatro_dmb", 7, 340000, "cuatro_dmb.sql", 1, OffsetDateTime.now(), true, null)));
        MockHttpSession sesion = new MockHttpSession();
        mvc.perform(multipart("/logs").file(fichero(LOG.getBytes(StandardCharsets.UTF_8)))
                        .param("bbdd", "cuatro_dmb").session(sesion).with(csrf()))
           .andExpect(redirectedUrl("/logs"));
        LogCargado log = (LogCargado) sesion.getAttribute("logCargado");
        assertThat(log.bbdd()).isEqualTo("cuatro_dmb");
        assertThat(log.estatico()).isFalse();
        assertThat(log.analyze()).isFalse();
        verify(api).analizarLog(LOG, "cuatro_dmb", false, false);

        // El desplegable recuerda la BBDD elegida y las casillas quedan desmarcadas.
        mvc.perform(get("/logs").session(sesion))
           .andExpect(content().string(containsString("<option value=\"cuatro_dmb\" selected=\"selected\">")))
           .andExpect(content().string(not(containsString("value=\"true\" checked"))))
           .andExpect(content().string(containsString("Análisis estático</dt>")));
    }

    @Test
    // Una BBDD que no es del usuario (formulario manipulado): error y no se carga.
    void bbddAjena() throws Exception {
        MockHttpSession sesion = new MockHttpSession();
        mvc.perform(multipart("/logs").file(fichero(LOG.getBytes(StandardCharsets.UTF_8)))
                        .param("bbdd", "otra").session(sesion).with(csrf()))
           .andExpect(flash().attribute("error", "Elige una de tus BBDD objetivo del módulo 1."));
        assertThat(sesion.getAttribute("logCargado")).isNull();
    }

    @Test
    // Un .txt que en realidad es binario.
    void ficheroBinario() throws Exception {
        mvc.perform(multipart("/logs").file(fichero(new byte[]{'P', 'K', 3, 4, 0, 0})).with(csrf()))
           .andExpect(flash().attribute("error", "«app.txt» no es un fichero de texto."));
    }

    @Test
    // El botón de cada consulta lleva al módulo 2 con el formulario relleno (consulta, BBDD y casillas del log).
    void analizarEnElModulo2() throws Exception {
        MockHttpSession sesion = new MockHttpSession();
        mvc.perform(multipart("/logs").file(fichero(LOG.getBytes(StandardCharsets.UTF_8)))
                .param("estatico", "true").session(sesion).with(csrf()));
        mvc.perform(get("/logs").session(sesion))
           .andExpect(content().string(containsString("action=\"/logs/consultas/1\"")))
           .andExpect(content().string(containsString("Analizar en el módulo 2")));

        var enviado = mvc.perform(post("/logs/consultas/1").session(sesion).with(csrf()))
           .andExpect(redirectedUrl("/analisis"))
           .andReturn().getFlashMap();
        AnalisisForm form = (AnalisisForm) enviado.get("form");
        assertThat(form.getSql()).isEqualTo("select * from clientes where id_cliente=$1");
        assertThat(form.getBbddDestino()).isNull();
        assertThat(form.isAnalisisEstatico()).isTrue();
        assertThat(form.isPermitirAnalyze()).isFalse();

        // El formulario del módulo 2 sale relleno.
        mvc.perform(get("/analisis").session(sesion).flashAttr("form", form))
           .andExpect(content().string(containsString("select * from clientes where id_cliente=$1</textarea>")));

        // Una consulta que no existe (o sin fichero cargado).
        mvc.perform(post("/logs/consultas/2").session(sesion).with(csrf()))
           .andExpect(redirectedUrl("/logs"))
           .andExpect(flash().attribute("error", "Esa consulta ya no está: vuelve a cargar el fichero."));
    }

    @Test
    // Quitar el fichero cargado.
    void quitar() throws Exception {
        MockHttpSession sesion = new MockHttpSession();
        mvc.perform(multipart("/logs").file(fichero(LOG.getBytes(StandardCharsets.UTF_8))).session(sesion).with(csrf()));
        mvc.perform(post("/logs/quitar").session(sesion).with(csrf()))
           .andExpect(redirectedUrl("/logs"));
        assertThat(sesion.getAttribute("logCargado")).isNull();
        assertThat(sesion.getAttribute("consultasLog")).isNull();
        mvc.perform(get("/logs").session(sesion))
           .andExpect(content().string(not(containsString("Fichero cargado"))))
           .andExpect(content().string(containsString("Todavía no se ha analizado")));
    }

    @Test
    // Codificaciones: UTF-8 (con o sin BOM), UTF-16 con BOM (el «>» de PowerShell 5.1) y Windows-1252.
    void codificaciones() {
        String texto = "Hibernate: select * from t where nombre='Peña'";
        byte[] bomUtf8 = {(byte) 0xEF, (byte) 0xBB, (byte) 0xBF};
        byte[] utf8 = texto.getBytes(StandardCharsets.UTF_8);
        byte[] conBom = new byte[bomUtf8.length + utf8.length];
        System.arraycopy(bomUtf8, 0, conBom, 0, 3);
        System.arraycopy(utf8, 0, conBom, 3, utf8.length);

        assertThat(LogCargado.texto(utf8)).isEqualTo(texto);
        assertThat(LogCargado.texto(conBom)).isEqualTo(texto);
        assertThat(LogCargado.texto(("\uFEFF" + texto).getBytes(StandardCharsets.UTF_16LE)))
                .isEqualTo(texto);
        assertThat(LogCargado.texto(texto.getBytes(Charset.forName("windows-1252"))))
                .isEqualTo(texto);
    }

    @Test
    // La vista previa: las 15 primeras líneas, recortadas a 200 caracteres.
    void vistaPrevia() {
        String largo = "x".repeat(250);
        String texto = largo + "\n" + "linea\n".repeat(20);
        String vista = LogCargado.leer("a.txt", 0, texto, null, true, true).vistaPrevia();
        assertThat(vista.lines().count()).isEqualTo(15);
        assertThat(vista.lines().findFirst().orElseThrow()).isEqualTo("x".repeat(200) + "…");
    }
}
