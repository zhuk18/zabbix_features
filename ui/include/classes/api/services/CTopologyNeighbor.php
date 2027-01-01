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
 * The neighbors of a host (task 213, D218): the neighbor rows that the topology rules (a rule with a topology prototype) create, one per row, with a status (current, or
 * lost until its lifetime ends) as the discovered items of a host. LLD writes them (topo_lld_row); this API reads them with the result that the run wrote next to each
 * (topo_link_state) and sets the flag "disabled" (a disabled neighbor is ignored by the run). The port and device rows of the same table are not objects of this API.
 *
 * Who sees them: a user who can read the host of the rule (the principle of FR-E "neighbor data belongs to the reporter"). The result shows the outcome, the precision and the reason;
 * the Device and the link of the result (device_id, linkid) only to a user who sees them in the topology (CTopologyVisibility); else they are empty.
 */
class CTopologyNeighbor extends CApiService {

	public const ACCESS_RULES = [
		'get' => ['min_user_type' => USER_TYPE_ZABBIX_USER],
		'update' => ['min_user_type' => USER_TYPE_ZABBIX_ADMIN]
	];

	protected $tableName = 'topo_lld_row';
	protected $tableAlias = 'r';
	protected $sortColumns = ['topo_lld_rowid', 'name', 'status', 'last_seen'];

	public const STATUS_CURRENT = 0;
	public const STATUS_LOST = 1;

	public const OUTPUT_FIELDS = ['topo_lld_rowid', 'itemid', 'hostid', 'raw_key', 'name', 'status', 'disabled', 'first_seen',
		'last_seen', 'ts_delete'
	];

	/**
	 * The filters, the rights of the user and the limit are part of the query (API 0.57 §5.8).
	 *
	 * @param array $options  groupids, hostids, itemids (the rules), topo_lld_rowids, status (0 current, 1 lost), disabled (0/1), search (the name of the
	 *                        row, or a value of it), used (1 or 0: the two groups of the page, API §4.4), outcomes (numbers of API §4.4, or "none": a row without a result), deviceids (the Device of the result; one that the user can't see gives nothing),
	 *                        portids (the local port of the result), limit, countOutput,
	 *                        selectResult (extend: outcome, precision, far_port_reason; the Device and the link as far as the user sees them)
	 */
	public function get(array $options = []) {
		$api_input_rules = ['type' => API_OBJECT, 'fields' => [
			'topo_lld_rowids' =>	['type' => API_IDS, 'flags' => API_ALLOW_NULL | API_NORMALIZE, 'default' => null],
			'groupids' =>			['type' => API_IDS, 'flags' => API_ALLOW_NULL | API_NORMALIZE, 'default' => null],
			'outcomes' =>			['type' => API_STRINGS_UTF8, 'flags' => API_ALLOW_NULL | API_NORMALIZE, 'in' => implode(',', array_merge(array_values(CTopologyGets::OBSERVATION_OUTCOMES), ['none'])), 'default' => null],
			'deviceids' =>			['type' => API_IDS, 'flags' => API_ALLOW_NULL | API_NORMALIZE, 'default' => null],
			'portids' =>			['type' => API_IDS, 'flags' => API_ALLOW_NULL | API_NORMALIZE, 'default' => null],
			'hostids' =>			['type' => API_IDS, 'flags' => API_ALLOW_NULL | API_NORMALIZE, 'default' => null],
			'itemids' =>			['type' => API_IDS, 'flags' => API_ALLOW_NULL | API_NORMALIZE, 'default' => null],
			'protocols' =>			['type' => API_STRINGS_UTF8, 'flags' => API_ALLOW_NULL | API_NORMALIZE, 'in' => 'lldp,cdp,mndp', 'default' => null],
			'status' =>				['type' => API_INT32, 'flags' => API_ALLOW_NULL, 'in' => self::STATUS_CURRENT.','.self::STATUS_LOST, 'default' => null],
			'used' =>				['type' => API_INT32, 'flags' => API_ALLOW_NULL, 'in' => '0,1', 'default' => null],
			'disabled' =>			['type' => API_INT32, 'flags' => API_ALLOW_NULL, 'in' => '0,1', 'default' => null],
			'search' =>				['type' => API_STRING_UTF8, 'flags' => API_ALLOW_NULL, 'default' => null],
			'output' =>				['type' => API_OUTPUT, 'in' => implode(',', self::OUTPUT_FIELDS), 'default' => API_OUTPUT_EXTEND],
			'countOutput' =>		['type' => API_FLAG, 'default' => false],
			'selectResult' =>		['type' => API_OUTPUT, 'flags' => API_ALLOW_NULL, 'in' => 'outcome,link_precision,far_port_reason,device_id,linkid,last_seen', 'default' => null],
			'sortfield' =>			['type' => API_STRINGS_UTF8, 'flags' => API_NORMALIZE, 'in' => implode(',', $this->sortColumns), 'uniq' => true, 'default' => []],
			'sortorder' =>			['type' => API_SORTORDER, 'default' => []],
			'limit' =>				['type' => API_INT32, 'flags' => API_ALLOW_NULL, 'in' => '1:'.ZBX_MAX_INT32, 'default' => null],
			'editable' =>			['type' => API_BOOLEAN, 'default' => false],
			'preservekeys' =>		['type' => API_BOOLEAN, 'default' => false]
		]];

		// the outcomes are numbers, "none" is a text: the numbers are taken as texts too
		if (array_key_exists('outcomes', $options) && $options['outcomes'] !== null) {
			$options['outcomes'] = array_map(static fn ($value) => is_int($value) ? (string) $value : $value, (array) $options['outcomes']);
		}

		if (!CApiInputValidator::validate($api_input_rules, $options, '/', $error)) {
			self::exception(ZBX_API_ERROR_PARAMETERS, $error);
		}

		$empty = $options['countOutput'] ? '0' : [];
		$super = self::$userData['type'] == USER_TYPE_SUPER_ADMIN;
		$join = ' JOIN items i ON i.itemid=r.itemid LEFT JOIN topo_lld_snapshot s ON s.itemid=r.itemid';
		$where = ['r.section='.ZBX_TOPOLOGY_SECTION_NEIGHBOR];

		// the rights of the host of the rule: the readable (or editable) hosts
		if (!$super) {
			if (self::$userData['ugsetid'] == 0) {
				return $empty;
			}

			$join .= ' JOIN host_hgset hh ON hh.hostid=i.hostid JOIN permission p ON p.hgsetid=hh.hgsetid';
			$where[] = 'p.ugsetid='.(int) self::$userData['ugsetid'];

			if ($options['editable']) {
				$where[] = 'p.permission='.PERM_READ_WRITE;
			}
		}

		foreach (['topo_lld_rowids' => 'r.topo_lld_rowid', 'itemids' => 'r.itemid', 'hostids' => 'i.hostid'] as $name => $column) {
			if ($options[$name] !== null) {
				$where[] = dbConditionId($column, $options[$name]);
			}
		}

		if ($options['groupids'] !== null) {
			$where[] = 'EXISTS (SELECT NULL FROM hosts_groups hg WHERE hg.hostid=i.hostid AND '.dbConditionId('hg.groupid', $options['groupids']).')';
		}

		if ($options['protocols'] !== null) {
			// the protocol that reported a neighbor is the field "source" of the row, which the server writes without spaces
			$any = array_map(static fn (string $protocol): string => 'r.row_json LIKE '.zbx_dbstr('%"source":"'.$protocol.'"%'),
				$options['protocols']
			);
			$where[] = $any ? '('.implode(' OR ', $any).')' : '1=0';
		}

		if ($options['status'] !== null) {
			$where[] = 'r.status='.(int) $options['status'];
		}

		if ($options['disabled'] !== null) {
			$where[] = 'r.disabled='.(int) $options['disabled'];
		}

		if ($options['search'] !== null && $options['search'] !== '') {
			// UI spec §12.11 "Neighbor": the name of the row, its key (hardware ID, port), or the start of the neighbor's address. Not the whole `row_json`: it has the names of the fields too.
			$text = mb_strtoupper(str_replace(['!', '%', '_'], ['!!', '!%', '!_'], $options['search']));
			$like = static fn (string $column, string $pattern): string => 'UPPER('.$column.') LIKE '.zbx_dbstr($pattern).' ESCAPE '.zbx_dbstr('!');
			$where[] = '('.$like('r.name', '%'.$text.'%').' OR '.$like('r.raw_key', '%'.$text.'%').' OR '.$like('r.row_json', '%"REM!_MGMT!_IP":"'.$text.'%').')';
		}

		if ($options['deviceids'] !== null) {
			$device_ids = $options['deviceids'];

			if (!$super && $device_ids) {
				// a Device that the user can't see gives nothing, no error
				$visible = (new CTopologyReader(new CTopologyVisibility(self::$userData)))->visibleDevices(array_map('strval', $device_ids));
				$device_ids = array_values(array_filter($device_ids, static fn ($id): bool => array_key_exists($id, $visible)));
			}

			if (!$device_ids) {
				return $empty;
			}
		}

		if ($options['outcomes'] !== null || $options['used'] !== null || $options['deviceids'] !== null || $options['portids'] !== null) {
			// one result for each row (unique on row_id)
			$join .= ' LEFT JOIN topo_link_state o ON o.row_id=r.topo_lld_rowid';

			if ($options['outcomes'] !== null) {
				// the numbers of API §4.4; the column has the names
				$outcomes = array_keys(array_intersect(CTopologyGets::OBSERVATION_OUTCOMES, $options['outcomes']));
				$any = $outcomes ? [dbConditionString('o.outcome', $outcomes)] : [];

				if (in_array('none', $options['outcomes'], true)) {
					$any[] = 'o.row_id IS NULL';
				}

				$where[] = $any ? '('.implode(' OR ', $any).')' : '1=0';
			}

			if ($options['used'] !== null) {
				// API §4.4 (D244): the two groups of the page. Old data counts by its link: the faded link is on the graph. Lost rows and rows without a result are in neither.
				$old = '(o.outcome='.zbx_dbstr('old_snapshot').' AND o.linkid IS '.($options['used'] == 1 ? 'NOT ' : '').'NULL)';
				$outcomes = $options['used'] == 1 ? CTopologyRunSummary::OUTCOMES_USED : array_diff(CTopologyRunSummary::OUTCOMES_NOT_USED, ['old_snapshot']);
				$where[] = 'r.status='.self::STATUS_CURRENT;
				$where[] = '('.dbConditionString('o.outcome', array_values($outcomes)).' OR '.$old.')';
			}

			if ($options['deviceids'] !== null) {
				$where[] = dbConditionId('o.device_id', $device_ids);
			}

			if ($options['portids'] !== null) {
				$where[] = dbConditionId('o.local_port_id', $options['portids']);
			}
		}

		$from = ' FROM topo_lld_row r'.$join.' WHERE '.implode(' AND ', $where);

		if ($options['countOutput']) {
			$count = DBfetch(DBselect('SELECT COUNT(*) AS cnt'.$from));

			return (string) ($options['limit'] === null ? $count['cnt'] : min($count['cnt'], $options['limit']));
		}

		// the last time that a current row was seen is the clock of the header of its rule
		$sort_columns = ['topo_lld_rowid' => 'r.topo_lld_rowid', 'name' => 'r.name', 'status' => 'r.status',
			'last_seen' => '(CASE WHEN r.status='.self::STATUS_CURRENT.' AND s.clock IS NOT NULL THEN s.clock ELSE r.last_seen END)'
		];
		$order = [];

		foreach ($options['sortfield'] as $i => $field) {
			$direction = is_array($options['sortorder']) ? ($options['sortorder'][$i] ?? ZBX_SORT_UP) : ($options['sortorder'] ?: ZBX_SORT_UP);
			$order[] = $sort_columns[$field].($direction === ZBX_SORT_DOWN ? ' DESC' : '');
		}

		if ($order) {
			$order[] = 'r.topo_lld_rowid';
		}

		$rows = [];
		$res = DBselect('SELECT r.topo_lld_rowid,r.itemid,i.hostid,r.raw_key,r.name,r.status,r.disabled,r.first_seen,r.last_seen,r.ts_delete,s.clock'.$from.
			($order ? ' ORDER BY '.implode(',', $order) : ''), $options['limit']
		);

		while ($row = DBfetch($res)) {
			$rows[$row['topo_lld_rowid']] = $row;
		}

		foreach ($rows as &$row) {
			// the last time that a current row was seen is the clock of the header of its rule (no write per row per value)
			if ((int) $row['status'] === self::STATUS_CURRENT && $row['clock'] !== null) {
				$row['last_seen'] = $row['clock'];
			}

			unset($row['clock']);
		}
		unset($row);

		if ($rows && $options['selectResult'] !== null) {
			$results = [];

			foreach (array_chunk(array_keys($rows), 1000) as $chunk) {
				$res = DBselect('SELECT o.row_id,o.outcome,o.link_precision,o.far_port_reason,o.device_id,o.linkid,o.last_seen FROM topo_link_state o WHERE '.dbConditionId('o.row_id', $chunk));

				// without the conversion of NULL to "0": a value that is not set is empty in the answer (model: a result without a link or a reason)
				while ($result = DBfetch($res, false)) {
					$results[$result['row_id']] = $result;
				}
			}

			foreach ($rows as $id => &$row) {
				$row['result'] = [];

				if (array_key_exists($id, $results)) {
					$wanted = $options['selectResult'] === API_OUTPUT_EXTEND ? ['outcome', 'link_precision', 'far_port_reason', 'device_id', 'linkid', 'last_seen'] : $options['selectResult'];
					$row['result'] = array_intersect_key($results[$id], array_flip($wanted));
					$row['result'] = array_map(static fn($v) => $v === null ? '' : $v, $row['result']);

				}
			}
			unset($row);

			$this->hideInvisible($rows);
		}

		if ($options['output'] !== API_OUTPUT_EXTEND) {
			$rows = $this->unsetExtraFields($rows, self::OUTPUT_FIELDS, $options['output']);
		}

		return $options['preservekeys'] ? $rows : array_values($rows);
	}

	/**
	 * The Device and the link of a result are objects of the topology: the user gets the id of one only when the topology shows that object to the user (CTopologyVisibility, the
	 * rules of the access spec §3: a Device that the user has evidence for; a link with both ends visible and, for a discovered one, confirmed by a readable reporter), else the field
	 * is empty (task 214 part 4). The row itself and its outcome are read by anyone who can read the host of the rule. A Super admin sees everything.
	 */
	private function hideInvisible(array &$rows): void {
		$device_ids = [];
		$link_ids = [];

		foreach ($rows as $row) {
			$device = $row['result']['device_id'] ?? '';
			$link = $row['result']['linkid'] ?? '';

			if ($device !== '' && $device !== '0') {
				$device_ids[$device] = true;
			}

			if ($link !== '' && $link !== '0') {
				$link_ids[$link] = true;
			}
		}

		if (!$device_ids && !$link_ids) {
			return;
		}

		$reader = new CTopologyReader(new CTopologyVisibility(self::$userData));
		$visible_devices = $reader->visibleDevices($device_ids ? array_map('strval', array_keys($device_ids)) : []);
		$visible_links = $link_ids ? $reader->linkObjects(array_map('strval', array_keys($link_ids))) : [];

		foreach ($rows as &$row) {
			if (!array_key_exists('result', $row) || !$row['result']) {
				continue;
			}

			if (array_key_exists('device_id', $row['result']) && !array_key_exists($row['result']['device_id'], $visible_devices)) {
				$row['result']['device_id'] = '';
			}

			if (array_key_exists('linkid', $row['result']) && !array_key_exists($row['result']['linkid'], $visible_links)) {
				$row['result']['linkid'] = '';
			}
		}
		unset($row);
	}

	/**
	 * Disable or enable neighbors: [{"topo_lld_rowid": "1", "disabled": 1}, ...]. A disabled one stays as it is for the user and is ignored by the run (the next run drops its result).
	 * The run is asked for (reason "user") so that the change reaches the graph.
	 *
	 * @return array  ['topo_lld_rowids' => [...]]
	 */
	public function update(array $rows): array {
		$api_input_rules = ['type' => API_OBJECTS, 'flags' => API_NOT_EMPTY | API_NORMALIZE, 'uniq' => [['topo_lld_rowid']], 'fields' => [
			'topo_lld_rowid' =>	['type' => API_ID, 'flags' => API_REQUIRED],
			'disabled' =>		['type' => API_INT32, 'flags' => API_REQUIRED, 'in' => '0,1']
		]];

		if (!CApiInputValidator::validate($api_input_rules, $rows, '/', $error)) {
			self::exception(ZBX_API_ERROR_PARAMETERS, $error);
		}

		$db = $this->get(['output' => ['topo_lld_rowid', 'itemid', 'name', 'disabled'], 'topo_lld_rowids' => array_column($rows, 'topo_lld_rowid'), 'editable' => true, 'preservekeys' => true]);

		foreach ($rows as $i => $row) {
			if (!array_key_exists($row['topo_lld_rowid'], $db)) {
				self::exception(ZBX_API_ERROR_PERMISSIONS, _('No permissions to referred object or it does not exist!'));
			}
		}

		$itemids = [];
		$audit_new = [];
		$audit_old = [];
		$locked = [];

		foreach ($rows as $row) {
			if ((int) $db[$row['topo_lld_rowid']]['disabled'] !== (int) $row['disabled']) {
				$locked[$db[$row['topo_lld_rowid']]['itemid']] = true;
			}
		}

		// LLD locks the header of its rule first and then writes the rows (lld_topology.c): the headers of the rules of the rows that change are locked first, in the order of itemid, so the two
		// writers wait for each other and never deadlock (model §5.4 "Writers", D111 item 2)
		if ($locked) {
			DBselect('SELECT s.itemid FROM topo_lld_snapshot s WHERE '.dbConditionId('s.itemid', array_keys($locked)).' ORDER BY s.itemid FOR UPDATE');
		}

		foreach ($rows as $row) {
			$id = $row['topo_lld_rowid'];

			if ((int) $db[$id]['disabled'] !== (int) $row['disabled']) {
				DB::update('topo_lld_row', ['values' => ['disabled' => (int) $row['disabled']], 'where' => ['topo_lld_rowid' => $id]]);
				$itemids[$db[$id]['itemid']] = true;

				// the audit record of a change (task 214 part 5): the resource "Topology neighbor", the id and the name of the row, the old and the new value of `disabled`
				$audit_old[$id] = ['topo_lld_rowid' => $id, 'name' => $db[$id]['name'], 'disabled' => (string) (int) $db[$id]['disabled']];
				$audit_new[$id] = ['topo_lld_rowid' => $id, 'name' => $db[$id]['name'], 'disabled' => (string) (int) $row['disabled']];
			}
		}

		if ($audit_new) {
			self::addAuditLog(CAudit::ACTION_UPDATE, CAudit::RESOURCE_TOPOLOGY_NEIGHBOR, $audit_new, $audit_old);
		}

		// the header of the rules: a value of the same data must not hide the change from the processor (the mark of a run compares rows_hash); the next value of the rule writes it again
		if ($itemids) {
			DB::update('topo_lld_snapshot', ['values' => ['rows_hash' => ''], 'where' => ['itemid' => array_keys($itemids)]]);
			CTopologyRunRow::requestData();
		}

		return ['topo_lld_rowids' => array_column($rows, 'topo_lld_rowid')];
	}
}
