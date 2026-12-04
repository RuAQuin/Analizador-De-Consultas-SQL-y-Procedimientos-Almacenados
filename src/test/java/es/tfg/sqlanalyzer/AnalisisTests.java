package es.tfg.sqlanalyzer;

import es.tfg.sqlanalyzer.api.AnalisisConsulta;
import es.tfg.sqlanalyzer.api.ApiNoDisponibleException;
import es.tfg.sqlanalyzer.api.ApiPythonClient;
import es.tfg.sqlanalyzer.api.BbddRegistrada;
import es.tfg.sqlanalyzer.api.ErrorDdl;
import es.tfg.sqlanalyzer.api.Hallazgo;
import es.tfg.sqlanalyzer.model.BbddPropietario;
import es.tfg.sqlanalyzer.repository.BbddPropietarioRepository;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.security.test.context.support.WithMockUser;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;

import java.time.OffsetDateTime;
import java.util.List;

import static org.hamcrest.Matchers.containsString;
import static org.hamcrest.Matchers.not;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyBoolean;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

/**
 * Módulo 2, con la API simulada. Parte 1: el SQL y la BBDD objetivo. Parte 2: error de sintaxis o SQL formateado.
 * Registro: «mia» (de pepe), «ajena» (de otro), «borrada» (ya no existe) y la copia de «mia» en otro equipo.
 */
@SpringBootTest
@AutoConfigureMockMvc
class AnalisisTests {

    private static final OffsetDateTime REGISTRADA = OffsetDateTime.parse("2026-11-24T10:15:00Z");

    @Autowired
    MockMvc mvc;

    @Autowired
    BbddPropietarioRepository propietarios;

    @MockitoBean
    ApiPythonClient api;

    @BeforeEach
    void propietariosYRegistro() {
        propietarios.deleteAll();
        propietarios.save(new BbddPropietario("mia", "pepe"));
        propietarios.save(new BbddPropietario("ajena", "otro"));
        propietarios.save(new BbddPropietario("borrada", "pepe"));
        when(api.listarRegistro()).thenReturn(List.of(
                new BbddRegistrada("mia", 1, 3, "mia_20261124_101500.dump", 900, REGISTRADA, null, "192.168.1.57:5432"),
                new BbddRegistrada("mia", 1, 3, "mia_20261124_101500.dump", 900, REGISTRADA, true, ""),
                new BbddRegistrada("ajena", 1, 5, "ajena_20261124_101500.dump", 900, REGISTRADA, true, ""),
                new BbddRegistrada("borrada", 1, 7, "borrada_20261101_090000.dump", 900, REGISTRADA, false, "")));
    }

    private static AnalisisConsulta recibido(String tipo, String bbdd) {
        return new AnalisisConsulta(true, List.of(), tipo, bbdd, bbdd == null ? null : "17.6", null, "SelectStmt",
                "SELECT 1", List.of(), "a92b7441ab59fa7b", List.of("a"), List.of(), "DQL", bbdd != null,
                bbdd != null ? "DQL: admite EXPLAIN; se analizará su plan de ejecución en «" + bbdd + "»"
                        : "DQL: admitiría EXPLAIN, pero no hay BBDD objetivo donde ejecutarlo: solo análisis estático");
    }

    // Respuesta de la API con un error (sin marca ni formato).
    private static AnalisisConsulta conError(ErrorDdl error, String marca) {
        return new AnalisisConsulta(false, List.of(error), "CONSULTA", null, null, marca, null, null, List.of(), null, List.of(), null,
                null, false, null);
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // USUARIO: en el desplegable solo sus BBDD del servidor de la aplicación que siguen existiendo.
    void usuarioSoloVeSusBbddObjetivo() throws Exception {
        mvc.perform(get("/analisis"))
           .andExpect(status().isOk())
           .andExpect(model().attribute("bbdds", List.of("mia")))
           .andExpect(content().string(containsString("Ninguna (solo análisis estático)")));
    }

    @Test
    @WithMockUser(username = "ana", roles = "ANALYST")
    // ANALYST (y ADMIN): todas, pero tampoco las borradas ni las copias de otros equipos.
    void analistaVeTodasLasBbddObjetivo() throws Exception {
        mvc.perform(get("/analisis")).andExpect(model().attribute("bbdds", List.of("mia", "ajena")));
    }

    @Test
    @WithMockUser(username = "nuevo", roles = "USUARIO")
    // Sin BBDD objetivo: se explica dónde generarlas.
    void sinBbddObjetivoSeExplicaDondeGenerarlas() throws Exception {
        mvc.perform(get("/analisis"))
           .andExpect(model().attribute("bbdds", List.of()))
           .andExpect(content().string(containsString("No tienes BBDD objetivo")));
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // La casilla «Permitir EXPLAIN ANALYZE» sustituye a las de Explain Plan y EXPLAIN ANALYZE; viene marcada.
    void formularioConLaCasillaDeExplainAnalyze() throws Exception {
        mvc.perform(get("/analisis"))
           .andExpect(content().string(containsString("Permitir EXPLAIN ANALYZE (ejecuta la consulta)")))
           .andExpect(content().string(not(containsString("Explain Plan</span>"))));
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Con su BBDD: se envía a la API y se muestra el resultado en la misma página.
    void analizaConSuBbdd() throws Exception {
        when(api.analizarConsulta("SELECT 1", "CONSULTA", "mia", true, true)).thenReturn(recibido("CONSULTA", "mia"));
        mvc.perform(post("/analisis").with(csrf())
                .param("sql", "SELECT 1").param("tipo", "CONSULTA").param("bbddDestino", "mia"))
           .andExpect(status().isOk())
           .andExpect(model().attributeExists("resultado"))
           .andExpect(content().string(containsString("SQL correcto (consulta, SelectStmt) para «mia» (PostgreSQL 17.6).")));
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Sin BBDD («Ninguna»): se envía null y solo habrá análisis estático. El tipo llega a la API.
    void sinBbddSoloAnalisisEstatico() throws Exception {
        when(api.analizarConsulta("CALL p()", "PROCEDIMIENTO", null, true, true)).thenReturn(recibido("PROCEDIMIENTO", null));
        mvc.perform(post("/analisis").with(csrf())
                .param("sql", "CALL p()").param("tipo", "PROCEDIMIENTO").param("bbddDestino", ""))
           .andExpect(content().string(containsString(
                   "SQL correcto (procedimiento, SelectStmt) sin BBDD objetivo: solo análisis estático.")));
        verify(api).analizarConsulta("CALL p()", "PROCEDIMIENTO", null, true, true);
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Una BBDD que no está en su desplegable (ajena, borrada o inventada) se rechaza sin llamar a la API.
    void bbddQueNoEstaEnElDesplegableSeRechaza() throws Exception {
        for (String bbdd : List.of("ajena", "borrada", "sqlanalyzer_repositorio")) {
            mvc.perform(post("/analisis").with(csrf())
                    .param("sql", "SELECT 1").param("tipo", "CONSULTA").param("bbddDestino", bbdd))
               .andExpect(status().isOk())
               .andExpect(model().attributeHasFieldErrors("form", "bbddDestino"))
               .andExpect(content().string(containsString("Elige una de tus BBDD objetivo del módulo 1")));
        }
        verify(api, never()).analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean());
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Si la API rechaza la BBDD (por ejemplo, se ha borrado justo antes), se muestra su motivo.
    void erroresDeLaApiSeMuestran() throws Exception {
        when(api.analizarConsulta("SELECT 1", "CONSULTA", "mia", true, true)).thenReturn(conError(
                new ErrorDdl("«mia» está en el registro, pero ya no existe en el servidor", null, null), null));
        mvc.perform(post("/analisis").with(csrf())
                .param("sql", "SELECT 1").param("tipo", "CONSULTA").param("bbddDestino", "mia"))
           .andExpect(content().string(containsString("No se ha podido analizar")))
           .andExpect(content().string(containsString("ya no existe en el servidor")))
           .andExpect(content().string(not(containsString("SQL correcto"))));
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // API parada al analizar: aviso, y el SQL escrito se conserva.
    void apiNoDisponibleAlAnalizar() throws Exception {
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean()))
                .thenThrow(new ApiNoDisponibleException("No se ha podido contactar con la API Python", null));
        mvc.perform(post("/analisis").with(csrf())
                .param("sql", "SELECT 42").param("tipo", "CONSULTA").param("bbddDestino", "mia"))
           .andExpect(status().isOk())
           .andExpect(model().attributeExists("error"))
           .andExpect(content().string(containsString("SELECT 42")));
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // API parada al leer el registro: la pantalla se abre igual, con el aviso y sin BBDD en el desplegable.
    void registroNoDisponible() throws Exception {
        when(api.listarRegistro()).thenThrow(new ApiNoDisponibleException("API parada", null));
        mvc.perform(get("/analisis"))
           .andExpect(status().isOk())
           .andExpect(model().attribute("bbdds", List.of()))
           .andExpect(content().string(containsString("No se han podido leer las BBDD objetivo")));
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Parte 2: error de sintaxis con su posición y la línea marcada con «^».
    void errorDeSintaxisConPosicionYMarca() throws Exception {
        when(api.analizarConsulta("SELECT * FORM clientes", "CONSULTA", null, true, true)).thenReturn(conError(
                new ErrorDdl("Error de sintaxis: syntax error at or near \"FORM\"", 1, 10),
                "SELECT * FORM clientes\n         ^"));
        mvc.perform(post("/analisis").with(csrf())
                .param("sql", "SELECT * FORM clientes").param("tipo", "CONSULTA").param("bbddDestino", ""))
           .andExpect(content().string(containsString("Línea 1, columna 10: Error de sintaxis")))
           .andExpect(content().string(containsString(">SELECT * FORM clientes\n         ^</pre>")))
           .andExpect(content().string(containsString("-- El SQL formateado con pglast aparecerá aquí")));
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Parte 2: el SQL formateado se muestra en su panel, escapado (el SQL puede llevar «<»).
    void sqlFormateadoEscapado() throws Exception {
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean())).thenReturn(new AnalisisConsulta(
                true, List.of(), "CONSULTA", null, null, null, "SelectStmt", "SELECT '<b>negrita</b>'\nFROM t",
                List.of(), "fp", List.of("t"), List.of(), "DQL", false, "DQL: ..."));
        mvc.perform(post("/analisis").with(csrf())
                .param("sql", "select '<b>negrita</b>' from t").param("tipo", "CONSULTA"))
           .andExpect(content().string(containsString("SELECT &#39;&lt;b&gt;negrita&lt;/b&gt;&#39;\nFROM t</pre>")))
           .andExpect(content().string(not(containsString("<b>negrita</b>"))));
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Parte 2: con la casilla «Formatear SQL» desmarcada se pide sin formato y se indica en el panel.
    void sinFormatear() throws Exception {
        when(api.analizarConsulta("SELECT 1", "CONSULTA", null, true, false)).thenReturn(new AnalisisConsulta(true,
                List.of(), "CONSULTA", null, null, null, "SelectStmt", null, List.of(), "fp", List.of(), List.of(),
                "DQL", false, "DQL: ..."));
        // Una casilla desmarcada no se envía: solo su marca oculta «_formatear».
        mvc.perform(post("/analisis").with(csrf())
                .param("sql", "SELECT 1").param("tipo", "CONSULTA").param("_formatear", "on"))
           .andExpect(content().string(containsString("-- No se ha pedido formatear el SQL")));
        verify(api).analizarConsulta("SELECT 1", "CONSULTA", null, true, false);
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Parte 2: los avisos que no impiden el análisis (por ejemplo, que no se haya podido formatear) se muestran.
    void avisosDeLaApi() throws Exception {
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean())).thenReturn(new AnalisisConsulta(
                true, List.of(), "CONSULTA", null, null, null, "SelectStmt", null,
                List.of("No se ha podido formatear el SQL (ValueError): se muestra tal cual"), "fp", List.of(), List.of(), "DQL", false,
                "DQL: ..."));
        mvc.perform(post("/analisis").with(csrf()).param("sql", "SELECT 1").param("tipo", "CONSULTA"))
           .andExpect(content().string(containsString("No se ha podido formatear el SQL (ValueError)")));
    }

    // Respuesta válida con los hallazgos indicados (null: no se ha pedido el análisis estático).
    private static AnalisisConsulta conHallazgos(List<Hallazgo> hallazgos) {
        return new AnalisisConsulta(true, List.of(), "CONSULTA", null, null, null, "UpdateStmt", null, List.of(),
                "de8bf9cebe12d3ce", List.of("clientes", "pedidos"), hallazgos, "DML", false, "DML: ...");
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Parte 3: las malas prácticas se muestran con su gravedad, su posición y marca (si la tienen) y su recomendación.
    void malasPracticasSeMuestran() throws Exception {
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean())).thenReturn(conHallazgos(
                List.of(new Hallazgo("SIN_WHERE", "GRAVE", "UPDATE sin WHERE: modifica todas las filas de la tabla",
                                "Si no es lo que quieres, añade un WHERE que limite las filas", null, null, null),
                        new Hallazgo("SELECT_ASTERISCO", "AVISO", "SELECT *: se leen todas las columnas",
                                "Escribe solo las columnas que necesitas", 1, 8, "select * from clientes\n       ^"))));
        mvc.perform(post("/analisis").with(csrf()).param("sql", "update clientes set x = 1").param("tipo", "CONSULTA"))
           .andExpect(content().string(containsString("etiqueta-grave")))
           .andExpect(content().string(containsString("UPDATE sin WHERE: modifica todas las filas de la tabla")))
           .andExpect(content().string(containsString("→ Si no es lo que quieres, añade un WHERE que limite las filas")))
           .andExpect(content().string(containsString("etiqueta-aviso")))
           .andExpect(content().string(containsString("Línea 1, columna 8:")))
           .andExpect(content().string(containsString(">select * from clientes\n       ^</pre>")))
           // Tablas y fingerprint en el panel Resultado.
           .andExpect(content().string(containsString("clientes, pedidos")))
           .andExpect(content().string(containsString("de8bf9cebe12d3ce")));
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Parte 3: sin malas prácticas se dice explícitamente.
    void sinMalasPracticas() throws Exception {
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean()))
                .thenReturn(conHallazgos(List.of()));
        mvc.perform(post("/analisis").with(csrf()).param("sql", "select id from clientes").param("tipo", "CONSULTA"))
           .andExpect(content().string(containsString("No se han detectado malas prácticas estructurales.")));
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Parte 3: con la casilla «Análisis estático» desmarcada se pide sin él y se indica en el panel.
    void sinAnalisisEstatico() throws Exception {
        when(api.analizarConsulta("SELECT 1", "CONSULTA", null, false, true)).thenReturn(conHallazgos(null));
        mvc.perform(post("/analisis").with(csrf())
                .param("sql", "SELECT 1").param("tipo", "CONSULTA").param("formatear", "true")
                .param("_analisisEstatico", "on"))
           .andExpect(content().string(containsString("No se ha pedido el análisis estático.")));
        verify(api).analizarConsulta("SELECT 1", "CONSULTA", null, false, true);
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Parte 4: un SELECT con BBDD objetivo admite EXPLAIN; se dice en Resultado y en el panel Explain Plan.
    void selectConBbddAdmiteExplain() throws Exception {
        when(api.analizarConsulta("SELECT 1", "CONSULTA", "mia", true, true)).thenReturn(recibido("CONSULTA", "mia"));
        mvc.perform(post("/analisis").with(csrf())
                .param("sql", "SELECT 1").param("tipo", "CONSULTA").param("bbddDestino", "mia"))
           .andExpect(content().string(containsString(">EXPLAIN</span>")))
           .andExpect(content().string(containsString("DQL: admite EXPLAIN; se analizará su plan de ejecución en «mia»")))
           .andExpect(content().string(containsString("Admite EXPLAIN: el plan de ejecución aparecerá aquí.")));
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Parte 4: un DDL (o un VACUUM...) se queda en el análisis estático; el panel Explain Plan dice por qué.
    void ddlSoloAnalisisEstatico() throws Exception {
        String motivo = "DDL: las sentencias de definición (CREATE, ALTER, DROP...) no tienen plan de ejecución:"
                + " solo análisis estático";
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean())).thenReturn(
                new AnalisisConsulta(true, List.of(), "CONSULTA", "mia", "17.6", null, "IndexStmt", null, List.of(),
                        "fp", List.of("clientes"), List.of(), "DDL", false, motivo));
        mvc.perform(post("/analisis").with(csrf())
                .param("sql", "create index on clientes (nombre)").param("tipo", "CONSULTA").param("bbddDestino", "mia"))
           .andExpect(content().string(containsString(">Solo análisis estático</span>")))
           .andExpect(content().string(containsString(motivo)))
           .andExpect(content().string(not(containsString("Admite EXPLAIN"))));
    }
}
