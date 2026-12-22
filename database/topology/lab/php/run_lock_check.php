<?php
// D109 (task 215): a frozen tool of the PHP-run era. It checks the lock of the PHP run (ingest.php, the PHP executor); frozen. It stays as the record of how it was checked; it is not run any more and it is not changed (README rule 8).
// Task 168 part 3 (API spec §6 first rule, §8; model §6.1; FR-C O-14; cases C-241, C-242): the run lock that the write methods of stage 4 take through the executor, tested with a test-only
// method (CTopologyLockProbe::probe), not with a stub of the API. Every run is started through the executor's `run()` (D23 item 3), not by `ingest.php` itself; to have a run that holds the lock
// for more than the wait of 5 s the real run is stopped (SIGSTOP) while it holds it, as test_ingest_lock.php does. Changes the run row for the time of the check and puts it back.
//   php run_lock_check.php          the check
//   php run_lock_check.php --run    (the child) one full run through the executor
declare(strict_types=1);
$ui = dirname(__DIR__, 4).'/ui';      // the repository root from this file's place (task 187), not a path of one machine
chdir($ui);
set_include_path($ui);
require_once 'include/defines.inc.php';
$_SERVER['REMOTE_ADDR'] = '127.0.0.1';
require_once 'include/classes/core/CAutoloader.php';
foreach (['debug', 'gettextwrapper', 'defines', 'func', 'html', 'perm', 'users', 'validate', 'locales', 'db'] as $file) {
	require_once "include/{$file}.inc.php";
}
$loader = new CAutoloader();
$loader->addNamespace('', array_map(static fn (string $path): string => "{$ui}/include/classes/{$path}", [
	'api', 'api/services', 'api/helpers', 'api/item_types', 'api/managers', 'api/clients', 'api/wrappers', 'core', 'data', 'mvc', 'db', 'debug', 'validators', 'validators/schema', 'validators/string',
	'helpers', 'json', 'routing', 'controllers', 'user', 'topology', 'parsers', 'parsers/results', 'regexp', 'macros', 'items', 'triggers'
]));
$loader->addNamespace('', ["{$ui}/app/controllers"]);
$loader->register();
require 'conf/zabbix.conf.php';
global $DB;
$DB['DB'] = null;
$backend = new MysqlDbBackend();
$DB['TRANSACTIONS'] = 0; $DB['TRANSACTION_NO_FAILED_SQLS'] = true; $DB['SELECT_COUNT'] = 0; $DB['EXECUTE_COUNT'] = 0;
$DB['TYPE'] = ZBX_DB_MYSQL;
$DB['DB'] = $backend->connect($DB['SERVER'], $DB['PORT'], $DB['USER'], $DB['PASSWORD'], $DB['DATABASE'], $DB['SCHEMA']);
$backend->init();

if (($argv[1] ?? '') === '--run') {
	$result = (new CTopologyCliExecutor())->run();
	echo json_encode(['ok' => $result['ok'], 'code' => $result['code'], 'seconds' => $result['seconds']]), "\n";
	exit($result['ok'] ? 0 : 1);
}

/** The test-only method: what a write method of stage 4 does with the wrapper. */
class CTopologyLockProbe extends CTopologyApiService {
	public const ACCESS_RULES = [];

	public static function probe(callable $action) {
		return self::withRunLock($action);
	}
}

class_exists('CTopologyRunRow');      // loads database/topology/topology_run.inc.php: the constants of the run lock

$failed = 0;
$checks = 0;
function check(bool $condition, string $text, $detail = null): void {
	global $failed, $checks;
	$checks++;
	echo ($condition ? '  ok: ' : '  FAIL: ').$text.($condition ? '' : ' '.json_encode($detail))."\n";
	$failed += $condition ? 0 : 1;
}
function row(): array {
	return DBfetch(DBselect('SELECT status,owner,heartbeat,requested_at,requested_by,requested_reason FROM topo_run WHERE id=1'), false);
}
/** Starts one full run in a child (the executor's run()); returns [process, pipes]. */
function start_run() {
	$p = proc_open([PHP_BINARY, __FILE__, '--run'], [0 => ['file', '/dev/null', 'r'], 1 => ['pipe', 'w'], 2 => ['pipe', 'w']], $pipes);

	return [$p, $pipes];
}
/** Waits until a real run holds the lock and stops it (SIGSTOP): the lock stays held; returns the pid of ingest.php. */
function hold_run(): ?int {
	for ($i = 0; $i < 600; $i++) {
		usleep(5000);
		$pid = (int) trim((string) shell_exec('pgrep -f "[d]iscovery/ingest.php" | tail -1'));

		if ($pid > 0) {
			$r = row();

			if ($r['status'] === 'running' && $r['owner'] !== '') {
				posix_kill($pid, SIGSTOP);

				return $pid;
			}
		}
	}

	return null;
}

$saved = row();
$busy = 'A reconciliation is in progress. Try again.';
echo "=== the constants: one place ===\n";
check(TOPOLOGY_ACTION_WAIT === 5 && TOPOLOGY_BUSY_MESSAGE === $busy && TOPOLOGY_RUN_LOCK_TIMEOUT === 120, 'the wait is 5 s, the message is the text of the model (API §8), the lock timeout is 120 s (database/topology/topology_run.inc.php)');

echo "\n=== the wrapper: the lock is held inside, released after, in every path ===\n";
DBexecute("UPDATE topo_run SET owner = '', heartbeat = 0 WHERE id = 1");
$seen = null;
$result = CTopologyLockProbe::probe(static function () use (&$seen) {
	$seen = row()['owner'];

	return 'done';
});
check($result === 'done' && $seen !== '' && $seen !== null, 'the action runs inside the lock (owner "'.$seen.'") and its result is returned');
check(row()['owner'] === '', 'the lock is released after the action');
$caught = null;
try {
	CTopologyLockProbe::probe(static function () {
		throw new RuntimeException('the action fails');
	});
}
catch (Throwable $e) {
	$caught = $e->getMessage();
}
check($caught === 'the action fails' && row()['owner'] === '', 'an exception of the action goes on and the lock is released');

echo "\n=== C-241: a run holds the lock for more than the wait: the call waits 5 s, fails with the exact message, nothing is written ===\n";
// a run lasts about half a second: the check may miss the moment that it holds the lock; then another run is started (up to 3)
$pid = null;

for ($attempt = 1; $attempt <= 3 && $pid === null; $attempt++) {
	[$p1, $pipes1] = start_run();
	$pid = hold_run();

	if ($pid === null) {
		stream_get_contents($pipes1[1]);
		fclose($pipes1[1]);
		fclose($pipes1[2]);
		proc_close($p1);
	}
}

check($pid !== null, 'a real run (started through the executor) holds the lock (stopped by the check): pid '.var_export($pid, true));
$written = false;
$t = microtime(true);
$error = null;
$code = null;

try {
	CTopologyLockProbe::probe(static function () use (&$written) {
		$written = true;
	});
}
catch (APIException $e) {
	$error = $e->getMessage();
	$code = $e->getCode();
}

$waited = microtime(true) - $t;
check($error === $busy && $code === ZBX_API_ERROR_PARAMETERS, 'the call fails with "'.$busy.'" (ZBX_API_ERROR_PARAMETERS)', [$error, $code]);
check($waited >= 4.9 && $waited < 7, sprintf('it waited 5 s (%.2f s)', $waited));
check($written === false, 'nothing is written: the action did not run');
check(row()['owner'] !== '' && row()['status'] === 'running', 'the run still holds the lock: the failed call did not take or free it', row());

echo "\n=== C-242: a run that ends within the wait lets the call go on ===\n";
// the same stopped run is continued after 2 s by a shell, while the call waits
$cont = proc_open(['sh', '-c', 'sleep 2; kill -CONT '.$pid], [0 => ['file', '/dev/null', 'r'], 1 => ['file', '/dev/null', 'w'], 2 => ['file', '/dev/null', 'w']], $cpipes);
$written = false;
$t = microtime(true);
$error = null;

try {
	CTopologyLockProbe::probe(static function () use (&$written) {
		$written = true;

		return 1;
	});
}
catch (APIException $e) {
	$error = $e->getMessage();
}

$waited = microtime(true) - $t;
check($error === null && $written === true, 'the run ended within the wait: the call took the lock and the action ran', $error);
check($waited >= 1.5 && $waited < 5, sprintf('it waited for the run (%.2f s: the run was continued after 2 s)', $waited));
check(row()['owner'] === '', 'the lock is free at the end');
stream_get_contents($pipes1[1]);
fclose($pipes1[1]);
fclose($pipes1[2]);
$out = proc_close($p1);
check(in_array($out, [0, 1], true), 'the run that was stopped ended (the child exit code '.$out.')');
proc_close($cont);

echo "\n=== a holder that died is freed by the 120 s timeout ===\n";
DBexecute("UPDATE topo_run SET owner = 'dead:1:holder', heartbeat = ".(time() - TOPOLOGY_RUN_LOCK_TIMEOUT - 1)." WHERE id = 1");
$t = microtime(true);
$ran = false;
CTopologyLockProbe::probe(static function () use (&$ran) {
	$ran = true;
});
check($ran && (microtime(true) - $t) < 1.5, sprintf('a lock whose heartbeat is 121 s old is free: the call takes it at once (%.2f s)', microtime(true) - $t));
DBexecute("UPDATE topo_run SET owner = 'alive:1:holder', heartbeat = ".(time() - 60)." WHERE id = 1");
$error = null;
$ran = false;
$t = microtime(true);

try {
	CTopologyLockProbe::probe(static function () use (&$ran) {
		$ran = true;
	});
}
catch (APIException $e) {
	$error = $e->getMessage();
}

check($error === $busy && !$ran && (microtime(true) - $t) >= 4.9, 'a lock whose heartbeat is 60 s old is held: the call waits 5 s and fails');

echo "\n=== the executor: requestRun, getRun, run ===\n";
DBexecute("UPDATE topo_run SET owner = '', heartbeat = 0, requested_at = 0, requested_by = '', requested_reason = '' WHERE id = 1");
$executor = new CTopologyCliExecutor();
$request = $executor->requestRun('1');
check($request['status'] === 'requested' && $request['requested_at'] > 0 && $request['requested_by'] === '1' && $request['changed'] === true, 'requestRun records a request of user 1', $request);
$again = $executor->requestRun('1');
check($again['requested_at'] === $request['requested_at'] && $again['changed'] === false, 'a request of the same user that waits is returned, nothing changes', $again);
$run = $executor->getRun();
check($run['status'] === 'requested' && $run['requested_reason'] === 'user' && $run['requested_by'] === 'Admin', 'getRun: a request waits, the reason `user`, the name of the user', $run);
$result = $executor->run();
check($result['ok'] === true && is_array($result['summary']) && $result['seconds'] > 0, sprintf('run() does one full run and returns its summary (%.2f s)', $result['seconds']));
$run = $executor->getRun();
check($run['status'] === 'done' && $run['started_reason'] === 'user' && $run['started_by'] === 'Admin' && $run['requested_at'] === 0, 'getRun: the run took the request: done, started_by Admin, reason `user`, no request waits', $run);
$owner = $executor->lock();
check($owner !== '' && row()['owner'] === $owner, 'lock() gives the owner token');
$executor->release('not-the-owner');
check(row()['owner'] === $owner, 'release() of another owner frees nothing');
$executor->release($owner);
check(row()['owner'] === '', 'release() of the owner frees the lock');

echo "\n=== task 192 (D101): the fence of an action, topo_run_mark.owner ===\n";
$second = static function (): mysqli {
	global $DB;
	$link = new mysqli($DB['SERVER'], $DB['USER'], $DB['PASSWORD'], $DB['DATABASE'], (int) $DB['PORT']);
	$link->set_charset('utf8mb4');

	return $link;
};
$fence_saved = (string) DBfetch(DBselect('SELECT owner FROM topo_run_mark WHERE id=1'), false)['owner'];
DBexecute("UPDATE topo_run SET owner = '', heartbeat = 0 WHERE id = 1");

// a normal action: its token is in the fence before its transaction starts; the transaction holds the fence row; the action runs
$seen = [];
$result = CTopologyLockProbe::probe(static function () use (&$seen) {
	$seen = ['fence' => DBfetch(DBselect('SELECT owner FROM topo_run_mark WHERE id=1'), false)['owner'], 'lock' => row()['owner']];

	return 'done';
});
check($result === 'done' && $seen['lock'] !== '' && $seen['fence'] === $seen['lock'], 'a normal action: the token of the lock is in the fence when the action runs, the action runs, the result is returned', $seen);
check(row()['owner'] === '' && DBfetch(DBselect('SELECT owner FROM topo_run_mark WHERE id=1'), false)['owner'] === $seen['lock'], 'the lock is released, the fence is left as it is');

// an action whose token is replaced between the lock and its transaction: fails as busy, writes nothing
class CTopologyFenceSwapExecutor extends CTopologyCliExecutor {
	public $link;

	public function lock(): string {
		$owner = parent::lock();
		$this->link->query("UPDATE topo_run_mark SET owner = 'intruder:1:x' WHERE id = 1");      // another run took the lease in between

		return $owner;
	}
}

$swap = new CTopologyFenceSwapExecutor();
$swap->link = $second();
CTopologyApiService::setExecutor($swap);
$ran = false;
$error = null;
$code = null;

try {
	CTopologyLockProbe::probe(static function () use (&$ran) {
		$ran = true;
		DBexecute("UPDATE topo_run SET error = 'written by the action' WHERE id = 1");
	});
}
catch (APIException $e) {
	$error = $e->getMessage();
	$code = $e->getCode();
}

CTopologyApiService::setExecutor(null);
check($error === $busy && $code === ZBX_API_ERROR_PARAMETERS && $ran === false, 'the token was replaced between the lock and the transaction: the action fails with the text of a busy lock (ZBX_API_ERROR_PARAMETERS) and does not run', [$error, $code, $ran]);
check(row()['owner'] === '' && DBfetch(DBselect('SELECT error FROM topo_run WHERE id=1'), false)['error'] !== 'written by the action', 'nothing was written and the lock is released');
$swap->link->close();

// the fence write of an action times out (a step of the old owner is open): the action waits TOPOLOGY_ACTION_WAIT, fails as busy, frees the lease
$holder = $second();
$holder->query("UPDATE topo_run_mark SET owner = 'A:9:z' WHERE id = 1");
$holder->begin_transaction();
$holder->query('SELECT owner FROM topo_run_mark WHERE id = 1 FOR UPDATE');
$ran = false;
$error = null;
$t = microtime(true);

try {
	CTopologyLockProbe::probe(static function () use (&$ran) {
		$ran = true;
	});
}
catch (APIException $e) {
	$error = $e->getMessage();
}

$waited = microtime(true) - $t;
$holder->rollback();
check($error === $busy && $ran === false && $waited >= 4.9 && $waited < 9, sprintf('the old owner\'s step is open: the fence write waits %.1f s, the action fails with the text of a busy lock and does not run', $waited), [$error, $ran]);
check(row()['owner'] === '' && DBfetch(DBselect('SELECT owner FROM topo_run_mark WHERE id=1'), false)['owner'] === 'A:9:z', 'the lease is free, the fence is still the old owner\'s');
$holder->close();
DBexecute('UPDATE topo_run_mark SET owner='.zbx_dbstr($fence_saved).' WHERE id=1');

// the run row as it was
DBexecute("UPDATE topo_run SET owner = '', heartbeat = 0, requested_at = 0, requested_by = '', requested_reason = '' WHERE id = 1");
echo "\n".($failed ? "{$failed} of {$checks} check(s) FAILED" : "ALL OK ({$checks} checks)")."\n";
exit($failed ? 1 : 0);
