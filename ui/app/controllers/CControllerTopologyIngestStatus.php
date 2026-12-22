<?php

/**
 * GET /topo/ingest/status (topology-1-model.md "Run summary") — reads the status file ingest.php (database/topology/discovery/
 * ingest.php) writes at start and end of a run. No state of its own: this controller is a thin reader,
 * same "logic lives elsewhere" shape as CControllerTopologyIngestRun.
 */
class CControllerTopologyIngestStatus extends CController {
	protected function init(): void {
		$this->disableCsrfValidation();
	}

	protected function checkInput(): bool { return true; }
	protected function checkPermissions(): bool { return !CWebUser::isGuest() && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY); }

	protected function doAction() {
		// the run row (model §6.1): written by the run, whatever its temporary directory
		$status = CTopologyRunRow::status();
		$state = CTopologyRunRow::state();

		// The run summary (counts and lists of the whole installation) is for Super admin only (topology-5-access-control.md §3.10);
		// everyone else gets the state of the run and nothing else.
		if (CWebUser::getType() != USER_TYPE_SUPER_ADMIN) {
			$status = ['status' => $status['status'] ?? 'idle'];
		}
		// the request and the lock (FR-C V-21): a request waits, a run works, a requested run does not start within 5 minutes
		// "<N> reporters have new data since the last run" (FR-C V-21): a count of the whole installation, for Super admin only like the run summary
		if (CWebUser::getType() == USER_TYPE_SUPER_ADMIN) {
			$status['reporters_new_data'] = CTopologyRunRow::reportersNewData();
		}
		// the time of the last run in the format of the user, as the header of the page writes it at its load (2.98)
		$status['finished_at_text'] = ($status['finished_at'] ?? null) ? zbx_date2str(DATE_TIME_FORMAT_SECONDS, (int) $status['finished_at']) : '';
		$status['requested_at'] = $state['requested_at'] ?: null;
		$status['requested'] = $state['requested'];
		$status['requested_reason'] = $state['requested_reason'];      // 2.146: data, timer or user; "Run requested" is for a user's request only (FR-C V-21)
		$status['requested_by_user'] = $state['requested_by_user'];
		$status['running'] = $state['locked'] && ($status['status'] ?? '') === 'running';
		$status['executor_missing'] = $state['executor_missing'];
		$status['never_ran'] = CTopologyRunRow::neverRan();

		// done / done_with_warnings / failed (model §12.7): the list "Needs attention" of a finished run is in its summary
		$status['result'] = CTopologyRunSummary::result($status['status'] ?? null, is_array($status['summary'] ?? null) ? $status['summary'] : null);

		$this->setResponse(new CControllerResponseData(['main_block' => json_encode($status, JSON_HEX_TAG | JSON_HEX_AMP | JSON_HEX_APOS | JSON_HEX_QUOT | JSON_INVALID_UTF8_SUBSTITUTE)]));
	}
}
