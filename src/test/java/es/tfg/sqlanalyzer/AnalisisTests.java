package es.tfg.sqlanalyzer;

import es.tfg.sqlanalyzer.api.AnalisisConsulta;
import es.tfg.sqlanalyzer.api.ApiNoDisponibleException;
import es.tfg.sqlanalyzer.api.ApiPythonClient;
import es.tfg.sqlanalyzer.api.BbddRegistrada;
import es.tfg.sqlanalyzer.api.ErrorDdl;
import es.tfg.sqlanalyzer.api.Hallazgo;
import es.tfg.sqlanalyzer.api.NodoPlan;
import es.tfg.sqlanalyzer.api.PlanEjecucion;
import es.tfg.sqlanalyzer.api.Rutina;
import es.tfg.sqlanalyzer.api.SentenciaRutina;
import es.tfg.sqlanalyzer.api.Recomendacion;
import es.tfg.sqlanalyzer.api.TareaIa;
import es.tfg.sqlanalyzer.model.BbddPropietario;
import es.tfg.sqlanalyzer.repository.BbddPropietarioRepository;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.security.test.context.support.WithMockUser;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.mock.web.MockHttpSession;
import org.springframework.test.web.servlet.MockMvc;

import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;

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
        when(api.analizarConsulta("SELECT 1", "CONSULTA", "mia", true, true, true, true)).thenReturn(recibido("CONSULTA", "mia"));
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
        when(api.analizarConsulta("CALL p()", "PROCEDIMIENTO", null, true, true, true, true)).thenReturn(recibido("PROCEDIMIENTO", null));
        mvc.perform(post("/analisis").with(csrf())
                .param("sql", "CALL p()").param("tipo", "PROCEDIMIENTO").param("bbddDestino", ""))
           .andExpect(content().string(containsString(
                   "SQL correcto (procedimiento, SelectStmt) sin BBDD objetivo: solo análisis estático.")));
        verify(api).analizarConsulta("CALL p()", "PROCEDIMIENTO", null, true, true, true, true);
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
        verify(api, never()).analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean(), anyBoolean(), anyBoolean());
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Si la API rechaza la BBDD (por ejemplo, se ha borrado justo antes), se muestra su motivo.
    void erroresDeLaApiSeMuestran() throws Exception {
        when(api.analizarConsulta("SELECT 1", "CONSULTA", "mia", true, true, true, true)).thenReturn(conError(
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
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean(), anyBoolean(), anyBoolean()))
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
        when(api.analizarConsulta("SELECT * FORM clientes", "CONSULTA", null, true, true, true, true)).thenReturn(conError(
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
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean(), anyBoolean(), anyBoolean())).thenReturn(new AnalisisConsulta(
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
        when(api.analizarConsulta("SELECT 1", "CONSULTA", null, true, false, true, true)).thenReturn(new AnalisisConsulta(true,
                List.of(), "CONSULTA", null, null, null, "SelectStmt", null, List.of(), "fp", List.of(), List.of(),
                "DQL", false, "DQL: ..."));
        // Una casilla desmarcada no se envía: solo su marca oculta «_formatear».
        mvc.perform(post("/analisis").with(csrf())
                .param("sql", "SELECT 1").param("tipo", "CONSULTA").param("_formatear", "on"))
           .andExpect(content().string(containsString("-- No se ha pedido formatear el SQL")));
        verify(api).analizarConsulta("SELECT 1", "CONSULTA", null, true, false, true, true);
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Parte 2: los avisos que no impiden el análisis (por ejemplo, que no se haya podido formatear) se muestran.
    void avisosDeLaApi() throws Exception {
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean(), anyBoolean(), anyBoolean())).thenReturn(new AnalisisConsulta(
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
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean(), anyBoolean(), anyBoolean())).thenReturn(conHallazgos(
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
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean(), anyBoolean(), anyBoolean()))
                .thenReturn(conHallazgos(List.of()));
        mvc.perform(post("/analisis").with(csrf()).param("sql", "select id from clientes").param("tipo", "CONSULTA"))
           .andExpect(content().string(containsString("No se han detectado malas prácticas estructurales.")));
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Parte 3: con la casilla «Análisis estático» desmarcada se pide sin él y se indica en el panel.
    void sinAnalisisEstatico() throws Exception {
        when(api.analizarConsulta("SELECT 1", "CONSULTA", null, false, true, true, true)).thenReturn(conHallazgos(null));
        mvc.perform(post("/analisis").with(csrf())
                .param("sql", "SELECT 1").param("tipo", "CONSULTA").param("formatear", "true")
                .param("_analisisEstatico", "on"))
           .andExpect(content().string(containsString("No se ha pedido el análisis estático.")));
        verify(api).analizarConsulta("SELECT 1", "CONSULTA", null, false, true, true, true);
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Parte 4: un SELECT con BBDD objetivo admite EXPLAIN; se dice en Resultado. Sin parámetros: «tiene sus valores».
    void selectConBbddAdmiteExplain() throws Exception {
        when(api.analizarConsulta("SELECT 1", "CONSULTA", "mia", true, true, true, true)).thenReturn(recibido("CONSULTA", "mia"));
        mvc.perform(post("/analisis").with(csrf())
                .param("sql", "SELECT 1").param("tipo", "CONSULTA").param("bbddDestino", "mia"))
           .andExpect(content().string(containsString(">EXPLAIN</span>")))
           .andExpect(content().string(containsString("DQL: admite EXPLAIN; se analizará su plan de ejecución en «mia»")))
           .andExpect(content().string(containsString("— (tiene sus valores)")));
    }

    // --- Parte 6: valores → EXPLAIN (ANALYZE, BUFFERS) ---

    private static AnalisisConsulta sinParametros(PlanEjecucion plan) {
        return new AnalisisConsulta(true, List.of(), "CONSULTA", "mia", "17.6", null, "SelectStmt", null, List.of(),
                "fp", List.of("a"), List.of(), "DQL", true, "DQL: admite EXPLAIN; ...", List.of(), plan);
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // La casilla «Permitir EXPLAIN ANALYZE» desmarcada llega a la API como analyze=false.
    void laCasillaAnalyzeLlegaALaApi() throws Exception {
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean(), anyBoolean(), anyBoolean()))
                .thenReturn(sinParametros(null));
        mvc.perform(post("/analisis").with(csrf()).param("sql", "SELECT 1").param("tipo", "CONSULTA")
                .param("bbddDestino", "mia").param("analisisEstatico", "true").param("formatear", "true")
                .param("_permitirAnalyze", "on"));
        verify(api).analizarConsulta("SELECT 1", "CONSULTA", "mia", true, true, false, true);
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Con ANALYZE: los tiempos, las filas reales × bucles, los bloques y la marca si la estimación se equivoca ×10.
    void conAnalyzeSeMuestranLosDatosReales() throws Exception {
        var plan = new PlanEjecucion("ANALYZE", List.of(), 180.0, List.of(
                new NodoPlan(0, "Hash Join", null, null, 5, 180, 50, 12, List.of(), 3.25, 1200.0, 1L, 40L, 2L, 24.0),
                new NodoPlan(1, "Seq Scan", "a", null, 0, 150, 10000, 8, List.of(), 1.5, 10000.0, 1L, 38L, 2L, 1.0),
                new NodoPlan(1, "Index Scan", "b", "b_pkey", 0.2, 8, 1, 4, List.of(), 0.0, 0.0, 0L, 0L, 0L, null)),
                null, null, null, null, null, true, 0.125, 3.5);
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean(), anyBoolean(), anyBoolean()))
                .thenReturn(sinParametros(plan));
        mvc.perform(post("/analisis").with(csrf())
                .param("sql", "select ...").param("tipo", "CONSULTA").param("bbddDestino", "mia"))
           .andExpect(content().string(containsString("EXPLAIN (ANALYZE, BUFFERS)")))
           .andExpect(content().string(containsString("Ejecutada en solo lectura y deshecha (ROLLBACK): no se ha modificado nada.")))
           .andExpect(content().string(containsString("Planificación: 0,125 ms · Ejecución: 3,500 ms")))
           .andExpect(content().string(containsString("<th>Filas reales × bucles</th>")))
           .andExpect(content().string(containsString("1.200 × 1")))
           .andExpect(content().string(containsString(">×24</span>")))
           .andExpect(content().string(containsString("38 / 2")))
           .andExpect(content().string(containsString("No se ha llegado a ejecutar")))
           .andExpect(content().string(containsString("las estadísticas pueden estar desactualizadas")));
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Un DML se ejecuta (no en solo lectura) y se deshace.
    void dmlConAnalyzeSeDeshace() throws Exception {
        var plan = new PlanEjecucion("ANALYZE", List.of(), 8.0, List.of(
                new NodoPlan(0, "ModifyTable", "a", null, 0, 8, 0, 0, List.of("Operation: Delete"), 0.5, 0.0, 1L, 3L, 0L, 1.0)),
                null, null, null, null, null, false, 0.1, 0.6);
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean(), anyBoolean(), anyBoolean()))
                .thenReturn(sinParametros(plan));
        mvc.perform(post("/analisis").with(csrf())
                .param("sql", "delete from a where id = 1").param("tipo", "CONSULTA").param("bbddDestino", "mia"))
           .andExpect(content().string(containsString("Ejecutada y deshecha (ROLLBACK): ningún cambio se ha guardado.")))
           .andExpect(content().string(not(containsString("las estadísticas pueden estar desactualizadas"))));
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Sin ejecutar (casilla desmarcada, nextval()...): EXPLAIN con su motivo y sin las columnas reales.
    void sinAnalyzePlanEstimadoConSuMotivo() throws Exception {
        String motivo = "No se ejecuta: usa nextval() (las secuencias no vuelven atrás), y ROLLBACK no lo deshace. "
                + "Plan estimado, la consulta no se ha ejecutado.";
        var plan = new PlanEjecucion("EXPLAIN", List.of(), 0.01, List.of(
                new NodoPlan(0, "Result", null, null, 0, 0.01, 1, 8, List.of())),
                null, null, null, null, motivo, null, null, null);
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean(), anyBoolean(), anyBoolean()))
                .thenReturn(sinParametros(plan));
        mvc.perform(post("/analisis").with(csrf())
                .param("sql", "select nextval('s')").param("tipo", "CONSULTA").param("bbddDestino", "mia"))
           .andExpect(content().string(containsString(">EXPLAIN</span>")))
           .andExpect(content().string(containsString(motivo)))
           .andExpect(content().string(containsString("Coste total estimado: 0,01")))
           .andExpect(content().string(not(containsString("Filas reales"))))
           .andExpect(content().string(not(containsString("Planificación:"))));
    }

    @Test
    // La respuesta JSON de la API de la parte 6 se lee en los records.
    void elPlanRealSeLeeDelJsonDeLaApi() throws Exception {
        var p = json.readValue("""
                {"modo": "ANALYZE", "motivo": null, "solo_lectura": true, "tiempo_planificacion": 0.1,
                 "tiempo_ejecucion": 2.5, "parametros": [], "coste": 8.3, "error": null, "linea": null,
                 "columna": null, "marca": null, "nodos": [{"nivel": 0, "tipo": "Seq Scan", "relacion": "a",
                 "indice": null, "coste_inicio": 0, "coste_total": 8.3, "filas": 10, "ancho": 4, "detalles": [],
                 "tiempo": 0.02, "filas_reales": 100, "bucles": 1, "bloques_memoria": 5, "bloques_disco": 1,
                 "desviacion": 10.0}]}
                """, PlanEjecucion.class);
        org.junit.jupiter.api.Assertions.assertTrue(p.analyze() && p.soloLectura());
        org.junit.jupiter.api.Assertions.assertEquals(2.5, p.tiempoEjecucion());
        var n = p.nodos().get(0);
        org.junit.jupiter.api.Assertions.assertEquals(100.0, n.filasReales());
        org.junit.jupiter.api.Assertions.assertEquals(5L, n.bloquesMemoria());
        org.junit.jupiter.api.Assertions.assertTrue(n.desviado());
    }

    // --- Parte 5: parámetros → EXPLAIN (GENERIC_PLAN) ---

    private static AnalisisConsulta conPlan(PlanEjecucion plan) {
        return new AnalisisConsulta(true, List.of(), "CONSULTA", "mia", "17.6", null, "SelectStmt", null, List.of(),
                "fp", List.of("pedidos", "clientes"), List.of(), "DQL", true, "DQL: admite EXPLAIN; ...", List.of(1, 2),
                plan);
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Con parámetros, el plan genérico: cada nodo con su nivel (sangría), relación, índice, costes, filas y detalles.
    void conParametrosSeMuestraElPlanGenerico() throws Exception {
        var plan = new PlanEjecucion("GENERIC_PLAN", List.of(1, 2), 30.25, List.of(
                new NodoPlan(0, "Hash Join", null, null, 1.5, 30.25, 100, 40,
                        List.of("Join Type: Inner", "Hash Cond: (p.cliente_id = c.id)")),
                new NodoPlan(1, "Seq Scan", "pedidos p", null, 0, 20, 100, 20, List.of("Filter: (total > $1)")),
                new NodoPlan(2, "Index Scan", "clientes c", "clientes_pkey", 0.15, 1.2, 1, 20,
                        List.of("Index Cond: (id = $2)"))), null, null, null, null);
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean(), anyBoolean(), anyBoolean())).thenReturn(conPlan(plan));
        mvc.perform(post("/analisis").with(csrf())
                .param("sql", "select ...").param("tipo", "CONSULTA").param("bbddDestino", "mia"))
           .andExpect(content().string(containsString(">$1, $2</dd>")))
           .andExpect(content().string(containsString("EXPLAIN (GENERIC_PLAN)")))
           .andExpect(content().string(containsString("Plan genérico para cualquier valor de $1, $2: la consulta no se ha ejecutado.")))
           .andExpect(content().string(containsString("Coste total estimado: 30,25")))
           .andExpect(content().string(containsString("class=\"plan-nivel-2\"")))
           .andExpect(content().string(containsString("usando clientes_pkey")))
           .andExpect(content().string(containsString("en pedidos p")))
           .andExpect(content().string(containsString("Hash Cond: (p.cliente_id = c.id)")))
           .andExpect(content().string(containsString("0,15 … 1,20")))
           .andExpect(content().string(not(containsString("su plan se obtendrá con EXPLAIN (ANALYZE, BUFFERS)"))));
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Si PostgreSQL no puede planificarla (tabla que no existe...), el error con su línea, columna y marca.
    void errorAlPlanificarConSuPosicion() throws Exception {
        var plan = new PlanEjecucion("GENERIC_PLAN", List.of(1), null, List.of(),
                "PostgreSQL no ha podido planificar la consulta: relation \"no_existe\" does not exist", 2, 6,
                "from no_existe\n     ^");
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean(), anyBoolean(), anyBoolean())).thenReturn(conPlan(plan));
        mvc.perform(post("/analisis").with(csrf())
                .param("sql", "select *\nfrom no_existe\nwhere id = $1").param("tipo", "CONSULTA").param("bbddDestino", "mia"))
           .andExpect(content().string(containsString("relation &quot;no_existe&quot; does not exist")))
           .andExpect(content().string(containsString("Línea 2, columna 6:")))
           .andExpect(content().string(containsString("from no_existe\n     ^")))
           .andExpect(content().string(not(containsString("Coste total estimado"))));
    }

    @Autowired
    private com.fasterxml.jackson.databind.ObjectMapper json;

    @Test
    // La respuesta JSON de la API (nombres con «_») se lee en los records del plan.
    void elPlanSeLeeDelJsonDeLaApi() throws Exception {
        var r = json.readValue("""
                {"valido": true, "errores": [], "tipo": "CONSULTA", "bbdd": "mia", "version": "17.6", "marca": null,
                 "sentencia": "SelectStmt", "formateado": null, "avisos": [], "fingerprint": "fp", "tablas": ["a"],
                 "hallazgos": [], "categoria": "DQL", "explain": true, "motivo": "DQL: ...", "parametros": [1],
                 "plan": {"modo": "GENERIC_PLAN", "parametros": [1], "coste": 8.29, "error": null, "linea": null,
                          "columna": null, "marca": null, "nodos": [{"nivel": 0, "tipo": "Index Scan", "relacion": "a",
                          "indice": "a_pkey", "coste_inicio": 0.29, "coste_total": 8.29, "filas": 1, "ancho": 36,
                          "detalles": ["Index Cond: (id = $1)"]}]}}
                """, AnalisisConsulta.class);
        org.junit.jupiter.api.Assertions.assertEquals(List.of(1), r.parametros());
        var nodo = r.plan().nodos().get(0);
        org.junit.jupiter.api.Assertions.assertEquals(0.29, nodo.costeInicio());
        org.junit.jupiter.api.Assertions.assertEquals(8.29, nodo.costeTotal());
        org.junit.jupiter.api.Assertions.assertEquals("a_pkey", nodo.indice());
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Parte 4: un DDL (o un VACUUM...) se queda en el análisis estático; el panel Explain Plan dice por qué.
    void ddlSoloAnalisisEstatico() throws Exception {
        String motivo = "DDL: las sentencias de definición (CREATE, ALTER, DROP...) no tienen plan de ejecución:"
                + " solo análisis estático";
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean(), anyBoolean(), anyBoolean())).thenReturn(
                new AnalisisConsulta(true, List.of(), "CONSULTA", "mia", "17.6", null, "IndexStmt", null, List.of(),
                        "fp", List.of("clientes"), List.of(), "DDL", false, motivo));
        mvc.perform(post("/analisis").with(csrf())
                .param("sql", "create index on clientes (nombre)").param("tipo", "CONSULTA").param("bbddDestino", "mia"))
           .andExpect(content().string(containsString(">Solo análisis estático</span>")))
           .andExpect(content().string(containsString(motivo)))
           .andExpect(content().string(not(containsString("Admite EXPLAIN"))));
    }

    // --- Parte 7.1: motor de reglas y recomendaciones ---

    private static AnalisisConsulta conRecomendaciones(PlanEjecucion plan, List<Recomendacion> recomendaciones) {
        return new AnalisisConsulta(true, List.of(), "CONSULTA", "mia", "17.6", null, "SelectStmt", null, List.of(),
                "fp", List.of("pedidos"), List.of(), "DQL", true, "DQL: admite EXPLAIN; ...", List.of(), plan,
                recomendaciones);
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Cada recomendación con su gravedad, su origen, el nodo del plan, la evidencia, el hallazgo que confirma y el
    // SQL propuesto; y el nodo marcado en la tabla del plan.
    void seMuestranLasRecomendaciones() throws Exception {
        var plan = new PlanEjecucion("ANALYZE", List.of(), 2268.0, List.of(
                new NodoPlan(0, "Seq Scan", "pedidos", null, 0, 2268, 500, 26,
                        List.of("Filter: (lower((estado)::text) = 'pendiente'::text)"),
                        120.0, 100000.0, 1L, 768L, 0L, 200.0)),
                null, null, null, null, null, true, 0.5, 130.0);
        var recomendaciones = List.of(
                new Recomendacion("INDICE_EXPRESION", "GRAVE", "lower(estado) en el filtro impide usar un índice",
                        "Crea el índice sobre la expresión lower(estado)",
                        "Seq Scan en pedidos: lee 100.000 filas y se queda con 0", "CREATE INDEX ON pedidos (lower(estado));",
                        "pglast + EXPLAIN", true, 0, List.of("FUNCION_EN_COLUMNA")),
                new Recomendacion("PARAMETROS_SIN_VALORES", "INFO", "La consulta tiene parámetros sin valor ($1)",
                        "Escribe la consulta con valores reales", null, null, "pglast", true, null, List.of()));
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean(), anyBoolean(), anyBoolean()))
                .thenReturn(conRecomendaciones(plan, recomendaciones));
        mvc.perform(post("/analisis").with(csrf())
                .param("sql", "select ...").param("tipo", "CONSULTA").param("bbddDestino", "mia"))
           .andExpect(content().string(containsString(">Grave</span>")))
           .andExpect(content().string(containsString("lower(estado) en el filtro impide usar un índice")))
           .andExpect(content().string(containsString("pglast + EXPLAIN · con datos reales (EXPLAIN ANALYZE)")))
           .andExpect(content().string(containsString("Nodo del plan: Seq Scan en pedidos")))
           .andExpect(content().string(containsString("Evidencia: Seq Scan en pedidos: lee 100.000 filas y se queda con 0")))
           .andExpect(content().string(containsString("Confirma el hallazgo estático FUNCION_EN_COLUMNA")))
           .andExpect(content().string(containsString("→ Crea el índice sobre la expresión lower(estado)")))
           .andExpect(content().string(containsString("CREATE INDEX ON pedidos (lower(estado));</pre>")))
           .andExpect(content().string(containsString(">Info</span>")))
           .andExpect(content().string(containsString("El SQL propuesto no se ejecuta")))
           .andExpect(content().string(containsString("title=\"Ver el panel Recomendaciones\">Recomendación</span>")));
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Con plan y sin patologías, el panel lo dice; sin plan, remite a las malas prácticas.
    void sinRecomendaciones() throws Exception {
        var plan = new PlanEjecucion("ANALYZE", List.of(), 8.3, List.of(
                new NodoPlan(0, "Index Scan", "a", "a_pkey", 0.29, 8.3, 1, 9, List.of())),
                null, null, null, null, null, true, 0.1, 0.05);
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean(), anyBoolean(), anyBoolean()))
                .thenReturn(conRecomendaciones(plan, List.of()));
        mvc.perform(post("/analisis").with(csrf())
                .param("sql", "select ...").param("tipo", "CONSULTA").param("bbddDestino", "mia"))
           .andExpect(content().string(containsString("El plan no muestra ninguna de las patologías del motor de reglas.")))
           .andExpect(content().string(not(containsString(">Recomendación</span>"))));
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean(), anyBoolean(), anyBoolean()))
                .thenReturn(conRecomendaciones(null, List.of()));
        mvc.perform(post("/analisis").with(csrf())
                .param("sql", "select ...").param("tipo", "CONSULTA").param("bbddDestino", "mia"))
           .andExpect(content().string(containsString("Sin plan de ejecución no hay recomendaciones del motor de reglas")));
    }

    @Test
    // La respuesta JSON de la API de la parte 7.1 se lee en los records.
    void lasRecomendacionesSeLeenDelJsonDeLaApi() throws Exception {
        var r = json.readValue("""
                {"valido": true, "errores": [], "tipo": "CONSULTA", "categoria": "DQL", "explain": true,
                 "parametros": [], "plan": null, "recomendaciones": [{"codigo": "SEQ_SCAN_SIN_INDICE",
                 "gravedad": "AVISO", "mensaje": "m", "recomendacion": "r", "evidencia": "e",
                 "sql": "CREATE INDEX ON a (nombre);", "origen": "EXPLAIN", "confirmada": true, "nodo": 0,
                 "relacionados": []}]}
                """, AnalisisConsulta.class);
        var rec = r.recomendaciones().get(0);
        org.junit.jupiter.api.Assertions.assertEquals("CREATE INDEX ON a (nombre);", rec.sql());
        org.junit.jupiter.api.Assertions.assertEquals(0, rec.nodo());
        org.junit.jupiter.api.Assertions.assertTrue(rec.confirmada());
        org.junit.jupiter.api.Assertions.assertEquals(java.util.Set.of(0), r.nodosConRecomendacion());
    }

    // --- Partes 7.2 y 7.3: IA local (Ollama) en segundo plano ---

    // Respuesta de la API con la tarea de IA que ha creado (parte 7.3: la crea /analisis con los hechos).
    private static AnalisisConsulta conTareaIa(TareaIa tarea) {
        var r = recibido("CONSULTA", "mia");
        return new AnalisisConsulta(r.valido(), r.errores(), r.tipo(), r.bbdd(), r.version(), r.marca(), r.sentencia(),
                r.formateado(), r.avisos(), r.fingerprint(), r.tablas(), r.hallazgos(), r.categoria(), r.explain(),
                r.motivo(), r.parametros(), r.plan(), r.recomendaciones(), tarea);
    }

    private static TareaIa pendiente(String id) {
        return new TareaIa(id, "analisis", "pendiente", 0, null, null, 0.0);
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // La casilla viene marcada: se pide a la API que la IA redacte el análisis (ia = true).
    void seLePideALaApiQueRedacteConIa() throws Exception {
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean(), anyBoolean(), anyBoolean()))
                .thenReturn(recibido("CONSULTA", "mia"));
        mvc.perform(post("/analisis").with(csrf()).param("sql", "SELECT 1").param("tipo", "CONSULTA").param("bbddDestino", "mia"));
        verify(api).analizarConsulta("SELECT 1", "CONSULTA", "mia", true, true, true, true);
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // El análisis se muestra sin esperar a la IA: la página lleva la URL de la tarea para que ia.js pregunte. Lo que
    // lleva redactado (las secciones) se reenvía tal cual.
    void laTareaDeIaSeMuestraSinEsperarla() throws Exception {
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean(), anyBoolean(), anyBoolean()))
                .thenReturn(conTareaIa(pendiente("abc123")));
        var sesion = new MockHttpSession();
        mvc.perform(post("/analisis").with(csrf()).session(sesion)
                .param("sql", "SELECT 1").param("tipo", "CONSULTA").param("bbddDestino", "mia"))
           .andExpect(content().string(containsString("Análisis con IA (Ollama)")))
           .andExpect(content().string(containsString("data-tarea-ia=\"/analisis/ia/abc123\"")))
           .andExpect(content().string(containsString("Esperando a Ollama…")))
           .andExpect(content().string(containsString("la opinión estática es suya y no está confirmada")))
           .andExpect(content().string(containsString("pero nunca contradice al motor de reglas")))
           .andExpect(content().string(containsString("La consulta reescrita solo se muestra si PostgreSQL verifica")))
           .andExpect(content().string(containsString("/js/ia.js")));
        // ia.js pregunta por la tarea con la misma sesión: la WebApp la reenvía a la API.
        var seccion = Map.<String, Object>of("seccion", "legibilidad", "titulo", "Explicación de las malas prácticas",
                "estado", "hecha", "confirmada", true,
                "items", List.of(Map.of("ref", "H1", "titulo", "SELECT *", "texto", "Trae todas las columnas.")));
        when(api.tareaIa("abc123")).thenReturn(new TareaIa("abc123", "analisis", "en_curso", null,
                Map.of("modelo", "qwen2.5-coder:3b", "secciones", List.of(seccion)), null, 3.2));
        mvc.perform(get("/analisis/ia/abc123").session(sesion))
           .andExpect(status().isOk())
           .andExpect(jsonPath("$.estado").value("en_curso"))
           .andExpect(jsonPath("$.resultado.secciones[0].seccion").value("legibilidad"))
           .andExpect(jsonPath("$.resultado.secciones[0].items[0].texto").value("Trae todas las columnas."));
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Solo se pueden consultar las tareas creadas en la propia sesión: las demás, 404 sin preguntar a la API.
    void noSePuedeConsultarUnaTareaAjena() throws Exception {
        mvc.perform(get("/analisis/ia/de-otro")).andExpect(status().isNotFound());
        verify(api, never()).tareaIa(anyString());
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Tarea caducada en la API: 404 (ia.js lo explica).
    void tareaCaducada() throws Exception {
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean(), anyBoolean(), anyBoolean()))
                .thenReturn(conTareaIa(pendiente("vieja")));
        var sesion = new MockHttpSession();
        mvc.perform(post("/analisis").with(csrf()).session(sesion).param("sql", "SELECT 1").param("tipo", "CONSULTA"));
        when(api.tareaIa("vieja")).thenReturn(null);
        mvc.perform(get("/analisis/ia/vieja").session(sesion)).andExpect(status().isNotFound());
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Ollama no disponible: se dice por qué y el resto del análisis se muestra igual.
    void sinOllamaElAnalisisSeMuestraIgual() throws Exception {
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean(), anyBoolean(), anyBoolean()))
                .thenReturn(conTareaIa(new TareaIa(null, "analisis", "error", null, null,
                        "Ollama no responde en http://ollama:11434: no se puede conectar", 0.0)));
        mvc.perform(post("/analisis").with(csrf()).param("sql", "SELECT 1").param("tipo", "CONSULTA").param("bbddDestino", "mia"))
           .andExpect(content().string(containsString("SQL correcto (consulta, SelectStmt) para «mia»")))
           .andExpect(content().string(containsString("IA no disponible: Ollama no responde en http://ollama:11434: no se puede conectar. El resto del análisis no depende de ella.")))
           .andExpect(content().string(not(containsString("data-tarea-ia"))));
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Casilla «Redactar con IA local» desmarcada: se pide el análisis sin IA (ia = false).
    void sinLaCasillaNoSePideNadaALaIa() throws Exception {
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean(), anyBoolean(), anyBoolean()))
                .thenReturn(recibido("CONSULTA", "mia"));
        mvc.perform(post("/analisis").with(csrf()).param("sql", "SELECT 1").param("tipo", "CONSULTA")
                .param("_redactarIa", "on"))
           .andExpect(content().string(containsString("No se ha pedido la redacción con IA.")));
        verify(api).analizarConsulta("SELECT 1", "CONSULTA", null, true, true, true, false);
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // SQL con error de sintaxis: no hay panel de IA.
    void conErrorDeSintaxisNoHayPanelDeIa() throws Exception {
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean(), anyBoolean(), anyBoolean()))
                .thenReturn(conError(new ErrorDdl("syntax error at or near \"FORM\"", 1, 10), "SELECT * FORM a"));
        mvc.perform(post("/analisis").with(csrf()).param("sql", "SELECT * FORM a").param("tipo", "CONSULTA"))
           .andExpect(content().string(not(containsString("Análisis con IA (Ollama)"))));
    }

    // --- Procedimientos, funciones y DO: sentencias del cuerpo ---

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Con los valores del CALL: la sentencia (WHERE id = 5) con los mismos paneles que una consulta (malas prácticas,
    // plan de EXPLAIN ANALYZE, SQL formateado y recomendaciones), sin aviso.
    void laSentenciaDelProcedimientoSeAnalizaComoUnaConsulta() throws Exception {
        var analyze = new PlanEjecucion("ANALYZE", List.of(), 8.29, List.of(new NodoPlan(0, "Index Scan", "mi_tabla",
                "mi_tabla_pkey", 0.29, 8.29, 1, 40, List.of("Index Cond: (id = 5)"), 0.015, 1.0, 1L, 3L, 0L, 1.0)),
                null, null, null, null, null, true, 0.1, 0.04);
        var sentencia = new AnalisisConsulta(true, List.of(), "CONSULTA", "mia", "17.6", null, "SelectStmt",
                "SELECT *\nFROM mi_tabla\nWHERE id = 5", List.of(), "fp", List.of("mi_tabla"),
                List.of(new Hallazgo("SELECT_ASTERISCO", "AVISO", "SELECT *: se leen todas las columnas",
                        "Escribe solo las columnas", null, null, null)),
                "DQL", true, "DQL: ...", List.of(), analyze,
                List.of(new Recomendacion("REGLA", "INFO", "Mensaje de la regla", "Haz esto", null, null, null, false,
                        null, List.of())));
        var rutina = new Rutina("PROCEDIMIENTO", "consultar_tabla", "plpgsql", List.of(new SentenciaRutina(8,
                "SELECT * FROM mi_tabla WHERE id = p_id", "SELECT * FROM mi_tabla WHERE id = 5", List.of(),
                List.of("p_id = 5"), null, sentencia)), 0, null);
        var procedimiento = new AnalisisConsulta(true, List.of(), "PROCEDIMIENTO", "mia", "17.6", null,
                "CreateFunctionStmt", null, List.of(), "fp", List.of(), List.of(), "DDL", false, "DDL: ...", List.of(),
                null, List.of(), null, rutina);
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean(), anyBoolean(), anyBoolean()))
                .thenReturn(procedimiento);
        mvc.perform(post("/analisis").with(csrf()).param("sql", "CREATE PROCEDURE ...").param("tipo", "PROCEDIMIENTO")
                .param("bbddDestino", "mia"))
           .andExpect(content().string(containsString("Sentencias del cuerpo · Procedimiento consultar_tabla (plpgsql)")))
           .andExpect(content().string(containsString("Sentencia 1 de 1 · línea 8")))
           .andExpect(content().string(containsString("Con los valores de la llamada: p_id = 5")))
           .andExpect(content().string(containsString("SELECT * FROM mi_tabla WHERE id = 5")))
           // Los paneles de una consulta.
           .andExpect(content().string(containsString("Malas prácticas detectadas")))
           .andExpect(content().string(containsString("SELECT *: se leen todas las columnas")))
           .andExpect(content().string(containsString("Ejecutada en solo lectura y deshecha (ROLLBACK)")))
           .andExpect(content().string(containsString("Index Cond: (id = 5)")))
           .andExpect(content().string(containsString("SELECT *\nFROM mi_tabla\nWHERE id = 5")))
           .andExpect(content().string(containsString("Mensaje de la regla")))
           .andExpect(content().string(not(containsString("alert-aviso"))))
           // Una sola vez: los paneles del CREATE no se muestran.
           .andExpect(content().string(not(containsString("DDL: ...</div>"))));
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Sin CALL: cada sentencia parametrizada, con su plan genérico y el aviso de por qué.
    void sinLlamadaLaSentenciaParametrizadaConSuAviso() throws Exception {
        var plan = new PlanEjecucion("GENERIC_PLAN", List.of(1), 8.29, List.of(
                new NodoPlan(0, "Index Scan", "mi_tabla", "mi_tabla_pkey", 0.29, 8.29, 1, 40, List.of())),
                null, null, null, null);
        var sentencia = new AnalisisConsulta(true, List.of(), "CONSULTA", "mia", "17.6", null, "SelectStmt", null,
                List.of(), "fp", List.of("mi_tabla"), List.of(), "DQL", true, "DQL: ...", List.of(1), plan);
        var aviso = "No hay ninguna llamada (CALL) que dé valores a sus parámetros: se analiza como consulta "
                + "parametrizada ($1 = p_id), con su plan genérico y sin ejecutarla.";
        var rutina = new Rutina("PROCEDIMIENTO", "consultar_tabla", "plpgsql", List.of(
                new SentenciaRutina(8, "SELECT * FROM mi_tabla WHERE id = p_id", "SELECT * FROM mi_tabla WHERE id = $1",
                        List.of("p_id"), List.of(), aviso, sentencia),
                new SentenciaRutina(12, "SELECT 1", "SELECT 1", List.of(), sentencia)), 0, null);
        var procedimiento = new AnalisisConsulta(true, List.of(), "PROCEDIMIENTO", "mia", "17.6", null,
                "CreateFunctionStmt", null, List.of(), "fp", List.of(), List.of(), "DDL", false, "DDL: ...", List.of(),
                null, List.of(), null, rutina);
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean(), anyBoolean(), anyBoolean()))
                .thenReturn(procedimiento);
        mvc.perform(post("/analisis").with(csrf()).param("sql", "CREATE PROCEDURE ...").param("tipo", "PROCEDIMIENTO")
                .param("bbddDestino", "mia"))
           .andExpect(content().string(containsString("Sentencia 1 de 2 · línea 8")))
           .andExpect(content().string(containsString("Sentencia 2 de 2 · línea 12")))
           .andExpect(content().string(containsString("SELECT * FROM mi_tabla WHERE id = $1")))
           .andExpect(content().string(containsString(aviso)))
           .andExpect(content().string(containsString("Plan genérico para cualquier valor de $1: la consulta no se ha ejecutado.")))
           .andExpect(content().string(not(containsString("Con los valores de la llamada"))));
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Con IA: cada sentencia tiene su panel de IA con su tarea, y la WebApp deja consultarlas todas.
    void cadaSentenciaTieneSuTareaDeIa() throws Exception {
        var sentencia1 = new AnalisisConsulta(true, List.of(), "CONSULTA", "mia", "17.6", null, "SelectStmt", null,
                List.of(), "fp", List.of(), List.of(), "DQL", true, "DQL: ...", List.of(), null, List.of(),
                new TareaIa("t-1", "analisis", "pendiente", 0, null, null, 0.0));
        var sentencia2 = new AnalisisConsulta(true, List.of(), "CONSULTA", "mia", "17.6", null, "SelectStmt", null,
                List.of(), "fp", List.of(), List.of(), "DQL", true, "DQL: ...", List.of(), null, List.of(),
                new TareaIa("t-2", "analisis", "pendiente", 1, null, null, 0.0));
        var rutina = new Rutina("FUNCION", "f", "sql", List.of(
                new SentenciaRutina(3, "SELECT 1", "SELECT 1", List.of(), sentencia1),
                new SentenciaRutina(4, "SELECT 2", "SELECT 2", List.of(), sentencia2)), 0, null);
        var funcion = new AnalisisConsulta(true, List.of(), "PROCEDIMIENTO", "mia", "17.6", null,
                "CreateFunctionStmt", null, List.of(), "fp", List.of(), List.of(), "DDL", false, "DDL: ...", List.of(),
                null, List.of(), null, rutina);
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean(), anyBoolean(), anyBoolean()))
                .thenReturn(funcion);
        var sesion = new org.springframework.mock.web.MockHttpSession();
        mvc.perform(post("/analisis").with(csrf()).session(sesion).param("sql", "CREATE FUNCTION ...")
                .param("tipo", "PROCEDIMIENTO").param("bbddDestino", "mia").param("redactarIa", "true"))
           .andExpect(content().string(containsString("data-tarea-ia=\"/analisis/ia/t-1\"")))
           .andExpect(content().string(containsString("data-tarea-ia=\"/analisis/ia/t-2\"")));
        when(api.tareaIa("t-2")).thenReturn(new TareaIa("t-2", "analisis", "en_curso", 0, null, null, 1.0));
        mvc.perform(get("/analisis/ia/t-2").session(sesion)).andExpect(status().isOk());
    }

    @Test
    @WithMockUser(username = "pepe", roles = "USUARIO")
    // Una rutina de la que no se pueden sacar sentencias (otro lenguaje): el motivo.
    void rutinaSinSentenciasMuestraElMotivo() throws Exception {
        var rutina = new Rutina("FUNCION", "f", "plpython3u", List.of(), 0,
                "Está escrita en plpython3u: solo se analizan las sentencias de las rutinas en SQL o PL/pgSQL.");
        var funcion = new AnalisisConsulta(true, List.of(), "PROCEDIMIENTO", null, null, null, "CreateFunctionStmt",
                null, List.of(), "fp", List.of(), List.of(), "DDL", false, "DDL: ...", List.of(), null, List.of(), null,
                rutina);
        when(api.analizarConsulta(anyString(), anyString(), any(), anyBoolean(), anyBoolean(), anyBoolean(), anyBoolean()))
                .thenReturn(funcion);
        mvc.perform(post("/analisis").with(csrf()).param("sql", "CREATE FUNCTION ...").param("tipo", "PROCEDIMIENTO"))
           .andExpect(content().string(containsString("Función f (plpython3u)")))
           .andExpect(content().string(containsString("solo se analizan las sentencias de las rutinas en SQL o PL/pgSQL")))
           .andExpect(content().string(not(containsString("Analizar esta sentencia"))));
    }
}
