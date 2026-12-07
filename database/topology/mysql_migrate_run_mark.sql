-- topology-12 §7.1 (server/012): the crash mark of the C topology manager is written in the transaction that commits the previous step, so it has its own
-- table and the work transaction never locks the run row (`topo_run`, one row by contract, topology-10 §2.5). Idempotent: running it again changes nothing.
CREATE TABLE IF NOT EXISTS topo_run_mark (
	id TINYINT UNSIGNED NOT NULL,
	crash_mark LONGTEXT NULL,
	PRIMARY KEY (id)
) ENGINE=InnoDB;
INSERT IGNORE INTO topo_run_mark (id) VALUES (1);
