<?php

/**
 * The topology page: the graph (§12.1 "Page header", D197). Release 1: Super admin only (the page itself refuses everyone else). The graph reads its data by the JSON actions of the page.
 * The last run is a window (CControllerTopologyLastRun); the observations are a list page of their own (CControllerTopologyObservationList).
 */
class CControllerTopologyView extends CController {

	// the legend of the graph can be collapsed; the state is kept per user (topology-1-model.md §12.2)
	public const PROFILE_LEGEND_COLLAPSED = 'web.topology.legend.collapsed';
	// the filter of the graph (model §12.7 "Filter in the profile", 2.118): kept at Apply, deleted at Reset, read when the page opens without a filter in the URL
	public const PROFILE_FILTER_GROUPIDS = 'web.topology.filter.groupids';
	public const PROFILE_FILTER_HOSTID = 'web.topology.filter.hostid';
	public const PROFILE_FILTER_HOPS = 'web.topology.filter.hops';
	public const PROFILE_FILTER_DUPLICATES = 'web.topology.filter.duplicates';
	public const PROFILE_FILTER_UNLINKED = 'web.topology.filter.unlinked';

	protected function init(): void {
		$this->disableCsrfValidation();
	}

	protected function checkInput(): bool {
		$ret = $this->validateInput([
			// the filter of the graph (the URL keeps it, so that Back returns to the graph with its filter: §12.1 "Page header")
			'groupids' => 'array_id',
			'hostid' => 'id',
			'hops' => 'string',
			'only_duplicates' => 'in 1',
			'show_unlinked' => 'in 1',
			// the trial of the tree (§12.10 item 23); the page reads it from the URL
			'layout' => 'in tree',
		]);

		if (!$ret) {
			$this->setResponse(new CControllerResponseFatal());
		}

		return $ret;
	}

	// release 1 (model §12.7): the page is for Super admin; anyone else gets the standard "no permissions" page
	protected function checkPermissions(): bool {
		return CWebUser::getType() == USER_TYPE_SUPER_ADMIN && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY);
	}

	protected function doAction() {
		$status = CTopologyRunRow::status();
		$state = CTopologyRunRow::state();

		// the header: the run state and the time of the last run; the warning when the executor does not run (§12.1 "Page header"; the same values as the status action reads, which the page polls)
		$data = [
			// task 172: Create host needs Manage topology and the host form (Data collection > Hosts)
			'can_create_host' => CWebUser::getType() == USER_TYPE_SUPER_ADMIN || ($this->checkAccess(CRoleHelper::ACTIONS_MANAGE_TOPOLOGY) && $this->checkAccess(CRoleHelper::UI_CONFIGURATION_HOSTS)),
			'can_discover' => CTopologyCrawlSetup::mayDiscover($this),      // UI §12.12: rules, actions and hosts may be made, and Manage topology
			'can_lastrun' => CWebUser::getType() >= USER_TYPE_ZABBIX_ADMIN && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY),
			'status' => $status,
			'reporters_new_data' => CTopologyRunRow::reportersNewData(),
			'running' => $state['locked'] && ($status['status'] ?? '') === 'running',
			'requested' => (bool) $state['requested'],
			'requested_by_user' => (bool) $state['requested_by_user'],      // 2.146 (FR-C V-21): "Run requested" only for a user's request
			'executor_missing' => (bool) ($state['requested'] && $state['executor_missing']),
			'never_ran' => CTopologyRunRow::neverRan(),
			'runs_stopped' => (bool) $state['automatic_runs_stopped'],      // D111 item 4: after a crash only a Super admin requests the next run
			'can_run_stopped' => CWebUser::getType() == USER_TYPE_SUPER_ADMIN,
			'legend_collapsed' => (int) CProfile::get(self::PROFILE_LEGEND_COLLAPSED, 1)
		];

		$data += $this->graphFilterData();

		$response = new CControllerResponseData($data);
		$response->setTitle(_('Topology'));
		$this->setResponse($response);
	}

	/**
	 * The filter of the graph from the URL (the page writes it there at Apply and Reset); the names of the host groups and of the focus host are read for the multiselects.
	 * Depth: 1 to 6 or empty (no limit); the page starts with 1.
	 */
	private function graphFilterData(): array {
		// 2.118: a URL that carries a filter shows that filter and does not change the kept one; the menu item (no filter in the URL) opens with the kept filter, and with none kept the empty start.
		// `hops` alone is no filter: the page writes it to the URL at Reset.
		$from_url = $this->hasInput('groupids') || $this->hasInput('hostid') || $this->hasInput('only_duplicates') || $this->hasInput('show_unlinked');
		if ($from_url) {
			$groupids = array_values((array) $this->getInput('groupids', []));
			$hostid = $this->hasInput('hostid') ? $this->getInput('hostid') : null;
			$hops = $this->hasInput('hops') ? (string) $this->getInput('hops') : '1';
			$duplicates = $this->hasInput('only_duplicates');
			$unlinked = $this->hasInput('show_unlinked');
		}
		else {
			$groupids = array_values(CProfile::getArray(self::PROFILE_FILTER_GROUPIDS, []));
			$hostid = CProfile::get(self::PROFILE_FILTER_HOSTID, null);
			$hops = (string) CProfile::get(self::PROFILE_FILTER_HOPS, '1');
			$duplicates = (int) CProfile::get(self::PROFILE_FILTER_DUPLICATES, 0) === 1;
			$unlinked = (int) CProfile::get(self::PROFILE_FILTER_UNLINKED, 0) === 1;
		}
		if (!in_array($hops, ['', '1', '2', '3', '4', '5', '6'], true)) {
			$hops = '1';
		}
		$groups = $groupids ? API::HostGroup()->get(['output' => ['groupid', 'name'], 'groupids' => $groupids, 'preservekeys' => false]) : [];
		$hosts = $hostid !== null ? API::Host()->get(['output' => ['hostid', 'name'], 'hostids' => [$hostid]]) : [];
		if (!$from_url && (count($groups) !== count($groupids) || ($hostid !== null && !$hosts))) {
			// a focus host or a host group that the user can no longer see, or that was deleted, is dropped from the kept filter when the page opens
			self::keepFilter(array_column($groups, 'groupid'), $hosts ? (string) $hosts[0]['hostid'] : null, $hops, $duplicates, $unlinked);
		}

		return [
			'filter_groups' => CArrayHelper::renameObjectsKeys($groups, ['groupid' => 'id']),
			'filter_host' => CArrayHelper::renameObjectsKeys($hosts, ['hostid' => 'id']),
			'filter_hops' => $hops,
			'filter_duplicates' => $duplicates,
			'filter_unlinked' => $unlinked
		];
	}

	/** Apply (model 2.118): the fields of the filter of the graph are kept in the user's profile. */
	public static function keepFilter(array $groupids, ?string $hostid, string $hops, bool $duplicates, bool $unlinked): void {
		$groupids ? CProfile::updateArray(self::PROFILE_FILTER_GROUPIDS, array_values($groupids), PROFILE_TYPE_ID) : CProfile::deleteIdx(self::PROFILE_FILTER_GROUPIDS);
		$hostid !== null && $hostid !== '' ? CProfile::update(self::PROFILE_FILTER_HOSTID, $hostid, PROFILE_TYPE_ID) : CProfile::deleteIdx(self::PROFILE_FILTER_HOSTID);
		CProfile::update(self::PROFILE_FILTER_HOPS, $hops, PROFILE_TYPE_STR);
		CProfile::update(self::PROFILE_FILTER_DUPLICATES, (int) $duplicates, PROFILE_TYPE_INT);
		CProfile::update(self::PROFILE_FILTER_UNLINKED, (int) $unlinked, PROFILE_TYPE_INT);
	}

	/** Reset (model 2.118): the kept filter is deleted; the next opening of the page is the empty start. */
	public static function forgetFilter(): void {
		foreach ([self::PROFILE_FILTER_GROUPIDS, self::PROFILE_FILTER_HOSTID, self::PROFILE_FILTER_HOPS, self::PROFILE_FILTER_DUPLICATES, self::PROFILE_FILTER_UNLINKED] as $idx) {
			CProfile::deleteIdx($idx);
		}
	}
}
