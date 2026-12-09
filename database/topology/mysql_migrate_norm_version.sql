-- topology-1-model.md §6.7.8 "One version for the installation" (2.133, task 145; FR-0 decision 13.3): the version of the normalization rules is one value for the installation, in the run row.
-- Idempotent: running it again changes nothing. The data of an installation has the version 1 (the constant of the code started at 1; the records of task 129 that had 24 were given 1 by mysql_migrate_decision.sql).
-- server/014 part 3: written with information_schema (MySQL 8.4 has no ADD COLUMN IF NOT EXISTS), so it runs on MariaDB and MySQL.
DELIMITER //

CREATE PROCEDURE topology_migrate_norm_version()
BEGIN
	DECLARE has_col INT DEFAULT 0;

	SELECT COUNT(*) INTO has_col FROM information_schema.columns
		WHERE table_schema = DATABASE() AND table_name = 'topo_run' AND column_name = 'norm_version';
	IF has_col = 0 THEN
		ALTER TABLE topo_run ADD COLUMN norm_version INT NOT NULL DEFAULT 1;
	END IF;

	-- the version per record is dropped: the conversion is done for all data at once, so a version per record says nothing more (an unused column would only be a value that nothing reads)
	SELECT COUNT(*) INTO has_col FROM information_schema.columns
		WHERE table_schema = DATABASE() AND table_name = 'topo_decision' AND column_name = 'norm_version';
	IF has_col > 0 THEN
		ALTER TABLE topo_decision DROP COLUMN norm_version;
	END IF;
END//

CALL topology_migrate_norm_version()//
DROP PROCEDURE topology_migrate_norm_version//

DELIMITER ;
