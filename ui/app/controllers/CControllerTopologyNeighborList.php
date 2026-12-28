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
 * The neighbors of the hosts that the user can read (UI spec §12.11, D197): the neighbor rows that the topology rules create, with their
 * results (task 249: no other rows are shown).
 *
 * The filter is kept in the profile; `filter_set=1` in a URL sets it, as in the other lists. "Neighbor" also finds the rows whose result is a Device with the text in its name or hardware
 * ID, "Local port" the rows whose result has a local port of exactly this name (D204).
 */
class CControllerTopologyNeighborList extends CController {

	private const PROFILE = 'web.topology.neighbors.';

	protected function init(): void {
		$this->disableCsrfValidation();
	}

	protected function checkInput(): bool {
		$ret = $this->validateInput([
			'hostid' =>				'db hosts.hostid',
			'filter_set' =>			'in 1',
			'filter_rst' =>			'in 1',
			'filter_groupids' =>	'array_db hosts_groups.groupid',
			'filter_hostids' =>		'array_db hosts.hostid',
			'filter_rule' =>		'string',
			'filter_protocols' =>	'array',
			'filter_neighbor' =>	'string',
			'filter_port' =>		'string',
			'filter_show' =>		'in '.implode(',', [CTopologyRunSummary::SHOW_ALL, CTopologyRunSummary::SHOW_USED, CTopologyRunSummary::SHOW_NOT_USED,
				CTopologyRunSummary::SHOW_LOST
			]),
			'filter_disabled' =>	'in -1,0,1',
			'sort' =>				'in host,neighbor,rule,last_seen',
			'sortorder' =>			'in '.ZBX_SORT_DOWN.','.ZBX_SORT_UP,
			'page' =>				'ge 1'
		]);

		if (!$ret) {
			$this->setResponse(new CControllerResponseFatal());
		}

		return $ret;
	}

	protected function checkPermissions(): bool {
		// the rights to the rows are those of the API: the hosts that the user can read
		return $this->getUserType() >= USER_TYPE_ZABBIX_USER;
	}

	protected function doAction(): void {
		$filter = $this->readFilter();
		// with exactly one host in the filter there is no column "Host" (D233)
		$one_host = count($filter['hostids']) == 1;

		// only a sort that the user chose is kept; a kept sort by "Host" does nothing without this column
		if ($this->hasInput('sort')) {
			CProfile::update(self::PROFILE.'sort', $this->getInput('sort'), PROFILE_TYPE_STR);
		}

		$sort = $this->getInput('sort', CProfile::get(self::PROFILE.'sort', ''));

		if (!in_array($sort, ['host', 'neighbor', 'rule', 'last_seen']) || ($one_host && $sort === 'host')) {
			$sort = $one_host ? 'neighbor' : 'host';
		}

		$sortorder = $this->getInput('sortorder', CProfile::get(self::PROFILE.'sortorder', ZBX_SORT_UP));
		CProfile::update(self::PROFILE.'sortorder', $sortorder, PROFILE_TYPE_STR);

		$limit = CSettingsHelper::get(CSettingsHelper::SEARCH_LIMIT) + 1;
		$rows = $this->getRows($filter, $sort, $sortorder, $limit);

		$hosts = $rows ? API::Host()->get([
			'output' => ['name', 'status'], 'hostids' => array_unique(array_column($rows, 'hostid')), 'preservekeys' => true
		]) : [];
		$rules = $rows ? API::DiscoveryRule()->get([
			'output' => ['name', 'status'], 'itemids' => array_unique(array_column($rows, 'itemid')), 'preservekeys' => true
		]) : [];

		foreach ($rows as &$row) {
			$row['host'] = $hosts[$row['hostid']]['name'] ?? '';
			$row['host_status'] = $hosts[$row['hostid']]['status'] ?? HOST_STATUS_MONITORED;
			$row['rule'] = $rules[$row['itemid']]['name'] ?? '';
			$row['rule_status'] = $rules[$row['itemid']]['status'] ?? ITEM_STATUS_ACTIVE;
		}
		unset($row);

		// the name that the column "Neighbor" shows comes from the details: to sort by it, all rows need them
		if ($sort === 'neighbor') {
			$this->addDetails($rows);
		}

		if ($sort !== 'last_seen') {
			order_result($rows, $sort, $sortorder);
		}

		$url = (new CUrl('zabbix.php'))->setArgument('action', $this->getAction());

		$page = $this->getInput('page', 1);
		CPagerHelper::savePage($this->getAction(), $page);
		$paging = CPagerHelper::paginate($page, $rows, $sortorder, $url);

		if ($sort !== 'neighbor') {
			$this->addDetails($rows);
		}

		$this->addNeighborHosts($rows);

		$response = new CControllerResponseData([
			'filter' => $filter,
			'filter_groups' => $filter['groupids'] ? CArrayHelper::renameObjectsKeys(API::HostGroup()->get([
				'output' => ['groupid', 'name'], 'groupids' => $filter['groupids']
			]), ['groupid' => 'id']) : [],
			'filter_hosts' => $filter['hostids'] ? CArrayHelper::renameObjectsKeys(API::Host()->get([
				'output' => ['hostid', 'name'], 'hostids' => $filter['hostids']
			]), ['hostid' => 'id']) : [],
			'active_tab' => CProfile::get(self::PROFILE.'filter.active', 1),
			'rows' => $rows,
			'show_host' => !$one_host,
			'sort' => $sort,
			'sortorder' => $sortorder,
			'paging' => $paging,
			'can_update' => $this->getUserType() >= USER_TYPE_ZABBIX_ADMIN && $this->checkAccess(CRoleHelper::UI_CONFIGURATION_HOSTS),
			'csrf_token' => CCsrfTokenHelper::get('topologyneighbor'),
			'user' => ['debug_mode' => $this->getDebugMode()]
		]);
		$response->setTitle(_('Neighbors'));
		$this->setResponse($response);
	}

	/**
	 * The kept filter, after the change that the URL asks for. An empty list means no restriction, so without a kept filter all rows are shown (D211).
	 */
	private function readFilter(): array {
		$ids = ['groupids' => PROFILE_TYPE_ID, 'hostids' => PROFILE_TYPE_ID, 'protocols' => PROFILE_TYPE_STR];
		$texts = ['rule', 'neighbor', 'port'];
		// the filters with one value and the value that means no restriction
		$states = ['show' => CTopologyRunSummary::SHOW_ALL, 'disabled' => -1];

		// an old URL of the page of one host is a filter by this host
		if ($this->hasInput('filter_set') || $this->hasInput('hostid')) {
			foreach ($ids as $name => $type) {
				$values = array_values((array) $this->getInput('filter_'.$name, []));

				if ($name === 'hostids' && $this->hasInput('hostid')) {
					$values = [$this->getInput('hostid')];
				}

				$values ? CProfile::updateArray(self::PROFILE.'filter.'.$name, $values, $type) : CProfile::deleteIdx(self::PROFILE.'filter.'.$name);
			}

			foreach ($texts as $name) {
				CProfile::update(self::PROFILE.'filter.'.$name, trim($this->getInput('filter_'.$name, '')), PROFILE_TYPE_STR);
			}

			foreach ($states as $name => $default) {
				CProfile::update(self::PROFILE.'filter.'.$name, $this->getInput('filter_'.$name, $default), PROFILE_TYPE_INT);
			}

			CPagerHelper::resetPage();
		}
		elseif ($this->hasInput('filter_rst')) {
			foreach (array_merge(array_keys($ids), $texts, array_keys($states)) as $name) {
				CProfile::deleteIdx(self::PROFILE.'filter.'.$name);
			}

			CPagerHelper::resetPage();
		}

		$filter = [];

		foreach (array_keys($ids) as $name) {
			$filter[$name] = array_values(CProfile::getArray(self::PROFILE.'filter.'.$name, []));
		}

		foreach ($texts as $name) {
			$filter[$name] = (string) CProfile::get(self::PROFILE.'filter.'.$name, '');
		}

		foreach ($states as $name => $default) {
			$filter[$name] = (int) CProfile::get(self::PROFILE.'filter.'.$name, $default);
		}

		return $filter;
	}

	private function getRows(array $filter, string $sort, string $sortorder, int $limit): array {
		$options = [
			'selectResult' => API_OUTPUT_EXTEND,
			'sortfield' => $sort === 'last_seen' ? $sort : 'name',
			'sortorder' => $sort === 'last_seen' ? $sortorder : ZBX_SORT_UP,
			'limit' => $limit
		];

		foreach (['groupids', 'hostids', 'protocols'] as $name) {
			if ($filter[$name]) {
				$options[$name] = $filter[$name];
			}
		}

		if ($filter['rule'] !== '') {
			$itemids = array_keys(API::DiscoveryRule()->get([
				'output' => [], 'search' => ['name' => $filter['rule']], 'preservekeys' => true
			]));

			if (!$itemids) {
				return [];
			}

			$options['itemids'] = $itemids;
		}

		if ($filter['show'] == CTopologyRunSummary::SHOW_LOST) {
			$options['status'] = CTopologyNeighbor::STATUS_LOST;
		}
		elseif ($filter['show'] != CTopologyRunSummary::SHOW_ALL) {
			$group = $filter['show'] == CTopologyRunSummary::SHOW_USED
				? CTopologyRunSummary::OUTCOMES_USED
				: CTopologyRunSummary::OUTCOMES_NOT_USED;
			$options['status'] = CTopologyNeighbor::STATUS_CURRENT;
			$options['outcomes'] = array_values(array_intersect_key(CTopologyGets::OBSERVATION_OUTCOMES, array_flip($group)));
		}

		if ($filter['disabled'] >= 0) {
			$options['disabled'] = $filter['disabled'];
		}

		if ($filter['port'] !== '') {
			$portids = $this->getPortIds($filter['port'], $filter['hostids']);

			if (!$portids) {
				return [];
			}

			$options['portids'] = $portids;
		}

		if ($filter['neighbor'] !== '') {
			return $this->getRowsOfNeighbor($filter['neighbor'], $options);
		}

		return API::TopologyNeighbor()->get($options);
	}

	/**
	 * The ports that the user sees with exactly this name, without a difference of upper and lower case.
	 */
	private function getPortIds(string $name, array $hostids): array {
		$ports = API::TopologyPort()->get(['output' => ['portid', 'name'], 'search' => ['name' => $name]]
			+ ($hostids ? ['hostids' => $hostids] : [])
		);
		$name = mb_strtolower($name);

		return array_column(array_filter($ports, static fn (array $port): bool => mb_strtolower($port['name']) === $name), 'portid');
	}

	/**
	 * The rows that have the text themselves (API §5.8 `search`) and the rows whose result is a Device with the text in its name or hardware ID; only Devices that the user sees are
	 * found. Both conditions are read with the other filters and the limit, and the rows of the two together are sorted and limited by the database: the list and its count are those of one
	 * query with both conditions.
	 */
	private function getRowsOfNeighbor(string $text, array $options): array {
		$devices = API::TopologyDevice()->get([
			'output' => ['deviceid'],
			'search' => ['name' => $text, 'chassis_id' => $text, 'chassis_text' => $text],
			'searchByAny' => true,
			'preservekeys' => true
		]);

		if (!$devices) {
			return API::TopologyNeighbor()->get($options + ['search' => $text]);
		}

		$ids_only = ['output' => ['topo_lld_rowid'], 'selectResult' => null] + $options;
		$rowids = array_merge(
			array_column(API::TopologyNeighbor()->get($ids_only + ['search' => $text]), 'topo_lld_rowid'),
			array_column(API::TopologyNeighbor()->get($ids_only + ['deviceids' => array_keys($devices)]), 'topo_lld_rowid')
		);

		return $rowids
			? API::TopologyNeighbor()->get(['topo_lld_rowids' => array_values(array_unique($rowids))] + $options)
			: [];
	}

	/**
	 * For the given rows: the values of the row, the observation with its reason, the name of the neighbor, and the name of the row that holds a duplicate claim.
	 */
	private function addDetails(array &$rows): void {
		if (!$rows) {
			return;
		}

		$rowids = array_column($rows, 'topo_lld_rowid');
		$values = [];
		$result = DBselect('SELECT topo_lld_rowid,row_json FROM topo_lld_row WHERE '.dbConditionId('topo_lld_rowid', $rowids));

		while ($row = DBfetch($result)) {
			$values[$row['topo_lld_rowid']] = json_decode($row['row_json'], true) ?: [];
		}

		$observations = [];

		$found = CTopologyPrototype::getObservations(CTopologyPrototype::OBSERVATION_OUTCOMES, null, count($rowids), false, null, null, null, $rowids);

		foreach (CTopologyNeighborText::restrict($found, CWebUser::$data) as $observation) {
			$observations[$observation['row_id']] = $observation;
		}

		$deviceids = array_filter(array_map(static fn (array $row): string => (string) ($row['result']['device_id'] ?? ''), $rows), static fn (string $id): bool => $id !== '');
		$devices = $deviceids ? API::TopologyDevice()->get([
			'output' => ['hostid'], 'deviceids' => array_values(array_unique($deviceids)), 'preservekeys' => true
		]) : [];
		$holders = [];

		foreach ($rows as $row) {
			if (($row['result']['claim_row_id'] ?? '') !== '') {
				$holders[] = $row['result']['claim_row_id'];
			}
		}

		$holder_names = $holders ? array_column(API::TopologyNeighbor()->get([
			'output' => ['topo_lld_rowid', 'name'], 'topo_lld_rowids' => $holders
		]), 'name', 'topo_lld_rowid') : [];

		foreach ($rows as &$row) {
			$row['values'] = $values[$row['topo_lld_rowid']] ?? [];
			$row['observation'] = $observations[$row['topo_lld_rowid']] ?? null;
			$deviceid = (string) ($row['result']['device_id'] ?? '');
			$row['neighbor_hostid'] = (string) ($devices[$deviceid]['hostid'] ?? '');

			// all of these values came from the network: the view escapes them
			$attrs = $row['observation']['remote_attrs'] ?? $row['values'];
			$name = (string) ($row['observation']['remote_device']['name'] ?? '');

			if ($name === '') {
				$name = implode(' ', array_filter([
					$attrs['rem_sysname'] ?? null, $attrs['rem_chassis'] ?? null, $attrs['rem_mgmt_ip'] ?? null
				], static fn ($part): bool => $part !== null && $part !== ''));
			}

			if ($name === '') {
				$name = CTopologyNeighborText::portMac($attrs);
			}

			$row['neighbor_name'] = $name;
			// a Device that the user sees and that has no name is shown by its ID
			$row['neighbor'] = $name === '' && array_key_exists($deviceid, $devices) ? '#'.$deviceid : $name;
			$holder = $row['result']['claim_row_id'] ?? '';
			$row['claim_name'] = $holder !== '' ? ($holder_names[$holder] ?? '#'.$holder) : '';
		}
		unset($row);
	}

	/**
	 * The host of a neighbor stays on a row only when the user can read it: it is what the host menu of the column "Neighbor" is for (D234).
	 */
	private function addNeighborHosts(array &$rows): void {
		$hostids = array_values(array_unique(array_filter(array_column($rows, 'neighbor_hostid'))));
		$hosts = $hostids ? API::Host()->get(['output' => [], 'hostids' => $hostids, 'preservekeys' => true]) : [];

		foreach ($rows as &$row) {
			if (!array_key_exists($row['neighbor_hostid'], $hosts)) {
				$row['neighbor_hostid'] = '';
			}
		}
		unset($row);
	}
}
