-- topology-1-model.md §6.1 and topology-12 §7.1: one row holds executor
-- requests, the run lock and crash diagnostics. MySQL 8.4 does not support
-- ALTER TABLE ADD COLUMN IF NOT EXISTS, so each addition is guarded with
-- information_schema and prepared SQL. Safe to run again.

SET @topology_run_schema = DATABASE();

SET @topology_run_sql = IF((SELECT COUNT(*) FROM information_schema.columns WHERE table_schema=@topology_run_schema
	AND table_name='topo_run' AND column_name='requested_by') = 0,
	'ALTER TABLE topo_run ADD COLUMN requested_by VARCHAR(100) NOT NULL DEFAULT '''' AFTER requested_at', 'SELECT 1');
PREPARE topology_run_stmt FROM @topology_run_sql;
EXECUTE topology_run_stmt;
DEALLOCATE PREPARE topology_run_stmt;

SET @topology_run_sql = IF((SELECT COUNT(*) FROM information_schema.columns WHERE table_schema=@topology_run_schema
	AND table_name='topo_run' AND column_name='requested_reason') = 0,
	'ALTER TABLE topo_run ADD COLUMN requested_reason VARCHAR(16) NOT NULL DEFAULT '''' AFTER requested_by', 'SELECT 1');
PREPARE topology_run_stmt FROM @topology_run_sql;
EXECUTE topology_run_stmt;
DEALLOCATE PREPARE topology_run_stmt;

SET @topology_run_sql = IF((SELECT COUNT(*) FROM information_schema.columns WHERE table_schema=@topology_run_schema
	AND table_name='topo_run' AND column_name='executor_seen_at') = 0,
	'ALTER TABLE topo_run ADD COLUMN executor_seen_at INT UNSIGNED NOT NULL DEFAULT 0 AFTER requested_reason', 'SELECT 1');
PREPARE topology_run_stmt FROM @topology_run_sql;
EXECUTE topology_run_stmt;
DEALLOCATE PREPARE topology_run_stmt;

SET @topology_run_sql = IF((SELECT COUNT(*) FROM information_schema.columns WHERE table_schema=@topology_run_schema
	AND table_name='topo_run' AND column_name='started_reason') = 0,
	'ALTER TABLE topo_run ADD COLUMN started_reason VARCHAR(16) NOT NULL DEFAULT '''' AFTER started_by', 'SELECT 1');
PREPARE topology_run_stmt FROM @topology_run_sql;
EXECUTE topology_run_stmt;
DEALLOCATE PREPARE topology_run_stmt;

SET @topology_run_sql = IF((SELECT COUNT(*) FROM information_schema.columns WHERE table_schema=@topology_run_schema
	AND table_name='topo_run' AND column_name='automatic_runs_stopped') = 0,
	'ALTER TABLE topo_run ADD COLUMN automatic_runs_stopped TINYINT UNSIGNED NOT NULL DEFAULT 0 AFTER started_reason', 'SELECT 1');
PREPARE topology_run_stmt FROM @topology_run_sql;
EXECUTE topology_run_stmt;
DEALLOCATE PREPARE topology_run_stmt;

SET @topology_run_sql = IF((SELECT COUNT(*) FROM information_schema.columns WHERE table_schema=@topology_run_schema
	AND table_name='topo_run' AND column_name='crash_mark') = 0,
	'ALTER TABLE topo_run ADD COLUMN crash_mark LONGTEXT NULL AFTER automatic_runs_stopped', 'SELECT 1');
PREPARE topology_run_stmt FROM @topology_run_sql;
EXECUTE topology_run_stmt;
DEALLOCATE PREPARE topology_run_stmt;
