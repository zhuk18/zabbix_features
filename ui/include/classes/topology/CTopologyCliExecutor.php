<?php declare(strict_types = 0);
/*
** Zabbix topology: the executor of today (task 168; D23): the run row and the lock through CTopologyRunRow, the run as a child process of `ingest.php`.
**/

require_once __DIR__.'/../../../../database/topology/topology_run.inc.php';

/**
 * Implements ITopologyExecutor with the code that exists: the request, the lock and the state are CTopologyRunRow (the frontend database layer, the same constants as ingest.php); `run()` starts
 * `ingest.php` as the worker does (`ingest.php --if-requested` in its own process, IngestWorker). `ingest.php --lock-owner` of the old partial run is gone (task 158): the run takes the lock itself.
 * There is no partial run in this tree that the API would need (the ad-hoc `--zabbix-host` scoping is for the lab and the tests).
 */
class CTopologyCliExecutor implements ITopologyExecutor {

	public function requestRun(string $userid): array {
		$before = CTopologyRunRow::state();
		$name = '';
		$row = DBfetch(DBselect('SELECT username FROM users WHERE userid='.zbx_dbstr($userid)), false);

		if ($row) {
			$name = (string) $row['username'];
		}

		// a `user` request that waits already (of this user or another): nothing changes, the waiting request is returned (the first request of a series keeps its time, an equal reason replaces nothing)
		$same = $before['requested'] && ($before['requested_reason'] ?? null) === 'user';
		$at = CTopologyRunRow::request($name);
		$waiting = (string) (CTopologyRunRow::row()['requested_by'] ?? '');
		$by = $userid;

		if ($waiting !== $name && $waiting !== '') {
			$other = DBfetch(DBselect('SELECT userid FROM users WHERE username='.zbx_dbstr($waiting)), false);
			$by = $other ? (string) $other['userid'] : '0';
		}

		return ['status' => 'requested', 'requested_at' => $at, 'requested_by' => $by, 'changed' => !$same];
	}

	public function getRun(): array {
		$status = CTopologyRunRow::status();
		$state = CTopologyRunRow::state();
		$row = CTopologyRunRow::row() ?: ['requested_by' => '', 'started_by' => ''];
		$running = $state['status'] === 'running';

		return [
			'status' => $running ? 'running' : ($state['requested'] ? 'requested' : (string) ($status['status'] ?? 'idle')),
			'requested_at' => (int) $state['requested_at'], 'started_at' => (int) ($status['started_at'] ?? 0), 'finished_at' => (int) ($status['finished_at'] ?? 0),
			'requested_by' => (string) $row['requested_by'], 'started_by' => (string) ($status['started_by'] ?? ''),
			'requested_reason' => (string) ($state['requested_reason'] ?? ''), 'started_reason' => (string) ($status['started_reason'] ?? ''),
			'error' => (string) ($status['error'] ?? ''), 'executor_missing' => (bool) $state['executor_missing'], 'summary' => $status['summary'] ?? null,
			'automatic_runs_stopped' => (int) $state['automatic_runs_stopped'], 'crash' => $state['crash']
		];
	}

	public function lock(): string {
		if (!CTopologyRunRow::lock()) {
			throw new CTopologyBusyException(TOPOLOGY_BUSY_MESSAGE);
		}

		return (string) CTopologyRunRow::owner();
	}

	public function release(string $owner): void {
		if (CTopologyRunRow::owner() === $owner) {
			CTopologyRunRow::release();
		}
	}

	public function run(array $hosts = []): array {
		$script = realpath(__DIR__.'/../../../../database/topology/discovery/ingest.php');
		$php = PHP_SAPI === 'cli' ? PHP_BINARY : (PHP_BINDIR.'/php');
		$command = [$php, $script];

		foreach ($hosts as $host) {
			array_push($command, '--zabbix-host', (string) $host);
		}

		$started = microtime(true);
		$process = proc_open($command, [0 => ['file', '/dev/null', 'r'], 1 => ['pipe', 'w'], 2 => ['pipe', 'w']], $pipes);

		if (!is_resource($process)) {
			return ['ok' => false, 'code' => -1, 'seconds' => 0.0, 'summary' => null];
		}

		stream_get_contents($pipes[1]);
		stream_get_contents($pipes[2]);
		fclose($pipes[1]);
		fclose($pipes[2]);
		$code = proc_close($process);
		$summary = $hosts ? null : (CTopologyRunRow::status()['summary'] ?? null);

		// the exit code of a run: 0 done, 3 done with warnings (CTopologyRunSummary); anything else is a failure
		return ['ok' => in_array($code, [0, 3], true), 'code' => $code, 'seconds' => round(microtime(true) - $started, 2), 'summary' => $summary];
	}
}
