<?php

declare(strict_types=1);

/**
 * The stand-in tables of the PHP tests for the rows of the topology rules (task 214 part 6).
 *
 * Since task 213 the run reads the rows of a rule from topo_lld_row (one row per observation, written by LLD) and the kind of a rule from its topology prototype; the header
 * topo_lld_snapshot keeps the clock, the hash and the counters. The tests of this folder build their data as a snapshot with a list of rows (`rows_json` of the stand-in header, the form
 * that a test reads best) in a stand-in database. standin_create_row_tables() puts the two tables of the real schema next to the stand-in tables and keeps them in step with what a test
 * writes, with triggers of the stand-in database (MySQL / MariaDB only, as these tests are):
 *   - a row of the header written with rows_json: the rows of the rule are upserted into topo_lld_row, one row for each element of the list, raw key `r<position>` (the same position keeps
 *     the same row and its result between two writes, as a row of a real rule keeps its id while its key stays); rows beyond the new length are deleted; if_index is the position, so the
 *     run reads the rows in the order of the test;
 *   - the stand-in items.topology_type is the kind of the rule: it is mirrored into topology_prototype (a rule with a kind has a prototype; kind 0 has none).
 * No assertion of a test depends on this; it is the one place that knows both forms.
 *
 * Call it once after the stand-in tables `items` and `topo_lld_snapshot` are created and before database/topology/mysql_schema.sql is run (topo_observations refers to topo_lld_row).
 */
function standin_create_row_tables(PDO $pdo): void {
	// server/055: topo_crawl_target has a foreign key to drules; a test with the foreign keys on (not SET FOREIGN_KEY_CHECKS = 0 around the schema) needs the table
	$pdo->exec('CREATE TABLE IF NOT EXISTS drules (druleid BIGINT UNSIGNED NOT NULL PRIMARY KEY)');
	// task 241: the frontend takes the ids of the topology rows with DB::reserveIds(), which keeps them in the table ids
	$pdo->exec('DROP TABLE IF EXISTS ids');
	$pdo->exec("CREATE TABLE ids (table_name VARCHAR(64) NOT NULL DEFAULT '', field_name VARCHAR(64) NOT NULL DEFAULT '', nextid BIGINT UNSIGNED NOT NULL,".
		' PRIMARY KEY (table_name, field_name))');
	foreach (['topo_lld_row', 'topology_prototype'] as $table) {
		$pdo->exec('SET FOREIGN_KEY_CHECKS = 0');
		$pdo->exec("DROP TABLE IF EXISTS {$table}");
		$pdo->exec('SET FOREIGN_KEY_CHECKS = 1');
	}

	$pdo->exec('CREATE TABLE topology_prototype (topology_prototypeid BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY, itemid BIGINT UNSIGNED NOT NULL,'.
		' kind INT NOT NULL DEFAULT 0, discover INT NOT NULL DEFAULT 0, UNIQUE KEY topology_prototype_1 (itemid))');
	$pdo->exec('CREATE TABLE topo_lld_row (topo_lld_rowid BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY, itemid BIGINT UNSIGNED NOT NULL,'.
		' topology_prototypeid BIGINT UNSIGNED NULL, raw_key VARCHAR(400) NOT NULL DEFAULT \'\', kind INT NOT NULL DEFAULT 0, name VARCHAR(255) NOT NULL DEFAULT \'\','.
		' row_json TEXT NOT NULL, if_index BIGINT UNSIGNED NOT NULL DEFAULT 0, status INT NOT NULL DEFAULT 0, first_seen INT NOT NULL DEFAULT 0, last_seen INT NOT NULL DEFAULT 0,'.
		' ts_delete INT NOT NULL DEFAULT 0, disabled INT NOT NULL DEFAULT 0, UNIQUE KEY topo_lld_row_1 (itemid, raw_key), KEY topo_lld_row_2 (topology_prototypeid))'.
		' ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin');

	standin_create_row_triggers($pdo);
}

/**
 * The triggers, for the stand-in tables that exist and have what they read: the header topo_lld_snapshot (rows_json), and items with topology_type. A test that creates its tables after
 * standin_create_row_tables() calls this again once they are there.
 */
function standin_create_row_triggers(PDO $pdo): void {
	// the rows of a header
	$rows_body = <<<'SQL'
BEGIN
	IF JSON_VALID(NEW.rows_json) AND JSON_TYPE(NEW.rows_json) = 'ARRAY' THEN
		INSERT INTO topo_lld_row (itemid, topology_prototypeid, raw_key, kind, name, row_json, if_index, status, first_seen, last_seen)
			SELECT NEW.itemid, (SELECT topology_prototypeid FROM topology_prototype WHERE itemid = NEW.itemid), CONCAT('r', t.ord), NEW.topology_type, '',
				-- json-ok: a stand-in of the test data, the list of a test is split into rows here
				JSON_EXTRACT(NEW.rows_json, CONCAT('$[', t.ord - 1, ']')),
				-- the run sorts the rows by (if_index, row_json); the position is the if_index so that the order of a test is the order of the run
				t.ord, 0, NEW.clock, NEW.clock
			FROM JSON_TABLE(NEW.rows_json, '$[*]' COLUMNS (ord FOR ORDINALITY)) t
		ON DUPLICATE KEY UPDATE kind = VALUES(kind), row_json = VALUES(row_json), if_index = VALUES(if_index), last_seen = VALUES(last_seen), status = 0;
		DELETE FROM topo_lld_row WHERE itemid = NEW.itemid AND CAST(SUBSTR(raw_key, 2) AS UNSIGNED) > JSON_LENGTH(NEW.rows_json);
	END IF;
END
SQL;
	$has = static fn(string $table, string $column): bool => (int) $pdo->query("SELECT COUNT(*) FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = '{$table}'".
		" AND column_name = '{$column}'")->fetchColumn() > 0;

	if ($has('topo_lld_snapshot', 'rows_json')) {
		foreach (['topo_lld_snapshot_standin_ai', 'topo_lld_snapshot_standin_au'] as $name) {
			$pdo->exec("DROP TRIGGER IF EXISTS {$name}");
		}
		$pdo->exec('CREATE TRIGGER topo_lld_snapshot_standin_ai AFTER INSERT ON topo_lld_snapshot FOR EACH ROW '.$rows_body);
		$pdo->exec('CREATE TRIGGER topo_lld_snapshot_standin_au AFTER UPDATE ON topo_lld_snapshot FOR EACH ROW '.$rows_body);
	}

	// the kind of a rule: the prototype
	$kind_body = <<<'SQL'
BEGIN
	IF NEW.topology_type > 0 THEN
		INSERT INTO topology_prototype (itemid, kind, discover) VALUES (NEW.itemid, NEW.topology_type, 0) ON DUPLICATE KEY UPDATE kind = NEW.topology_type;
	ELSE
		DELETE FROM topology_prototype WHERE itemid = NEW.itemid;
	END IF;
END
SQL;
	if ($has('items', 'topology_type')) {
		foreach (['items_standin_ai', 'items_standin_au'] as $name) {
			$pdo->exec("DROP TRIGGER IF EXISTS {$name}");
		}
		$pdo->exec('CREATE TRIGGER items_standin_ai AFTER INSERT ON items FOR EACH ROW '.$kind_body);
		$pdo->exec('CREATE TRIGGER items_standin_au AFTER UPDATE ON items FOR EACH ROW '.$kind_body);
	}
}

/**
 * The row of a rule that a hand-made result (an INSERT into topo_observations, which the run would have written) belongs to: a result always has its row (row_id). The row is made next
 * to the rule if it is not there; the same $key gives the same row.
 */
function standin_row_id(PDO $pdo, int $itemid, string $key = ''): int {
	$pdo->prepare('INSERT INTO topo_lld_row (itemid, raw_key, row_json) VALUES (?, ?, \'{}\') ON DUPLICATE KEY UPDATE topo_lld_rowid = LAST_INSERT_ID(topo_lld_rowid)')->execute([$itemid, 'o'.$key]);

	return (int) $pdo->lastInsertId();
}
