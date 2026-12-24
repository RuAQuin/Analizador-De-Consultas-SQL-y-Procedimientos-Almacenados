package es.tfg.sqlanalyzer.repository;

import es.tfg.sqlanalyzer.model.AnalisisLogGuardado;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Modifying;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

import java.util.List;

public interface AnalisisLogGuardadoRepository extends JpaRepository<AnalisisLogGuardado, Long> {

    // ADMIN y ANALYST: todos, el más reciente primero.
    List<AnalisisLogGuardado> findAllByOrderByFechaDescIdDesc();

    // USUARIO: solo los suyos.
    List<AnalisisLogGuardado> findByUsernameOrderByFechaDescIdDesc(String username);

    // Al renombrar un usuario, sus análisis pasan al nombre nuevo.
    @Modifying
    @Query("UPDATE AnalisisLogGuardado a SET a.username = :nuevo WHERE a.username = :anterior")
    int renombrar(@Param("anterior") String anterior, @Param("nuevo") String nuevo);

    // Al eliminar un usuario se borran sus análisis (no los heredaría otro que se registre con el mismo nombre).
    @Modifying
    @Query("DELETE FROM AnalisisLogGuardado a WHERE a.username = :username")
    int borrarDe(@Param("username") String username);
}
