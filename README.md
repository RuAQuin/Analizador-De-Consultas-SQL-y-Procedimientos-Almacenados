# SQL Analyzer

Analizador de consultas SQL y procedimientos almacenados (TFG, Grado en Ingeniería Informática, Universidad de
Burgos). Tiene tres módulos:

| Módulo | Qué hace | Estado |
|--------|----------|--------|
| 1. Generación de BBDD | A partir de un DDL y del número de filas de cada tabla, crea la BBDD en PostgreSQL, la llena de datos, la analiza (ANALYZE), la exporta con `pg_dump` y la registra como BBDD objetivo. Opcionalmente, la restaura en el PostgreSQL de otro equipo | Hecho |
| 2. Análisis de consultas | Hecho |
| 3. Logs JPA/Hibernate | Cargar un `.txt` de logs, extraer las consultas y analizarlas | En desarrollo (hechos el 3.1, carga del fichero, y el 3.2, búsqueda de las consultas) |

## Arquitectura

```
Navegador ──► WebApp (Spring Boot, :8080) ──REST──► API Python (FastAPI, :8000) ──► PostgreSQL (:5433)
               usuarios, roles y pantallas          parseo, generación de datos,      BBDD objetivo, dumps y
               (BBDD propia H2)                     pg_dump / pg_restore              repositorio de BBDD objetivo
                                                            │
                                                            └──► Ollama (:11434, GPU): IA local que redacta (módulo 2)
```

- **La WebApp nunca se conecta a las BBDD**: solo muestra y llama a la API (`app.api.url`, variable `API_URL`).
- **La API no guarda nada entre peticiones**: la WebApp le envía en cada paso el DDL y las filas que tiene en la
  sesión del usuario.
- **Ollama solo lo usa la API** y es opcional: si no está arrancado, el análisis se hace igual sin la parte de IA.
  Las tareas de IA van en segundo plano: la página del análisis no espera al modelo (`static/js/ia.js` pregunta
  cómo va).
- La API, PostgreSQL y Ollama corren en Docker (`docker-compose.yml`) y solo se publican en `127.0.0.1`: la API no tiene
  login, así que los roles de la WebApp no se pueden saltar por ella.

La API (endpoints, pasos del módulo 1 y sus tests) se documenta en [`api-python/README.md`](api-python/README.md).

## Módulo 3: logs JPA/Hibernate

El log lo aporta el usuario: es la salida de **su** aplicación Spring Boot con `spring.jpa.show-sql=true` (y, si
quiere los valores de los `?`, `logging.level.org.hibernate.orm.jdbc.bind=TRACE`). SQLAnalyzer no lo genera.

| Punto | Qué hace | Dónde | Estado |
|-------|----------|-------|--------|
| 3.1. Carga | Subir el `.txt` con la BBDD objetivo y los análisis estático (pglast) y dinámico (EXPLAIN) con que se analizarán sus consultas | WebApp | Hecho |
| 3.2. Búsqueda de las consultas | Entradas `Hibernate:` y sus valores (`?` → valor o `$n`) | API (`plano_logs/`) | Hecho |
| 3.3. Análisis | Cada consulta distinta con el análisis del módulo 2 | API (`plano_logs/`) | Pendiente |
| 3.4. Almacenamiento | Los análisis guardados, para verlos, descargarlos y borrarlos | WebApp (H2) | Pendiente |

**3.1, carga** (`LogsController`, `logs/LogCargado`):

- Solo `.txt` de hasta 20 MB y que sea texto (un binario renombrado se rechaza). Se lee en UTF-8 (con o sin BOM),
  UTF-16 con BOM (lo que guarda el `>` de PowerShell 5.1) o, si no es UTF-8 válido, Windows-1252.
- La BBDD objetivo es una de las del usuario (las mismas que en el módulo 2, `service/BbddsObjetivo`) o ninguna
  (solo análisis estático). Las casillas «Análisis estático (pglast)» y «Análisis dinámico (EXPLAIN)» son las del
  módulo 2 y vienen marcadas.
- El fichero y sus opciones se guardan en la sesión hasta que se analiza o se quita (`POST /logs/quitar`). La página
  muestra su nombre, tamaño, líneas, opciones y las 15 primeras líneas.

**3.2, búsqueda de las consultas** (`POST /logs/extraer` de la API, ver
[`api-python/README.md`](api-python/README.md#módulo-3-logs-jpahibernate)): al cargar el fichero, la WebApp pide a
la API sus consultas y las guarda en la sesión junto a él. La tabla «Consultas encontradas» muestra cada una con su
línea y la consulta que se analizará: con los valores del log o, si no los trae, parametrizada (`$1...`). Si la API
no responde, el fichero queda cargado sin consultas y se dice por qué.

## Arrancar

Requisitos: Docker Desktop, Java 21 y Maven. Para la IA local (opcional), unos 12 GB de disco (imagen de Ollama,
~9,4 GB, y modelo, ~2 GB) y, para que vaya rápida, una GPU NVIDIA (con 4 GB de VRAM basta).

1. **API, PostgreSQL y Ollama** (desde esta carpeta; la primera vez se descarga el modelo de IA, ~2 GB):
   ```bash
   docker compose up -d --build --wait
   ```
2. **WebApp**:
   ```bash
   mvn spring-boot:run
   # o
   mvn package && java -jar target/sqlanalyzer-webapp-0.1.0.jar
   ```
3. Abrir http://localhost:8080 y entrar con uno de los usuarios iniciales (ver abajo).

Para parar: `docker compose down` (se conservan BBDD, dumps y el modelo) o `docker compose down -v` (se borran).

## Configuración de la WebApp

En `src/main/resources/application.properties`:

| Propiedad | Por defecto | Qué es |
|-----------|-------------|--------|
| `app.api.url` (variable `API_URL`) | `http://127.0.0.1:8000` | Dirección de la API Python |
| `app.api.timeout` | `10m` | Máximo que se espera la respuesta de la API (la inserción de millones de filas tarda más de 30 s). Si la API está parada se detecta enseguida: la conexión tiene su propio límite de 3 s |
| `server.servlet.session.timeout` | `30m` | Caducidad de la sesión. El progreso del módulo 1 (DDL validado, prototipo, BBDD creada...) se guarda en ella |
| `spring.datasource.url` | `./data/sqlanalyzer` | BBDD propia H2 (usuarios y propietarios de las BBDD) |

## Usuarios y roles

Las cuentas se guardan en la BBDD propia H2 (fichero `./data/sqlanalyzer`, tabla `usuarios`), con Spring Data
JPA. La primera vez que arranca la aplicación (tabla vacía) se crean dos cuentas:

| Usuario    | Contraseña    | Rol     |
|------------|---------------|---------|
| `admin`    | `admin123`    | ADMIN   |
| `analista` | `analista123` | ANALYST |

Son contraseñas de ejemplo. Se cambian con las variables `APP_ADMIN_USER`, `APP_ADMIN_PASSWORD`,
`APP_ANALYST_USER` y `APP_ANALYST_PASSWORD`, que solo tienen efecto con la tabla vacía; después, desde la pantalla
**Usuarios**.

| Rol | Puede |
|-----|-------|
| ADMIN | Todo salvo el paso 9: todas las BBDD, análisis, logs y gestión de usuarios |
| ANALYST | Todas las BBDD, análisis y logs. Sin paso 9 ni gestión de usuarios |
| USUARIO | Solo las BBDD que crea él, paso 9 (restaurar en otro servidor), análisis y logs. Sin gestión de usuarios |

- **Registro público** (`/registro`, enlazado desde el login): crea cuentas con rol USUARIO. Los roles ANALYST y
  ADMIN solo los da un administrador.
- **Gestión de usuarios** (`/usuarios`, solo ADMIN): listar, crear, editar (usuario, contraseña opcional, rol,
  habilitado) y eliminar. No se puede eliminar la propia cuenta ni dejar la aplicación sin ningún administrador.
- **Propietario de cada BBDD** (tabla `bbdd_propietarios` de H2): se apunta al crearla en el paso 5. El rol
  USUARIO solo ve en el registro sus BBDD. Si se renombra a un usuario, sus BBDD le siguen; si se elimina, quedan sin
  propietario y solo las ven ADMIN y ANALYST.
- **Descarga de dumps:** los tres roles, pero cada uno solo los de las BBDD que ha creado él. Los demás dan 404 (sin
  decir si existen).
- **Registro de BBDD objetivo (paso 8):** de las BBDD propias se ven las 7 columnas. ADMIN y ANALYST ven además las
  ajenas, pero solo su nombre: el resto de columnas sale como `???` (ni servidor, ni dump, ni tablas, filas o fecha).
  USUARIO solo ve las suyas.

## Seguridad

- Login por formulario propio (`/login`) contra la BBDD de usuarios; logout por POST que invalida la sesión.
- Contraseñas con BCrypt, nunca en claro ni en los formularios de edición.
- Autorización por rol: `/usuarios/**` solo ADMIN; el paso 9 (`/bbdd/servidor/**`, `/bbdd/restaurar`) solo USUARIO;
  `/bbdd/**`, `/analisis/**` y `/logs/**` los tres roles. Los dumps (`/bbdd/dumps/**`), solo los de las BBDD propias.
- CSRF activo en todos los formularios (incluida la subida de ficheros).
- Cabeceras: Content-Security-Policy sin scripts ni estilos inline, `frame-ancestors 'none'`, Referrer-Policy.
- Cookie de sesión `HttpOnly` y `SameSite=Strict`, caducidad 30 min, protección contra fijación de sesión.
- La contraseña del PostgreSQL de otro equipo (paso 9) solo se guarda en la sesión, nunca en H2.
- Paso 9: la BBDD viaja siempre cifrada (`sslmode=require`); si el otro servidor no admite SSL, no se envía. Antes
  se comprueba la huella SHA-256 del dump, escrita al exportarlo (paso 8).
- Páginas propias de acceso denegado (403) y de error.

## Estructura de la WebApp

```
src/main/java/es/tfg/sqlanalyzer
├── SqlAnalyzerApplication.java
├── api/           ApiPythonClient (único cliente de la API) y los records de sus respuestas
│                  (ValidacionDdl, PrototipoDatos, CreacionBbdd, InsercionDatos, AnalisisBbdd,
│                  ExportacionBbdd, RestauracionBbdd, BbddRegistrada, AnalisisConsulta, ExtraccionLog...)
├── config/        SecurityConfig, DataInitializer
├── controller/    HomeController, BbddController (módulo 1), AnalisisController (módulo 2), LogsController
│                  (módulo 3), RegistroController, UsuarioController, UploadErrorHandler
├── form/          CreacionBbddForm, ServidorForm, AnalisisForm, RegistroForm, UsuarioForm
├── logs/          LogCargado (módulo 3: el fichero de logs cargado y sus opciones)
├── model/         Usuario, Rol, BbddPropietario
├── repository/    UsuarioRepository, BbddPropietarioRepository
├── security/      UsuarioDetailsService
└── service/       UsuarioService, PermisosBbdd, BbddsObjetivo (BBDD objetivo del usuario, módulos 2 y 3)
src/main/resources
├── application.properties
├── static/css/app.css
├── static/js/carga.js   reloj de la carga de datos (paso 6)
├── static/js/ia.js      panel «Análisis con IA»: pregunta cómo va la tarea de Ollama y pinta sus secciones (7.2 a 7.4)
└── templates/           login, registro, dashboard, bbdd, analisis, logs, usuarios, usuario-form,
                         acceso-denegado, error, fragments/layout
```

## Tests

`mvn test` ejecuta los tests de la WebApp. No necesitan ni la API ni PostgreSQL: la API se sustituye por un
simulacro (`@MockitoBean ApiPythonClient`) y H2 va en memoria (`src/test/resources/application.properties`),
independiente del fichero `./data/sqlanalyzer`.

| Clase | Qué comprueba |
|-------|---------------|
| `BbddTests` | Pasos 1 a 8 del módulo 1: validación del DDL, prototipo, creación, inserción, ANALYZE, exportación, registro y descarga de dumps |
| `ServidorTests` | Paso 9: probar conexión, restaurar y recordar la contraseña solo en la sesión |
| `FilasPorDefectoTests` | Filas que se proponen por defecto en el paso 3 |
| `AnalisisTests` | Módulo 2: BBDD objetivo que ve cada rol, rechazo de BBDD ajenas, errores de sintaxis con su marca, SQL formateado (escapado), malas prácticas del análisis estático, si admite EXPLAIN o solo análisis estático, y errores de la API |
| `LogsTests` | Módulo 3: carga del fichero (opciones, BBDD ajena, binarios, codificaciones, vista previa y quitar) y consultas encontradas (tabla, límite, log sin consultas y API parada) |
| `RolesTests` | Qué ve y qué puede hacer cada rol (paso 9, registro, dumps, progreso de la carga) |
| `SecurityTests` | Redirección a login, credenciales, permisos, CSRF, validación de formularios y subida de logs |
| `UsuarioTests` | Registro público, gestión de usuarios y propietarios de las BBDD al renombrar o eliminar |

Los tests de la API se lanzan aparte con `pytest` (ver [`api-python/README.md`](api-python/README.md)).
