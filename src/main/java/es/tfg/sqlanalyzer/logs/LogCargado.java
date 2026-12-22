package es.tfg.sqlanalyzer.logs;

import java.io.Serializable;
import java.nio.ByteBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.Charset;
import java.nio.charset.CodingErrorAction;
import java.nio.charset.StandardCharsets;
import java.time.LocalDateTime;
import java.util.stream.Collectors;

/**
 * Módulo 3, punto 3.1: el fichero de logs cargado por el usuario y las opciones con las que se analizará.
 * Se guarda en la sesión hasta que se analiza (punto 3.3) o se quita.
 */
public record LogCargado(String nombre,
                         long bytes,
                         // El contenido, ya como texto.
                         String texto,
                         long lineas,
                         // BBDD objetivo del módulo 1; null: solo análisis estático.
                         String bbdd,
                         // Análisis estático con pglast, como en el módulo 2.
                         boolean estatico,
                         // Análisis dinámico (EXPLAIN), como en el módulo 2.
                         boolean analyze,
                         LocalDateTime cargado) implements Serializable {

    // Líneas que se muestran como vista previa y máximo de caracteres de cada una.
    private static final int LINEAS_VISTA = 15;
    private static final int ANCHO_VISTA = 200;

    /** Lee el fichero. IllegalArgumentException si no es un fichero de texto. */
    public static LogCargado leer(String nombre, byte[] contenido, String bbdd, boolean estatico, boolean analyze) {
        String texto = texto(contenido);
        return new LogCargado(nombre, contenido.length, texto, texto.lines().count(), bbdd, estatico, analyze,
                LocalDateTime.now());
    }

    /** Tamaño legible: KB (como mínimo 1) o MB. */
    public String tamano() {
        return bytes < 1024 * 1024 ? Math.max(1, bytes / 1024) + " KB"
                : String.format(java.util.Locale.ROOT, "%.1f MB", bytes / (1024.0 * 1024));
    }

    /** Las primeras líneas del fichero, recortadas, para comprobar que es el fichero correcto. */
    public String vistaPrevia() {
        return texto.lines().limit(LINEAS_VISTA)
                .map(l -> l.length() > ANCHO_VISTA ? l.substring(0, ANCHO_VISTA) + "…" : l)
                .collect(Collectors.joining("\n"));
    }

    // El contenido como texto. UTF-16 si empieza por su BOM (el «>» de PowerShell 5.1 guarda así la consola);
    // si no, UTF-8 (sin su BOM) y, si no es UTF-8 válido, Windows-1252 (la consola de Windows en español).
    // Un byte 0 fuera de UTF-16: es un fichero binario, no un log.
    static String texto(byte[] b) {
        if (b.length >= 2 && b[0] == (byte) 0xFF && b[1] == (byte) 0xFE) {
            return new String(b, 2, b.length - 2, StandardCharsets.UTF_16LE);
        }
        if (b.length >= 2 && b[0] == (byte) 0xFE && b[1] == (byte) 0xFF) {
            return new String(b, 2, b.length - 2, StandardCharsets.UTF_16BE);
        }
        int inicio = b.length >= 3 && b[0] == (byte) 0xEF && b[1] == (byte) 0xBB && b[2] == (byte) 0xBF ? 3 : 0;
        for (byte x : b) {
            if (x == 0) {
                throw new IllegalArgumentException("no es un fichero de texto");
            }
        }
        try {
            return StandardCharsets.UTF_8.newDecoder()
                    .onMalformedInput(CodingErrorAction.REPORT)
                    .onUnmappableCharacter(CodingErrorAction.REPORT)
                    .decode(ByteBuffer.wrap(b, inicio, b.length - inicio)).toString();
        } catch (CharacterCodingException e) {
            return new String(b, inicio, b.length - inicio, Charset.forName("windows-1252"));
        }
    }
}
