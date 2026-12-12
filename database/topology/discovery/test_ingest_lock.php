#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * test_ingest_lock.php — task 087, topology-1-model.md §6.1 (2.65): the run lock is the row of the table topo_run (one conditional UPDATE, a heartbeat, a timeout), so two runs
 * exclude each other even when their temp dirs differ (PHP-FPM has a private /tmp; the CLI does not). The CLI executes every run: `--if-requested` runs only when a request waits; a run
 * that starts takes the request.
 *
 * Usage: test_ingest_lock.php <PDO DSN> <database user> [password]
 * Needs the stand-in schema of test_snapshot_ingest.php in the database (run that first), with the table topo_run. MySQL only.
 */

[$dsn, $user, $password] = [$argv[1] ?? '', $argv[2] ?? '', $argv[3] ?? ''];

function check(bool $condition, string $description, $detail = null): void {
	if (!$condition) {
		fwrite(STDERR, "FAIL: {$description}".($detail !== null ? ' '.json_encode($detail) : '')."\n");
		exit(1);
	}
	echo "  ok: {$description}\n";
}

function start(string $dsn, string $user, string $password, string $tmp, array $env = [], array $args = []) {
	@mkdir($tmp);
	$cmd = [PHP_BINARY, __DIR__.'/ingest.php', '--pdo-dsn', $dsn, '--pdo-user', $user, '--pdo-password', $password];
	foreach ($args as $i => $a) {
		$cmd[] = $a;
	}
	$p = proc_open($cmd, [1 => ['pipe', 'w'], 2 => ['pipe', 'w']], $pipes, null, ['TMPDIR' => $tmp] + $env);
	return [$p, $pipes];
}

function finish($proc): array {
	[$p, $pipes] = $proc;
	$out = stream_get_contents($pipes[1]).stream_get_contents($pipes[2]);
	return ['code' => proc_close($p), 'out' => $out];
}

require_once __DIR__.'/../topology_run.inc.php';

$base = sys_get_temp_dir().'/topology-lock-test-'.getmypid();
$pdo = new PDO($dsn, $user, $password, [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
TopologyRunRow::ensure($pdo);
$reset = static function () use ($pdo): void {
	$pdo->exec("UPDATE topo_run SET status = 'idle', owner = '', heartbeat = 0, requested_at = 0, started_at = 0, finished_at = 0, started_by = '', run_id = '', error = NULL, summary = NULL WHERE id = 1");
};
$row = static fn (): array => TopologyRunRow::fetch($pdo);
$reset();

echo "\n=== --if-requested ===\n";
$t0 = microtime(true);
$run = finish(start($dsn, $user, $password, $base.'-cli', [], ['--if-requested']));
check($run['code'] === 0 && str_contains($run['out'], 'No run is requested') && $row()['status'] === 'idle' && (int) $row()['started_at'] === 0, 'no request: exit 0 at once, no run (the row is untouched)', [$run, $row()]);
$pdo->exec('UPDATE topo_run SET requested_at = '.(time() - 30).' WHERE id = 1');
$run = finish(start($dsn, $user, $password, $base.'-cli', [], ['--if-requested']));
$r = $row();
check(in_array($run['code'], [0, 3], true) && $r['status'] === 'done' && (int) $r['requested_at'] === 0 && $r['owner'] === '' && (int) $r['finished_at'] > 0, 'a request: the run takes it (cleared), status done, the lock is free again', $r);
check(is_array(json_decode((string) $r['summary'], true)) && $r['started_by'] === 'Zabbix server' && $r['run_id'] !== '', 'the row has the summary, started_by and the run id');

echo "\n=== a full run takes a waiting request, a partial run does not ===\n";
$pdo->exec('UPDATE topo_run SET requested_at = '.time().' WHERE id = 1');
$run = finish(start($dsn, $user, $password, $base.'-cli', [], ['--zabbix-host', 'no-such-host']));
check((int) $row()['requested_at'] > 0, 'a run with --zabbix-host leaves the request');
$run = finish(start($dsn, $user, $password, $base.'-cli'));
check((int) $row()['requested_at'] === 0 && in_array($run['code'], [0, 3], true), 'a full run without the option clears it');

echo "\n=== the lock is the row ===\n";
$reset();
$pdo->exec("UPDATE topo_run SET owner = 'someone:1:x', heartbeat = ".time().", status = 'running' WHERE id = 1");
$run = finish(start($dsn, $user, $password, $base.'-cli'));
check($run['code'] === 1 && str_contains($run['out'], 'Ingest already running'), 'a run while a fresh lock is held exits with 1 and says "Ingest already running"', $run);
check($row()['owner'] === 'someone:1:x' && $row()['status'] === 'running', 'the holder\'s row is not touched by the loser');
$status = json_decode((string) @file_get_contents($base.'-cli/topology-ingest-status.json'), true);
check(($status['status'] ?? '') === 'error' && str_contains($status['error'] ?? '', 'Ingest already running'), 'its own status file reports the same');
$pdo->exec('UPDATE topo_run SET requested_at = '.time().' WHERE id = 1');
$run = finish(start($dsn, $user, $password, $base.'-cli', [], ['--if-requested']));
check($run['code'] === 0 && (int) $row()['requested_at'] > 0, '--if-requested while a run works: exit 0, the request stays for the next start');

echo "\n=== a dead run: an old heartbeat frees the lock ===\n";
$pdo->exec("UPDATE topo_run SET owner = 'dead:1:x', status = 'running', heartbeat = ".(time() - TOPOLOGY_RUN_LOCK_TIMEOUT - 5).' WHERE id = 1');
$state = topology_run_state($row(), time());
check($state['status'] === 'error' && !$state['locked'], 'the state of a "running" row with an old heartbeat: error, not locked', $state);
$run = finish(start($dsn, $user, $password, $base.'-cli'));
check(in_array($run['code'], [0, 3], true) && $row()['status'] === 'done' && $row()['owner'] === '', 'the next run takes the lock and finishes', [$run['code'], $row()]);

echo "\n=== the heartbeat belongs to the owner ===\n";
$reset();
check(TopologyRunRow::lock($pdo, 'a:1', time()) && !TopologyRunRow::lock($pdo, 'b:2', time()), 'one takes the lock, the other does not');
check(TopologyRunRow::heartbeat($pdo, 'a:1', time() + 1) && !TopologyRunRow::heartbeat($pdo, 'b:2', time() + 1), 'only the owner updates the heartbeat');
$pdo->exec('UPDATE topo_run SET heartbeat = '.(time() - TOPOLOGY_RUN_LOCK_TIMEOUT - 1).' WHERE id = 1');
check(TopologyRunRow::lock($pdo, 'b:2', time()) && !TopologyRunRow::heartbeat($pdo, 'a:1', time()), 'after the timeout the other takes it; the first finds that its lock is gone');
TopologyRunRow::release($pdo, 'b:2');

echo "\n=== the end of a run: the final status and the release of the lock are one statement (task 187) ===\n";
// a trigger records every change of the row: a status `done` with the owner still set (two statements) would be a row of its own in the log
$pdo->exec('DROP TABLE IF EXISTS topo_run_changes');
$pdo->exec('CREATE TABLE topo_run_changes (n INT AUTO_INCREMENT PRIMARY KEY, status VARCHAR(16), owner VARCHAR(190))');
$pdo->exec('DROP TRIGGER IF EXISTS topo_run_changes_t');
$pdo->exec('CREATE TRIGGER topo_run_changes_t AFTER UPDATE ON topo_run FOR EACH ROW INSERT INTO topo_run_changes (status, owner) VALUES (NEW.status, NEW.owner)');
$reset();
check(TopologyRunRow::lock($pdo, 'f:1', time()), 'a run takes the lock');
$pdo->exec('DELETE FROM topo_run_changes');
TopologyRunRow::finish($pdo, 'f:1', true, 'done', time(), null, '{}');
$changes = $pdo->query('SELECT status, owner FROM topo_run_changes ORDER BY n')->fetchAll(PDO::FETCH_NUM);
check($changes === [['done', '']], 'finish: one change of the row, status done with the lock free (no moment with done and the owner set)', $changes);
check(!TopologyRunRow::heartbeat($pdo, 'f:1', time()) && $row()['status'] === 'done' && $row()['owner'] === '', 'the lock is free after finish');
$reset();
TopologyRunRow::lock($pdo, 'f:2', time());
$before = $row()['status'];
$pdo->exec('DELETE FROM topo_run_changes');
TopologyRunRow::finish($pdo, 'g:9', true, 'done', time(), null, '{}');
check($pdo->query('SELECT COUNT(*) FROM topo_run_changes')->fetchColumn() == 0 && $row()['owner'] === 'f:2' && $row()['status'] === $before, 'finish by a run that is not the owner changes nothing', $row());
TopologyRunRow::finish($pdo, 'f:2', false, 'done', time(), null, '{}');
check($row()['owner'] === '' && $row()['status'] === $before, 'a partial run (no write): only the lock is freed, the status of the last full run stays');
$pdo->exec('DROP TRIGGER topo_run_changes_t');
$pdo->exec('DROP TABLE topo_run_changes');

echo "\n=== a real run holds the lock (stopped mid-flight), a second run with another temp dir exits ===\n";
$reset();
$first = start($dsn, $user, $password, $base.'-a');
$holder = false;
for ($i = 0; $i < 100 && !$holder; $i++) {
	usleep(20000);
	$holder = $row()['status'] === 'running' && $row()['owner'] !== '';
}
$st = proc_get_status($first[0]);
if ($st['running'] && $holder) {
	posix_kill($st['pid'], SIGSTOP);
	$second = finish(start($dsn, $user, $password, $base.'-b'));
	check($second['code'] === 1 && str_contains($second['out'], 'Ingest already running'), 'a real run in progress (other temp dir) makes a second run exit with "Ingest already running"');
	posix_kill($st['pid'], SIGCONT);
	$r = finish($first);
	check(in_array($r['code'], [0, 3], true) && $row()['owner'] === '', 'the stopped run finishes normally after SIGCONT and frees the lock');
}
else {
	finish($first);
	echo "  note: the first run finished before it could be stopped; this scenario not exercised\n";
}

echo "\n=== task 157 part 5: a request made while a full run works stays set when that run ends, and the next run takes it ===\n";
$reset();
$pdo->exec('UPDATE topo_run SET requested_at = '.(time() - 30).' WHERE id = 1');      // the request that this run takes when it starts
$first = start($dsn, $user, $password, $base.'-c', [], ['--if-requested']);
$holder = false;
for ($i = 0; $i < 150 && !$holder; $i++) {
	usleep(20000);
	$holder = $row()['status'] === 'running' && $row()['owner'] !== '';
}
$st = proc_get_status($first[0]);
if ($st['running'] && $holder) {
	posix_kill($st['pid'], SIGSTOP);
	check((int) $row()['requested_at'] === 0, 'the run took its request when it started (cleared at the start, not at the end)', $row());
	TopologyRunRow::request($pdo, time(), 'Admin');      // the page: "Run reconciliation" or Accept discovery while the run works
	check((int) $row()['requested_at'] > 0 && $row()['requested_by'] === 'Admin', 'a request made while the run works is recorded (the run is in progress)', $row());
	posix_kill($st['pid'], SIGCONT);
	$r = finish($first);
	$after = $row();
	check(in_array($r['code'], [0, 3], true) && $after['status'] === 'done' && (int) $after['requested_at'] > 0 && $after['requested_by'] === 'Admin',
		'the run ends: the request that came during it is still set (the end of a run clears no request)', $after);
	$next = finish(start($dsn, $user, $password, $base.'-c', [], ['--if-requested']));
	$after = $row();
	check(in_array($next['code'], [0, 3], true) && $after['status'] === 'done' && (int) $after['requested_at'] === 0 && $after['started_by'] === 'Admin',
		'the next run (--if-requested) starts because of it, takes it and is started by the user who asked', $after);
}
else {
	finish($first);
	echo "  note: the first run finished before it could be stopped; this scenario not exercised\n";
}

echo "\n=== task 159 part 4: the worker (ingest.php --worker) executes the requests ===\n";
$reset();
$worker_cmd = [PHP_BINARY, __DIR__.'/ingest.php', '--worker', '--worker-poll', '1', '--worker-min-interval', '3600', '--pdo-dsn', $dsn, '--pdo-user', $user];
@mkdir($base.'-w');
$wp = proc_open($worker_cmd, [1 => ['pipe', 'w'], 2 => ['pipe', 'w']], $wpipes, null, ['TMPDIR' => $base.'-w', 'TOPOLOGY_PDO_PASSWORD' => $password]);
stream_set_blocking($wpipes[1], false);
stream_set_blocking($wpipes[2], false);
$wait_until = static function (callable $condition, float $seconds) {
	$end = microtime(true) + $seconds;
	while (microtime(true) < $end) {
		if ($condition()) {
			return true;
		}
		usleep(100000);
	}
	return $condition();
};
check($wait_until(fn () => (int) $row()['executor_seen_at'] > 0, 10), 'the worker writes executor_seen_at at its poll', $row());
$seen = (int) $row()['executor_seen_at'];
check($wait_until(fn () => (int) $row()['executor_seen_at'] >= $seen && time() - (int) $row()['executor_seen_at'] <= 2, 10), 'and keeps it fresh (a poll every second here)');
check($row()['status'] === 'idle' && (int) $row()['started_at'] === 0, 'no request: no run starts');
TopologyRunRow::request($pdo, time(), 'Admin', 'user');
check($wait_until(fn () => $row()['status'] === 'done' && (int) $row()['finished_at'] > 0, 60), 'a `user` request: the worker starts a run (a child process) and it ends done', $row());
$r = $row();
check($r['started_by'] === 'Admin' && $r['started_reason'] === 'user' && (int) $r['requested_at'] === 0 && $r['owner'] === '', 'the run is the request taken: started_by Admin, started_reason `user`, the request cleared, the lock free', $r);
$finished = (int) $r['finished_at'];
TopologyRunRow::request($pdo, time(), '', 'data');
sleep(4);
check((int) $row()['requested_at'] > 0 && (int) $row()['finished_at'] === $finished, 'a `data` request right after a run waits (the minimum interval is 3600 s here): no run starts', $row());
$pdo->exec('UPDATE topo_run SET finished_at = '.(time() - 4000).' WHERE id = 1');
check($wait_until(fn () => (int) $row()['requested_at'] === 0 && (int) $row()['finished_at'] > time() - 100 && $row()['status'] === 'done', 60), 'the last run ended long ago: the `data` request starts a run', $row());
check($row()['started_reason'] === 'data', 'started_reason is `data`', $row());
TopologyRunRow::request($pdo, time(), '', 'timer');
check($wait_until(fn () => (int) $row()['requested_at'] === 0 && $row()['started_reason'] === 'timer', 60), 'a `timer` request starts a run at once, also right after the last run', $row());
$status = proc_get_status($wp);
posix_kill($status['pid'], SIGTERM);
$ended = $wait_until(function () use ($wp) {
	return !proc_get_status($wp)['running'];
}, 10);
check($ended, 'SIGTERM: the worker stops between runs');
$output = stream_get_contents($wpipes[1]).stream_get_contents($wpipes[2]);
proc_close($wp);
check(str_contains($output, 'worker: started') && str_contains($output, 'worker: stopped') && substr_count($output, 'starting a run') === 3, 'the log of the worker: started, three runs, stopped', $output);

echo "\n=== task 192 (D101): the fence, topo_run_mark.owner ===\n";
$model_tables = ['topo_nodes', 'topo_edges', 'topo_observations', 'topo_identity_keys', 'topo_decision'];
$model_hash = static function () use ($pdo, $model_tables): string {
	$all = [];
	foreach ($model_tables as $table) {
		$all[$table] = $pdo->query("SELECT * FROM {$table} ORDER BY 1")->fetchAll(PDO::FETCH_ASSOC);
	}

	return md5(json_encode($all));
};
$fence = static fn (): string => (string) $pdo->query('SELECT owner FROM topo_run_mark WHERE id = 1')->fetchColumn();
$fence_wait = static function (string $what, callable $condition, float $seconds) {
	$end = microtime(true) + $seconds;
	while (microtime(true) < $end && !$condition()) {
		usleep(50000);
	}

	return $condition();
};
$pdo->exec('INSERT IGNORE INTO topo_run_mark (id) VALUES (1)');

// a normal run: its token is in the fence, the run ends done, the fence stays (releasing the lease leaves it)
$reset();
$pdo->exec("UPDATE topo_run_mark SET owner = ''");
$model_before = $model_hash();
$run = finish(start($dsn, $user, $password, $base.'-f0'));
$r = $row();
check(in_array($run['code'], [0, 3], true) && $r['status'] === 'done' && $r['owner'] === '', 'a normal run: done, the lease is free', [$run, $r]);
check($fence() !== '' && str_ends_with($fence(), ':'.$r['run_id']), 'the fence holds the token of that run (host:pid:run id); releasing the lease leaves it', [$fence(), $r['run_id']]);

// a run whose token is not in the fence writes nothing and stops at its next step (the row is changed by a second connection between two steps)
$reset();
$pause = $base.'-pause-1';
@unlink($pause.'.waiting');
@unlink($pause.'.go');
$proc = start($dsn, $user, $password, $base.'-f1', [], ['--pause-before-pass-b', $pause]);
check($fence_wait('paused', static fn () => is_file($pause.'.waiting'), 30), 'the run reaches the pause before pass B (pass A is committed)');
$pdo->exec("UPDATE topo_run_mark SET owner = 'intruder:1:x' WHERE id = 1");
$model_before = $model_hash();
touch($pause.'.go');
$run = finish($proc);
check($run['code'] === 1 && str_contains($run['out'], 'Lost the run lock at the fence'), 'the next step finds another token: the run stops with exit 1 and one line "Lost the run lock at the fence"', $run);
check($model_hash() === $model_before, 'the run wrote nothing to the model after the fence changed');
check($fence() === 'intruder:1:x' && !str_contains($run['out'], 'Done') && $row()['status'] === 'running', 'the fence is as the second connection set it; the run wrote no final status (as a lost lock at a tick)', $row());

// a takeover: owner A holds an open step transaction (the fence row locked); B takes the lease, its fence write waits until A commits; A's next step fails the check; B completes
$reset();
$pdo->exec("UPDATE topo_run_mark SET owner = 'A:1:x'");
require_once __DIR__.'/ingest/IngestProfile.php';
IngestDb::load(__DIR__.'/../../../ui');
$settings = IngestDb::settings(__DIR__.'/../../../ui/conf/zabbix.conf.php', IngestDb::overrideFrom($dsn, $user, $password));
$a = IngestDb::connect($settings, false);
$a->fenceOwner('A:1:x');
$lost = 0;
IngestDb::$on_fence_lost = static function () use (&$lost): void {
	$lost++;
};
check($a->beginTransaction() === true && $lost === 0, 'A starts a step: the fence is its own, the row is locked until the end of the step');
$model_before = $model_hash();
$proc = start($dsn, $user, $password, $base.'-f2', ['TOPOLOGY_FENCE_WAIT' => '30']);
check($fence_wait('B takes the lease', static fn () => $row()['owner'] !== '' && $row()['status'] === 'running', 20), 'B takes the lease while A is in its step', $row());
sleep(2);
$st = proc_get_status($proc[0]);
check($st['running'] && $fence() === 'A:1:x' && $model_hash() === $model_before, 'B waits: the fence is still A\'s, B wrote nothing to the model (its fence write waits for A\'s step)', [$st['running'], $fence()]);
$a->commit();
$run = finish($proc);
$r = $row();
check(in_array($run['code'], [0, 3], true) && $r['status'] === 'done' && $r['owner'] === '' && str_ends_with($fence(), ':'.$r['run_id']), 'A commits: B\'s fence write goes through, B completes (done) and the fence is B\'s', [$run['code'], $r, $fence()]);
$model_before = $model_hash();
$threw = false;
try {
	$a->beginTransaction();
}
catch (Throwable $exception) {
	$threw = str_contains($exception->getMessage(), 'fence');
}
check($threw && $lost === 1 && !$a->inTransaction() && $model_hash() === $model_before, 'A\'s next step fails the check: rolled back, nothing written, A is told that the lock is lost', [$lost, $threw]);
IngestDb::$on_fence_lost = null;

// B's fence write times out while A's transaction stays open: B frees the lease, does not start, the request is back
$reset();
$pdo->exec("UPDATE topo_run_mark SET owner = 'A:2:y'");
$requested = time() - 60;
// task 194 (D103 item 7): the row of a finished run with its result; the failed take must leave every one of these columns as it is
$pdo->exec("UPDATE topo_run SET status = 'error', started_at = 1000, finished_at = 1050, started_by = 'Zabbix server', started_reason = 'timer', run_id = 'old-run-id', error = 'the old error', summary = '{\"devices\":7}',
	requested_at = {$requested}, requested_by = 'Admin', requested_reason = 'user' WHERE id = 1");
$row_before = $row();
$a2 = IngestDb::connect($settings, false);
$a2->fenceOwner('A:2:y');
$a2->beginTransaction();
$model_before = $model_hash();
$t = microtime(true);
$run = finish(start($dsn, $user, $password, $base.'-f3', ['TOPOLOGY_FENCE_WAIT' => '2'], ['--if-requested']));
$waited = microtime(true) - $t;
$r = $row();
check($run['code'] === 0 && str_contains($run['out'], 'The run did not start') && $waited >= 1.9 && $waited < 15, sprintf('the fence write times out after the wait (%.1f s): the run says it did not start (exit 0 for --if-requested)', $waited), $run);
$same = true;
foreach (['status', 'started_at', 'finished_at', 'started_by', 'started_reason', 'run_id', 'error', 'summary', 'requested_at', 'requested_by', 'requested_reason', 'crash_mark', 'automatic_runs_stopped'] as $column) {
	$same = $same && $r[$column] === $row_before[$column];
}
check($r['owner'] === '' && (int) $r['heartbeat'] === 0 && $same && $r['status'] === 'error' && $r['summary'] === '{"devices":7}',
	'the run row: the lease is free and every column of the last run (status, start, end, started_by, started_reason, run_id, error, summary) and the request are as before the take (no `interrupted`, no new error)', [$r, $row_before]);
check($fence() === 'A:2:y' && $model_hash() === $model_before, 'the fence is still A\'s and nothing was written to the model');
$a2->rollBack();
$run = finish(start($dsn, $user, $password, $base.'-f4', [], ['--if-requested']));
check(in_array($run['code'], [0, 3], true) && $row()['status'] === 'done' && (int) $row()['requested_at'] === 0 && $row()['started_by'] === 'Admin', 'the next start takes the request that came back and the run completes (done, started by the user)', [$run['code'], $row()]);
// a partial run that cannot write the fence only frees the lease (it took no request)
$pdo->exec("UPDATE topo_run_mark SET owner = 'A:3:z'");
$a2->fenceOwner('A:3:z');
$a2->beginTransaction();
$pdo->exec('UPDATE topo_run SET requested_at = '.time().", requested_by = '', requested_reason = 'data', status = 'done' WHERE id = 1");
$run = finish(start($dsn, $user, $password, $base.'-f5', ['TOPOLOGY_FENCE_WAIT' => '2'], ['--zabbix-host', 'no-such-host']));
$a2->rollBack();
check($run['code'] === 1 && $row()['owner'] === '' && $row()['status'] === 'done' && (int) $row()['requested_at'] > 0 && $row()['requested_reason'] === 'data', 'a partial run that cannot write the fence frees the lease and leaves the row (status, request) as it was', $row());
$pdo->exec("UPDATE topo_run_mark SET owner = ''");

echo "\nAll ingest lock tests passed.\n";
