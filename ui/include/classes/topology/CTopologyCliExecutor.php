<?php declare(strict_types = 0);
/*
** Zabbix topology: the executor of today (task 168; D23): the run row and the lock through CTopologyRunRow; the run is made by the server.
**/


/**
 * Implements ITopologyExecutor over the row of topo_run: the request, the lock and the state are CTopologyRunRow (the frontend database layer). The run itself is made by the topology processor of
 * the server, which takes the request from the row.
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
			throw new CTopologyBusyException(CTopologyRunRules::BUSY_MESSAGE);
		}

		return (string) CTopologyRunRow::owner();
	}

	public function release(string $owner): void {
		if (CTopologyRunRow::owner() === $owner) {
			CTopologyRunRow::release();
		}
	}
}
