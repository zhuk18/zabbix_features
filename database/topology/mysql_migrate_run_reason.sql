-- topology-1-model.md §6.1 "Requests and the executor" (2.146; D41 item 8, D44; task 159 part 1): the reason of a request, the reason of the run that took it, and the time that the executor
-- (the worker or the CLI job with --if-requested) was last seen. Idempotent: running it again changes nothing.
-- requested_reason: '' (no request), 'data', 'timer' or 'user' (a waiting request is not replaced by a weaker reason: user > timer > data).
-- started_reason: the reason of the request that the last run took when it started ('' when it took none).
-- executor_seen_at: the executor writes it at each poll; `executor_missing` (FR-C V-21) is a request that waits while it is older than 3 poll intervals.
-- server/014 part 3: written with information_schema (MySQL 8.4 has no ADD COLUMN IF NOT EXISTS), so it runs on MariaDB and MySQL.
DELIMITER //

CREATE PROCEDURE topology_migrate_run_reason()
BEGIN
	DECLARE has_col INT DEFAULT 0;

	SELECT COUNT(*) INTO has_col FROM information_schema.columns
		WHERE table_schema = DATABASE() AND table_name = 'topo_run' AND column_name = 'requested_reason';
	IF has_col = 0 THEN
		ALTER TABLE topo_run ADD COLUMN requested_reason VARCHAR(16) NOT NULL DEFAULT '' AFTER requested_by;
	END IF;

	SELECT COUNT(*) INTO has_col FROM information_schema.columns
		WHERE table_schema = DATABASE() AND table_name = 'topo_run' AND column_name = 'started_reason';
	IF has_col = 0 THEN
		ALTER TABLE topo_run ADD COLUMN started_reason VARCHAR(16) NOT NULL DEFAULT '' AFTER started_by;
	END IF;

	SELECT COUNT(*) INTO has_col FROM information_schema.columns
		WHERE table_schema = DATABASE() AND table_name = 'topo_run' AND column_name = 'executor_seen_at';
	IF has_col = 0 THEN
		ALTER TABLE topo_run ADD COLUMN executor_seen_at INT UNSIGNED NOT NULL DEFAULT 0 AFTER heartbeat;
	END IF;
END//

CALL topology_migrate_run_reason()//
DROP PROCEDURE topology_migrate_run_reason//

DELIMITER ;
