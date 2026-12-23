package es.tfg.sqlanalyzer;

import es.tfg.sqlanalyzer.api.ApiNoDisponibleException;
import es.tfg.sqlanalyzer.api.ApiPythonClient;
import es.tfg.sqlanalyzer.api.ExtraccionLog;
import es.tfg.sqlanalyzer.api.ExtraccionLog.ConsultaLog;
import es.tfg.sqlanalyzer.api.BbddRegistrada;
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
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.when;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.multipart;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

/** Módulo 3, puntos 3.1 (carga del fichero de logs) y 3.2 (búsqueda de sus consultas). */
@SpringBootTest
@AutoConfigureMockMvc
@WithMockUser(roles = "ANALYST")
class LogsTests {

    private static final String LOG = "INFO arrancando\nHibernate: select * from clientes where id_cliente=?\n";

    @Autowired
    MockMvc mvc;

    @MockitoBean
    ApiPythonClient api;

    // Punto 3.2: lo que devuelve la API simulada al buscar las consultas de LOG.
    private static final ExtraccionLog UNA = new ExtraccionLog(List.of(new ConsultaLog(2,
            "select * from clientes where id_cliente=?", "select * from clientes where id_cliente=$1", List.of(), 1)), 1);

    @BeforeEach
    void apiSimulada() {
        when(api.extraerLog(anyString())).thenReturn(UNA);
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
           .andExpect(flash().attribute("aviso", "Fichero «app.txt» cargado (1 KB, 2 líneas): 1 consulta encontrada."));

        LogCargado log = (LogCargado) sesion.getAttribute("logCargado");
        assertThat(log.texto()).isEqualTo(LOG);
        assertThat(log.bbdd()).isNull();
        assertThat(log.estatico()).isTrue();
        assertThat(log.analyze()).isTrue();

        mvc.perform(get("/logs").session(sesion))
           .andExpect(content().string(containsString("Fichero cargado")))
           .andExpect(content().string(containsString("Ninguna (solo análisis estático)")))
           .andExpect(content().string(containsString("Sí (pglast)")))
           .andExpect(content().string(containsString("Sí (EXPLAIN)")))
           .andExpect(content().string(containsString("Hibernate: select * from clientes where id_cliente=?")));
    }

    @Test
    // Punto 3.2: cada consulta en la tabla con su línea; con los valores del log o como consulta parametrizada.
    void muestraLasConsultasEncontradas() throws Exception {
        when(api.extraerLog(LOG)).thenReturn(new ExtraccionLog(List.of(
                new ConsultaLog(2, "select * from t where id=?", "select * from t where id=5", List.of("5"), 1),
                new ConsultaLog(7, "select * from t where id=?", "select * from t where id=$1", List.of(), 1),
                new ConsultaLog(9, "select count(*) from t", "select count(*) from t", List.of(), 0)), 3));
        MockHttpSession sesion = new MockHttpSession();
        mvc.perform(multipart("/logs").file(fichero(LOG.getBytes(StandardCharsets.UTF_8))).session(sesion).with(csrf()))
           .andExpect(flash().attribute("aviso", "Fichero «app.txt» cargado (1 KB, 2 líneas): 3 consultas encontradas."));
        mvc.perform(get("/logs").session(sesion))
           .andExpect(content().string(containsString("select * from t where id=5")))
           .andExpect(content().string(containsString("Con los valores del log: 5")))
           .andExpect(content().string(containsString("select * from t where id=$1")))
           .andExpect(content().string(containsString("El log no trae los valores")))
           .andExpect(content().string(containsString("select count(*) from t")))
           .andExpect(content().string(not(containsString("Todavía no se ha analizado"))));
    }

    @Test
    // Si la API devuelve menos consultas que las encontradas (límite), lo dice.
    void avisaDelLimite() throws Exception {
        when(api.extraerLog(anyString())).thenReturn(new ExtraccionLog(List.of(
                new ConsultaLog(1, "select 1", "select 1", List.of(), 0)), 20000));
        mvc.perform(multipart("/logs").file(fichero(LOG.getBytes(StandardCharsets.UTF_8))).with(csrf()))
           .andExpect(flash().attribute("aviso",
                   "Fichero «app.txt» cargado (1 KB, 2 líneas): 20000 consultas encontradas (se muestran las 1 primeras)."));
    }

    @Test
    // Un log sin entradas «Hibernate:».
    void logSinConsultas() throws Exception {
        when(api.extraerLog(anyString())).thenReturn(new ExtraccionLog(List.of(), 0));
        mvc.perform(multipart("/logs").file(fichero("INFO arrancando".getBytes(StandardCharsets.UTF_8))).with(csrf()))
           .andExpect(flash().attribute("aviso",
                   "Fichero «app.txt» cargado (1 KB, 1 línea): no tiene ninguna entrada «Hibernate:» (¿spring.jpa.show-sql=true?)."));
    }

    @Test
    // Sin la API Python: el fichero queda cargado, sin consultas, y se dice por qué.
    void sinApi() throws Exception {
        when(api.extraerLog(anyString())).thenThrow(new ApiNoDisponibleException("La API Python no responde", null));
        MockHttpSession sesion = new MockHttpSession();
        mvc.perform(multipart("/logs").file(fichero(LOG.getBytes(StandardCharsets.UTF_8))).session(sesion).with(csrf()))
           .andExpect(flash().attribute("aviso", "Fichero «app.txt» cargado (1 KB, 2 líneas)."))
           .andExpect(flash().attribute("error", "No se han podido buscar sus consultas: La API Python no responde"));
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

        assertThat(LogCargado.leer("a.txt", utf8, null, true, true).texto()).isEqualTo(texto);
        assertThat(LogCargado.leer("a.txt", conBom, null, true, true).texto()).isEqualTo(texto);
        assertThat(LogCargado.leer("a.txt", ("\uFEFF" + texto).getBytes(StandardCharsets.UTF_16LE), null, true, true).texto())
                .isEqualTo(texto);
        assertThat(LogCargado.leer("a.txt", texto.getBytes(Charset.forName("windows-1252")), null, true, true).texto())
                .isEqualTo(texto);
    }

    @Test
    // La vista previa: las 15 primeras líneas, recortadas a 200 caracteres.
    void vistaPrevia() {
        String largo = "x".repeat(250);
        String texto = largo + "\n" + "linea\n".repeat(20);
        String vista = LogCargado.leer("a.txt", texto.getBytes(StandardCharsets.UTF_8), null, true, true).vistaPrevia();
        assertThat(vista.lines().count()).isEqualTo(15);
        assertThat(vista.lines().findFirst().orElseThrow()).isEqualTo("x".repeat(200) + "…");
    }
}
