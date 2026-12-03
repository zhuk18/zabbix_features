<?php declare(strict_types = 0);
/*
** Zabbix topology: the audit record of a run (task 169; D53 item 3; API spec §9; FR-C V-20 item 1; access spec §2.1).
**/

/**
 * One record of the resource "Topology run" (CAudit::RESOURCE_TOPOLOGY_RUN) when a full run ends: who requested it (the user, or Zabbix server with the reason `timer` or `data`), start and end, the
 * status (done, done with warnings, failed) and the numbers of FR-C V-18 item 1.2 (Devices created, links created, links superseded and revived, new possible duplicate candidates). The resource name is the
 * run_id. The record names no object that the run changed: the run is a system process (access spec §2.1) and writes no record per object (API §9).
 *
 * Audit action: add. Zabbix has no "run" action (its audit actions are add, update, delete, login, logout, execute of a script, history clear, config refresh, push); a run is a new record of the topology
 * run history, as the request that precedes it is (topologyrun.request writes an add too), and an update would say that an object was changed.
 *
 * The run (`ingest.php`) reaches CAudit through the database layer of the frontend that it loads and connects (IngestDb::load, DBconnect) and the autoloader of the topology classes; the actor is the system
 * (no user id, the name "Zabbix server"). Written by the run itself, after its final status, because the run is the one process that knows the summary at that moment, whichever process started it (the
 * worker, a CLI job, the executor of the frontend); it is not written by a run scoped with --zabbix-host (the tests, the lab) and not by a run that died (no final status): the next run writes its own.
 * A failure to write the record never fails the run (record() catches every Throwable and returns the message).
 */
class CTopologyRunAudit {

	/**
	 * @param array  $final   the final status of the run: status, started_at, finished_at, summary, error, started_by, started_reason
	 * @param string $run_id
	 *
	 * @return string|null  null when the record was written (or auditing is off), the error message when it could not be written
	 */
	public static function record(array $final, string $run_id): ?string {
		try {
			$summary = is_array($final['summary'] ?? null) ? $final['summary'] : [];
			$reason = (string) ($final['started_reason'] ?? '');
			$by = (string) ($final['started_by'] ?? '');

			CAudit::log(null, '', 'Zabbix server', CAudit::ACTION_ADD, CAudit::RESOURCE_TOPOLOGY_RUN, [[
				'id' => '1',
				'name' => $run_id,
				'status' => CTopologyRunSummary::result((string) $final['status'], $summary),
				'requested_by' => $by !== '' ? $by : 'Zabbix server',
				'requested_reason' => $reason,
				'started_at' => (string) (int) $final['started_at'],
				'finished_at' => (string) (int) $final['finished_at'],
				'devices_created' => (string) (int) ($summary['devices_created'] ?? 0),
				'links_created' => (string) (int) ($summary['links_created'] ?? 0),
				'links_superseded' => (string) (int) ($summary['links_superseded'] ?? 0),
				'links_revived' => (string) (int) ($summary['links_revived'] ?? 0),
				'duplicate_candidates_new' => (string) (int) ($summary['duplicate_candidates']['new'] ?? 0)
			]], []);

			return null;
		}
		catch (Throwable $e) {
			return $e->getMessage();
		}
	}
}
