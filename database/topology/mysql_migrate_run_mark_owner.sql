-- topology-10 §2 "Run lock", topology-12 §7.1 item 1 (D101, task 192): the fence of every write to the model. `topo_run_mark.owner` holds the token of the run or the action that holds
-- the lease; every transaction that writes the model starts with `SELECT owner FROM topo_run_mark WHERE id=1 FOR UPDATE` and stops when the value is not its own token. The same type and width
-- as `topo_run.owner`. Idempotent: running it again changes nothing. Needs mysql_migrate_run_mark.sql (the table) first. Written with information_schema (MySQL 8.4 has no ADD COLUMN IF NOT EXISTS).
DELIMITER //

CREATE PROCEDURE topology_migrate_run_mark_owner()
BEGIN
	DECLARE has_col INT DEFAULT 0;

	SELECT COUNT(*) INTO has_col FROM information_schema.columns
		WHERE table_schema = DATABASE() AND table_name = 'topo_run_mark' AND column_name = 'owner';
	IF has_col = 0 THEN
		ALTER TABLE topo_run_mark ADD COLUMN owner VARCHAR(190) NOT NULL DEFAULT '';
	END IF;

	INSERT IGNORE INTO topo_run_mark (id) VALUES (1);
END//

CALL topology_migrate_run_mark_owner()//
DROP PROCEDURE topology_migrate_run_mark_owner//

DELIMITER ;
