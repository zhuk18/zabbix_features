<?php

/**
 * The topology page: two views of one page with one header (topology-1-model.md 2.98, §12.1 "Page header"): `view=graph` (default) and `view=lastrun` (§12.7).
 * Release 1: Super admin only (the page itself refuses everyone else).
 *
 * The graph view reads its data by the JSON actions of the page. The last run view reads its data here: the filter of the list (outcomes, one reporter host; kept in the profile),
 * the Device and the Port (from the links "Neighbor reports" of the side panel, not kept), the page; the data: the status file and CTopologyPrototype::getObservations,
 * the same code as the API.
 */
class CControllerTopologyView extends CController {

	public const VIEW_GRAPH = 'graph';
	public const VIEW_LASTRUN = 'lastrun';
	public const VIEW_SNAPSHOTS = 'snapshots';      // 2.140 (FR-C 0.69 V-26): the state of the data collection now, the third view, for the Super admin only

	// the legend of the graph can be collapsed; the state is kept per user (topology-1-model.md §12.2)
	public const PROFILE_LEGEND_COLLAPSED = 'web.topology.legend.collapsed';
	public const PROFILE_OUTCOMES = 'web.topology.lastrun.outcomes';
	public const PROFILE_HOSTID = 'web.topology.lastrun.hostid';
	// the kept filter of the Snapshots view (2.142; task 155): the keys of the three fields; PROFILE_SNAPSHOTS_HOSTID_OLD is the key of task 153, moved at the first read
	public const PROFILE_SNAPSHOTS_HOSTIDS = 'web.topology.snapshots.filter.hostids';
	public const PROFILE_SNAPSHOTS_SNAPSHOT = 'web.topology.snapshots.filter.snapshot';
	public const PROFILE_SNAPSHOTS_STATE = 'web.topology.snapshots.filter.state';
	public const PROFILE_SNAPSHOTS_HOSTID_OLD = 'web.topology.snapshots.hostid';

	// the filter of the graph (model §12.7 "Filter in the profile", 2.118): kept at Apply, deleted at Reset, read when the page opens without a filter in the URL
	public const PROFILE_FILTER_GROUPIDS = 'web.topology.filter.groupids';
	public const PROFILE_FILTER_HOSTID = 'web.topology.filter.hostid';
	public const PROFILE_FILTER_HOPS = 'web.topology.filter.hops';
	public const PROFILE_FILTER_DUPLICATES = 'web.topology.filter.duplicates';
	public const PROFILE_FILTER_UNLINKED = 'web.topology.filter.unlinked';

	// the rows of the list that one request reads; the pages cut them (the standard pager of the list pages)
	private const ROW_LIMIT = 5000;

	/**
	 * The views of the page that a user of this type is offered in the switch of the page header (model 2.140 §12.7, FR-C V-26, A-6): the Snapshots view count the whole installation and is only for the
	 * Super admin; the other views are for every user that has the page.
	 *
	 * @return string[]
	 */
	public static function viewsFor(int $user_type): array {
		return $user_type == USER_TYPE_SUPER_ADMIN ? [self::VIEW_GRAPH, self::VIEW_LASTRUN, self::VIEW_SNAPSHOTS] : [self::VIEW_GRAPH, self::VIEW_LASTRUN];
	}

	protected function init(): void {
		$this->disableCsrfValidation();
	}

	protected function checkInput(): bool {
		$ret = $this->validateInput([
			'view' => 'in '.self::VIEW_GRAPH.','.self::VIEW_LASTRUN.','.self::VIEW_SNAPSHOTS,
			// the filter of the graph (the URL keeps it, so that Back returns to the graph with its filter: §12.1 "Page header")
			'groupids' => 'array_id',
			'hostid' => 'id',
			'hops' => 'string',
			'only_duplicates' => 'in 1',
			'show_unlinked' => 'in 1',
			'filter_set' => 'in 1',
			'filter_rst' => 'in 1',
			'filter_outcomes' => 'array',
			'filter_hostids' => 'array_id',
			'device_id' => 'id',
			'port_id' => 'id',
			'page' => 'ge 1',
			// 2.104 (§12.7 part 3): the list of the snapshots: its page; 2.142 (D38): the filter row, Snapshot (the state of the snapshot, or any) and State (the rule is supported now or not, or any)
			'filter_snapshot_state' => 'in any,'.implode(',', CTopologyPrototype::SNAPSHOT_STATES),
			'filter_state' => 'in any,'.implode(',', CTopologyPrototype::RULE_STATES),
			'snapshot_page' => 'ge 1'
		]);

		if ($ret) {
			foreach ((array) $this->getInput('filter_outcomes', []) as $outcome) {
				if (!is_string($outcome) || !in_array($outcome, CTopologyPrototype::OBSERVATION_OUTCOMES, true)) {
					$ret = false;
					break;
				}
			}
		}
		if (!$ret) {
			$this->setResponse(new CControllerResponseFatal());
		}

		return $ret;
	}

	// release 1 (model §12.7): the page is for Super admin; anyone else gets the standard "no permissions" page
	protected function checkPermissions(): bool {
		// the page is for the Super admin in release 1; the Snapshots view is for the Super admin whoever else gets the page (A-6: the user is refused as if the view did not exist: no list, no count)
		return in_array($this->hasInput('view') ? $this->getInput('view') : self::VIEW_GRAPH, self::viewsFor((int) CWebUser::getType()), true) && CWebUser::getType() == USER_TYPE_SUPER_ADMIN && $this->checkAccess(CRoleHelper::UI_MONITORING_TOPOLOGY);
	}

	protected function doAction() {
		$view = $this->getInput('view', self::VIEW_GRAPH);
		$status = CTopologyRunRow::status();
		$state = CTopologyRunRow::state();

		// the header of both views: the run state and the time of the last run; the warning when the executor does not run (§12.1 "Page header"; the same values as the status
		// action reads, which the page polls)
		$data = [
			'view' => $view,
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

		if ($view === self::VIEW_LASTRUN) {
			$data += $this->lastRunData($status);
		}
		elseif ($view === self::VIEW_SNAPSHOTS) {
			$data += $this->snapshotsData();
		}
		else {
			$data += $this->graphFilterData();
		}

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

	/**
	 * The Snapshots view (model 2.140 §12.7; FR-C 0.69 V-26): one row for each topology rule with the state of its snapshot, read now (no run needed). The filter (2.142, D38) is one row under the
	 * header: Hosts, Snapshot (any, fresh, old, not used, none: shown as "No data"), State (any, normal, not supported). It is kept in the profile of the user as the graph filter is (2.118): `filter_set`
	 * (Apply) keeps what the row sends, `filter_rst` (Reset) clears it; a URL that names a field (a link: "Why the graph is empty", Needs attention) shows that filter alone and does not change the kept
	 * one; no field in the URL: the kept filter. Paginated.
	 */
	private function snapshotsData(): array {
		$this->moveSnapshotsHostKey();
		$in_url = $this->hasInput('filter_hostids') || $this->hasInput('filter_snapshot_state') || $this->hasInput('filter_state');
		if ($this->hasInput('filter_rst')) {
			foreach ([self::PROFILE_SNAPSHOTS_HOSTIDS, self::PROFILE_SNAPSHOTS_SNAPSHOT, self::PROFILE_SNAPSHOTS_STATE] as $idx) {
				CProfile::deleteIdx($idx);
			}
			$hostids = [];
			$snapshot_state = $rule_state = null;
		}
		elseif ($this->hasInput('filter_set') || $in_url) {
			$hostids = array_values(array_unique(array_map('strval', (array) $this->getInput('filter_hostids', []))));
			$snapshot_state = $this->hasInput('filter_snapshot_state') && $this->getInput('filter_snapshot_state') !== 'any' ? (string) $this->getInput('filter_snapshot_state') : null;
			$rule_state = $this->hasInput('filter_state') && $this->getInput('filter_state') !== 'any' ? (string) $this->getInput('filter_state') : null;
			if ($this->hasInput('filter_set')) {
				$hostids ? CProfile::updateArray(self::PROFILE_SNAPSHOTS_HOSTIDS, $hostids, PROFILE_TYPE_ID) : CProfile::deleteIdx(self::PROFILE_SNAPSHOTS_HOSTIDS);
				$snapshot_state !== null ? CProfile::update(self::PROFILE_SNAPSHOTS_SNAPSHOT, $snapshot_state, PROFILE_TYPE_STR) : CProfile::deleteIdx(self::PROFILE_SNAPSHOTS_SNAPSHOT);
				$rule_state !== null ? CProfile::update(self::PROFILE_SNAPSHOTS_STATE, $rule_state, PROFILE_TYPE_STR) : CProfile::deleteIdx(self::PROFILE_SNAPSHOTS_STATE);
			}
		}
		else {
			$hostids = array_map('strval', CProfile::getArray(self::PROFILE_SNAPSHOTS_HOSTIDS, []));
			$snapshot_state = CProfile::get(self::PROFILE_SNAPSHOTS_SNAPSHOT, null);
			$rule_state = CProfile::get(self::PROFILE_SNAPSHOTS_STATE, null);
			// a value that the code does not know any more (a profile written by another version) is no filter
			$snapshot_state = in_array($snapshot_state, CTopologyPrototype::SNAPSHOT_STATES, true) ? $snapshot_state : null;
			$rule_state = in_array($rule_state, CTopologyPrototype::RULE_STATES, true) ? $rule_state : null;
		}
		$hosts = $hostids ? API::Host()->get(['output' => ['hostid', 'name'], 'hostids' => $hostids, 'preservekeys' => false]) : [];
		if ($hostids && count($hosts) !== count($hostids)) {
			// a host that the user cannot see any more, or that was deleted, leaves the filter (and the kept one)
			$hostids = array_values(array_intersect($hostids, array_column($hosts, 'hostid')));
			if (!$in_url && !$this->hasInput('filter_set')) {
				$hostids ? CProfile::updateArray(self::PROFILE_SNAPSHOTS_HOSTIDS, $hostids, PROFILE_TYPE_ID) : CProfile::deleteIdx(self::PROFILE_SNAPSHOTS_HOSTIDS);
			}
		}

		return [
			'snapshots' => CTopologyPrototype::getSnapshots($snapshot_state, $hostids, (int) $this->getInput('snapshot_page', 1), (int) (CWebUser::$data['rows_per_page'] ?? 50), $rule_state),
			'snapshot_state' => $snapshot_state,
			'rule_state' => $rule_state,
			'filter' => ['hosts' => CArrayHelper::renameObjectsKeys($hosts, ['hostid' => 'id'])]
		];
	}

	/** Task 155 part 6: the host that task 153 kept in `web.topology.snapshots.hostid` is moved to the keys of the filter (once: the old key is deleted). */
	private function moveSnapshotsHostKey(): void {
		$old = CProfile::getArray(self::PROFILE_SNAPSHOTS_HOSTID_OLD, []);
		if (!$old) {
			return;
		}
		if (!CProfile::getArray(self::PROFILE_SNAPSHOTS_HOSTIDS, [])) {
			CProfile::updateArray(self::PROFILE_SNAPSHOTS_HOSTIDS, array_values($old), PROFILE_TYPE_ID);
		}
		CProfile::deleteIdx(self::PROFILE_SNAPSHOTS_HOSTID_OLD);
	}

	private function lastRunData(array $status): array {
		if ($this->hasInput('filter_set')) {
			CProfile::updateArray(self::PROFILE_OUTCOMES, array_values((array) $this->getInput('filter_outcomes', [])), PROFILE_TYPE_STR);
			CProfile::updateArray(self::PROFILE_HOSTID, array_slice(array_values((array) $this->getInput('filter_hostids', [])), 0, 1), PROFILE_TYPE_ID);
			CPagerHelper::resetPage();
		}
		elseif ($this->hasInput('filter_rst')) {
			CProfile::deleteIdx(self::PROFILE_OUTCOMES);
			CProfile::deleteIdx(self::PROFILE_HOSTID);
			CPagerHelper::resetPage();
		}

		// default (model §11): everything except `applied`
		$device_id = $this->hasInput('device_id') ? $this->getInput('device_id') : null;
		$port_id = $this->hasInput('port_id') ? $this->getInput('port_id') : null;
		$outcomes = CProfile::getArray(self::PROFILE_OUTCOMES, null) ?? array_values(array_diff(CTopologyPrototype::OBSERVATION_OUTCOMES, ['applied']));
		if (($device_id !== null || $port_id !== null) && !$this->hasInput('filter_set')) {
			// the link "Neighbor reports" of the side panel: every report about the Device or the Port, the applied ones too (what the stored filter hides is no answer to it)
			$outcomes = CTopologyPrototype::OBSERVATION_OUTCOMES;
		}
		$hostid = CProfile::getArray(self::PROFILE_HOSTID, [])[0] ?? null;

		$summary = is_array($status['summary'] ?? null) ? $status['summary'] : null;

		$rows = $outcomes
			? CTopologyPrototype::getObservations($outcomes, $device_id, self::ROW_LIMIT, false, null, $hostid, $port_id)
			: [];

		$names = ['device' => null, 'port' => null, 'host' => null];
		if ($device_id !== null) {
			$names['device'] = CTopologyPrototype::deviceLabel($device_id);
		}
		if ($port_id !== null) {
			$names['port'] = CTopologyPrototype::portLabel($port_id);
		}
		$hosts = $hostid !== null ? API::Host()->get(['output' => ['hostid', 'name'], 'hostids' => [$hostid]]) : [];

		$page = $this->getInput('page', 1);
		CPagerHelper::savePage('topology.view', $page);
		$url = (new CUrl('zabbix.php'))->setArgument('action', 'topology.view')->setArgument('view', self::VIEW_LASTRUN);
		foreach (['device_id' => $device_id, 'port_id' => $port_id] as $name => $value) {
			if ($value !== null) {
				$url->setArgument($name, $value);
			}
		}
		$paging = CPagerHelper::paginate($page, $rows, ZBX_SORT_UP, $url);

		return [
			'summary' => $summary,
			'result' => CTopologyRunSummary::result($status['status'] ?? null, $summary),
			'filter' => [
				'outcomes' => $outcomes,
				'hosts' => CArrayHelper::renameObjectsKeys($hosts, ['hostid' => 'id']),
				'device_id' => $device_id, 'port_id' => $port_id, 'names' => $names
			],
			'rows' => $rows,
			'paging' => $paging
		];
	}
}
