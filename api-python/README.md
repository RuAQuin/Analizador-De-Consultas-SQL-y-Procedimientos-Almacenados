# SQL Analyzer · API Python

API REST (FastAPI) que consume la WebApp Spring Boot. Implementa el Módulo 1
(generación de BBDD, `plano_datos/`) paso a paso según el esquema funcional, y empieza el Módulo 2
(análisis de consultas, `plano_consultas/`). Lo del Módulo 3 (logs JPA/Hibernate) irá en su propio plano,
`plano_logs/`.

| Paso | Estado |
|------|--------|
| 1. El usuario escribe el DDL y se parsea con pglast | Hecho |
| 2.1. Se leen las FK del DDL y se ordenan las tablas con Kahn | Hecho |
| 2.2. FK de agrupación de cada tabla y formación de los árboles | Hecho |
| 2.3. Kahn entre árboles | Hecho |
| 3. Prototipo de datos (número de filas por tabla) | Hecho |
| 4. Revisión y confirmación | Hecho (junto con el paso 5) |
| 5. CREATE DATABASE / CREATE TABLE | Hecho |
| 6.1. Inserción: recorrer los árboles en orden de carga | Hecho |
| 6.2. Inserción: generar las tuplas de cada árbol en profundidad | Hecho |
| 6.3. Inserción: escribir las tuplas en PostgreSQL (tabla a tabla en orden de Kahn) | Hecho |
| 7. ANALYZE para cerrar la carga | Hecho |
| 8.1. Respaldo: COPY ... TO PROGRAM 'pg_dump -F c' | Hecho |
| 8.2. Registro de la BBDD objetivo en el repositorio | Hecho |

## Arrancar

Con Docker (desde la raíz del proyecto):

```bash
docker compose up -d --build --wait   # API en http://127.0.0.1:8000, PostgreSQL en 127.0.0.1:5433
                                      # y Ollama en http://127.0.0.1:11434 (parte 7.2 del módulo 2)
```

Los dos puertos se publican solo en `127.0.0.1`: se llega desde este equipo (la WebApp, pgAdmin, psql), pero no
desde otros equipos de la red. La API no tiene login, así que los roles de la WebApp no se pueden saltar por ella.
Conviene usar `127.0.0.1` y no `localhost`: en Windows, `localhost` prueba antes IPv6 (`::1`), donde no escucha, y
cada conexión tarda unos segundos más.

En local:

```bash
py -3.11 -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
pip install -e .
uvicorn sqlanalyzer_api.app:app --reload
```

## Endpoints

| Método | Ruta | Qué hace |
|--------|------|----------|
| GET | `/salud` | Comprueba que la API está arrancada |
| POST | `/bbdd/ddl` | Paso 1: parsea el DDL con pglast. Paso 2.1: lee las FK y ordena las tablas con Kahn. Paso 2.2: forma los árboles de agrupación. Paso 2.3: ordena los árboles con Kahn |
| POST | `/bbdd/prototipo` | Paso 3: comprueba el número de filas de cada tabla y devuelve una muestra de los datos |
| POST | `/bbdd/crear` | Pasos 4 y 5: revisa el nombre de la BBDD contra el servidor, la crea y crea sus tablas en el orden de Kahn |
| POST | `/bbdd/insertar` | Paso 6: genera las tuplas siguiendo el diagrama y las escribe tabla a tabla en el orden de Kahn |
| GET | `/bbdd/insertar/progreso/{nombre}` | Paso 6: cómo va la inserción en marcha (reloj de la carga) |
| POST | `/bbdd/analizar` | Paso 7: ANALYZE de cada tabla en el orden de Kahn para cerrar la carga |
| POST | `/bbdd/exportar` | Paso 8: respaldo con COPY ... TO PROGRAM 'pg_dump -F c' y registro como BBDD objetivo |
| GET | `/bbdd/registro` | Paso 8.2: BBDD objetivo registradas, la última primero |
| GET | `/bbdd/dumps/{fichero}` | Paso 8.1: descarga un dump |
| POST | `/bbdd/servidor/probar` | Paso 9: prueba la conexión con el PostgreSQL de otro equipo de la red |
| POST | `/bbdd/restaurar` | Paso 9: restaura el respaldo del paso 8 en el PostgreSQL de otro equipo |
| POST | `/analisis` | Módulo 2: análisis de una consulta o procedimiento (partes 1 a 7.4: parseo con pglast, SQL formateado, análisis estático, BBDD objetivo, si admite EXPLAIN, plan genérico con parámetros, EXPLAIN ANALYZE con valores, motor de reglas y, con `ia`, la tarea de IA que lo redacta y propone una reescritura verificada) |
| GET | `/ia/estado` | Parte 7.2: si Ollama está arrancado, si tiene el modelo y dónde está cargado (GPU o CPU) |
| GET | `/ia/tareas/{id}` | Partes 7.2 a 7.4: cómo va la tarea de IA (pendiente, en curso, hecha o error) y lo que lleva redactado |
| POST | `/logs/analizar` | Módulo 3, punto 3.3: busca las consultas del log, las agrupa por fingerprint y analiza una de cada grupo con el análisis del módulo 2 (sin IA) |

`POST /bbdd/ddl` recibe `{"ddl": "CREATE TABLE ..."}` y siempre responde 200:

```json
{"valido": true, "tablas": ["compras", "clientes"], "errores": [],
 "claves_foraneas": [{"tabla": "compras", "columnas": ["cliente_id"], "tabla_padre": "clientes", "columnas_padre": ["id"]}],
 "orden": [{"tabla": "clientes", "nivel": 0}, {"tabla": "compras", "nivel": 1}],
 "arboles": [{"raiz": "clientes", "nodos": [
   {"tabla": "clientes", "padre": null, "nivel": 0, "fk_agrupacion": null},
   {"tabla": "compras", "padre": "clientes", "nivel": 1, "fk_agrupacion": {"tabla": "compras", "columnas": ["cliente_id"], ...}}]}],
 "orden_carga": [{"raiz": "clientes", "nivel": 0, "depende_de": [], "referencias": []}]}

{"valido": false, "tablas": [], "errores": [{"mensaje": "Error de sintaxis: syntax error at or near \"NUL\"", "linea": 3, "columna": 19}],
 "claves_foraneas": [], "orden": [], "arboles": [], "orden_carga": []}
```

- **Paso 1** (`plano_datos/ddl.py`): solo se admiten sentencias `CREATE TABLE`; cualquier
  otra se devuelve como error indicando su línea.
- **Paso 2.1** (`plano_datos/dependencias.py`): se leen las FK de columna (`REFERENCES`) y
  de tabla (`FOREIGN KEY`). `columnas_padre` vacío significa que se referencia la PK del
  padre. `orden` es el orden topológico de Kahn (padres antes que hijas; a igual nivel,
  el orden del DDL) y `nivel` es el camino más largo desde una tabla sin padres.
  Son errores, porque PostgreSQL no podría crear las tablas solo con `CREATE TABLE`:
  una FK a una tabla no definida, una tabla definida dos veces y un ciclo de FK entre
  tablas (los ciclos no se resuelven: el error lista las FK del ciclo y recomienda
  eliminar una de ellas). Una FK de una
  tabla a sí misma sí se permite y no cuenta para el orden.
- **Paso 2.2** (`plano_datos/arboles.py`): la FK de agrupación de cada tabla es la que
  apunta al padre de nivel más alto (en empate, la primera del DDL; las autorreferencias
  no cuentan). Las tablas sin padres son raíces y cada tabla cuelga de su FK de
  agrupación, así que pertenece a un único árbol. `arboles` sigue el orden de Kahn y sus
  `nodos` van en preorden (cada tabla antes que las que cuelgan de ella). La profundidad
  de una tabla en su árbol coincide con su nivel de Kahn. Las demás FK se resolverán al
  insertar los datos y servirán para ordenar los árboles entre sí (paso 2.3).
- **Paso 2.3** (`plano_datos/orden_arboles.py`): las FK que no son de agrupación y van
  de una tabla de un árbol a una tabla de otro árbol obligan a cargar antes este último.
  Con esas aristas se aplica Kahn entre árboles (la misma función `kahn` del paso 2.1;
  a igual nivel, el orden de los árboles). `orden_carga` es la lista de árboles en orden
  de carga con su `nivel`, los árboles de los que dependen (`depende_de`) y las FK que lo
  causan (`referencias`). Aunque las tablas no tengan ciclos, los árboles sí pueden
  formarlos (una tabla de A referencia a B y otra de B a A): en ese caso se devuelve un
  error que nombra los árboles del ciclo y las FK que lo causan, sin intentar resolverlo.
  El error recomienda cambiar el orden de las columnas FK de una tabla (si tiene dos padres
  del mismo nivel, la FK de agrupación es la primera, así que escribir antes la otra la
  cambia de árbol). Solo se proponen los cambios que de verdad rompen el ciclo; si no hay
  ninguno, recomienda eliminar una de las FK que lo causan.

### Prototipo de datos (paso 3)

`POST /bbdd/prototipo` recibe el DDL y el número de filas de cada tabla (el único dato que
indica el usuario). La API no guarda nada entre peticiones, así que vuelve a analizar el
DDL (pasos 1 y 2) y, si es válido, comprueba el prototipo y devuelve una muestra:

```json
{"ddl": "CREATE TABLE ...", "filas": {"clientes": 100, "compras": 300}}

{"valido": true, "errores": [], "tablas": [
  {"tabla": "clientes", "filas": 100,
   "columnas": [{"nombre": "id", "tipo": "serial", "origen": "auto"}, {"nombre": "nombre", "tipo": "varchar(100)", "origen": "tipo"}],
   "muestra": [["(auto)", "AAA"], ["(auto)", "BBB"], ...]}, ...]}
```

`plano_datos/prototipo.py`. Los valores no tienen que ser coherentes: solo respetan el tipo
y se calculan a partir del número de fila, así que no se repiten (sirven para PK y UNIQUE):

| Tipo | Valores |
|------|---------|
| `smallint`, `integer`, `bigint` | 1, 2, 3… |
| `numeric(p,s)`, `real`, `double precision` | 1, 2, 3… dentro de la precisión |
| `varchar(n)`, `char(n)`, `text` | "AAA", "BBB"… "ZZZ", "AAAB", "BBBB"… recortado a `n` |
| `boolean` | true, false, true… |
| `date`, `timestamp`, `time` | 2024-01-01, 2024-01-02… / 00:00:00, 00:00:01… |
| `uuid` | `00000000-0000-4000-8000-000000000001`… |

- `origen` dice de dónde sale cada columna: `tipo` (según su tipo), `fk` (valor de una fila
  de la tabla padre) o `auto` (serial, IDENTITY, DEFAULT o columna generada: la rellena
  PostgreSQL y se muestra como "(auto)").
- La FK de agrupación reparte las filas en bloques consecutivos y equilibrados entre las del
  padre (6 compras y 3 clientes: 1, 1, 2, 2, 3, 3; 7 compras: 1, 1, 1, 2, 2, 3, 3), para que al
  recorrer el árbol en profundidad (paso 6.2) se cumpla `id = contador + 1`. Las demás FK, en base
  mixta para no repetir combinaciones en PK compuestas. Una FK de una tabla a sí misma queda a
  NULL si es nulable.
- La muestra tiene como mucho 5 filas por tabla, en el orden de Kahn de las tablas.
- **Avisos de coherencia** (`valido: false`): falta el número de filas de una tabla, está fuera
  de 0–100.000 o la tabla no existe; un tipo que no se sabe generar (`json`, arrays,
  `interval`…); una FK NOT NULL hacia una tabla con 0 filas; una PK o UNIQUE que repetiría
  valores (se indica a partir de qué fila).
- Las restricciones `CHECK` no se tienen en cuenta.

### Revisión, confirmación y creación (pasos 4 y 5)

En la WebApp, el botón "Confirmar y crear la BBDD" (debajo de la vista previa) llama a
`POST /bbdd/crear`, que recibe lo mismo que `/bbdd/prototipo` más el nombre de la BBDD:

```json
{"nombre": "tienda_demo", "ddl": "CREATE TABLE ...", "filas": {"clientes": 3, "compras": 6}}

{"valido": true, "errores": [], "bbdd": "tienda_demo", "esquemas": [],
 "tablas": [{"tabla": "clientes", "sentencia": "CREATE TABLE clientes (id serial PRIMARY KEY, ...)"},
            {"tabla": "compras", "sentencia": "CREATE TABLE compras (...)"}]}
```

`plano_datos/creacion.py` (con `psycopg`; la conexión sale de las variables `PG_*` de
`docker-compose.yml`, y sin ellas, de `127.0.0.1:5433` con `postgres`/`postgres`):

1. Vuelve a comprobar el DDL (pasos 1 y 2) y el prototipo (paso 3): la API no guarda nada.
2. **Revisión (paso 4)**: el nombre debe tener un formato válido, no ser una BBDD reservada
   (`postgres`, `template0`, `template1` ni la del repositorio) y no existir ya en el servidor.
   Si PostgreSQL no responde, también se avisa.
3. **Creación (paso 5)**: `CREATE DATABASE` y, en una sola transacción, `CREATE SCHEMA IF NOT EXISTS`
   de los esquemas del DDL (`ventas.clientes`) y los `CREATE TABLE` en el orden de Kahn. Las
   sentencias las regenera pglast a partir del árbol del paso 1.
4. Si falla algún `CREATE TABLE` (por ejemplo, un `CHECK` sobre una columna que no existe, que
   pglast sí parsea), se deshace la transacción y se borra la BBDD: el error indica la tabla y el
   mensaje de PostgreSQL.

#### Comprobar que la BBDD se ha creado

Las BBDD se crean en el PostgreSQL del contenedor `sqlanalyzer-postgres`, publicado en el puerto
**5433** del host. El 5432 es el PostgreSQL instalado en Windows: es otro servidor y allí no aparecen.

Con `psql` dentro del contenedor (no hace falta instalar nada):

```bash
docker exec -it sqlanalyzer-postgres psql -U postgres -c "\l"                    # BBDD del servidor
docker exec -it sqlanalyzer-postgres psql -U postgres -d tienda_demo -c "\dt"    # tablas de tienda_demo
docker exec -it sqlanalyzer-postgres psql -U postgres -d tienda_demo             # consola interactiva
```

| Comando (en la consola) | Qué muestra |
|-------------------------|-------------|
| `\l` | Todas las BBDD: la creada debe aparecer y una que haya fallado, no |
| `\dt` / `\dt ventas.*` | Tablas del esquema `public` / del esquema `ventas` |
| `\dn` | Esquemas de la BBDD |
| `\d compras` | Columnas, tipos, PK y FK de una tabla |
| `\c otra_bbdd` | Cambiar de BBDD |
| `\q` | Salir |

Las tablas están vacías hasta el paso 6 (inserción de datos): `SELECT count(*) FROM clientes;` da 0
antes de pulsar "Insertar N filas" y el número de filas indicado después.

Con un cliente gráfico (pgAdmin, DBeaver...): host `127.0.0.1`, puerto `5433`, usuario y contraseña
`postgres`, BBDD `postgres` (desde ella se ven todas las demás).

Para repetir una prueba con el mismo nombre, se borra la BBDD:

```bash
docker exec -it sqlanalyzer-postgres psql -U postgres -c "DROP DATABASE tienda_demo WITH (FORCE);"
```

### Inserción de datos (paso 6)

`plano_datos/insercion.py` sigue el sub-diagrama «Inserción de datos» en tres pasos:

- **6.1. Recorrer los árboles en orden de carga** (hecho): `recorrer_arboles(arboles, orden_carga)`
  devuelve los árboles uno a uno («Siguiente árbol» … «¿Último árbol?») en el orden del paso 2.3,
  con un `EstadoCarga` compartido: un contador de filas por tabla (para `id = contador + 1`) y los
  árboles ya cargados. Comprueba que los árboles de los que depende cada uno ya se han cargado y no
  recorre nada si hay un ciclo entre árboles.
- **6.2. Generar las tuplas de cada árbol en profundidad** (hecho): `generar_tuplas(arbol_a_cargar,
  generador)` sigue los bucles interiores del diagrama: genera una tupla de la raíz (id = contador + 1),
  después sus tuplas hijas y, bajo cada una, sus nietas; cuando no quedan, sube a la tabla padre y
  genera su siguiente tupla. `generar_carga` une 6.1 y 6.2 (todas las tuplas, árbol a árbol).
  - Usa el mismo `Generador` que la vista previa (`preparar_generador` en `prototipo.py`): lo que se
    genera coincide con lo que el usuario ha confirmado.
  - Las hijas de la fila k del padre son un bloque de filas consecutivas (`Generador.filas_hijas`), así
    que cada tabla se genera en orden y su id es siempre el contador + 1.
  - Tuplas huérfanas: si la tabla padre tiene 0 filas y la FK admite NULL, se generan al final del
    árbol con la FK a NULL.
  - serial e IDENTITY reciben id = contador + 1; un `DEFAULT` que no es un número y las columnas
    `GENERATED ... STORED` quedan como `AUTO` (las rellenará PostgreSQL).
  - Al terminar cada árbol comprueba que cada tabla tiene todas sus filas.
  - Genera las tuplas una a una, sin guardarlas: 300.000 tuplas (100.000 por tabla) en ~1,5 s.
- **6.3. Escribir las tuplas en PostgreSQL** (hecho): `insertar_datos` y `POST /bbdd/insertar`
  (recibe lo mismo que `/bbdd/crear`). En la WebApp, el botón "Insertar N filas" aparece tras crear la BBDD.
  - Las tuplas se generan con 6.1 y 6.2 (orden del diagrama), se agrupan por tabla y se escriben
    **tabla a tabla en el orden de Kahn** (paso 2.1). El orden de carga solo ordena los árboles entre sí:
    una FK que no es de agrupación entre dos tablas del mismo árbol (`envios → direcciones`, las dos en el
    árbol de `clientes`) fallaría si se insertara en el orden en que se generan. Los valores no cambian y
    dentro de cada tabla se mantiene el orden del diagrama (id 1, 2, 3...).
  - Se escribe con `COPY`, que también acepta valores en `GENERATED ALWAYS AS IDENTITY`. Las columnas
    `AUTO` quedan fuera (si una tabla no tiene ninguna otra, cada fila toma sus `DEFAULT`).
  - Al final se ajustan las secuencias de serial/IDENTITY (`setval`): el siguiente `INSERT` del usuario
    sigue la numeración.
  - Todo va en una transacción: si una fila falla (un `CHECK`, que el prototipo no tiene en cuenta, un
    trigger...) no se inserta nada y el error indica la tabla y la fila. Si alguna tabla ya tiene filas no
    se inserta (los datos se insertan una vez, en la BBDD recién creada).
  - 300.000 filas (100.000 por tabla) tardan ~4,5 s.
  - **Progreso (reloj de la carga):** mientras dura `POST /bbdd/insertar`,
    `GET /bbdd/insertar/progreso/{nombre}` devuelve la fase (`generando` las tuplas o `escribiendo` con
    COPY), la tabla que se escribe y las filas hechas de `total` (se actualiza cada 1.000 filas). Da 404
    si no hay ninguna inserción en marcha en esa BBDD (aún no ha empezado o ya ha terminado). El estado
    está en memoria (`progreso_insercion`): sirve porque la API corre en un solo proceso. La WebApp lo
    consulta cada segundo (`static/js/carga.js`) si la inserción tarda más de 2 s.
  - **Mejora futura:** la inserción es síncrona. El esquema funcional prevé workers asíncronos para las tareas
    largas; con el límite de 100.000 filas por tabla basta, pero con muchas tablas grandes convendría
    pasarla a un worker.

```json
{"nombre": "tienda_demo", "ddl": "CREATE TABLE ...", "filas": {"clientes": 3, "compras": 7}}

{"valido": true, "errores": [], "bbdd": "tienda_demo", "segundos": 0.01,
 "tablas": [{"tabla": "clientes", "filas": 3}, {"tabla": "compras", "filas": 7}]}
```

### ANALYZE para cerrar la carga (paso 7)

`analizar_bbdd` (`plano_datos/estadisticas.py`) y `POST /bbdd/analizar`. La petición es igual que la de
`/bbdd/insertar`: el DDL da las tablas y `filas` indica cuántas debería tener cada una.

Hasta que no se analiza una tabla, PostgreSQL no sabe cuántas filas tiene (`pg_class.reltuples` = -1) ni
cómo se reparten sus valores (`pg_stats` vacío). El planificador usaría estimaciones por defecto y los
EXPLAIN del módulo 2 darían planes engañosos.

- Se ejecuta `ANALYZE` tabla a tabla en el orden de Kahn, solo sobre las tablas del DDL.
- Antes se comprueba que los datos estén insertados: si una tabla debería tener filas y está vacía, no
  se analiza nada («inserta antes los datos (paso 6)»).
- De cada tabla se devuelven las filas estimadas antes y después (`reltuples`), las páginas
  (`relpages`) y las columnas con estadísticas (`pg_stats`). Con hasta 30.000 filas (la muestra de
  ANALYZE) la estimación es exacta; con más, sale de una muestra y puede variar un poco.
- ANALYZE no cambia los datos: se puede repetir sin problema.

```json
{"valido": true, "errores": [], "bbdd": "tienda_demo", "segundos": 0.03,
 "tablas": [{"tabla": "clientes", "filas": 1000, "estimadas_antes": -1, "estimadas": 1000, "paginas": 6, "columnas": 3},
            {"tabla": "pedidos", "filas": 50000, "estimadas_antes": -1, "estimadas": 50000, "paginas": 288, "columnas": 3}]}
```

Para comprobarlo en PostgreSQL:

```bash
docker exec -it sqlanalyzer-postgres psql -U postgres -d tienda_demo -c "SELECT relname, reltuples, relpages FROM pg_class WHERE relname IN ('clientes', 'pedidos')"
docker exec -it sqlanalyzer-postgres psql -U postgres -d tienda_demo -c "SELECT tablename, attname, n_distinct FROM pg_stats WHERE schemaname = 'public'"
docker exec -it sqlanalyzer-postgres psql -U postgres -d tienda_demo -c "SELECT relname, last_analyze FROM pg_stat_user_tables"
```

### pg_dump y registro (paso 8)

`exportar_bbdd` (`plano_datos/exportacion.py`) y `POST /bbdd/exportar`, con la misma petición que
`/bbdd/analizar`. Corresponde a «Exportación pg_dump» y «Registro de BBDD objetivo» del plano de datos.

- **Comprobación previa:** la carga debe estar cerrada. Si una tabla con filas no está analizada, no se
  respalda («ejecuta antes ANALYZE (paso 7)»).
- **8.1. Respaldo:** conectados a la BBDD que se respalda, se ejecuta

  ```sql
  COPY (SELECT 1) TO PROGRAM 'pg_dump -U postgres -d <bbdd> -F c -f /datos/dumps/<bbdd>_<AAAAMMDD>_<HHMMSS>.dump';
  ```

  - El programa lo lanza el propio servidor de PostgreSQL: pg_dump es siempre el del servidor (misma
    versión) y la API no necesita instalarlo.
  - Requiere un superusuario o el rol `pg_execute_server_program`.
  - Formato custom (`-F c`): binario y comprimido, con tablas, datos, secuencias, restricciones e
    índices. Se restaura con `pg_restore`.
  - Solo llega a Windows al pulsar el enlace de descarga en la WebApp (se guarda en `Descargas`).
  - Se escribe en `DIRECTORIO_DUMPS_SERVIDOR` (`/datos/dumps` del contenedor de PostgreSQL). Es el volumen
    `dumps`, que la API monta en solo lectura en `DIRECTORIO_DUMPS` para poder descargarlo.
  - El `entrypoint` de PostgreSQL en `docker-compose.yml` da el directorio al usuario `postgres`.
  - `umask 022`: el dump queda legible para la API.
  - Si pg_dump falla, se borra lo que haya escrito: nunca queda un dump a medias.
  - Junto al dump, el servidor escribe su huella SHA-256 (`<dump>.sha256`, con `sha256sum`). El paso 9 la
    comprueba antes de restaurar.
  - El tamaño se lee con `pg_stat_file`.
- **8.2. Registro:** la BBDD queda apuntada en el repositorio de la aplicación (`sqlanalyzer_repositorio`,
  tabla `bbdd_objetivo`) con su DDL, las filas de cada tabla y su último dump. El módulo 2 podrá elegir entre
  estas BBDD.
  - El repositorio y su tabla se crean la primera vez.
  - Volver a respaldar actualiza el registro.
  - Si el registro falla, se borra el dump.
- `GET /bbdd/registro` lista las BBDD registradas. `existe` indica si siguen en el servidor (se pueden haber
  borrado a mano).
- `GET /bbdd/dumps/{fichero}` descarga un dump. Solo acepta nombres de dump, no rutas. También acepta los
  `.sql` de las exportaciones anteriores (formato script).

```json
{"valido": true, "errores": [], "bbdd": "tienda_demo", "fichero": "tienda_demo_20261121_153642.dump",
 "bytes": 93758, "registrada": "2026-11-21T15:36:42.674274Z", "segundos": 0.13}
```

Para comprobarlo:

```bash
docker exec -it sqlanalyzer-postgres ls -l /datos/dumps                             # dumps generados
docker exec -it sqlanalyzer-postgres pg_restore --list /datos/dumps/tienda_demo_20261121_153642.dump   # contenido
docker exec -it sqlanalyzer-postgres psql -U postgres -d sqlanalyzer_repositorio -c "SELECT nombre, tablas, total_filas, fichero_dump, registrada FROM bbdd_objetivo"
```

Para restaurarlo (`--create` crea la BBDD, así que no debe existir). El dump ya está en el servidor:

```bash
docker exec -it sqlanalyzer-postgres pg_restore -U postgres -d postgres --create /datos/dumps/tienda_demo_20261121_153642.dump
```

### Restaurar en otro servidor (paso 9, opcional)

La BBDD se genera siempre en el servidor de la aplicación (pasos 1 a 8). Para llevarla al PostgreSQL de otro
equipo de la red se aprovecha el respaldo del paso 8 (`plano_datos/restauracion.py`):

- `POST /bbdd/servidor/probar` (`{"host", "puerto", "usuario", "contrasena"}`) comprueba que la API llega al
  servidor y que el usuario puede crear BBDD (`CREATEDB` o superusuario), con una pista si falla
  (contraseña, `pg_hba.conf`, `listen_addresses`, firewall...).
- `POST /bbdd/restaurar` (`{"nombre", "fichero", "servidor"}`):
  1. Solo acepta el `.dump` registrado en el paso 8 para esa BBDD, y la BBDD no debe existir en el otro servidor.
     Su SHA-256 debe coincidir con la huella del paso 8: si el dump ha cambiado, está dañado o no tiene huella, no
     se restaura.
  2. `pg_restore --create --no-owner --no-privileges --exit-on-error` contra el otro servidor
     (`postgresql-client` del repositorio oficial en la imagen de la API; la contraseña va en `PGPASSWORD`).
     `--no-owner --no-privileges`: los objetos pasan a ser del usuario con el que se conecta. Si falla a medias,
     se borra lo restaurado.
  3. `ANALYZE`: el dump no lleva las estadísticas del planificador.
  4. Registro: la copia queda como BBDD objetivo de ese servidor (columna `servidor` = «host:puerto», clave
     `(servidor, nombre)`; vacío = el servidor de la aplicación).
     «¿Existe?» solo se comprueba en el servidor de la aplicación (`null` en los demás: no se guarda su contraseña).
- **Conexión cifrada:** todas las conexiones con el otro servidor (probar, `pg_restore`, `ANALYZE`) usan
  `sslmode=require` (`PGSSLMODE` en `pg_restore`). Quien escuche la red solo ve datos cifrados (TLS). Si el otro
  servidor no admite SSL, no se envía nada y se avisa: «el servidor no admite conexiones cifradas».
  `require` cifra, pero no comprueba el certificado del servidor (eso sería `verify-full`, con su CA).
- La API no guarda la contraseña (la WebApp la tiene solo en la sesión del usuario). «localhost» es el equipo del
  usuario, no el contenedor de la API: se cambia por `HOST_LOCAL` (`host.docker.internal` en `docker-compose.yml`).

En el otro equipo, PostgreSQL debe escuchar en la red (`listen_addresses = '*'`), aceptar al equipo de la API
en `pg_hba.conf`, tener el puerto abierto en el firewall, SSL activado (`ssl = on`, con `ssl_cert_file` y
`ssl_key_file`), un usuario con `CREATEDB` y una versión igual o mayor que la del servidor de la aplicación (17).
Para probarlo sin otro equipo, `docker compose --profile pruebas up -d otro-equipo` arranca un PostgreSQL 17 en
el puerto 5434 (`postgres` / `otroequipo`), con SSL y el certificado autofirmado de la imagen. El PostgreSQL de la
aplicación también tiene SSL: los tests lo usan como «otro servidor».

## Módulo 2: análisis de consultas

Plano de consultas (`plano_consultas/`), separado del plano de datos: lee las BBDD objetivo, pero no las crea ni
las modifica. Se hace parte por parte siguiendo el diagrama del esquema:

| Parte | Estado |
|-------|--------|
| 1. Entrada del SQL y BBDD objetivo | Hecho |
| 2. ¿Parsea con pglast? → error de sintaxis; SQL formateado | Hecho |
| 3. Análisis estático con pglast | Hecho |
| 4. ¿DQL o DML? → admite explain | Hecho |
| 5. Parámetros (`ParamRef`) → `EXPLAIN (GENERIC_PLAN)` | Hecho |
| 6. Valores (`A_Const`) → `EXPLAIN (ANALYZE, BUFFERS)` | Hecho |
| 7.1 Motor de reglas y recomendaciones | Hecho |
| 7.2 Ollama en el proyecto | Hecho |
| 7.3 Ollama redacta (legibilidad, planes, recomendaciones, opiniones estática y dinámica) | Hecho |
| 7.4 Ollama reescribe SQL (verificando el resultado) | Hecho |
| Corrección: Procedimientos, funciones y DO: sus sentencias, analizadas una a una (versión mínima) | Hecho |
| Corrección: Rutina con su llamada (CALL/SELECT): cada sentencia con los valores de la llamada, analizada como una consulta | Hecho |

`POST /analisis` recibe `{"sql": "...", "tipo": "CONSULTA" | "PROCEDIMIENTO", "bbdd": "tienda" | null,
"estatico": true, "formatear": true, "analyze": true}` y responde 200 (422 si el SQL está vacío, pasa de 50 000 caracteres o el
tipo no es uno de los dos):

```json
{"valido": true, "errores": [], "tipo": "CONSULTA", "bbdd": "tienda", "version": "17.11", "marca": null,
 "sentencia": "SelectStmt", "formateado": "SELECT *\nFROM clientes\nWHERE upper(nombre) = 'ANA'", "avisos": [],
 "fingerprint": "3b4fe9769977f83c", "tablas": ["clientes"],
 "hallazgos": [{"codigo": "SELECT_ASTERISCO", "gravedad": "AVISO", "mensaje": "SELECT *: ...",
                "recomendacion": "Escribe solo las columnas que necesitas...", "linea": 1, "columna": 8,
                "marca": "select * from clientes where upper(nombre) = 'ANA'\n       ^"}, ...],
 "categoria": "DQL", "explain": true, "motivo": "DQL: admite EXPLAIN; se analizará su plan de ejecución en «tienda»"}
```

**Parte 2, parseo** (`plano_consultas/parseo.py`). Es lo primero que se hace: con un error de sintaxis se
responde sin conectar con el servidor.

- Error de sintaxis con línea, columna y `marca` (la línea con `^` debajo de la posición):
  ```json
  {"valido": false, "errores": [{"mensaje": "Error de sintaxis: syntax error at or near \"FORM\"", "linea": 1, "columna": 10}],
   "marca": "SELECT * FORM clientes\n         ^", ...}
  ```
  pglast descuadra la posición si antes del error hay tildes, `ñ` u otros caracteres de más de un byte; se
  corrige repitiendo el parseo con esos caracteres cambiados por una letra ASCII (`posicion_error` en
  `plano_datos/ddl.py`, que usa también el paso 1 del módulo 1). En `syntax error at end of input` pglast no da la
  posición: se señala el final del texto.
- **Una sola sentencia** cada vez (EXPLAIN analiza una sentencia): si hay más, se señala dónde empieza la segunda.
  Un texto con solo comentarios o `;` es un error.
- Funciones, procedimientos y bloques `DO`: pglast solo valida la cabecera, así que el cuerpo se valida aparte, con
  el parser de PL/pgSQL o con el de SQL (`LANGUAGE sql`). El de PL/pgSQL no da la posición: se busca en el cuerpo
  la palabra del mensaje (`at or near "UPDTE"`) y, si aparece una sola vez, esa es la posición; si aparece más, el
  error queda sin posición.
- `formateado`: `prettify` de pglast conservando los comentarios. Si el formateador no admite alguna construcción,
  no es un error: se devuelve sin formato y con un aviso en `avisos`.

**Parte 3, análisis estático** (`plano_consultas/estatico.py`). pglast actúa sin tocar la BBDD: decide la forma de
la consulta y busca malas prácticas **estructurales**. No sabe si la consulta es lenta ni si faltan índices (eso lo
confirmará EXPLAIN), así que cada hallazgo es una sospecha con su recomendación, y decide el usuario.

- `fingerprint`: huella de la forma de la consulta, igual aunque cambien los valores (`id = 1`, `id = 99` e
  `id = $1` dan la misma). Para agrupar consultas repetidas (módulo 3) y el repositorio de análisis.
- `tablas`: las que usa la consulta, sin repetir y sin los nombres de las CTE de su `WITH`.
- `hallazgos`: de más grave a menos y, a igual gravedad, en el orden del texto; `null` si `"estatico": false`.
  Cada uno con su línea, columna y `marca` si se sabe dónde está:

| Código | Gravedad | Cuándo |
|--------|----------|--------|
| `SIN_WHERE` | GRAVE | `UPDATE` o `DELETE` sin `WHERE` |
| `PRODUCTO_CARTESIANO` | GRAVE | `FROM a, b` sin `WHERE` |
| `SELECT_ASTERISCO` | AVISO | `SELECT *` o `t.*` (no `count(*)`) |
| `FUNCION_EN_COLUMNA` | AVISO / INFO | `upper`/`lower` (AVISO) u otra función (INFO) sobre una columna en una condición (`WHERE`, `ON`, `HAVING`) |
| `FUNCION_EN_FECHA` | AVISO | `date_trunc`, `extract`, `to_char`... sobre una columna en una condición |
| `CONVERSION_EN_COLUMNA` | AVISO | `columna::tipo` en una condición |
| `NOT_IN_SUBCONSULTA` | AVISO | `NOT IN (SELECT ...)` |
| `LIKE_COMODIN_INICIAL` | AVISO | `LIKE`/`ILIKE` con un patrón que empieza por `%` o `_` |
| `OFFSET_GRANDE` | AVISO | `OFFSET` de 1 000 o más |
| `ORDER_BY_POSICION` | INFO | `ORDER BY 2` |
| `INSERT_SIN_COLUMNAS` | INFO | `INSERT` sin lista de columnas |

pglast no guarda la posición de las constantes, así que la de `ORDER BY 2` y `OFFSET 5000` se busca en el texto
(si aparece una sola vez). Las reglas se aplican también dentro de las subconsultas. Del cuerpo de las funciones y
procedimientos todavía no se analizan las sentencias.

**Parte 4, ¿SELECT o DML?** (`plano_consultas/clasificacion.py`). Con el nodo de pglast (parte 2) se saca la
categoría de la sentencia; solo las que tienen plan de ejecución admiten EXPLAIN:

| Categoría | Sentencias | EXPLAIN |
|-----------|------------|---------|
| DQL | `SELECT`, `VALUES`, `WITH ... SELECT` | Sí |
| DML | `INSERT`, `UPDATE`, `DELETE`, `MERGE` | Sí |
| DDL | `CREATE`, `ALTER`, `DROP`, `TRUNCATE`, `CREATE INDEX`, `CREATE FUNCTION/PROCEDURE`, `SELECT ... INTO` (crea una tabla) | No |
| DCL | `GRANT`, `REVOKE`, `CREATE/ALTER/DROP ROLE` | No |
| TCL | `BEGIN`, `COMMIT`, `ROLLBACK`, `SAVEPOINT` | No |
| Utilidad | `VACUUM`, `ANALYZE`, `REINDEX`, `CALL`, `DO`, `SET`, `COPY`, `EXPLAIN`... | No |

`explain` es `true` solo si es DQL o DML **y** hay BBDD objetivo válida; `motivo` dice por qué en cada caso (por
ejemplo, *«DQL: admitiría EXPLAIN, pero no hay BBDD objetivo donde ejecutarlo: solo análisis estático»*). Si el tipo
elegido (consulta o procedimiento) no coincide con la sentencia, se añade un aviso en `avisos`. Esta clasificación
dice si una sentencia **admite** EXPLAIN, no si es seguro ejecutarla con EXPLAIN ANALYZE (una CTE con `DELETE` o
`nextval()` tienen efectos): eso es de la parte 6.

**Parte 5, parámetros → `EXPLAIN (GENERIC_PLAN)`** (`plano_consultas/plan.py`). Un visitor de pglast recoge los
`ParamRef` (`$1`, `$2`...) de la sentencia, también en subconsultas y CTE (un `'$1'` dentro de un texto no cuenta);
se devuelven en `parametros`. Si admite EXPLAIN (parte 4) **y** tiene parámetros, no hay valores con los que
ejecutarla, así que se pide a PostgreSQL (≥ 16) el plan genérico, válido para cualquier valor:
`EXPLAIN (GENERIC_PLAN, FORMAT JSON)`. La consulta **no se ejecuta** (tampoco un `DELETE`), y además se planifica
en una transacción `READ ONLY` con `statement_timeout` de 10 s que siempre se deshace. El árbol del plan se aplana
en `plan.nodos` (nivel, tipo de nodo, relación y alias, índice, coste de inicio y total, filas y ancho estimados, y
detalles como `Index Cond`, `Filter`, `Hash Cond`...); `plan.coste` es el coste total de la raíz:

```json
"parametros": [1],
"plan": {"modo": "GENERIC_PLAN", "parametros": [1], "coste": 8.3, "error": null, "linea": null, "columna": null,
         "marca": null, "nodos": [{"nivel": 0, "tipo": "Index Scan", "relacion": "a", "indice": "a_pkey",
         "coste_inicio": 0.29, "coste_total": 8.3, "filas": 1, "ancho": 9, "detalles": ["Index Cond: (id = $1)"]}]}
```

Si PostgreSQL no puede planificarla (tabla o columna que no existe, tipos...), `plan.error` lo explica con la
línea, columna y marca de la posición en el SQL original. Sin parámetros, la consulta tiene sus valores: parte 6.

**Parte 6, valores → `EXPLAIN (ANALYZE, BUFFERS)`** (`plan_real` en `plano_consultas/plan.py`). Sin `$n`, la
consulta se puede ejecutar para obtener el plan **real**. EXPLAIN ANALYZE la ejecuta de verdad (también un
`DELETE`), así que se hace siempre dentro de una transacción que termina en `ROLLBACK`, con `statement_timeout`
de 10 s y `lock_timeout` de 5 s. Un DQL que no escribe ni bloquea filas (sin CTE con DML ni `FOR UPDATE`) se ejecuta
además en `READ ONLY`: si una función intenta escribir, PostgreSQL da error y no se modifica nada. Qué se hace:

| Situación | `plan.modo` | ¿Se ejecuta? |
|-----------|-------------|--------------|
| `"analyze": false` (casilla «Análisis dinámico (EXPLAIN)» desmarcada) | Ningún plan (ni el genérico de la parte 5): `explain` es `false` y solo hay análisis estático | No |
| Usa funciones cuyos efectos no deshace el `ROLLBACK`: `nextval()`/`setval()` (las secuencias no vuelven atrás), bloqueos consultivos de sesión, `dblink*`, `lo_import`/`lo_export`, `pg_terminate_backend()`, `pg_stat_reset*()`... | `EXPLAIN` | No |
| `INSERT`/`MERGE` en una tabla con columnas `serial` o `identity` (su valor por defecto llama a `nextval()`) | `EXPLAIN` | No |
| Resto | `ANALYZE` | Sí, y se deshace |

`plan.motivo` dice por qué cuando no se ejecuta. Con `ANALYZE` se añaden `plan.solo_lectura`,
`plan.tiempo_planificacion` y `plan.tiempo_ejecucion` (ms), y en cada nodo `tiempo` (ms por bucle),
`filas_reales` (por bucle), `bucles` (0: no se ha llegado a ejecutar), `bloques_memoria` y `bloques_disco`
(bloques de 8 kB leídos de la caché de PostgreSQL o del disco) y `desviacion`: cuántas veces se equivoca la
estimación de filas (la WebApp lo marca desde ×10). Esos bloques son de las tablas: si una ordenación o un hash no caben
en `work_mem`, los ficheros temporales salen en `detalles` («Sort Method», «Bloques temporales»). Las filas que devuelve la consulta no se leen: EXPLAIN ANALYZE
las descarta.

**Parte 7.1, motor de reglas** (`plano_consultas/reglas.py`). Aplica las patologías del esquema funcional al plan
JSON (partes 5 y 6) y las cruza con los hallazgos estáticos (parte 3): pglast sospecha y EXPLAIN confirma. No se
conecta a la BBDD ni cambia nada; el SQL propuesto solo se muestra. Responde en `recomendaciones`, de más grave a
menos (y por nodo del plan):

```json
{"codigo": "INDICE_EXPRESION", "gravedad": "AVISO", "origen": "pglast + EXPLAIN", "confirmada": true, "nodo": 0,
 "relacionados": ["FUNCION_EN_COLUMNA"],
 "mensaje": "lower(estado) en el filtro impide usar un índice sobre estado: se recorre la tabla entera",
 "evidencia": "Seq Scan en pedidos: lee 100.000 filas y se queda con 0 (100% descartadas por el filtro ...)",
 "recomendacion": "Crea el índice sobre la expresión lower(estado)...", "sql": "CREATE INDEX ON pedidos (lower(estado));"}
```

`nodo` es la posición del nodo en `plan.nodos`; `confirmada` es `true` con datos reales (ANALYZE) y `false` con
estimaciones (GENERIC_PLAN o EXPLAIN); `relacionados`, los hallazgos estáticos que confirma (si se ha pedido el
análisis estático). Las cantidades del plan son por bucle: se multiplican por `Actual Loops` (también en paralelo).

| Código | Patología (esquema) | Cuándo | SQL propuesto |
|--------|---------------------|--------|---------------|
| `PARAMETROS_SIN_VALORES` | Consulta parametrizada | Tiene `$n` (DQL o DML) | — |
| `SEQ_SCAN_SIN_INDICE` | Seq Scan en tabla grande con Rows Removed by Filter elevado | Lee ≥ 10 000 filas y descarta ≥ 90 % (GRAVE desde 1 000 000) | `CREATE INDEX` sobre las columnas del filtro |
| `INDICE_EXPRESION` | Problemas con UPPER/LOWER | Ese Seq Scan filtra con `lower()`/`upper()` de una columna | `CREATE INDEX ON t (lower(col))` |
| `FECHA_SIN_RANGO` | Problemas con los TIMESTAMP | Ese Seq Scan filtra con una función de fechas o `col::date` | Rango + `CREATE INDEX` sobre la columna |
| `LIKE_SIN_TRIGRAMAS` | (extra) LIKE con comodín inicial | Ese Seq Scan filtra con `LIKE '%...'` | `pg_trgm` + índice GIN |
| `ESTIMACION_FILAS` | Rows estimados muy distintos del real | Desviación ≥ ×10 con ≥ 100 filas, solo en el nodo origen del error (no bajo un LIMIT) | `ANALYZE`; `CREATE STATISTICS` si hay varias columnas o una expresión |
| `INDICE_COMPUESTO` | Index Scan con filtro que descarta mucho | Descarta ≥ 90 % y ≥ 1 000 filas | Índice con las columnas del índice y del filtro, primero las de igualdad |
| `HEAP_FETCHES` | Index Only Scan con Heap Fetches altos | ≥ 100 y ≥ 10 % de las filas | `VACUUM (ANALYZE)` |
| `BITMAP_LOSSY` | Bitmap Heap Scan con bloques lossy | Lossy Heap Blocks > 0 | `SET work_mem` |
| `BITMAP_AND` | BitmapAnd | Nodo BitmapAnd sobre dos índices | Índice compuesto |
| `BUCLES_ALTOS` / `BUCLES_SEQ_SCAN` | Nodo interior con loops muy altos | Interior de un Nested Loop con ≥ 1 000 bucles: Seq Scan (GRAVE) o con el externo mal estimado | `ANALYZE` / índice sobre la columna del JOIN |
| `FUNCION_FILAS` | Function Scan con rows = 1000 | Estimación ×10 distinta de lo devuelto, o 1 000 sin ANALYZE | `ALTER FUNCTION f ROWS n` (ninguno si la función es de PostgreSQL) |
| `CTE_FILTRA` | CTE Scan que filtra casi todo | Descarta ≥ 90 % y ≥ 1 000 filas | — (`NOT MATERIALIZED`) |
| `JOIN_FILTRO` | (extra) condición del JOIN fila a fila | Rows Removed by Join Filter ≥ 10 000 y ≥ 90 % | — (reescribir como igualdad) |
| `ORDENACION_EN_DISCO` / `HASH_EN_DISCO` | (extra) work_mem insuficiente | Sort en disco / Hash con más de un lote | `SET work_mem` (el doble de lo usado) |

Sin datos reales (GENERIC_PLAN o EXPLAIN) no se sabe cuántas filas descarta un filtro: el Seq Scan solo se
recomienda (como INFO) si pglast ya sospechaba de ese filtro. Las reglas «no parsea» y «es DDL» del esquema ya las
resuelven las partes 2 y 4. Los umbrales son constantes con nombre al principio de `reglas.py`.

**Parte 7.2, Ollama en el proyecto** (`ia/`). Ollama es el modelo de lenguaje local: no descubre nada, redacta los
hechos que ya han obtenido pglast, EXPLAIN y el motor de reglas (7.3) y propone reescrituras que se verifican antes
de mostrarlas (7.4). Solo la API habla con él (la WebApp nunca), y **la API no depende de Ollama**: si no está
arrancado, no tiene el modelo o tarda demasiado, `/analisis` funciona igual y la tarea de IA acaba en error con el
motivo.

- **Servicios** (`docker-compose.yml`): `ollama` (imagen `ollama/ollama:0.40.6`, versión fija, puerto `127.0.0.1:11434`, volumen
  `ollama` con los modelos, GPU NVIDIA) y `ollama-modelo`, que descarga el modelo la primera vez y termina.
- **Modelo**: `qwen2.5-coder:3b` (~2 GB), que cabe entero en 4 GB de VRAM y está entrenado con código y SQL. Se
  cambia con la variable `OLLAMA_MODELO` (por ejemplo `OLLAMA_MODELO=llama3.2:3b docker compose up -d`). Un modelo
  de 7B (~4,7 GB) no cabe en 4 GB de VRAM: Ollama lo reparte con la CPU y va mucho más lento.
- **Cliente** (`ia/ollama.py`, con httpx): `estado()` (`/api/tags` y `/api/ps`) y `generar(mensajes, esquema)`
  (`/api/chat` con `format`: la respuesta es JSON que cumple un JSON Schema, sin streaming y con temperatura 0).
  Configuración: `OLLAMA_URL`, `OLLAMA_MODELO` y `OLLAMA_TIMEOUT` (120 s por respuesta; 2 s para conectar).
- **Tareas asíncronas** (`ia/tareas.py`): el primer worker del proyecto. Una tarea devuelve su id al momento y un
  único hilo las hace por orden (la GPU no genera dos respuestas a la vez); `GET /ia/tareas/{id}` dice cómo va
  (`posicion` en la cola si espera) y, desde la 7.3, lo que lleva hecho (resultado parcial). Se guardan en memoria,
  se olvidan 10 minutos después de terminar y como mucho esperan 10 a la vez. Para una aplicación local no hacen
  falta Celery ni Redis.

```bash
docker compose up -d ollama ollama-modelo      # arrancar Ollama y descargar el modelo (solo la primera vez)
curl http://127.0.0.1:8000/ia/estado
# {"disponible": true, "modelo": "qwen2.5-coder:3b", "descargado": true, "procesador": "GPU", "error": null}
```

`procesador` es `GPU`, `CPU` o el reparto (`GPU 60 % / CPU 40 %`), como `ollama ps`; `null` si el modelo aún no está
cargado (se carga con la primera tarea y se descarga tras 10 minutos sin uso). En un equipo sin GPU NVIDIA hay que
quitar el bloque `deploy` del servicio `ollama`: funciona igual en CPU, pero más lento.

**Parte 7.3, Ollama redacta el análisis** (`ia/redaccion.py`). Con `"ia": true`, `POST /analisis` crea una tarea de
IA con los hechos del análisis y devuelve su id en `tarea_ia` sin esperarla (sin Ollama: `tarea_ia` con estado
`error`, sin id, y el análisis entero). Los hechos no salen de la API: ya no se pueden crear tareas con
`POST /ia/tareas`, así que nadie puede pasarle a la IA hechos distintos. Siguiendo la «Toma de decisiones» del
esquema (cada actor decide solo sobre lo que sabe con certeza), el modelo redacta cinco secciones, una llamada cada
una, publicadas en cuanto están:

| Sección | Qué redacta | Hechos que recibe | Se omite si |
|---------|-------------|-------------------|-------------|
| `legibilidad` | Explica cada hallazgo (H1, H2...) | Hallazgos de pglast y el SQL | No se ha pedido el análisis estático o no hay hallazgos |
| `plan` | Resumen del plan y sus pasos importantes (como mucho 6) | Nodos del plan (como mucho 15: los primeros, los que tienen recomendación y el más lento), modo y el nodo donde se va el tiempo (o el coste) | No hay plan |
| `recomendaciones` | Explica cada recomendación (R1, R2...) sin cambiarla | Recomendaciones del motor de reglas, con su evidencia y su SQL | El motor de reglas no ha recomendado nada |
| `opinion_estatica` | Malas prácticas que ve el modelo y pglast no ha señalado (como mucho 4) | El SQL y los hallazgos de pglast (para no repetirlos) | El SQL pasa de 4.000 caracteres |
| `opinion_dinamica` | Anomalías que ve el modelo en el plan real además de lo que recomienda el motor de reglas (como mucho 3) | El SQL, los nodos del plan (con el tiempo propio de cada uno) y las recomendaciones del motor (para no repetirlas ni contradecirlas) | El plan no es de EXPLAIN ANALYZE (con estimaciones no hay datos reales que opinar) |

Las tres primeras solo redactan hechos (`confirmada: true`); en las dos opiniones el modelo opina por su cuenta
(`confirmada: false`, «No confirmada» en la WebApp). La opinión dinámica puede proponer algo distinto del motor de
reglas, pero **nunca contradecirlo**. Lo que escribe se comprueba antes de mostrarlo, y lo que no
cuadra se descarta (`descartados` dice cuántos textos):

- solo puede citar hallazgos, recomendaciones y nodos que existan, una vez cada uno;
- las cifras del texto deben estar en los hechos (redondeadas valen; también cuentas hasta 10). Una cifra
  inventada descarta ese texto;
- al explicar recomendaciones no puede escribir sentencias (`CREATE`, `ALTER`, `DROP`...) distintas del SQL
  propuesto por el motor de reglas: reescribir SQL es de la 7.4, que lo verifica;
- en la opinión, el fragmento señalado debe estar literalmente en el SQL (sin distinguir mayúsculas ni espacios),
  no puede ser casi toda la consulta y no puede repetir un hallazgo de pglast (ni en el mismo sitio ni con otras
  palabras);
- en la opinión dinámica, el nodo y el dato en que se basa (`dato`: un dato del nodo o una línea de sus detalles,
  como `Sort Method`) deben existir y mostrar una anomalía: más de un bucle, lecturas de disco, estimación
  equivocada ×3 o más, un nodo que se lleve el doble de su parte del tiempo (si se repartiera por igual entre
  los n nodos) y nunca menos del 30 % (con uno o dos nodos no es anomalía: alguno se lleva casi todo por fuerza),
  o un detalle del plan. No vale un dato normal ni
  el coste (es una estimación). Tampoco puede repetir el mismo dato o el mismo consejo, ni escribir SQL
  (`VACUUM`, `REINDEX`...);
- y no puede chocar con el motor de reglas: si habla del mismo tema que una recomendación (índice, `work_mem`,
  estadísticas, `VACUUM`, materialización, filas de la función, trigramas) y lo niega, lo desaconseja o propone otra
  cosa «en lugar de» ella, la contradice; si es el mismo tema en el mismo nodo o lo dice con otras palabras, la
  repite. Las dos se descartan. El filtro es conservador: ante la duda descarta, porque una opinión perdida importa
  menos que una que contradiga un hecho confirmado. Además, el prompt le da las recomendaciones como hechos
  confirmados que no puede contradecir.

Si una sección no cuadra o el modelo no devuelve el JSON pedido, acaba en `error` y se sigue con las demás; si Ollama
deja de responder, las que faltan acaban en error sin volver a esperarlo. El contexto del modelo sube a 8192
tokens (unos 300 MB más de VRAM). Resultado de la tarea (`GET /ia/tareas/{id}`):

```json
{"estado": "hecha", "segundos": 14.0, "resultado": {"modelo": "qwen2.5-coder:3b", "procesador": "GPU", "secciones": [
  {"seccion": "opinion", "titulo": "Opinión estática de la IA", "confirmada": false, "estado": "hecha",
   "fuente": "Opinión del modelo sobre el SQL: no la confirman ni pglast ni EXPLAIN", "motivo": null, "error": null,
   "resumen": null, "descartados": 1, "items": [{"ref": null, "titulo": "c.email = null", "codigo": true,
   "texto": "Comparación con NULL usando = o <>", "sugerencia": "Utiliza IS NULL o IS NOT NULL"}]},
  {"seccion": "opinion_dinamica", "titulo": "Opinión dinámica de la IA", "confirmada": false, "estado": "hecha",
   "fuente": "Opinión del modelo sobre el plan de EXPLAIN ANALYZE: no la confirma el motor de reglas, pero nunca lo contradice",
   "motivo": null, "error": null, "resumen": null, "descartados": 2, "items": [{"ref": "Nodo 0", "nodo": 0,
   "dato": "tiempo_propio_ms", "titulo": "Seq Scan en pedidos · tiempo_propio_ms: 31.065",
   "texto": "El tiempo propio del nodo 0 es muy alto, concentrado en un solo bucle",
   "sugerencia": "Verifica si el filtro (lower(estado) = 'enviado') está aplicando correctamente a los datos"}]}]}}
```

Un modelo de 3B redacta con algún fallo (simplifica o generaliza); las comprobaciones evitan cifras, referencias y
fragmentos inventados, pero no que una frase sea imprecisa: por eso la WebApp indica de dónde sale cada sección y
que el texto lo ha generado una IA.

**Parte 7.4, Ollama reescribe la consulta y PostgreSQL lo verifica** (`ia/reescritura.py` y
`plano_consultas/verificacion.py`). Es la sexta sección de la misma tarea (`reescritura`) y la única en la que el modelo
escribe SQL. Recibe la consulta, los nombres de sus columnas y sus malas prácticas (pglast y motor de reglas) y propone
una versión reescrita (`{"sql", "cambios"}`). **Solo se muestra si PostgreSQL demuestra que devuelve lo mismo**:

1. pglast, sin tocar la BBDD: una sola consulta de lectura (SELECT, sin `INTO`), sin escrituras, `FOR UPDATE` ni
   funciones con efectos o volátiles (`random()`, `clock_timestamp()`...), que conserve el ORDER BY de la original
   (EXCEPT no ve el orden; da igual el alias), que no añada malas prácticas y que no sea la misma consulta (mismo
   fingerprint: entonces «no propone ninguna reescritura»);
2. PostgreSQL, en una transacción de solo lectura con tiempo máximo y ROLLBACK (como EXPLAIN ANALYZE):
   - mismas columnas: `SELECT * FROM (consulta) LIMIT 0` de las dos, con los mismos nombres y tipos en el mismo orden;
   - mismas filas: `A EXCEPT ALL B` y `B EXCEPT ALL A` vacías. Con `ALL` cuentan las repetidas (un `DISTINCT` que
     pierde duplicados no pasa). Cada consulta se ejecuta una sola vez (CTE `MATERIALIZED`);
3. si no cuadra, se le dice al modelo por qué («le faltan 3 fila(s) de la original», el error de PostgreSQL...) y
   tiene una oportunidad más (`MAX_INTENTOS = 2`). Lo que no puede arreglar (tiempo máximo, conexión, columnas
   `json` o `xml` que no se pueden comparar) no se reintenta.

La verificada se ejecuta con EXPLAIN ANALYZE para dar su tiempo junto al de la original (una ejecución de cada una:
orientativo; si es más lenta, se avisa). De los «cambios» del modelo se quitan los que no son cambios del SQL (crear
índices, ANALYZE, work_mem).

Se omite si no hay plan de EXPLAIN ANALYZE en solo lectura (hace falta «Análisis dinámico (EXPLAIN)»: verificar es
ejecutar las dos consultas), si no es un SELECT (verificar un DML obligaría a ejecutarlo), si usa funciones volátiles,
si tiene LIMIT u OFFSET sin ORDER BY (qué filas devuelve no está determinado) o si el SQL pasa de 4.000 caracteres.

Verificada quiere decir **mismo resultado con los datos actuales, no equivalente siempre**: `NOT IN` y `NOT EXISTS`,
por ejemplo, solo se diferencian si hay NULL. Si ahora ninguna de las dos devuelve filas, la sección avisa de que la
comprobación dice poco.

```json
{"seccion": "reescritura", "titulo": "Consulta reescrita por la IA", "confirmada": true, "estado": "hecha",
 "descartados": 0, "items": [{"titulo": "Consulta reescrita",
   "sql": "SELECT p.id_pedido\n     , COALESCE(sum(d.cantidad)\n              , 0) AS unidades\nFROM pedidos AS p\n     LEFT JOIN detalle_pedido AS d ON p.id_pedido = d.id_pedido\nGROUP BY p.id_pedido",
   "cambios": ["Usé un LEFT JOIN para asegurarme de que todos los pedidos sean incluidos, incluso si no tienen detalles asociados."],
   "resueltos": [], "texto": "Verificada: devuelve lo mismo que la original con los datos actuales (100.000 fila(s), 2 columna(s) con los mismos nombres y tipos).",
   "sugerencia": "Tiempo de ejecución: 412,962 ms la original y 63,525 ms la reescrita (una ejecución de cada una: orientativo).",
   "verificacion": {"filas": 100000, "columnas": 2, "tiempo_original_ms": 412.962, "tiempo_reescrita_ms": 63.525}}]}
```

**Procedimientos, funciones y bloques DO** (`plano_consultas/rutinas.py` y `plano_consultas/guion.py`). pglast
solo analiza la cabecera de `CREATE PROCEDURE/FUNCTION` (el cuerpo entre `$$` es un texto) y `CALL` no tiene plan de
ejecución. Pero una rutina es un conjunto de consultas, y esas sí se saben analizar: `POST /analisis` saca las
sentencias del cuerpo y analiza cada una **igual que una consulta** (mismas opciones: estático, EXPLAIN ANALYZE si se
permite, motor de reglas e IA si se pide), en `rutina.sentencias`. La rutina no se crea ni se ejecuta.

- `LANGUAGE sql`: cada sentencia del cuerpo; `LANGUAGE plpgsql` (y `DO`): las sentencias SQL completas del árbol de
  `parse_plpgsql_json` (SELECT, `OPEN ... FOR`, `FOR ... IN SELECT`, `RETURN QUERY`, INSERT/UPDATE/DELETE...), con su
  línea y sin el `INTO variable`. Las condiciones (`IF v > 0`), las asignaciones y el SQL dinámico (`EXECUTE`) no son
  sentencias;
- **con su llamada** (el guion: la definición y detrás `CALL`, `SELECT`, `FETCH`, `CLOSE` o `BEGIN/COMMIT`; otra
  cosa es un error), los valores constantes de la primera llamada se ponen en lugar de sus parámetros en el árbol de
  pglast: con `CALL consultar_tabla(5, 'mi_cursor')`, `WHERE id = p_id` queda `WHERE id = 5` y se analiza como si
  se hubiera escrito a mano (con EXPLAIN ANALYZE, que la ejecuta y la deshace). Los argumentos van por posición o por
  nombre (`p_id => 5`); los que faltan toman su `DEFAULT` si es constante; en un `CALL` también se escriben los `OUT`
  (y se saltan);
- **sin valor** (no hay llamada, variables internas como `v_total` o el campo `r.id` de un `record`, argumentos que no
  son constantes), la variable se cambia por `$1`, `$2`...: la sentencia se analiza como consulta parametrizada, con
  su plan genérico (parte 5) y sin ejecutarla, y `aviso` dice por qué;
- como mucho 20 sentencias (`MAX_SENTENCIAS`); las rutinas en otros lenguajes o sin cuerpo `$$` dicen por qué no se
  analizan.

```json
"rutina": {"tipo": "PROCEDIMIENTO", "nombre": "consultar_tabla", "lenguaje": "plpgsql", "omitidas": 0, "motivo": null,
  "sentencias": [{"linea": 8, "sql": "SELECT * FROM mi_tabla WHERE id = p_id",
                  "analizada": "SELECT * FROM mi_tabla WHERE id = 5", "variables": [], "valores": ["p_id = 5"],
                  "aviso": null,
                  "analisis": {"hallazgos": [...], "plan": {"modo": "ANALYZE", ...}, "recomendaciones": [...],
                               "tarea_ia": {...}}}]}
```

En la WebApp, cada sentencia se muestra con los mismos paneles que una consulta (malas prácticas, Explain Plan, SQL
formateado, recomendaciones e IA), precedidos de «Sentencia 1 de N · línea 8», los valores de la llamada y, si se
analiza con parámetros, el aviso.

**Parte 1, BBDD objetivo** (`plano_consultas/entrada.py`). Sin `bbdd` solo se podrá hacer el análisis estático y
no se conecta al servidor. Con `bbdd`, la API comprueba que:

- tenga un nombre válido y no sea una BBDD reservada (`postgres`, `template0`, `template1`, el repositorio);
- esté en el registro de BBDD objetivo **del servidor de la aplicación** (paso 8). Las copias restauradas en otros
  equipos (paso 9) no valen: su contraseña no se guarda;
- siga existiendo en el servidor.

Así la API solo analiza BBDD generadas en el módulo 1, aunque alguien la llame sin pasar por la WebApp (que
además solo ofrece a cada usuario las suyas).

## Módulo 3: logs JPA/Hibernate

Plano de logs (`plano_logs/`), separado de los otros dos. Se hace punto por punto siguiendo los pasos del esquema:

| Punto | Dónde | Estado |
|-------|-------|--------|
| 3.1. Carga del `.txt` con la BBDD objetivo y los análisis estático y dinámico | WebApp | Hecho |
| 3.2. Búsqueda de las consultas: entradas `Hibernate:` y sus valores (`?` → valor o `$n`) | API (`plano_logs/`) | Hecho |
| 3.3. Análisis de cada consulta distinta con el del módulo 2 | API (`plano_logs/`) | Hecho |
| 3.4. Almacenamiento de los análisis (ver, descargar y borrar) | WebApp (H2) | Hecho |

El punto 3.1 no usa la API: la WebApp valida el fichero, lo lee y lo guarda en la sesión con sus opciones.

**Punto 3.2, búsqueda de las consultas** (`plano_logs/extraccion.py`). `extraer(texto)` (el log, hasta 20 MB)
devuelve un `ExtraccionLog` con sus consultas, sin tocar ninguna BBDD. No tiene endpoint propio: lo usa
`POST /logs/analizar` (punto 3.3), que devuelve cada consulta con estos campos dentro de su grupo:

```json
{"total": 2, "consultas": [
  {"linea": 3, "sql": "select * from clientes c1_0 where c1_0.id_cliente=?",
   "analizable": "select * from clientes c1_0 where c1_0.id_cliente=42", "valores": ["42"], "parametros": 1},
  {"linea": 8, "sql": "select count(*) from pedidos p1_0 where p1_0.estado=?",
   "analizable": "select count(*) from pedidos p1_0 where p1_0.estado=$1", "valores": [], "parametros": 1}]}
```

- **Entradas:** las líneas con `Hibernate:` (`spring.jpa.show-sql=true`). Con `format_sql`, la consulta sigue en
  las líneas sangradas, hasta una línea en blanco, una sin sangría u otra entrada; se une en una sola línea. `linea`
  es la de `Hibernate:`.
- **Valores:** las líneas de bind que siguen a la consulta, hasta la siguiente entrada: Hibernate 6
  (`binding parameter (1:INTEGER) <- [5]`, logger `org.hibernate.orm.jdbc.bind` en TRACE) y Hibernate 5
  (`binding parameter [1] as [INTEGER] - [5]`). Se escriben como literales SQL: los tipos numéricos sin comillas,
  `BOOLEAN` como `TRUE`/`FALSE`, `null` como `NULL` y el resto entre comillas (con `''` para la comilla). En un lote
  (la misma posición otra vez) se usan los de la primera ejecución.
- **`?` → valor o `$n`:** pglast no entiende `?`. Si el log trae el valor de todos, `analizable` lleva los valores
  (y se podrá ejecutar con EXPLAIN ANALYZE); si falta alguno, cada `?` pasa a `$1, $2...` (plan genérico). Los `?`
  dentro de cadenas, identificadores entre comillas o comentarios no son parámetros.
- Como máximo se devuelven 10 000 consultas; `total` dice cuántas hay.

**Punto 3.3, análisis de cada consulta distinta** (`plano_logs/agrupacion.py`). `POST /logs/analizar` recibe
`{"texto": "...", "bbdd": "cuatro_dmb", "estatico": true, "analyze": true}` (`bbdd` null: solo análisis estático) y
responde:

```json
{"total": 11, "distintas": 9, "grupos": [
  {"fingerprint": "a92b7441ab59fa7b", "veces": 3, "lineas": [19, 21, 23],
   "consulta": {"linea": 19, "sql": "...", "analizable": "...", "valores": ["1"], "parametros": 1},
   "analisis": {"valido": true, "hallazgos": [], "plan": {"modo": "ANALYZE", "coste": 8.31}, "recomendaciones": []}}]}
```

- **Agrupación:** por el fingerprint de pglast, que no cambia con los valores ni con el número de elementos de un
  `IN` (`id = 5`, `id = 7` e `id = $1` son la misma consulta). Las que no parsean se agrupan por su texto. Los grupos
  van en el orden en que aparecen por primera vez.
- **Representante:** la primera repetición que trae los valores del log (EXPLAIN ANALYZE con datos reales); si
  ninguna los trae, la primera (plan genérico con `$1...`).
- **Análisis:** el `analizar_consulta` del módulo 2 (`POST /analisis`) con la BBDD y las casillas pedidas: parseo,
  estático, ¿SELECT o DML?, plan y motor de reglas. Sin IA (serían decenas de tareas de Ollama).
- Como máximo se analizan 50 consultas distintas (`MAX_GRUPOS`): cada una puede ejecutar un EXPLAIN ANALYZE;
  `distintas` dice cuántas hay.

**Punto 3.4, almacenamiento** (WebApp, no usa la API): cada análisis con consultas se guarda en la BBDD propia de la
WebApp (H2, tabla `analisis_logs`) con el usuario, la fecha, el fichero, la BBDD objetivo, las casillas y el resultado
de `POST /logs/analizar` en JSON (no el log). El panel «Análisis guardados» permite verlo (la misma tabla, con el botón
al módulo 2), descargarlo en JSON y borrarlo. Permisos como las BBDD del módulo 1: USUARIO solo ve los suyos; ADMIN y
ANALYST ven todos, pero de los ajenos solo el fichero y el usuario («???» en el resto). Ver, descargar y borrar, cada
uno solo los suyos, sea cual sea su rol (como los dumps). Si se renombra un
usuario, sus análisis pasan al nombre nuevo; si se elimina, se borran.

## Tests

```bash
pytest
```

Los tests de `test_creacion.py` que necesitan PostgreSQL se saltan si no está arrancado
(`docker compose up -d`); crean BBDD `test_...` y las borran al terminar.

Los de `test_analisis_rutinas.py` (procedimientos) comprueban con la BBDD de pruebas que cada sentencia del cuerpo,
con los valores de la llamada, tiene el mismo análisis que la consulta escrita a mano (EXPLAIN ANALYZE incluido), que
sin llamada se analiza con parámetros y aviso, y que no queda nada: ni la rutina (no se crea) ni cambios en los datos
(aunque una sentencia borre filas).

Los de `test_logs_extraccion.py` (módulo 3, punto 3.2) no necesitan PostgreSQL: entradas en una y varias líneas,
valores de Hibernate 5 y 6, valores que faltan, lotes, `?` que no son parámetros y el límite de consultas.
Los de `test_logs_analisis.py` (punto 3.3) tampoco: agrupación por fingerprint, representante con valores, consultas
que no parsean, análisis estático de cada grupo, BBDD reservada y el límite de grupos.

Los de `test_ia.py` (parte 7.2), `test_ia_redaccion.py` (parte 7.3) y `test_ia_reescritura.py` (parte 7.4) usan un
Ollama falso (`httpx.MockTransport`, que responde según la sección pedida): no necesitan Ollama ni GPU. Los de la
comparación de la 7.4 usan la BBDD de pruebas de la parte 5 y comprueban que nunca modifica nada (ni con una función
que borra filas: la transacción es de solo lectura). Los últimos de
cada fichero usan el Ollama de verdad (`OLLAMA_URL`, por defecto `http://127.0.0.1:11434`) y se saltan si no está
arrancado o no tiene el modelo.
