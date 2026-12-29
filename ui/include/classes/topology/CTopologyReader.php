<?php declare(strict_types = 0);
/*
** Zabbix topology: the objects of the API reads (task 165, plan D18 stage 3; API spec §4.1 to §4.3, §7.1; access spec §3.2 to §3.4, §3.12).
**/


/**
 * Builds the Device, Port and link objects of API spec §4 for one user, from the rows of `topo_*` that CTopologyVisibility lets the user see. The answer gives ids, ints and times as strings
 * (API §4: the strings of the Zabbix API). A key that starts with `_` is for the filters of the service (`_addresses`, `_editable`) and is removed before the answer.
 */
class CTopologyReader {

	public const DEVICE_CLASSES = ['other' => '0', 'router' => '1', 'switch' => '2', 'access_point' => '3', 'phone' => '4', 'station' => '5'];
	private const ASSOCIATION_TYPES = ['mac' => '1', 'reporter_self' => '2', 'manual' => '3', 'fdb' => '4'];
	private const PORT_TYPES = ['physical' => '0', 'lag' => '1', 'mgmt' => '2', 'virtual' => '3'];
	private const STATUSES = ['up' => '1', 'down' => '2', 'testing' => '3'];
	private const FAR_PORT_REASONS = ['port_unmatched' => '1', 'port_shared_id' => '2', 'lag_ambiguous' => '3', 'lldp_cdp_ports_differ' => '4', 'manual' => '5', 'fdb_mac_only' => '6', 'port_not_advertised' => '7'];

	private CTopologyVisibility $visibility;
	private array $devices_cache = [];

	public function __construct(CTopologyVisibility $visibility) {
		$this->visibility = $visibility;
	}

	public function visibility(): CTopologyVisibility {
		return $this->visibility;
	}

	/** @return array  deviceid => the visible Device with its evidence flags (CTopologyVisibility::devices) */
	public function visibleDevices(?array $device_ids): array {
		return $this->visibility->devices($device_ids);
	}

	/**
	 * The Devices that are seen (model 8.7): a current neighbor row names the Device, or its own snapshot is current (§6.2). A Device that is not seen is `stale`.
	 *
	 * @param array $devices  deviceid => hostid of the Device, null when it has none
	 *
	 * @return array  deviceid => true
	 */
	private static function seenDevices(array $devices): array {
		$enabled = ' AND i.status='.ITEM_STATUS_ACTIVE.' AND h.status='.HOST_STATUS_MONITORED;
		$seen = [];
		$result_set = DBselect(
			'SELECT DISTINCT o.device_id FROM topo_link_state o JOIN topo_lld_row r ON r.topo_lld_rowid=o.row_id JOIN items i ON i.itemid=r.itemid JOIN hosts h ON h.hostid=i.hostid'.
			' WHERE o.outcome<>'.zbx_dbstr('old_snapshot').' AND r.status=0 AND r.disabled=0'.$enabled.' AND '.dbConditionInt('o.device_id', array_keys($devices))
		);

		while ($row = DBfetch($result_set)) {
			$seen[(string) $row['device_id']] = true;
		}

		$hosts = [];

		foreach ($devices as $id => $hostid) {
			if ($hostid !== null && !isset($seen[$id])) {
				$hosts[$hostid][] = (string) $id;
			}
		}

		if (!$hosts) {
			return $seen;
		}

		$select = static fn (string $sql): array => DBfetchArray(DBselect($sql));
		$now = time();
		$result_set = DBselect(
			'SELECT s.hostid,s.itemid,s.clock FROM topo_lld_snapshot s JOIN items i ON i.itemid=s.itemid JOIN hosts h ON h.hostid=i.hostid'.
			' WHERE '.dbConditionInt('s.hostid', array_keys($hosts)).$enabled.' ORDER BY s.clock DESC'
		);

		while ($row = DBfetch($result_set)) {
			$ids = $hosts[$row['hostid']];
			$age = $now - (int) $row['clock'];

			// no rule allows less than the minimum: the rule is read only for an older snapshot
			if (isset($seen[$ids[0]]) || ($age > CTopologyFreshness::AGE_MIN
					&& $age > CTopologyFreshness::allowedAge(CTopologyFreshness::ruleBase($select, (int) $row['itemid']), CTopologyFreshness::FRESH_DEFAULT))) {
				continue;
			}

			foreach ($ids as $id) {
				$seen[$id] = true;
			}
		}

		return $seen;
	}

	/**
	 * The objects of §4.1 of the visible Devices.
	 *
	 * @param array $visible  deviceid => the flags of CTopologyVisibility::devices
	 *
	 * @return array  deviceid => object (with the keys `_addresses`, `_editable` for the filters)
	 */
	public function deviceObjects(array $visible): array {
		if (!$visible) {
			return [];
		}

		$ids = array_keys($visible);
		$super = $this->visibility->isSuper();
		$nodes = [];
		$result_set = DBselect('SELECT d.id,d.attrs,d.created_at,d.represented_by_matched_by,d.represented_by_at FROM topo_nodes d WHERE d.type='.zbx_dbstr('device').' AND '.dbConditionInt('d.id', $ids));

		while ($row = DBfetch($result_set)) {
			$nodes[(string) $row['id']] = $row + ['attrs_decoded' => json_decode((string) $row['attrs'], true) ?: []];
		}

		$keys = [];
		$result_set = DBselect('SELECT device_id,key_ AS k FROM topo_identity_keys WHERE replaced=0 AND '.dbConditionInt('device_id', $ids));

		while ($row = DBfetch($result_set)) {
			$keys[(string) $row['device_id']][] = $row['k'];
		}

		// the natural key of a Device with no key: `port:<reporter hostid>:<port name key>:<name key>` from its scope ports (CTopologyPrototype::deviceNaturalKey)
		$scope = $ports = [];

		foreach ($nodes as $id => $node) {
			if (!isset($keys[$id])) {
				foreach (CTopologyAddress::scopePorts($node['attrs_decoded']) as $port_id) {
					$scope[(string) $port_id][] = $id;
				}
			}
		}

		if ($scope) {
			$result_set = DBselect(
				'SELECT p.id,p.attrs,h.host_ref FROM topo_nodes p JOIN topo_nodes d ON d.id=p.device_id JOIN topo_nodes h ON h.id=d.represented_by_node_id AND h.type='.zbx_dbstr('host').
				' WHERE p.type='.zbx_dbstr('port').' AND '.dbConditionInt('p.id', array_keys($scope))
			);

			while ($row = DBfetch($result_set)) {
				$port_attrs = json_decode((string) $row['attrs'], true) ?: [];

				foreach ($scope[(string) $row['id']] ?? [] as $device_id) {
					$ports[$device_id][] = ['hostid' => (int) $row['host_ref'], 'name' => (string) ($port_attrs['name'] ?? '')];
				}
			}
		}

		// observations: the capabilities of every Device (the class), and the values of a Device whose host the user can't read, from the readable reporters only (§3.12)
		$restricted = [];

		foreach ($visible as $id => $device) {
			if (!$super && !$device['host_readable'] && !$device['manual']) {
				$restricted[$id] = true;
			}
		}

		$observations = $restricted_rows = [];
		$result_set = DBselect(
			'SELECT o.device_id,o.remote_attrs,o.last_seen,i.hostid FROM topo_link_state o JOIN topo_lld_row lr ON lr.topo_lld_rowid=o.row_id JOIN items i ON i.itemid=lr.itemid WHERE '.dbConditionInt('o.device_id', $ids)
		);

		while ($row = DBfetch($result_set)) {
			$observations[(string) $row['device_id']][] = $row;
		}

		if ($restricted) {
			$readable = $this->visibility->readableHosts(array_unique(array_column(array_merge(...array_values($observations ?: [[]])), 'hostid')));

			foreach (array_keys($restricted) as $id) {
				$restricted_rows[$id] = array_values(array_filter($observations[$id] ?? [], static fn (array $row): bool => isset($readable[(string) $row['hostid']])));
			}
		}

		$seen = self::seenDevices(array_map(static fn (array $device): ?string => $device['represented_hostid'] === null ? null : (string) $device['represented_hostid'], $visible));
		$users = $this->visibleUsers($nodes);
		$proxies = $this->visibility->readableProxies(array_filter(array_column($visible, 'represented_proxyid')));
		$result = [];

		foreach ($visible as $id => $device) {
			if (!isset($nodes[$id])) {
				continue;
			}

			$attrs = $nodes[$id]['attrs_decoded'];
			$manual = $device['manual'];
			$values = [
				'sysname' => (string) ($attrs['sysname'] ?? ''), 'chassis_id' => (string) ($attrs['chassis_id'] ?? ''), 'mgmt_ip' => (string) ($attrs['mgmt_ip'] ?? ''),
				'vendor' => (string) ($attrs['vendor'] ?? ''), 'sys_desc' => (string) ($attrs['sys_desc'] ?? ''), 'last_seen' => (int) ($attrs['last_seen'] ?? 0), 'class' => null
			];
			$own_caps = isset($attrs['sys_cap']) && is_string($attrs['sys_cap']) ? [$id => $attrs['sys_cap']] : [];
			$addresses = [];

			if (isset($restricted[$id])) {
				// access spec §3.12: what the user's own reporters heard, nothing of the Device's own report
				$values = ['sysname' => '', 'chassis_id' => '', 'mgmt_ip' => '', 'vendor' => '', 'sys_desc' => '', 'last_seen' => 0, 'class' => null];
				$use = $restricted_rows[$id] ?? [];
				usort($use, static fn (array $a, array $b): int => (int) $b['last_seen'] <=> (int) $a['last_seen']);

				foreach ($use as $row) {
					$remote = json_decode((string) $row['remote_attrs'], true) ?: [];
					$values['sysname'] = $values['sysname'] !== '' ? $values['sysname'] : (string) ($remote['rem_sysname'] ?? '');
					$values['mgmt_ip'] = $values['mgmt_ip'] !== '' ? $values['mgmt_ip'] : (string) ($remote['rem_mgmt_ip'] ?? '');
					$values['chassis_id'] = $values['chassis_id'] !== '' ? $values['chassis_id'] : (string) ($remote['rem_chassis'] ?? '');
					$values['sys_desc'] = $values['sys_desc'] !== '' ? $values['sys_desc'] : (string) ($remote['rem_sys_desc'] ?? '');
					$values['last_seen'] = max($values['last_seen'], (int) $row['last_seen']);

					if (($remote['rem_mgmt_ip'] ?? '') !== '') {
						$addresses[(string) $remote['rem_mgmt_ip']] = true;
					}
				}

				$class = CTopologyDeviceClass::ofObservations(array_map(static fn (array $row): array => ['device_id' => $id, 'remote_attrs' => $row['remote_attrs']], $use));
				$values['class'] = $class[$id]['class'] ?? null;
			}
			else {
				$class = CTopologyDeviceClass::ofObservations(array_map(static fn (array $row): array => ['device_id' => $id, 'remote_attrs' => $row['remote_attrs']], $observations[$id] ?? []), $own_caps);
				$values['class'] = $manual ? (string) ($attrs['device_class'] ?? '') : ($class[$id]['class'] ?? null);

				if ($values['mgmt_ip'] !== '') {
					$addresses[$values['mgmt_ip']] = true;
				}

				foreach ($observations[$id] ?? [] as $row) {
					$remote = json_decode((string) $row['remote_attrs'], true) ?: [];

					if (($remote['rem_mgmt_ip'] ?? '') !== '') {
						$addresses[(string) $remote['rem_mgmt_ip']] = true;
					}
				}
			}

			if (isset($restricted[$id]) && $values['mgmt_ip'] !== '') {
				$addresses[$values['mgmt_ip']] = true;
			}

			$chassis = $values['chassis_id'];
			$is_mac = $chassis !== '' && preg_match('/^[0-9a-fA-F]{2}([:.-]?[0-9a-fA-F]{2}){5}$/', $chassis) === 1;
			$chassis_mac = $is_mac ? implode(':', str_split(strtolower(preg_replace('/[^0-9a-fA-F]/', '', $chassis)), 2)) : '';
			$class_name = $values['class'] === null || $values['class'] === '' ? 'other' : (string) $values['class'];
			$host_visible = $device['host_readable'] && $device['represented_hostid'] !== null;
			$last_seen = (int) $values['last_seen'];
			$natural = $this->naturalKey($keys[$id] ?? [], $attrs, $ports[$id] ?? []);

			$result[$id] = [
				'deviceid' => (string) $id,
				'natural_key' => $natural,
				'name' => CTopologyPrototype::nodeLabel('device', null, $values['sysname'], $chassis, $values['mgmt_ip']),
				'sysname' => $values['sysname'],
				'chassis_id' => $chassis_mac,
				'chassis_text' => $is_mac ? '' : $chassis,
				'mgmt_ip' => $values['mgmt_ip'],
				'vendor' => $values['vendor'],
				'sys_desc' => $values['sys_desc'],
				'device_class' => self::DEVICE_CLASSES[$class_name] ?? '0',
				'source' => $manual ? '1' : '0',
				'hostid' => $host_visible ? (string) $device['represented_hostid'] : '0',
				'proxyid' => $device['represented_proxyid'] !== null && isset($proxies[$device['represented_proxyid']]) ? (string) $device['represented_proxyid'] : '0',      // D51 item 4: by the proxy rights of the user
				'association_type' => $device['represented_hostid'] !== null || $device['represented_proxyid'] !== null
					? (self::ASSOCIATION_TYPES[(string) $nodes[$id]['represented_by_matched_by']] ?? '0') : '0',
				'associated_at' => (string) (int) $nodes[$id]['represented_by_at'],
				'last_seen' => (string) $last_seen,
				'stale' => isset($seen[$id]) || $manual ? '0' : '1',
				'created_at' => (string) (int) $nodes[$id]['created_at'],
				'created_by' => $manual ? $this->userOrZero((string) ($attrs['created_by'] ?? '0'), $users) : '0',
				'updated_by' => $manual ? $this->userOrZero((string) ($attrs['updated_by'] ?? '0'), $users) : '0',
				'updated_at' => $manual ? (string) (int) ($attrs['updated_at'] ?? 0) : '0',
				'_addresses' => array_keys($addresses),
				'_editable' => $device['editable'],
				'_host_visible' => $host_visible
			];
		}

		return $result;
	}

	/**
	 * The natural key of §6.7.8 (the strongest identity key, else the `port:` key), `""` when it names a host that the user can't read, or a proxy or a proxy group (API §7.1: a key that
	 * names such an object is given only to a Super admin or to a user who can read it; the proxies are not checked: only a Super admin gets such a key).
	 */
	private function naturalKey(array $names, array $attrs, array $ports): string {
		$key = CTopologyDecisionRules::naturalKey(array_map('strval', $names), $attrs, $ports);

		return $key === null || $this->keyHidden($key) ? '' : $key;
	}

	/** The identity keys of API §5.1 `selectIdentityKeys` of the Devices: deviceid => [{k, kind, first_seen, replaced}], without the keys that API §7.1 hides. */
	public function deviceKeys(array $device_ids): array {
		$result = [];

		if (!$device_ids) {
			return $result;
		}

		$result_set = DBselect('SELECT device_id,key_ AS k,kind,first_seen,replaced FROM topo_identity_keys WHERE '.dbConditionInt('device_id', array_map('strval', $device_ids)));

		while ($row = DBfetch($result_set)) {
			if (!$this->keyHidden((string) $row['k'])) {
				$result[(string) $row['device_id']][] = $row;
			}
		}

		return $result;
	}

	/** Is the key one that names a host, proxy or proxy group that the user can't read (API §7.1). */
	public function keyHidden(string $key): bool {
		if ($this->visibility->isSuper()) {
			return false;
		}

		// a key that names a proxy or a proxy group (the segment of an identity key, model §6.7.0): given when the user can read it (proxy.get, proxygroup.get; D51 item 4)
		if (preg_match_all('/(?:^|:)(proxy|pg):(\d+)/', $key, $m, PREG_SET_ORDER)) {
			foreach ($m as [, $kind, $id]) {
				$readable = $kind === 'proxy' ? $this->visibility->readableProxies([$id]) : $this->visibility->readableProxyGroups([$id]);

				if (!isset($readable[$id])) {
					return true;
				}
			}
		}

		if (preg_match('/^port:(\d+):/', $key, $m) === 1) {
			return !isset($this->visibility->readableHosts([$m[1]])[$m[1]]);
		}

		return false;
	}

	/** @return array  userid => true for the users of the list that the viewer may see (user.get rules; a Super admin sees all) */
	public function seeUsers(array $userids): array {
		return $this->visibleUsers(array_map(static fn ($id): array => ['attrs_decoded' => ['created_by' => (string) $id]], array_values(array_filter(array_map('strval', $userids), static fn (string $id): bool => $id !== '' && $id !== '0'))));
	}

	/**
	 * Access spec §3.11: the stored name of a user ("kept by", "dismissed by": the run and the actions store the user NAME) as the userid that the viewer may see, "0" for a user that the viewer can't see
	 * (user.get rules) or that does not exist any more.
	 *
	 * @param string[] $names
	 *
	 * @return array  name => userid or "0"
	 */
	public function userIdsByName(array $names): array {
		$names = array_values(array_filter(array_unique(array_map('strval', $names)), static fn (string $name): bool => $name !== ''));
		$result = array_fill_keys($names, '0');

		if (!$names) {
			return $result;
		}

		$ids = [];
		$result_set = DBselect('SELECT userid,username FROM users WHERE '.dbConditionString('username', $names));

		while ($row = DBfetch($result_set)) {
			$ids[(string) $row['username']] = (string) $row['userid'];
		}

		$seen = $this->visibleUsers(array_map(static fn (string $userid): array => ['attrs_decoded' => ['created_by' => $userid]], array_values($ids)));

		foreach ($ids as $name => $userid) {
			$result[$name] = isset($seen[$userid]) ? $userid : '0';
		}

		return $result;
	}

	/** The user ids that the current user may see (access spec §3.11), by the rules of user.get. */
	private function visibleUsers(array $nodes): array {
		$ids = [];

		foreach ($nodes as $node) {
			foreach (['created_by', 'updated_by', 'superseded_user'] as $field) {
				if (($node['attrs_decoded'][$field] ?? '') !== '') {
					$ids[(string) $node['attrs_decoded'][$field]] = true;
				}
			}
		}

		if (!$ids || $this->visibility->isSuper()) {
			return $ids;
		}

		$visible = [];

		foreach (API::User()->get(['output' => ['userid'], 'userids' => array_keys($ids)]) as $user) {
			$visible[(string) $user['userid']] = true;
		}

		return $visible;
	}

	private function userOrZero(string $userid, array $visible_users): string {
		return $userid !== '' && isset($visible_users[$userid]) ? $userid : '0';
	}

	/**
	 * The links of §4.3 that the user sees. A discovered link: both ends visible and a readable reporter confirmed it (access spec §3.4); a manual link: both ends visible.
	 *
	 * @param array|null $link_ids    only these links
	 * @param array|null $device_ids  only the links with an end on these Devices (the other end must be visible too)
	 * @param array|null $port_ids    only the links with an end on these Ports
	 * @param bool       $cause       the cause of the replacement of a superseded link (API §4.3 0.24; access §3.4): false for the inner read of the links that replaced them
	 *
	 * @return array  linkid => object (the keys `_src_port`, `_dst_port` are Port ids; `_src_device`, `_dst_device` the Device ids)
	 */
	public function linkObjects(?array $link_ids = null, ?array $device_ids = null, ?array $port_ids = null, ?array $visible_devices = null, bool $cause = true): array {
		$where = [];

		if ($link_ids !== null) {
			$where[] = dbConditionInt('e.id', array_map('strval', $link_ids));
		}

		if ($device_ids !== null) {
			$ids = array_map('strval', $device_ids);
			$where[] = '('.dbConditionInt('sp.device_id', $ids).' OR '.dbConditionInt('CASE WHEN e.type='.zbx_dbstr('device_link').' THEN e.dst_id ELSE dp.device_id END', $ids).')';
		}

		if ($port_ids !== null) {
			$ids = array_map('strval', $port_ids);
			$where[] = '('.dbConditionInt('e.src_id', $ids).' OR (e.type='.zbx_dbstr('physical_link').' AND '.dbConditionInt('e.dst_id', $ids).'))';
		}

		$rows = [];
		$result_set = DBselect(
			'SELECT e.id,e.type,e.src_id,e.dst_id,e.attrs,e.created_at,sp.device_id AS d1,CASE WHEN e.type='.zbx_dbstr('device_link').' THEN e.dst_id ELSE dp.device_id END AS d2'.
			' FROM topo_edges e JOIN topo_nodes sp ON sp.id=e.src_id LEFT JOIN topo_nodes dp ON dp.id=e.dst_id'.
			' WHERE e.type IN ('.zbx_dbstr('physical_link').','.zbx_dbstr('device_link').')'.($where ? ' AND '.implode(' AND ', $where) : '')
		);

		while ($row = DBfetch($result_set)) {
			if ($row['d1'] !== null && $row['d2'] !== null) {
				$rows[(string) $row['id']] = $row + ['attrs_decoded' => json_decode((string) $row['attrs'], true) ?: []];
			}
		}

		if (!$rows) {
			return [];
		}

		$ends = [];

		foreach ($rows as $row) {
			$ends[(string) $row['d1']] = true;
			$ends[(string) $row['d2']] = true;
		}

		$visible = $visible_devices ?? $this->visibility->devices(count($ends) > 1000 ? null : array_keys($ends));
		$super = $this->visibility->isSuper();
		$readable_reporters = [];

		if (!$super) {
			$reporters = $this->visibility->reportersOf(count($ends) > 1000 ? null : array_keys($ends));
			$all_hosts = [];

			foreach ($reporters as $set) {
				$all_hosts = array_merge($all_hosts, array_keys($set));
			}

			$readable = $this->visibility->readableHosts($all_hosts);

			foreach ($reporters as $id => $set) {
				$readable_reporters[(string) $id] = (bool) array_intersect_key($set, $readable);
			}
		}

		$users = $this->visibleUsers(array_map(static fn (array $row): array => ['attrs_decoded' => $row['attrs_decoded']], $rows));
		$result = [];

		foreach ($rows as $id => $row) {
			$d1 = (string) $row['d1'];
			$d2 = (string) $row['d2'];

			if (!isset($visible[$d1]) || !isset($visible[$d2])) {
				continue;
			}

			$attrs = $row['attrs_decoded'];
			$manual = ($attrs['discovered_via'] ?? '') === 'manual';

			if (!$super && !$manual) {
				$confirmed = (($attrs['last_seen_src'] ?? null) !== null && ($readable_reporters[$d1] ?? false))
					|| (($attrs['last_seen_dst'] ?? null) !== null && ($readable_reporters[$d2] ?? false));

				if (!$confirmed) {
					continue;
				}
			}

			$device_link = $row['type'] === 'device_link';
			$superseded = (int) ($attrs['superseded_at'] ?? 0);
			$last_seen = isset($attrs['last_seen']) ? (int) $attrs['last_seen'] : null;
			$hint = $device_link && is_array($attrs['far_port_hint'] ?? null) ? $attrs['far_port_hint'] : null;
			$result[$id] = [
				'linkid' => (string) $id,
				'type' => $device_link ? '1' : '0',
				'src_portid' => (string) $row['src_id'],
				'dst_portid' => $device_link ? '0' : (string) $row['dst_id'],
				'dst_deviceid' => $d2,
				'src_deviceid' => $d1,
				'discovered_via' => (string) ($attrs['discovered_via'] ?? ''),
				'far_port_reason' => $device_link ? (self::FAR_PORT_REASONS[(string) ($attrs['far_port_reason'] ?? '')] ?? '0') : '0',
				'far_port_hint' => $hint === null ? null : ['port_id' => (string) ($hint['port_id'] ?? ''), 'port_desc' => (string) ($hint['port_desc'] ?? ''), 'port_subtype' => (string) ($hint['port_subtype'] ?? '')],
				'last_seen' => (string) (int) ($attrs['last_seen'] ?? 0),
				'last_seen_src' => (string) (int) ($attrs['last_seen_src'] ?? 0),
				'last_seen_dst' => (string) (int) ($attrs['last_seen_dst'] ?? 0),
				'last_seen_port' => (string) (int) ($attrs['last_seen_port'] ?? 0),
				'superseded_at' => (string) $superseded,
				'stale' => CTopologyPrototype::isLinkStale($last_seen, $superseded > 0 ? $superseded : null, !empty($attrs['faded'])) ? '1' : '0',
				'ports_differ' => $superseded === 0 && is_array($attrs['ports_differ'] ?? null) ? '1' : '0',
				'created_at' => $manual ? (string) (int) ($attrs['created_at'] ?? $row['created_at']) : '0',
				'created_by' => $manual ? $this->userOrZero((string) ($attrs['created_by'] ?? '0'), $users) : '0',
				// API §4.3 0.24 (model §4.2 2.159): the cause of the last replacement; the link and the host by access §3.4 below (fillCause), the user by §3.11
				'superseded_by' => $superseded > 0 ? (string) (int) ($attrs['superseded_by'] ?? 0) : '0',
				'superseded_reporter' => $superseded > 0 ? (string) (int) ($attrs['superseded_reporter'] ?? 0) : '0',
				'superseded_run' => $superseded > 0 ? (string) ($attrs['superseded_run'] ?? '') : '',
				'superseded_userid' => $superseded > 0 ? $this->userOrZero((string) ($attrs['superseded_user'] ?? ''), $users) : '0',
				'contradiction' => '0',
				'_cause' => $superseded > 0 && array_intersect_key($attrs, array_flip(CTopologyReplacement::FIELDS)) !== [],
				'_manual' => $manual,
				'_visible_devices' => [$d1, $d2],
				'_hidden_neighbors' => [],
				'_acknowledgments' => []
			];
		}

		$result = $cause ? $this->fillCause($result) : $result;

		return $this->fillContradictions($result);
	}

	/**
	 * Access spec §3.4 (0.24, D59): of the cause of a replacement the user gets the link that replaced it only when that link is visible by the rules of a link (both ends visible; a discovered
	 * one confirmed by a readable reporter), and the reporter only when the user can read that host (and it still exists); else 0, with no placeholder (§2.4).
	 */
	private function fillCause(array $links): array {
		$by = [];
		$hosts = [];

		foreach ($links as $link) {
			if ($link['superseded_by'] !== '0') {
				$by[$link['superseded_by']] = true;
			}

			if ($link['superseded_reporter'] !== '0') {
				$hosts[$link['superseded_reporter']] = true;
			}
		}

		$visible_by = $by ? $this->linkObjects(array_keys($by), null, null, null, false) : [];
		$readable = [];

		if ($hosts) {
			$result_set = DBselect('SELECT hostid FROM hosts WHERE '.dbConditionInt('hostid', array_keys($hosts)));

			while ($row = DBfetch($result_set)) {
				$readable[(string) $row['hostid']] = true;
			}

			$readable = array_intersect_key($readable, $this->visibility->readableHosts(array_keys($readable)));
		}

		foreach ($links as $id => $link) {
			if (!isset($visible_by[$link['superseded_by']])) {
				$links[$id]['superseded_by'] = '0';
			}

			if (!isset($readable[$link['superseded_reporter']])) {
				$links[$id]['superseded_reporter'] = '0';
			}
		}

		return $links;
	}

	private ?array $contradictions = null;

	/**
	 * Access spec §3.8, model §9.4 and §9.5: the `contradiction` of the manual links (0 none, 1 contradicted, 2 acknowledged), their hidden neighbors and acknowledgments, as the user sees them: a shadow
	 * counts only when every Device that it names (the reporter's Device, the Device it saw, the hidden neighbor) is visible to the user, so a manual link contradicted only by neighbors the user can't
	 * see is a plain manual link, with no badge and no trace (task 166 part 4). The shadows themselves are the prototype's (getContradictions: observations of the reporters the user reads).
	 */
	private function fillContradictions(array $links): array {
		$manual = array_keys(array_filter($links, static fn (array $link): bool => $link['_manual']));

		if (!$manual) {
			return $links;
		}

		$this->contradictions ??= array_column(CTopologyPrototype::getContradictions(), null, 'edge_id');
		$named = [];

		foreach ($manual as $id) {
			$entry = $this->contradictions[(string) $id] ?? null;

			foreach ($entry['shadows'] ?? [] as $shadow) {
				foreach (['local_device_id', 'remote_device_id', 'hidden_device_id'] as $field) {
					if ($shadow[$field] !== null) {
						$named[(string) $shadow[$field]] = true;
					}
				}
			}

			foreach ($entry['acks'] ?? [] as $ack) {
				$named[(string) $ack['device_id']] = true;
			}
		}

		$visible = $named ? $this->visibility->devices(array_keys($named)) : [];
		// the acknowledgments store the user NAME (`by`); the API gives the userid, 0 when the user can't see that user (access spec §3.11)
		$names = [];

		foreach ($manual as $id) {
			foreach ($this->contradictions[(string) $id]['acks'] ?? [] as $ack) {
				if ((string) $ack['by'] !== '') {
					$names[(string) $ack['by']] = true;
				}
			}
		}

		$ids_of = [];

		if ($names) {
			$result_set = DBselect('SELECT userid,username FROM users WHERE '.dbConditionString('username', array_keys($names)));

			while ($row = DBfetch($result_set)) {
				$ids_of[(string) $row['username']] = (string) $row['userid'];
			}
		}

		$users = $this->visibleUsers(array_map(static fn (string $userid): array => ['attrs_decoded' => ['created_by' => $userid]], array_values($ids_of)));

		foreach ($manual as $id) {
			$entry = $this->contradictions[(string) $id] ?? null;

			if ($entry === null) {
				continue;
			}

			$counted = [];

			foreach ($entry['shadows'] as $shadow) {
				$all = array_filter([$shadow['local_device_id'], $shadow['remote_device_id'], $shadow['hidden_device_id']], static fn ($d): bool => $d !== null);

				if (count(array_filter($all, static fn ($d): bool => isset($visible[(string) $d]))) === count($all)) {
					$counted[] = $shadow;
				}
			}

			$links[$id]['_open_shadows'] = array_values(array_map(static fn (array $shadow): string => (string) $shadow['observation_id'], array_filter($counted, static fn (array $shadow): bool => !$shadow['acknowledged'])));
			$links[$id]['contradiction'] = !$counted ? '0' : (array_filter($counted, static fn (array $shadow): bool => !$shadow['acknowledged']) ? '1' : '2');
			$links[$id]['_hidden_neighbors'] = array_values(array_map(static fn (array $shadow): array => ['deviceid' => (string) $shadow['hidden_device_id'],
				'observationid' => (string) $shadow['observation_id'], 'acknowledged' => $shadow['acknowledged'] ? '1' : '0'
			], array_filter($counted, static fn (array $shadow): bool => $shadow['hidden_device_id'] !== null)));

			foreach ($entry['acks'] as $ack) {
				if (isset($visible[(string) $ack['device_id']])) {
					$key = (string) $ack['remote_key'];
					$links[$id]['_acknowledgments'][] = ['deviceid' => (string) $ack['device_id'], 'remote_key' => $this->keyHidden($key) ? '' : $key, 'created_at' => (string) (int) $ack['at'],
						'created_by' => $this->userOrZero($ids_of[(string) $ack['by']] ?? '', $users)
					];
				}
			}
		}

		return $links;
	}

	/**
	 * The Ports of §4.2 of the visible Devices. A Device whose host the user can't read, or that has none (and is not manual), gives only the Ports that are an end of one of the user's visible links,
	 * with `alias` and `description` empty (access spec §3.3, §3.12).
	 *
	 * @param array      $visible       deviceid => flags
	 * @param array      $visible_links linkid => link object (CTopologyReader::linkObjects)
	 * @param array|null $port_ids      only these Ports
	 */
	public function portObjects(array $visible, array $visible_links, ?array $port_ids = null, ?array $device_ids = null): array {
		if (!$visible) {
			return [];
		}

		$ids = $device_ids === null ? array_keys($visible) : array_values(array_intersect(array_keys($visible), array_map('strval', $device_ids)));

		if (!$ids) {
			return [];
		}

		$link_ports = [];

		foreach ($visible_links as $link) {
			$link_ports[$link['src_portid']] = true;

			if ($link['dst_portid'] !== '0') {
				$link_ports[$link['dst_portid']] = true;
			}
		}

		$active_ports = [];

		foreach ($visible_links as $link) {
			if ($link['superseded_at'] === '0') {
				$active_ports[$link['src_portid']] = true;

				if ($link['dst_portid'] !== '0') {
					$active_ports[$link['dst_portid']] = true;
				}
			}
		}

		$where = $port_ids === null ? '' : ' AND '.dbConditionInt('p.id', array_map('strval', $port_ids));
		$result = [];
		$in_sql = count($ids) > 1000 ? '1=1' : dbConditionInt('p.device_id', $ids);      // a long list of ids is a query that the frontend keeps in memory: filtered here instead
		$wanted = count($ids) > 1000 ? array_flip($ids) : null;
		$result_set = DBselect('SELECT p.id,p.device_id,p.lag_id,p.attrs FROM topo_nodes p WHERE p.type='.zbx_dbstr('port').' AND '.$in_sql.$where);

		while ($row = DBfetch($result_set)) {
			$device_id = (string) $row['device_id'];
			$id = (string) $row['id'];

			if ($wanted !== null && !isset($wanted[$device_id])) {
				continue;
			}

			$device = $visible[$device_id];
			$restricted = !$this->visibility->isSuper() && !$device['host_readable'] && !$device['manual'];

			if ($restricted && !isset($link_ports[$id])) {
				continue;
			}

			$attrs = json_decode((string) $row['attrs'], true) ?: [];
			$manual = ($attrs['source'] ?? null) === 'manual';
			$pseudo = !empty($attrs['pseudo']);
			$status = static fn ($value): string => is_numeric($value) ? (string) (int) $value : (self::STATUSES[(string) $value] ?? '0');
			$binding = null;

			// 2.180 (D128): a pseudo port has a binding too; its index is `bind_if_index`, never its own `if_index`
			$bound_key = $manual ? 'if_index' : ($pseudo ? 'bind_if_index' : null);

			if ($bound_key !== null && (isset($attrs[$bound_key]) || ($attrs['interface_name'] ?? '') !== '')) {
				$binding = ['if_index' => isset($attrs[$bound_key]) ? (string) (int) $attrs[$bound_key] : '0', 'name' => (string) ($attrs['interface_name'] ?? ''), 'missing' => false];
			}

			$result[$id] = [
				'portid' => $id,
				'deviceid' => $device_id,
				'name' => (string) ($attrs['name'] ?? ''),
				'description' => $restricted ? '' : (string) ($attrs['description'] ?? ''),
				'alias' => $restricted ? '' : (string) ($attrs['alias'] ?? ''),
				'if_index' => $manual ? '0' : (string) (int) ($attrs['if_index'] ?? 0),
				'if_type' => self::PORT_TYPES[(string) ($attrs['if_type'] ?? 'physical')] ?? '0',
				'lag_portid' => '0',
				'mac' => (string) ($attrs['mac'] ?? ''),
				'speed' => (string) ($attrs['speed'] ?? '0'),
				'admin_status' => $status($attrs['admin_status'] ?? 0),
				'oper_status' => $status($attrs['oper_status'] ?? 0),
				'source' => $manual ? '2' : ($pseudo ? '1' : '0'),
				'learned_mac_count' => '0',
				'binding' => $binding,
				'has_link' => isset($active_ports[$id]) ? '1' : '0'
			];
		}

		return $result;
	}
}
