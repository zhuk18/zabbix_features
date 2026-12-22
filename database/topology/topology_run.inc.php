<?php

require_once __DIR__.'/discovery/ingest/IngestDb.php';      // the constants of the fetch modes (task 157)

/**
 * The run row of the topology reconciliation (topology-1-model.md §6.1, 2.65): the constants of the run lock and the request, and the state that the row tells. No Zabbix dependencies:
 * ingest.php and the tests use the PDO functions, the frontend reads and writes the row through its own database layer (CTopologyRunRow) with the same constants and the same state function.
 */

/** A lock whose `heartbeat` is older than this many seconds is free (the run or the action that took it died). A run updates the heartbeat at least every TOPOLOGY_RUN_HEARTBEAT_EVERY seconds. */
const TOPOLOGY_RUN_LOCK_TIMEOUT = 120;
const TOPOLOGY_RUN_HEARTBEAT_EVERY = 10;
/** An operator write action waits this many seconds for the lock, then is refused. */
const TOPOLOGY_ACTION_WAIT = 5;
const TOPOLOGY_BUSY_MESSAGE = 'A reconciliation is in progress. Try again.';
/**
 * The fence (D101, topology-10 §2 "Run lock"): a run waits this many seconds (TOPOLOGY_FENCE_WAIT, or the environment variable of that name: the tests) for the write of its token into topo_run_mark.owner,
 * which waits for a step of the old owner that is still open; past it the run frees the lease and does not start. Less than TOPOLOGY_RUN_LOCK_TIMEOUT: the heartbeat does not run while the run waits.
 * An operator action waits TOPOLOGY_ACTION_WAIT.
 */
const TOPOLOGY_FENCE_WAIT = 20;
/**
 * The executor (model 2.146 §6.1 "Requests and the executor"; D44), the values in one place: the worker (`ingest.php --worker`) polls the run row every TOPOLOGY_WORKER_POLL seconds, writes
 * `executor_seen_at` and starts a run when a request waits and the lock is free; a `data` request starts a run only TOPOLOGY_WORKER_MIN_INTERVAL seconds or more after the last run ended
 * (`timer` and `user` at once); `executor_missing` is a request that waits while the executor was last seen more than TOPOLOGY_EXECUTOR_MISSING_AFTER (2 minutes) ago.
 */
const TOPOLOGY_WORKER_POLL = 10;
const TOPOLOGY_WORKER_MIN_INTERVAL = 300;
/** `executor_missing`: a request waits and the executor (the worker, or the CLI job each minute) was last seen more than this many seconds ago (2 minutes: longer than the minute of a CLI job; D45 item 5.1). */
const TOPOLOGY_EXECUTOR_MISSING_AFTER = 120;
/**
 * The reasons of a request (model 2.146 §6.1 "Requests and the executor"; D44), weakest first: `data` (the server wrote a snapshot with new rows), `timer` (the server's timer), `user` (the frontend:
 * "Run reconciliation", Accept discovery). One request waits at a time; a weaker reason does not replace a stronger one.
 */
const TOPOLOGY_REQUEST_REASONS = ['data' => 1, 'timer' => 2, 'user' => 3];
/** The SQL that gives the rank of the reason that a waiting request has (the column `requested_reason`). */
const TOPOLOGY_REASON_RANK_SQL = "CASE requested_reason WHEN 'user' THEN 3 WHEN 'timer' THEN 2 WHEN 'data' THEN 1 ELSE 0 END";

/**
 * The statement that records a request: one conditional UPDATE, the same on both sides (the frontend's layer and the run's connection). No request waits: the time, the user and the reason are recorded.
 * A request waits: its time stays (the first request of a series keeps its time); a stronger reason replaces the reason (and the user); a weaker or equal one changes nothing. The assignments are
 * in the order that makes each one read the columns that it needs as they were before the statement: MySQL and MariaDB read a column that an assignment before it changed as it is now, so the
 * columns that the others read (`requested_at`, `requested_reason`) are assigned last.
 *
 * @param callable $quote  string => the quoted literal
 */
function topology_request_statement(string $reason, string $by, int $now, callable $quote): string {
	if (!isset(TOPOLOGY_REQUEST_REASONS[$reason])) {
		throw new InvalidArgumentException("unknown reason of a request: {$reason}");
	}
	$stronger = '(requested_at = 0 OR '.TOPOLOGY_REQUEST_REASONS[$reason].' > '.TOPOLOGY_REASON_RANK_SQL.')';

	return 'UPDATE topo_run SET requested_by = IF('.$stronger.', '.$quote(substr($by, 0, 100)).', requested_by), requested_reason = IF('.$stronger.', '.$quote($reason).', requested_reason),'.
		' requested_at = IF(requested_at = 0, '.(int) $now.', requested_at) WHERE id = 1';
}

/**
 * The decision of the worker at one poll: what to do with the run row now. No database, no clock: the row and the time are the arguments (tested without a database).
 *
 * @param array|null $row           the row of topo_run (null: no row yet)
 * @param int        $min_interval  the minimum time between the end of the last run and the start of a run for a `data` request
 *
 * @return string  `idle` (no request waits), `locked` (a run or an action holds the lock: wait), `wait` (a `data` request, the last run ended less than $min_interval ago: wait),
 *                 `start` (start one full run now)
 */
function topology_worker_decision(?array $row, int $now, int $min_interval = TOPOLOGY_WORKER_MIN_INTERVAL): string {
	if ($row === null || (int) $row['requested_at'] <= 0) {
		return 'idle';
	}
	if ($row['owner'] !== '' && (int) $row['heartbeat'] >= $now - TOPOLOGY_RUN_LOCK_TIMEOUT) {
		return 'locked';
	}
	if ((int) ($row['automatic_runs_stopped'] ?? 0) !== 0 && (string) ($row['requested_reason'] ?? '') !== 'user') {
		return 'wait';
	}
	if ((string) $row['requested_reason'] === 'data' && (int) $row['finished_at'] > 0 && $now - (int) $row['finished_at'] < $min_interval) {
		return 'wait';
	}

	return 'start';
}

/**
 * What the row says now.
 *
 * @param array $row  the row of topo_run (null: no row yet)
 *
 * @return array  status (idle|running|done|error: a "running" row whose heartbeat is older than the timeout is a run that died: error), locked (a run or an action holds the lock),
 *                requested (a request waits), requested_at, requested_reason, requested_by_user, started_reason, executor_missing
 */
function topology_run_state(?array $row, int $now): array {
	if ($row === null) {
		return ['status' => 'idle', 'locked' => false, 'requested' => false, 'requested_at' => 0, 'requested_reason' => null, 'requested_by_user' => false, 'started_reason' => null, 'executor_missing' => false];
	}
	$alive = (int) $row['heartbeat'] >= $now - TOPOLOGY_RUN_LOCK_TIMEOUT;
	$locked = $row['owner'] !== '' && $alive;
	$status = (string) $row['status'];
	if ($status === 'running' && !$alive) {
		$status = 'error';      // the run died without a final status
	}
	$requested_at = (int) $row['requested_at'];

	$reason = (string) ($row['requested_reason'] ?? '');

	return ['status' => $status, 'locked' => $locked, 'requested' => $requested_at > 0, 'requested_at' => $requested_at,
		// the reason of the waiting request (data, timer, user), and "Run requested" on the page only for a user's request (FR-C V-21, 2.146)
		'requested_reason' => $requested_at > 0 && $reason !== '' ? $reason : null, 'requested_by_user' => $requested_at > 0 && $reason === 'user',
		'started_reason' => ($row['started_reason'] ?? '') !== '' ? (string) $row['started_reason'] : null,
		// 2.146 (D44), 2.147 (D45): a request waits and the executor (the worker or the CLI job each minute) was last seen more than 2 minutes ago; was 3 poll intervals (30 s), before:  a request older than 5 minutes (a `data` request waits on purpose)
		'executor_missing' => $requested_at > 0 && (int) ($row['executor_seen_at'] ?? 0) < $now - TOPOLOGY_EXECUTOR_MISSING_AFTER,
		'automatic_runs_stopped' => (int) ($row['automatic_runs_stopped'] ?? 0),
		'crash' => !empty($row['crash_mark']) ? json_decode((string) $row['crash_mark'], true) : null];
}

/** The run row through IngestDb (or a PDO in a test) (ingest.php, the tests, the lab). */
class TopologyRunRow {

	public static function ensure($pdo): void {
		$pdo->exec($pdo->getAttribute(IngestDb::ATTR_DRIVER_NAME) === 'pgsql'
			? 'INSERT INTO topo_run (id) VALUES (1) ON CONFLICT DO NOTHING'
			: 'INSERT IGNORE INTO topo_run (id) VALUES (1)');
	}

	public static function fetch($pdo): ?array {
		$row = $pdo->query('SELECT * FROM topo_run WHERE id = 1')->fetch(IngestDb::FETCH_ASSOC);

		return $row === false ? null : $row;
	}

	/** A request waits. */
	public static function requested($pdo): bool {
		return (int) $pdo->query('SELECT requested_at FROM topo_run WHERE id = 1')->fetchColumn() > 0;
	}

	/**
	 * Takes the lock with one conditional UPDATE: the row is free (no owner) or its heartbeat is older than the timeout. A run (`$run` = [started_by, run_id]) also becomes the running
	 * run and takes the request ($clear_request); an action only holds the lock.
	 */
	public static function lock($pdo, string $owner, int $now, ?array $run = null, bool $clear_request = false): bool {
		self::ensure($pdo);
		$set = 'owner = ?, heartbeat = ?';
		$params = [$owner, $now];
		if ($run !== null) {
			$set .= ", status = 'running', started_at = ?, finished_at = 0, started_by = ?, run_id = ?, error = NULL, summary = NULL";
			array_push($params, $now, $run[0], $run[1]);
			// the reason of the request that the run takes is copied before the request is cleared (a later assignment reads the columns that an earlier one changed as they are now: started_reason comes first)
			$set .= $clear_request ? ", started_reason = IF(requested_at > 0, requested_reason, ''), requested_at = 0, requested_by = '', requested_reason = ''" : ", started_reason = ''";
		}
		$stmt = $pdo->prepare("UPDATE topo_run SET {$set} WHERE id = 1 AND (owner = '' OR heartbeat < ?)");
		$stmt->execute(array_merge($params, [$now - TOPOLOGY_RUN_LOCK_TIMEOUT]));

		return self::owner($pdo) === $owner;
	}

	/**
	 * The fence (D101): writes `$owner` into topo_run_mark.owner in a short transaction of its own, after the lease is taken and before the first write to the model. The write waits for a transaction of
	 * the old owner that holds the row (a step in progress); $wait seconds at most (the lock wait of this connection for this statement). False: the write timed out or failed; the caller frees the lease.
	 * Releasing the lease leaves the fence as it is: the next owner overwrites it.
	 */
	public static function fence($pdo, string $owner, int $wait): bool {
		try {
			$pdo->exec('SET SESSION innodb_lock_wait_timeout = '.max(1, $wait));
			$pdo->beginTransaction();
			$pdo->prepare('INSERT INTO topo_run_mark (id, owner) VALUES (1, ?) ON DUPLICATE KEY UPDATE owner = VALUES(owner)')->execute([$owner]);
			$pdo->commit();
			$pdo->exec('SET SESSION innodb_lock_wait_timeout = DEFAULT');

			return true;
		}
		catch (Throwable $exception) {
			try {
				$pdo->inTransaction() && $pdo->rollBack();
				$pdo->exec('SET SESSION innodb_lock_wait_timeout = DEFAULT');
			}
			catch (Throwable $ignored) {
			}
			fwrite(STDERR, 'The fence was not written: '.$exception->getMessage()."\n");

			return false;
		}
	}

	/**
	 * A run that took the lease and then could not write the fence did not start (D103 item 7): the lease is freed and the run row is put back as it was before the take, together with the request that
	 * the run took (the stronger reason, the earlier time), in ONE statement `WHERE owner = <own token>`. `$before` is the row of topo_run read before the lock (fetch); null for a row that did not exist
	 * (the defaults of a new row). No `interrupted`, no new text in `error`: the page and `topologyrun.get` keep the result of the last real run. The lock wrote status, start, end, `started_by`,
	 * `run_id`, `started_reason`, `error` and `summary`: these eight columns come back.
	 */
	public static function unstart($pdo, string $owner, ?array $before): void {
		$columns = ['status' => 'idle', 'started_at' => 0, 'finished_at' => 0, 'started_by' => '', 'started_reason' => '', 'run_id' => '', 'error' => null, 'summary' => null];
		$set = [];
		$params = [];
		$request = $before !== null && (int) $before['requested_at'] > 0 ? $before : null;
		if ($request !== null) {
			// requested_by and requested_reason are assigned before requested_at: they read the old value of requested_at and of the reason
			$rank = static fn (string $reason): string => "(CASE {$reason} WHEN 'user' THEN 3 WHEN 'timer' THEN 2 WHEN 'data' THEN 1 ELSE 0 END)";
			$stronger = '(requested_at = 0 OR '.$rank('?').' > '.$rank('requested_reason').')';
			$set = ["requested_by = IF({$stronger}, ?, requested_by)", "requested_reason = IF({$stronger}, ?, requested_reason)", 'requested_at = IF(requested_at = 0, ?, LEAST(requested_at, ?))'];
			array_push($params, (string) $request['requested_reason'], (string) $request['requested_by'], (string) $request['requested_reason'], (string) $request['requested_reason'],
				(int) $request['requested_at'], (int) $request['requested_at']);
		}
		foreach ($columns as $name => $default) {
			$set[] = $name.' = ?';
			$params[] = $before !== null ? $before[$name] : $default;
		}
		$params[] = $owner;
		$pdo->prepare("UPDATE topo_run SET ".implode(', ', $set).", owner = '', heartbeat = 0 WHERE id = 1 AND owner = ?")->execute($params);
	}

	public static function owner($pdo): string {
		return (string) $pdo->query('SELECT owner FROM topo_run WHERE id = 1')->fetchColumn();
	}

	/** False when the lock is no longer ours (it was free by the timeout and another run took it). */
	public static function heartbeat($pdo, string $owner, int $now): bool {
		$stmt = $pdo->prepare('UPDATE topo_run SET heartbeat = ? WHERE id = 1 AND owner = ?');
		$stmt->execute([$now, $owner]);

		return self::owner($pdo) === $owner;
	}

	public static function release($pdo, string $owner): void {
		$pdo->prepare("UPDATE topo_run SET owner = '' WHERE id = 1 AND owner = ?")->execute([$owner]);
	}

	/** The status of the run that holds the lock (only the owner writes it): status, finished_at, error, summary (JSON). */
	public static function write($pdo, string $owner, string $status, int $finished_at, ?string $error, ?string $summary): void {
		$pdo->prepare("UPDATE topo_run SET status = ?, finished_at = ?, error = ?, summary = ?, automatic_runs_stopped = IF(started_reason = 'user' AND ? IN ('done','error'), 0, automatic_runs_stopped) WHERE id = 1 AND owner = ?")
			->execute([$status, $finished_at, $error, $summary, $status, $owner]);
	}

	/**
	 * The end of a run: the final status and the release of the lock in ONE statement (task 187, D95 item 4). Two statements (write, then release) left a moment with
	 * status `done` and the owner still set, which the page, the API and a second executor read as a run that has not ended; the C run has always written them together
	 * (topology_manager_finish). A partial run (`$write` false) does not write the status (the row keeps the last full run) and only frees the lock.
	 */
	public static function finish($pdo, string $owner, bool $write, string $status, int $finished_at, ?string $error, ?string $summary): void {
		if (!$write) {
			self::release($pdo, $owner);

			return;
		}

		$pdo->prepare("UPDATE topo_run SET status = ?, finished_at = ?, error = ?, summary = ?, automatic_runs_stopped = IF(started_reason = 'user' AND ? IN ('done','error'), 0, automatic_runs_stopped), owner = '' WHERE id = 1 AND owner = ?")
			->execute([$status, $finished_at, $error, $summary, $status, $owner]);
	}

	/** The UI side of the request, for the tests: record a request. */
	public static function request($pdo, int $now, string $by = '', string $reason = 'user'): void {
		self::ensure($pdo);
		$pdo->exec(topology_request_statement($reason, $by, $now, static fn (string $value): string => $pdo instanceof IngestDb ? $pdo->escape($value) : $pdo->quote($value)));
	}

	/** The executor (the worker or the CLI job) was seen now: `executor_missing` is told from it (model 2.146 §6.1). */
	public static function seen($pdo, int $now): void {
		self::ensure($pdo);
		$pdo->prepare('UPDATE topo_run SET executor_seen_at = ? WHERE id = 1')->execute([$now]);
	}

	/** The version of the normalization rules of the stored identity keys and records (model §6.7.8 "One version for the installation", 2.133): one value for the installation. */
	public static function normVersion($pdo): int {
		self::ensure($pdo);

		return (int) $pdo->query('SELECT norm_version FROM topo_run WHERE id = 1')->fetchColumn();
	}

	/** Writes the version after the conversion of the stored data; only the owner of the lock writes it. */
	public static function setNormVersion($pdo, string $owner, int $version): bool {
		$stmt = $pdo->prepare('UPDATE topo_run SET norm_version = ? WHERE id = 1 AND owner = ?');
		$stmt->execute([$version, $owner]);

		return self::owner($pdo) === $owner;
	}

	/** Who requested the run that waits ('' when none or unknown). */
	public static function requestedBy($pdo): string {
		return (string) $pdo->query('SELECT requested_by FROM topo_run WHERE id = 1 AND requested_at > 0')->fetchColumn();
	}
}
