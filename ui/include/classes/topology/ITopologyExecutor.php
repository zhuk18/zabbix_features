<?php declare(strict_types = 0);
/*
** Zabbix topology: the boundary between the API and the executor of the run (task 168, plan D18 stage 4, D23, D26 item 6; report 143 part 6; API spec §6, §6.4; model §6.1).
**/

/**
 * What the API needs from the process that executes the runs (FR-0 open question 13 decides which process it is: the worker, a CLI job, a Zabbix server process). The API never runs the reconciliation
 * in a request: it records a request, reads the run row and takes the run lock around a write. `acceptDiscovery` of report 143 is not here: since API 0.13 and D42 Accept discovery requests a full run
 * and runs no partial run (API §6.3).
 */
interface ITopologyExecutor {

	/**
	 * Records a request for a full run (never runs it) with the reason `user`. A request that waits is returned, not an error (its time stays; a weaker reason of the server, `timer` or `data`,
	 * becomes `user`).
	 *
	 * @param string $userid  the Zabbix user who requests
	 *
	 * @return array  {status: "requested", requested_at: int, requested_by: userid, changed: bool}; `changed` is false when a request of this user waited already (nothing was recorded)
	 */
	public function requestRun(string $userid): array;

	/**
	 * The run row, for the API to shape: {status: idle|requested|running|done|error, requested_at, started_at, finished_at: int, requested_by, started_by: the user name or "Zabbix server" or "",
	 * requested_reason, started_reason, error: string, executor_missing: bool, summary: ?array}.
	 */
	public function getRun(): array;

	/**
	 * The run lock for a write action (model §6.1): waits up to TOPOLOGY_ACTION_WAIT seconds (5, one place: database/topology/topology_run.inc.php), then throws CTopologyBusyException.
	 *
	 * @return string  the owner token, for release(); a holder that died is freed by the time limit (TOPOLOGY_RUN_LOCK_TIMEOUT, 120 s, the heartbeat)
	 *
	 * @throws CTopologyBusyException
	 */
	public function lock(): string;

	public function release(string $owner): void;

	/**
	 * For the tests and the lab (D23 item 3): one full run in a child process, so that no test starts `ingest.php` by itself. Not for a web request: it blocks until the run ends.
	 *
	 * @param string[] $hosts  technical host names: the ad-hoc scoping of the lab and the tests (`--zabbix-host`; a scoped run only holds the lock, it is not the last run); [] for a full run
	 *
	 * @return array  {ok: bool, code: int, seconds: float, summary: ?array (a full run)}
	 */
	public function run(array $hosts = []): array;
}
