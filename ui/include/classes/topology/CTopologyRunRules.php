<?php declare(strict_types = 0);
/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**
** This program is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY;
** without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.
** See the GNU Affero General Public License for more details.
**
** You should have received a copy of the GNU Affero General Public License along with this program.
** If not, see <https://www.gnu.org/licenses/>.
**/


/**
 * The run lock and the request of the topology reconciliation (topology-1-model.md §6.1, 2.65): the constants, the statement that records a request, and the state that the row of topo_run tells.
 * No database access: the frontend reads and writes the row through its own database layer (CTopologyRunRow).
 */
final class CTopologyRunRules {

	/** A lock whose `heartbeat` is older than this many seconds is free (the run or the action that took it died). A run updates the heartbeat at least every RUN_HEARTBEAT_EVERY seconds. */
	public const RUN_LOCK_TIMEOUT = 120;
	public const RUN_HEARTBEAT_EVERY = 10;

	/** An operator write action waits this many seconds for the lock, then is refused. */
	public const ACTION_WAIT = 5;
	public const BUSY_MESSAGE = 'A reconciliation is in progress. Try again.';

	/**
	 * The fence (D101, topology-10 §2 "Run lock"): a run waits this many seconds (FENCE_WAIT, or the environment variable of that name: the tests) for the write of its token into topo_run_mark.owner,
	 * which waits for a step of the old owner that is still open; past it the run frees the lease and does not start. Less than RUN_LOCK_TIMEOUT: the heartbeat does not run while the run waits.
	 * An operator action waits ACTION_WAIT.
	 */
	public const FENCE_WAIT = 20;

	/**
	 * The executor (model 2.146 §6.1 "Requests and the executor"; D44), the values in one place: the worker (`ingest.php --worker`) polls the run row every WORKER_POLL seconds, writes
	 * `executor_seen_at` and starts a run when a request waits and the lock is free; a `data` request starts a run only WORKER_MIN_INTERVAL seconds or more after the last run ended
	 * (`timer` and `user` at once); `executor_missing` is a request that waits while the executor was last seen more than EXECUTOR_MISSING_AFTER (2 minutes) ago.
	 */
	public const WORKER_POLL = 10;
	public const WORKER_MIN_INTERVAL = 300;

	/** `executor_missing`: a request waits and the executor (the worker, or the CLI job each minute) was last seen more than this many seconds ago (2 minutes: longer than the minute of a CLI job; D45 item 5.1). */
	public const EXECUTOR_MISSING_AFTER = 120;

	/**
	 * The reasons of a request (model 2.146 §6.1 "Requests and the executor"; D44), weakest first: `data` (the server wrote a snapshot with new rows), `timer` (the server's timer), `user` (the frontend:
	 * "Run reconciliation", Accept discovery). One request waits at a time; a weaker reason does not replace a stronger one.
	 */
	public const REQUEST_REASONS = ['data' => 1, 'timer' => 2, 'user' => 3];

	/** The SQL that gives the rank of the reason that a waiting request has (the column `requested_reason`). */
	public const REASON_RANK_SQL = "CASE requested_reason WHEN 'user' THEN 3 WHEN 'timer' THEN 2 WHEN 'data' THEN 1 ELSE 0 END";

	/**
	 * The statement that records a request: one conditional UPDATE, the same on both sides (the frontend's layer and the run's connection). No request waits: the time, the user and the reason are recorded.
	 * A request waits: its time stays (the first request of a series keeps its time); a stronger reason replaces the reason (and the user); a weaker or equal one changes nothing. The assignments are
	 * in the order that makes each one read the columns that it needs as they were before the statement: MySQL and MariaDB read a column that an assignment before it changed as it is now, so the
	 * columns that the others read (`requested_at`, `requested_reason`) are assigned last.
	 *
	 * @param callable $quote  string => the quoted literal
	 */
	public static function requestStatement(string $reason, string $by, int $now, callable $quote): string {
		if (!isset(self::REQUEST_REASONS[$reason])) {
			throw new InvalidArgumentException("unknown reason of a request: {$reason}");
		}
		$stronger = '(requested_at = 0 OR '.self::REQUEST_REASONS[$reason].' > '.self::REASON_RANK_SQL.')';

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
	public static function workerDecision(?array $row, int $now, int $min_interval = self::WORKER_MIN_INTERVAL): string {
		if ($row === null || (int) $row['requested_at'] <= 0) {
			return 'idle';
		}
		if ($row['owner'] !== '' && (int) $row['heartbeat'] >= $now - self::RUN_LOCK_TIMEOUT) {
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
	public static function state(?array $row, int $now): array {
		if ($row === null) {
			return ['status' => 'idle', 'locked' => false, 'requested' => false, 'requested_at' => 0, 'requested_reason' => null, 'requested_by_user' => false, 'started_reason' => null, 'executor_missing' => false];
		}
		$alive = (int) $row['heartbeat'] >= $now - self::RUN_LOCK_TIMEOUT;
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
			'executor_missing' => $requested_at > 0 && (int) ($row['executor_seen_at'] ?? 0) < $now - self::EXECUTOR_MISSING_AFTER,
			'automatic_runs_stopped' => (int) ($row['automatic_runs_stopped'] ?? 0),
			'crash' => !empty($row['crash_mark']) ? json_decode((string) $row['crash_mark'], true) : null];
	}
}
