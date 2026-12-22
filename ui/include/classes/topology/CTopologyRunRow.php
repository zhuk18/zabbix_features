<?php


/**
 * The run row of the topology reconciliation (topology-1-model.md §6.1, 2.65; FR-C O-7, O-14, V-21), through the frontend database layer: the UI only requests a run (the scheduled
 * CLI job executes it), reads the state and the last run from the row, and takes the run lock around a write action. The constants are in CTopologyRunRules,
 * the same file that ingest.php uses.
 */
class CTopologyRunRow {

	/**
	 * A topology rule: a rule with a topology prototype that is not switched off (task 223, D121: the prototype has the sections; a rule and a header have no type). SQL condition over the alias `i`
	 * of items; every query that joins a rule to its header uses it.
	 */
	public const RULE_IS_TOPOLOGY = 'EXISTS (SELECT NULL FROM topology_prototype tp WHERE tp.itemid=i.itemid AND tp.discover=0)';

	/** SQL condition over the alias `i`: the prototype of the rule has a section Neighbor (ZBX_TOPOLOGY_SECTION_NEIGHBOR = 2). */
	public const RULE_HAS_NEIGHBORS = 'EXISTS (SELECT NULL FROM topology_prototype tp JOIN topology_prototype_section ps ON ps.topology_prototypeid=tp.topology_prototypeid'.
		' WHERE tp.itemid=i.itemid AND tp.discover=0 AND ps.section=2)';

	/** the lock this request holds, for the shutdown release */
	private static ?string $held = null;

	private static function ensure(): void {
		DBexecute(CTopologyRunRow::isPostgres()
			? 'INSERT INTO topo_run (id) VALUES (1) ON CONFLICT DO NOTHING'
			: 'INSERT IGNORE INTO topo_run (id) VALUES (1)');
	}

	private static function isPostgres(): bool {
		global $DB;

		return $DB['TYPE'] === ZBX_DB_POSTGRESQL;
	}

	/** @return array|null  the row of topo_run */
	public static function row(): ?array {
		$row = DBfetch(DBselect('SELECT * FROM topo_run WHERE id=1'), false);

		return $row ?: null;
	}

	/** The state of the run and the request (CTopologyRunRules::state). */
	public static function state(): array {
		return CTopologyRunRules::state(self::row(), time());
	}

	/**
	 * Records "run requested" (POST /topo/ingest/run, "accept discovery") with the user name: the run that takes the request records it as `started_by`. The first request of a series keeps its time and its user, so `executor_missing` counts from it.
	 */
	public static function request(?string $username = null): int {      // task 168: the API gives the name of its user (a call by token has no web session)
		self::ensure();
		$now = time();
		// 2.146 (D44): the frontend's request has the reason `user`; a waiting request of a weaker reason (a server's `timer` or `data`) becomes a `user` request and keeps its time
		DBexecute(CTopologyRunRules::requestStatement('user', $username ?? (string) (CWebUser::$data['username'] ?? ''), $now, static fn (string $value): string => zbx_dbstr($value)));

		return (int) (self::row()['requested_at'] ?? $now);
	}

	/**
	 * Records a request with the reason `data` (a snapshot was deleted by a change of the topology type, model §5.5 rule 6, §6.1; the server records the same for a snapshot that it writes): one
	 * conditional UPDATE, the first time stays, a stronger reason (`timer`, `user`) is not replaced.
	 */
	public static function requestData(): void {
		self::ensure();
		DBexecute(CTopologyRunRules::requestStatement('data', '', time(), static fn (string $value): string => zbx_dbstr($value)));
	}

	/**
	 * The status of the last run as the status endpoint and the last run view read it (the shape of the status file): status, started_at, finished_at, started_by, run_id, error, summary.
	 * A run that died (status running, heartbeat older than the timeout) is an error.
	 */
	public static function status(): array {
		$row = self::row();
		if ($row === null || $row['status'] === 'idle') {
			return ['status' => 'idle', 'started_at' => null, 'finished_at' => null, 'summary' => null,
				'automatic_runs_stopped' => 0, 'crash' => null];
		}
		$state = CTopologyRunRules::state($row, time());
		$summary = $row['summary'] !== null && $row['summary'] !== '' ? json_decode((string) $row['summary'], true) : null;

		return [
			'status' => $state['status'],
			'started_at' => (int) $row['started_at'] ?: null,
			'finished_at' => (int) $row['finished_at'] ?: null,
			'started_by' => $row['started_by'],
			'started_reason' => ($row['started_reason'] ?? '') !== '' ? (string) $row['started_reason'] : null,      // 2.146: the reason of the request that this run took
			'run_id' => $row['run_id'],
			'error' => $state['status'] === 'error' && $row['status'] === 'running' ? 'The run stopped without a final status' : $row['error'],
			'summary' => is_array($summary) ? $summary : null,
			'automatic_runs_stopped' => (int) ($row['automatic_runs_stopped'] ?? 0),
			'crash' => $state['crash']
		];
	}

	/**
	 * FR-C V-21 / model "Behind the data" (2.137): no run has ended yet (the run row has no finished full run) and at least one topology rule has a snapshot: the page says "The reconciliation has
	 * never run." A partial run is not the last run (§6.1), so it ends nothing here.
	 */
	public static function neverRan(): bool {
		$run = DBfetch(DBselect('SELECT finished_at FROM topo_run WHERE id=1'), false);
		if ($run && (int) $run['finished_at'] > 0) {
			return false;
		}

		return (bool) DBfetch(DBselect('SELECT s.itemid FROM topo_lld_snapshot s JOIN items i ON i.itemid=s.itemid WHERE '.self::RULE_IS_TOPOLOGY, 1), false);
	}

	/**
	 * The number of reporters with new data (model §12.7 "Behind the data", 2.67): the hosts with at least one usable snapshot (§6.2: an enabled topology rule on a
	 * monitored host) whose `rows_hash` is not the hash that the last runs read (table topo_run_input), or that no run read. The hash, not `clock`: the clock changes at every poll.
	 */
	public static function reportersNewData(): int {
		$row = DBfetch(DBselect(
			'SELECT COUNT(DISTINCT s.hostid) AS cnt FROM topo_lld_snapshot s'.
			' JOIN items i ON i.itemid=s.itemid AND i.status='.ITEM_STATUS_ACTIVE.' AND '.self::RULE_IS_TOPOLOGY.
			' JOIN hosts h ON h.hostid=s.hostid AND h.status='.HOST_STATUS_MONITORED.
			' LEFT JOIN topo_run_input r ON r.itemid=s.itemid'.
			' WHERE r.itemid IS NULL OR r.rows_hash<>s.rows_hash'
		), false);

		return (int) ($row['cnt'] ?? 0);
	}

	/**
	 * Takes the run lock for a write action: waits up to CTopologyRunRules::ACTION_WAIT seconds, then gives up. The lock is released by release() and, whatever happens to the request, at its end.
	 */
	public static function lock(): bool {
		self::ensure();
		$owner = 'action:'.(gethostname() ?: 'host').':'.getmypid().':'.bin2hex(random_bytes(4));
		$deadline = microtime(true) + CTopologyRunRules::ACTION_WAIT;
		do {
			$now = time();
			DBexecute('UPDATE topo_run SET owner='.zbx_dbstr($owner).', heartbeat='.zbx_dbstr($now).
				' WHERE id=1 AND (owner='.zbx_dbstr('').' OR heartbeat<'.zbx_dbstr($now - CTopologyRunRules::RUN_LOCK_TIMEOUT).')');
			if ((self::row()['owner'] ?? '') === $owner) {
				if (self::$held === null) {
					register_shutdown_function([self::class, 'release']);
				}
				self::$held = $owner;

				// D101: the token goes into the fence before the first write to the model; the write waits for a step of the old owner that is still open
				if (!self::writeFence($owner)) {
					self::release();

					return false;
				}

				return true;
			}
			usleep(100000);
		} while (microtime(true) < $deadline);

		return false;
	}

	/**
	 * The fence (D101): the token of this request into topo_run_mark.owner, one statement, so a transaction of its own (no transaction is open here: the caller closed the client's transaction).
	 * Waits CTopologyRunRules::ACTION_WAIT seconds at most for a step of the old owner that holds the row; false: it timed out or failed (the action is refused as busy). The fence stays when the lock is released.
	 */
	private static function writeFence(string $owner): bool {
		try {
			DBexecute('SET SESSION innodb_lock_wait_timeout='.(int) CTopologyRunRules::ACTION_WAIT);
			$written = DBexecute('INSERT INTO topo_run_mark (id,owner) VALUES (1,'.zbx_dbstr($owner).') ON DUPLICATE KEY UPDATE owner=VALUES(owner)');
		}
		catch (Throwable $e) {
			$written = false;
		}
		finally {
			try {
				DBexecute('SET SESSION innodb_lock_wait_timeout=DEFAULT');
			}
			catch (Throwable $e) {
			}
		}

		return $written !== false;
	}

	/**
	 * The first statement of a transaction of an action (D101): a row lock on the fence, held to the end of the transaction, and the comparison of the value with the token of this request. False: another run
	 * or action holds the lease now (the caller rolls back and refuses the action as busy). The caller has opened the transaction.
	 */
	public static function fenceHolds(string $owner): bool {
		$row = DBfetch(DBselect('SELECT owner FROM topo_run_mark WHERE id=1 FOR UPDATE'), false);

		if ($row && (string) $row['owner'] === $owner) {
			return true;
		}

		error_log('topology: lost the run lock at the fence');

		return false;
	}

	/** The owner token of the lock this request holds (null: none): an action that changes the topology runs under it (CTopologyRunRow::guard). */
	public static function owner(): ?string {
		return self::$held;
	}

	public static function release(): void {
		if (self::$held !== null) {
			DBexecute('UPDATE topo_run SET owner='.zbx_dbstr('').' WHERE id=1 AND owner='.zbx_dbstr(self::$held));
			self::$held = null;
		}
	}

	/**
	 * Runs $action while this request holds the run lock (the transaction of the action is inside). When a run holds the lock for more than CTopologyRunRules::ACTION_WAIT seconds, the action
	 * is refused with an Exception whose message is the text of the model (§6.1); the controllers show it in the JSON error form of the other topology errors.
	 *
	 * @throws Exception
	 */
	public static function guard(callable $action) {
		global $DB;

		// D103 item 8: a transaction that is already open can not be fenced: the statements that it has run are not covered by a check that comes after them, and the write of the fence (a transaction of its
		// own) can not commit inside it. So the action does not run (checked before the lease is taken); no caller opens a transaction before guard().
		if (($DB['TRANSACTIONS'] ?? 0) != 0) {
			throw new Exception('A topology action must not run inside an open database transaction.');
		}

		if (!self::lock()) {
			throw new Exception(CTopologyRunRules::BUSY_MESSAGE);
		}
		try {
			// D101: the action runs in a transaction of its own that starts with the check of the fence (an API call has its own: CTopologyApiService::withRunLock)
			DBstart();

			if (!self::fenceHolds((string) self::$held)) {
				DBend(false);

				throw new Exception(CTopologyRunRules::BUSY_MESSAGE);
			}

			try {
				$result = $action();
			}
			catch (Throwable $e) {
				DBend(false);

				throw $e;
			}

			// a statement that failed in the action (DBexecute returns false, it does not throw) makes DBend roll the whole transaction back: that is an error of the action, not a success
			if (!DBend(true)) {
				throw new Exception('The action failed and nothing was changed.');
			}

			return $result;
		}
		finally {
			self::release();
		}
	}
}
