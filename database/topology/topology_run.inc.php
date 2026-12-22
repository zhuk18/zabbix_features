<?php

/**
 * The global names of CTopologyRunRules for ingest.php and the tests, and the run row through IngestDb (or a PDO in a test).
 */
require_once __DIR__.'/discovery/ingest/IngestDb.php';      // the constants of the fetch modes (task 157)
require_once __DIR__.'/../../ui/include/classes/topology/CTopologyRunRules.php';

const TOPOLOGY_RUN_LOCK_TIMEOUT = CTopologyRunRules::RUN_LOCK_TIMEOUT;
const TOPOLOGY_RUN_HEARTBEAT_EVERY = CTopologyRunRules::RUN_HEARTBEAT_EVERY;
const TOPOLOGY_ACTION_WAIT = CTopologyRunRules::ACTION_WAIT;
const TOPOLOGY_BUSY_MESSAGE = CTopologyRunRules::BUSY_MESSAGE;
const TOPOLOGY_FENCE_WAIT = CTopologyRunRules::FENCE_WAIT;
const TOPOLOGY_WORKER_POLL = CTopologyRunRules::WORKER_POLL;
const TOPOLOGY_WORKER_MIN_INTERVAL = CTopologyRunRules::WORKER_MIN_INTERVAL;
const TOPOLOGY_EXECUTOR_MISSING_AFTER = CTopologyRunRules::EXECUTOR_MISSING_AFTER;
const TOPOLOGY_REQUEST_REASONS = CTopologyRunRules::REQUEST_REASONS;
const TOPOLOGY_REASON_RANK_SQL = CTopologyRunRules::REASON_RANK_SQL;

function topology_request_statement(string $reason, string $by, int $now, callable $quote): string {
	return CTopologyRunRules::requestStatement($reason, $by, $now, $quote);
}

function topology_worker_decision(?array $row, int $now, int $min_interval = TOPOLOGY_WORKER_MIN_INTERVAL): string {
	return CTopologyRunRules::workerDecision($row, $now, $min_interval);
}

function topology_run_state(?array $row, int $now): array {
	return CTopologyRunRules::state($row, $now);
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
