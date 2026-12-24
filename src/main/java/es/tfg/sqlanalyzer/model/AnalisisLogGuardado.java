package es.tfg.sqlanalyzer.model;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Lob;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.NoArgsConstructor;
import lombok.Setter;

import java.time.LocalDateTime;

/**
 * Módulo 3, punto 3.4: el análisis de un log (punto 3.3), guardado en la BBDD propia (H2) para verlo, descargarlo y
 * borrarlo después. Se guarda el resultado, no el log. USUARIO solo ve los suyos; ADMIN y ANALYST, todos.
 */
@Entity
@Table(name = "analisis_logs")
@Getter
@Setter
@NoArgsConstructor
public class AnalisisLogGuardado {

    // ID autogenerado.
    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    // Usuario de la aplicación que lo ha analizado.
    @Column(nullable = false, length = 50)
    private String username;

    // Fecha y hora del análisis.
    @Column(nullable = false)
    private LocalDateTime fecha;

    // Nombre del fichero de logs.
    @Column(nullable = false)
    private String fichero;

    // BBDD objetivo; null si solo análisis estático.
    @Column(length = 63)
    private String bbdd;

    // Casillas «Análisis estático» y «Análisis dinámico».
    private boolean estatico;
    private boolean analyze;

    // Consultas encontradas y distintas.
    private int total;
    private int distintas;

    // El AnalisisLog de la API en JSON.
    @Lob
    @Column(nullable = false)
    private String resultado;
}
