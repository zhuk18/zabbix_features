#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * test_run_reasons.php — task 159 part 1 (model 2.146 §6.1 "Requests and the executor"; D44): the reasons of a request (`user` > `timer` > `data`) in the statement that the frontend
 * writes a request with (CTopologyRunRules::requestStatement). What the run does with a request is in the server (C). The database only: no server.
 *
 * Usage: test_run_reasons.php <PDO DSN> <database user> [password]
 */

[$dsn, $user, $password] = [$argv[1] ?? '', $argv[2] ?? '', $argv[3] ?? ''];
$failures = 0;
function check(bool $condition, string $description, $detail = null): void {
	global $failures;
	$failures += $condition ? 0 : 1;
	echo ($condition ? '  ok: ' : '  FAIL: ').$description.(!$condition && $detail !== null ? ' '.json_encode($detail) : '')."\n";
}

require_once __DIR__.'/../../../ui/include/classes/topology/CTopologyRunRules.php';
require_once __DIR__.'/topology_tables.inc.php';
$pdo = new PDO($dsn, $user, $password, [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
// the table topo_run of the schema, alone (the other tables need the tables of Zabbix)
$pdo->exec('DROP TABLE IF EXISTS topo_run');
$pdo->exec(topology_table_statements()['topo_run']['create']);
$pdo->exec('INSERT INTO topo_run (id) VALUES (1)');
$request = static function (int $now, string $by = '', string $reason = 'user') use ($pdo): void {
	$pdo->exec(CTopologyRunRules::requestStatement($reason, $by, $now, static fn (string $value): string => $pdo->quote($value)));
};
$reset = static fn () => $pdo->exec("UPDATE topo_run SET status = 'idle', owner = '', heartbeat = 0, executor_seen_at = 0, requested_at = 0, requested_by = '', requested_reason = '', started_at = 0, finished_at = 0, started_by = '', started_reason = '', run_id = '', error = NULL, summary = NULL WHERE id = 1");
$row = static fn (): array => $pdo->query('SELECT * FROM topo_run WHERE id = 1')->fetch(PDO::FETCH_ASSOC);
$show = static fn (): array => array_intersect_key($row(), array_flip(['requested_at', 'requested_by', 'requested_reason', 'started_reason', 'started_by']));

echo "=== the columns ===\n";
$columns = array_column($pdo->query('SHOW COLUMNS FROM topo_run')->fetchAll(PDO::FETCH_ASSOC), 'Field');
check(count(array_intersect(['requested_reason', 'started_reason', 'executor_seen_at'], $columns)) === 3, 'topo_run has requested_reason, started_reason and executor_seen_at', $columns);

echo "\n=== a request has a reason; a waiting request is not replaced by a weaker one ===\n";
$reset();
$request(1000, '', 'data');
check($show()['requested_at'] === 1000 && $row()['requested_reason'] === 'data', 'no request waits: a `data` request is recorded with its time', $show());
$request(1010, '', 'data');
check((int) $row()['requested_at'] === 1000 && $row()['requested_reason'] === 'data', 'a second `data` request changes nothing (many changed snapshots give one request: the first time stays)', $show());
$request(1020, '', 'timer');
check((int) $row()['requested_at'] === 1000 && $row()['requested_reason'] === 'timer', '`timer` replaces `data`; the time of the first request stays', $show());
$request(1030, '', 'data');
check((int) $row()['requested_at'] === 1000 && $row()['requested_reason'] === 'timer', '`data` does not replace `timer`', $show());
$request(1040, 'Admin', 'user');
check((int) $row()['requested_at'] === 1000 && $row()['requested_reason'] === 'user' && $row()['requested_by'] === 'Admin', '`user` replaces `timer`, with the user; the time stays', $show());
$request(1050, '', 'timer');
$request(1060, '', 'data');
check($row()['requested_reason'] === 'user' && $row()['requested_by'] === 'Admin' && (int) $row()['requested_at'] === 1000, '`timer` and `data` do not replace `user`, nor its user', $show());
$request(1070, 'Other', 'user');
check($row()['requested_by'] === 'Admin' && (int) $row()['requested_at'] === 1000, 'a second `user` request keeps the first user and time (the first request of a series wins)', $show());
$threw = false;
try {
	$request(1080, '', 'weekly');
}
catch (InvalidArgumentException $e) {
	$threw = true;
}
check($threw && $row()['requested_reason'] === 'user', 'a reason that is none of the three is refused');
$reset();
$request(2000, 'Admin');
check($row()['requested_reason'] === 'user' && $row()['requested_by'] === 'Admin', 'the default reason of a request made without one is `user` (the old callers)', $show());

$reset();
echo $failures ? "\nFAILED: {$failures}\n" : "\nOK: all checks passed\n";
exit($failures ? 1 : 0);
