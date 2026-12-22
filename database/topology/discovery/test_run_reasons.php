#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * test_run_reasons.php — task 159 part 1 (model 2.146 §6.1 "Requests and the executor"; D44): the reasons of a request (`user` > `timer` > `data`), the reason that a run copies into `started_reason`
 * when it takes the request, `executor_seen_at`. PHP and the database only: no server, no run of ingest.php.
 *
 * Usage: test_run_reasons.php <PDO DSN> <database user> [password]   (a database with the table topo_run of mysql_schema.sql)
 */

[$dsn, $user, $password] = [$argv[1] ?? '', $argv[2] ?? '', $argv[3] ?? ''];
$failures = 0;
function check(bool $condition, string $description, $detail = null): void {
	global $failures;
	$failures += $condition ? 0 : 1;
	echo ($condition ? '  ok: ' : '  FAIL: ').$description.(!$condition && $detail !== null ? ' '.json_encode($detail) : '')."\n";
}

require_once __DIR__.'/../topology_run.inc.php';
$pdo = new PDO($dsn, $user, $password, [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
// the table topo_run of the schema, alone (the other tables need the tables of Zabbix)
preg_match('/CREATE TABLE IF NOT EXISTS topo_run \(.*?\) ENGINE=InnoDB;/s', (string) file_get_contents(__DIR__.'/../mysql_schema.sql'), $create);
$pdo->exec('DROP TABLE IF EXISTS topo_run');
$pdo->exec($create[0]);
TopologyRunRow::ensure($pdo);
$reset = static fn () => $pdo->exec("UPDATE topo_run SET status = 'idle', owner = '', heartbeat = 0, executor_seen_at = 0, requested_at = 0, requested_by = '', requested_reason = '', started_at = 0, finished_at = 0, started_by = '', started_reason = '', run_id = '', error = NULL, summary = NULL WHERE id = 1");
$row = static fn (): array => TopologyRunRow::fetch($pdo);
$show = static fn (): array => array_intersect_key($row(), array_flip(['requested_at', 'requested_by', 'requested_reason', 'started_reason', 'started_by']));

echo "=== the columns ===\n";
$columns = array_column($pdo->query('SHOW COLUMNS FROM topo_run')->fetchAll(PDO::FETCH_ASSOC), 'Field');
check(count(array_intersect(['requested_reason', 'started_reason', 'executor_seen_at'], $columns)) === 3, 'topo_run has requested_reason, started_reason and executor_seen_at', $columns);

echo "\n=== a request has a reason; a waiting request is not replaced by a weaker one ===\n";
$reset();
TopologyRunRow::request($pdo, 1000, '', 'data');
check($show()['requested_at'] === 1000 && $row()['requested_reason'] === 'data', 'no request waits: a `data` request is recorded with its time', $show());
TopologyRunRow::request($pdo, 1010, '', 'data');
check((int) $row()['requested_at'] === 1000 && $row()['requested_reason'] === 'data', 'a second `data` request changes nothing (many changed snapshots give one request: the first time stays)', $show());
TopologyRunRow::request($pdo, 1020, '', 'timer');
check((int) $row()['requested_at'] === 1000 && $row()['requested_reason'] === 'timer', '`timer` replaces `data`; the time of the first request stays', $show());
TopologyRunRow::request($pdo, 1030, '', 'data');
check((int) $row()['requested_at'] === 1000 && $row()['requested_reason'] === 'timer', '`data` does not replace `timer`', $show());
TopologyRunRow::request($pdo, 1040, 'Admin', 'user');
check((int) $row()['requested_at'] === 1000 && $row()['requested_reason'] === 'user' && $row()['requested_by'] === 'Admin', '`user` replaces `timer`, with the user; the time stays', $show());
TopologyRunRow::request($pdo, 1050, '', 'timer');
TopologyRunRow::request($pdo, 1060, '', 'data');
check($row()['requested_reason'] === 'user' && $row()['requested_by'] === 'Admin' && (int) $row()['requested_at'] === 1000, '`timer` and `data` do not replace `user`, nor its user', $show());
TopologyRunRow::request($pdo, 1070, 'Other', 'user');
check($row()['requested_by'] === 'Admin' && (int) $row()['requested_at'] === 1000, 'a second `user` request keeps the first user and time (the first request of a series wins)', $show());
$threw = false;
try {
	TopologyRunRow::request($pdo, 1080, '', 'weekly');
}
catch (InvalidArgumentException $e) {
	$threw = true;
}
check($threw && $row()['requested_reason'] === 'user', 'a reason that is none of the three is refused');
$reset();
TopologyRunRow::request($pdo, 2000, 'Admin');
check($row()['requested_reason'] === 'user' && $row()['requested_by'] === 'Admin', 'the default reason of a request made without one is `user` (the old callers)', $show());

echo "\n=== a run copies the reason when it takes the request ===\n";
foreach (['data', 'timer', 'user'] as $reason) {
	$reset();
	TopologyRunRow::request($pdo, 3000, $reason === 'user' ? 'Admin' : '', $reason);
	check(TopologyRunRow::lock($pdo, 'run:1', 3001, ['CLI', 'r1'], true), "a run takes the lock and the {$reason} request");
	check($row()['started_reason'] === $reason && (int) $row()['requested_at'] === 0 && $row()['requested_reason'] === '' && $row()['requested_by'] === '', "started_reason is `{$reason}`; the request and its reason are cleared", $show());
	TopologyRunRow::release($pdo, 'run:1');
}
$reset();
check(TopologyRunRow::lock($pdo, 'run:2', 4000, ['CLI', 'r2'], true) && $row()['started_reason'] === '', 'a run that takes no request has an empty started_reason', $show());
echo "\n=== a request made during the run stays for the next run, with its reason ===\n";
TopologyRunRow::request($pdo, 4005, '', 'data');
check((int) $row()['requested_at'] === 4005 && $row()['requested_reason'] === 'data' && $row()['started_reason'] === '', 'a `data` request during the run is recorded; started_reason of the running run is not changed', $show());
TopologyRunRow::write($pdo, 'run:2', 'done', 4010, null, '{}');
TopologyRunRow::release($pdo, 'run:2');
check((int) $row()['requested_at'] === 4005 && $row()['requested_reason'] === 'data' && $row()['started_reason'] === '', 'the end of the run clears no request and no reason', $show());
check(TopologyRunRow::lock($pdo, 'run:3', 4100, ['CLI', 'r3'], true) && $row()['started_reason'] === 'data', 'the next run takes it: started_reason `data`', $show());
TopologyRunRow::release($pdo, 'run:3');
$reset();
TopologyRunRow::request($pdo, 5000, '', 'timer');
check(TopologyRunRow::lock($pdo, 'run:4', 5001, null, false) && (int) $row()['requested_at'] === 5000 && $row()['started_reason'] === '', 'a run scoped to hosts (no run row, no request taken) leaves the request and the reason', $show());
TopologyRunRow::release($pdo, 'run:4');

echo "\n=== executor_seen_at ===\n";
$reset();
check((int) $row()['executor_seen_at'] === 0, 'a new row: the executor was never seen');
TopologyRunRow::seen($pdo, 6000);
check((int) $row()['executor_seen_at'] === 6000, 'seen() writes the time', $row()['executor_seen_at']);
TopologyRunRow::seen($pdo, 6010);
check((int) $row()['executor_seen_at'] === 6010 && (int) $row()['requested_at'] === 0, 'and only the time', $row());

$reset();
echo $failures ? "\nFAILED: {$failures}\n" : "\nOK: all checks passed\n";
exit($failures ? 1 : 0);
