package es.tfg.sqlanalyzer;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import es.tfg.sqlanalyzer.api.AnalisisConsulta;
import es.tfg.sqlanalyzer.api.AnalisisLog;
import es.tfg.sqlanalyzer.api.AnalisisLog.GrupoLog;
import es.tfg.sqlanalyzer.api.ApiPythonClient;
import es.tfg.sqlanalyzer.api.AnalisisLog.ConsultaLog;
import es.tfg.sqlanalyzer.api.Hallazgo;
import es.tfg.sqlanalyzer.api.PlanEjecucion;
import es.tfg.sqlanalyzer.form.AnalisisForm;
import es.tfg.sqlanalyzer.model.AnalisisLogGuardado;
import es.tfg.sqlanalyzer.repository.AnalisisLogGuardadoRepository;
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

import java.nio.charset.StandardCharsets;
import java.time.LocalDateTime;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.hamcrest.Matchers.containsString;
import static org.hamcrest.Matchers.not;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyBoolean;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.when;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.multipart;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

/** Módulo 3, punto 3.4: almacenamiento de los análisis de logs (ver, descargar y borrar) y quién ve cada uno. */
@SpringBootTest
@AutoConfigureMockMvc
@WithMockUser(username = "analista", roles = "ANALYST")
class LogsGuardadosTests {

    private static final String LOG = "Hibernate: select * from t where id=?\n";

    @Autowired
    MockMvc mvc;

    @Autowired
    AnalisisLogGuardadoRepository repo;

    @Autowired
    ObjectMapper json;

    @MockitoBean
    ApiPythonClient api;

    // Lo que devuelve la API simulada: 3 consultas, 1 distinta, con los valores del log, un hallazgo y su plan.
    private static final AnalisisLog ANALISIS = new AnalisisLog(3, 1, List.of(new GrupoLog("fp", 3, List.of(1, 4, 9),
            new ConsultaLog(4, "select * from t where id=?", "select * from t where id=5", List.of("5"), 1),
            new AnalisisConsulta(true, List.of(), "CONSULTA", "cuatro_dmb", "17.6", null, "SelectStmt", null, List.of(),
                    "fp", List.of("t"),
                    List.of(new Hallazgo("SELECT_ASTERISCO", "AVISO", "SELECT * trae todas las columnas", "r",
                            1, 8, null)),
                    "DQL", true, null, List.of(),
                    new PlanEjecucion("ANALYZE", List.of(), 12.5, List.of(), null, null, null, null), List.of()))));

    @BeforeEach
    void preparar() {
        repo.deleteAll();
        when(api.analizarLog(anyString(), any(), anyBoolean(), anyBoolean())).thenReturn(ANALISIS);
    }

    private Long subir(MockHttpSession sesion) throws Exception {
        mvc.perform(multipart("/logs").file(new MockMultipartFile("fichero", "app.txt", "text/plain",
                        LOG.getBytes(StandardCharsets.UTF_8))).param("estatico", "true").session(sesion).with(csrf()))
           .andExpect(flash().attribute("aviso", containsString("Se ha guardado en «Análisis guardados».")));
        return repo.findAll().getFirst().getId();
    }

    private AnalisisLogGuardado guardadoDe(String username) {
        AnalisisLogGuardado a = new AnalisisLogGuardado();
        a.setUsername(username);
        a.setFecha(LocalDateTime.now());
        a.setFichero(username + ".txt");
        a.setTotal(1);
        a.setDistintas(1);
        a.setResultado("{\"total\":1,\"distintas\":1,\"grupos\":[]}");
        return repo.save(a);
    }

    @Test
    // Al analizar el log, se guarda el resultado con el usuario, el fichero y las opciones, y aparece en el panel.
    void seGuardaAlAnalizar() throws Exception {
        subir(new MockHttpSession());
        AnalisisLogGuardado a = repo.findAll().getFirst();
        assertThat(a.getUsername()).isEqualTo("analista");
        assertThat(a.getFichero()).isEqualTo("app.txt");
        assertThat(a.getBbdd()).isNull();
        assertThat(a.isEstatico()).isTrue();
        assertThat(a.isAnalyze()).isFalse();
        assertThat(a.getTotal()).isEqualTo(3);
        assertThat(a.getDistintas()).isEqualTo(1);

        mvc.perform(get("/logs"))
           .andExpect(content().string(not(containsString("Todavía no hay ningún análisis guardado"))))
           .andExpect(content().string(containsString("3 (1 distintas)")))
           .andExpect(content().string(containsString("/logs/guardados/" + a.getId() + "/descargar")));
    }

    @Test
    // Un log sin consultas no se guarda.
    void sinConsultasNoSeGuarda() throws Exception {
        when(api.analizarLog(anyString(), any(), anyBoolean(), anyBoolean())).thenReturn(new AnalisisLog(0, 0, List.of()));
        mvc.perform(multipart("/logs").file(new MockMultipartFile("fichero", "app.txt", "text/plain",
                        "nada".getBytes(StandardCharsets.UTF_8))).with(csrf()))
           .andExpect(flash().attribute("aviso", not(containsString("Se ha guardado"))));
        assertThat(repo.count()).isZero();
        mvc.perform(get("/logs")).andExpect(content().string(containsString("Todavía no hay ningún análisis guardado")));
    }

    @Test
    // Ver: la misma tabla que el análisis recién hecho, leída de H2 (aunque ya no esté el fichero en la sesión).
    void verGuardado() throws Exception {
        Long id = subir(new MockHttpSession());
        MockHttpSession otra = new MockHttpSession();
        mvc.perform(get("/logs/guardados/" + id).session(otra))
           .andExpect(status().isOk())
           .andExpect(content().string(containsString("Análisis guardado de")))
           .andExpect(content().string(containsString("select * from t where id=5")))
           .andExpect(content().string(containsString("<td>1, 4, 9</td>")))
           .andExpect(content().string(containsString("Aviso: SELECT * trae todas las columnas (pglast)")))
           .andExpect(content().string(containsString("12.50 (EXPLAIN (ANALYZE, BUFFERS))")))
           .andExpect(content().string(containsString("action=\"/logs/guardados/" + id + "/consultas/1\"")));

        // Su botón lleva al módulo 2 con las opciones con que se analizó.
        AnalisisForm form = (AnalisisForm) mvc.perform(post("/logs/guardados/" + id + "/consultas/1").with(csrf()))
           .andExpect(redirectedUrl("/analisis"))
           .andReturn().getFlashMap().get("form");
        assertThat(form.getSql()).isEqualTo("select * from t where id=5");
        assertThat(form.isAnalisisEstatico()).isTrue();
        assertThat(form.isPermitirAnalyze()).isFalse();
    }

    @Test
    // Descargar: JSON con los datos del análisis y su resultado completo.
    void descargarGuardado() throws Exception {
        Long id = subir(new MockHttpSession());
        byte[] cuerpo = mvc.perform(get("/logs/guardados/" + id + "/descargar"))
           .andExpect(status().isOk())
           .andExpect(header().string("Content-Disposition", containsString("analisis-log-" + id + ".json")))
           .andExpect(content().contentTypeCompatibleWith("application/json"))
           .andReturn().getResponse().getContentAsByteArray();
        JsonNode datos = json.readTree(cuerpo);
        assertThat(datos.get("fichero").asText()).isEqualTo("app.txt");
        assertThat(datos.get("usuario").asText()).isEqualTo("analista");
        assertThat(datos.at("/analisis/total").asInt()).isEqualTo(3);
        assertThat(datos.at("/analisis/grupos/0/consulta/analizable").asText()).isEqualTo("select * from t where id=5");
        assertThat(datos.at("/analisis/grupos/0/analisis/plan/coste").asDouble()).isEqualTo(12.5);
    }

    @Test
    // Borrar.
    void borrarGuardado() throws Exception {
        Long id = subir(new MockHttpSession());
        mvc.perform(post("/logs/guardados/" + id + "/borrar").with(csrf()))
           .andExpect(redirectedUrl("/logs"))
           .andExpect(flash().attribute("aviso", "Se ha borrado el análisis guardado."));
        assertThat(repo.count()).isZero();
        mvc.perform(get("/logs/guardados/" + id))
           .andExpect(redirectedUrl("/logs"))
           .andExpect(flash().attribute("error", "Ese análisis guardado no existe (o no es tuyo)."));
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // USUARIO: solo ve, descarga y borra los suyos (sin columna Usuario).
    void usuarioSoloLosSuyos() throws Exception {
        Long suyo = guardadoDe("pepe").getId();
        Long ajeno = guardadoDe("otro").getId();
        mvc.perform(get("/logs"))
           .andExpect(content().string(containsString("pepe.txt")))
           .andExpect(content().string(not(containsString("otro.txt"))))
           .andExpect(content().string(not(containsString("<th>Usuario</th>"))));
        mvc.perform(get("/logs/guardados/" + suyo)).andExpect(status().isOk());
        mvc.perform(get("/logs/guardados/" + ajeno)).andExpect(redirectedUrl("/logs"));
        mvc.perform(get("/logs/guardados/" + ajeno + "/descargar")).andExpect(status().isNotFound());
        mvc.perform(post("/logs/guardados/" + ajeno + "/borrar").with(csrf()))
           .andExpect(flash().attribute("error", "Ese análisis guardado no existe (o no es tuyo)."));
        mvc.perform(post("/logs/guardados/" + ajeno + "/consultas/1").with(csrf())).andExpect(redirectedUrl("/logs"));
        assertThat(repo.existsById(ajeno)).isTrue();
    }

    @Test
    // ADMIN y ANALYST (como las BBDD del módulo 1): ven todos en la lista, con la columna Usuario, pero de los ajenos
    // solo el fichero y el usuario («???» en el resto) y sin Ver, Descargar ni Borrar, que solo valen para los suyos.
    void analistaVeTodosPeroLosAjenosSinDatos() throws Exception {
        Long propio = guardadoDe("analista").getId();
        Long ajeno = guardadoDe("pepe").getId();
        mvc.perform(get("/logs"))
           .andExpect(content().string(containsString("analista.txt")))
           .andExpect(content().string(containsString("pepe.txt")))
           .andExpect(content().string(containsString("<th>Usuario</th>")))
           .andExpect(content().string(containsString("<td>???</td>")))
           .andExpect(content().string(containsString("/logs/guardados/" + propio + "/descargar")))
           .andExpect(content().string(not(containsString("/logs/guardados/" + ajeno))));
        mvc.perform(get("/logs/guardados/" + propio)).andExpect(status().isOk());
        mvc.perform(get("/logs/guardados/" + ajeno))
           .andExpect(redirectedUrl("/logs"))
           .andExpect(flash().attribute("error", "Ese análisis guardado no existe (o no es tuyo)."));
        mvc.perform(get("/logs/guardados/" + ajeno + "/descargar")).andExpect(status().isNotFound());
        mvc.perform(post("/logs/guardados/" + ajeno + "/borrar").with(csrf()))
           .andExpect(flash().attribute("error", "Ese análisis guardado no existe (o no es tuyo)."));
        mvc.perform(post("/logs/guardados/" + ajeno + "/consultas/1").with(csrf())).andExpect(redirectedUrl("/logs"));
        assertThat(repo.existsById(ajeno)).isTrue();
    }

    @Test
    @WithMockUser(username = "admin", roles = "ADMIN")
    // ADMIN, igual que ANALYST.
    void adminTampocoAbreLosAjenos() throws Exception {
        Long ajeno = guardadoDe("pepe").getId();
        mvc.perform(get("/logs"))
           .andExpect(content().string(containsString("pepe.txt")))
           .andExpect(content().string(not(containsString("/logs/guardados/" + ajeno))));
        mvc.perform(get("/logs/guardados/" + ajeno + "/descargar")).andExpect(status().isNotFound());
    }
}
