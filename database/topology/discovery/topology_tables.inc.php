<?php

declare(strict_types=1);

/**
 * The topology tables of a stand-in database of the PHP tests, taken from the product schema (create/src/schema.tmpl through create/bin/gen_schema.pl; MySQL / MariaDB, as these tests are).
 *
 * Two differences from a product database, both only here: the id columns are AUTO_INCREMENT, because the tests insert rows without an id, and a foreign key is made only when the table that it
 * refers to is in the stand-in database (the stand-in has a few product tables, not all).
 */

/** @return array table => ['create' => CREATE TABLE, 'indexes' => [CREATE INDEX, ...], 'keys' => [[ALTER TABLE ... FOREIGN KEY, referred table], ...]] */
function topology_table_statements(): array {
	$root = dirname(__DIR__, 3);
	$sql = (string) shell_exec('cd '.escapeshellarg($root.'/create/bin').' && perl gen_schema.pl mysql');
	$tables = [];

	preg_match_all('/^CREATE TABLE `(topo_[a-z_]+)` \(.*?\) ENGINE=InnoDB;$/ms', $sql, $creates, PREG_SET_ORDER);

	foreach ($creates as [$create, $table]) {
		// topo_lld_row is the stand-in of standin_rows.inc.php, topo_lld_snapshot and topo_lld_source are the stand-ins of the tests
		if (str_starts_with($table, 'topo_lld_')) {
			continue;
		}

		$create = preg_replace('/^(\t`(?:id|decisionid)`\s+bigint unsigned\s+NOT NULL),$/m', '$1 AUTO_INCREMENT,', $create);

		preg_match_all('/^CREATE (?:UNIQUE )?INDEX `\w+` ON `'.$table.'` \(.*\);$/m', $sql, $indexes);
		preg_match_all('/^ALTER TABLE `'.$table.'` ADD CONSTRAINT `\w+` FOREIGN KEY \(`\w+`\) REFERENCES `(\w+)` .*;$/m', $sql, $keys, PREG_SET_ORDER);

		$tables[$table] = ['create' => $create, 'indexes' => $indexes[0],
			'keys' => array_map(static fn (array $key): array => [$key[0], $key[1]], $keys)
		];
	}

	if (!$tables) {
		throw new RuntimeException('create/bin/gen_schema.pl gave no topology tables');
	}

	return $tables;
}

/** Creates the topology tables that the database does not have yet, with their fixed rows. */
function topology_tables_apply(PDO $pdo): void {
	$existing = static fn (): array => $pdo->query('SELECT table_name FROM information_schema.tables WHERE table_schema = DATABASE()')->fetchAll(PDO::FETCH_COLUMN);
	$before = $existing();
	$new = array_diff_key(topology_table_statements(), array_flip($before));

	foreach ($new as $table) {
		$pdo->exec($table['create']);

		foreach ($table['indexes'] as $index) {
			$pdo->exec($index);
		}
	}

	$all = array_flip($existing());

	foreach ($new as $table) {
		foreach ($table['keys'] as [$key, $referred]) {
			if (isset($all[$referred])) {
				$pdo->exec($key);
			}
		}
	}

	$pdo->exec('INSERT IGNORE INTO topo_run (id) VALUES (1)');
	$pdo->exec('INSERT IGNORE INTO topo_run_mark (id) VALUES (1)');
}
