-- task 213 part 1: the result table topo_observations (written by the run only) points to the row of the observation that LLD wrote (topo_lld_row, made by the server upgrade 8010012):
-- row_id, unique (one result per row), ON DELETE CASCADE (a row that LLD deletes takes its result with it). Idempotent (information_schema; MariaDB and MySQL).
-- The results that are there do not point to a row: they are emptied; the next value of each rule writes its rows and the next full run writes the results (first_seen starts again once).
DELIMITER //

CREATE PROCEDURE topology_migrate_observation_row()
BEGIN
	DECLARE has_col INT DEFAULT 0;

	SELECT COUNT(*) INTO has_col FROM information_schema.columns
		WHERE table_schema = DATABASE() AND table_name = 'topo_observations' AND column_name = 'row_id';
	IF has_col = 0 THEN
		DELETE FROM topo_observations;
		ALTER TABLE topo_observations ADD COLUMN row_id BIGINT UNSIGNED NULL AFTER itemid;
		ALTER TABLE topo_observations ADD UNIQUE KEY topo_observations_5 (row_id);
		ALTER TABLE topo_observations ADD CONSTRAINT topo_observations_5 FOREIGN KEY (row_id) REFERENCES topo_lld_row (topo_lld_rowid) ON DELETE CASCADE;
	END IF;
END//

CALL topology_migrate_observation_row()//
DROP PROCEDURE topology_migrate_observation_row//

DELIMITER ;
