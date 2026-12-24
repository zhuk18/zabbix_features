<?php declare(strict_types = 0);
/*
** Zabbix topology: the get methods of the Device, the Port and the link (task 165, plan D18 stage 3 part 1; API spec §5.1 to §5.3).
**/

/**
 * The three get methods that every other read depends on. They read `topo_*` through CTopologyVisibility and CTopologyReader and write nothing. The selects that need the reads of row "144c"
 * fail with "Not implemented.": `selectAddresses`, `selectDuplicateCandidates`, `selectDismissed` and the parameter `with_duplicates` of the Device; `selectItems`, `selectLoad`,
 * `selectInterfaces` of the Port; `selectSeverity`, `selectLoad`, `selectAcknowledgments` and the parameter `contradicted` of the link; the link field `contradiction`.
 * An id that the user can't read gives an empty answer, the same as an id that does not exist (API §7.1).
 */
class CTopologyGets {

	/** @throws APIException */
	private static function fail(int $code, string $message): void {
		throw new APIException($code, $message);
	}


	public const DEVICE_FIELDS = ['deviceid', 'natural_key', 'name', 'sysname', 'chassis_id', 'chassis_text', 'mgmt_ip', 'vendor', 'sys_desc', 'device_class', 'source', 'hostid', 'proxyid', 'association_type',
		'associated_at', 'last_seen', 'stale', 'created_at', 'created_by', 'updated_by', 'updated_at'
	];
	public const DEVICE_TEXT = ['natural_key', 'name', 'sysname', 'chassis_id', 'chassis_text', 'mgmt_ip', 'vendor', 'sys_desc', 'device_class', 'source', 'hostid', 'proxyid', 'association_type', 'stale', 'deviceid'];
	public const PORT_FIELDS = ['portid', 'deviceid', 'name', 'description', 'alias', 'if_index', 'if_type', 'lag_portid', 'mac', 'speed', 'admin_status', 'oper_status', 'source', 'learned_mac_count',
		'binding', 'has_link'
	];
	public const PORT_TEXT = ['name', 'description', 'alias', 'mac', 'speed', 'portid', 'deviceid'];
	public const LINK_FIELDS = ['linkid', 'type', 'src_portid', 'dst_portid', 'dst_deviceid', 'src_deviceid', 'discovered_via', 'far_port_reason', 'far_port_hint', 'last_seen', 'last_seen_src',
		'last_seen_dst', 'last_seen_port', 'superseded_at', 'superseded_by', 'superseded_reporter', 'superseded_run', 'superseded_userid', 'stale', 'contradiction', 'ports_differ', 'created_at',
		'created_by'
	];
	public const OBSERVATION_FIELDS = ['observationid', 'hostid', 'unit', 'itemid', 'local_port_ref', 'local_portid', 'remote_key', 'remote', 'source', 'outcome', 'deviceid', 'linkid', 'link_precision',
		'far_port_reason', 'precision_lower', 'first_seen', 'last_seen'
	];
	public const OBSERVATION_TEXT = ['observationid', 'hostid', 'itemid', 'local_port_ref', 'local_portid', 'remote_key', 'source', 'outcome', 'deviceid', 'linkid'];
	public const OBSERVATION_OUTCOMES = ['applied' => '0', 'device_only' => '1', 'shadowed' => '2', 'conflict' => '3', 'ambiguous' => '4', 'local_port_unresolved' => '5', 'old_snapshot' => '6', 'port_limit' => '7', 'duplicate_claim' => '8'];
	public const SNAPSHOT_FIELDS = ['itemid', 'hostid', 'unit', 'sources', 'clock', 'rows_valid', 'state', 'allowed_age', 'ignored_clock', 'ignored_reason', 'rows_total',
		'rows_received'];
	public const SNAPSHOT_STATES = ['fresh' => '0', 'old' => '1', 'not_used' => '2', 'none' => '3'];
	public const DECISION_FIELDS = ['decisionid', 'kind', 'key_a', 'key_b', 'keys_b', 'hostid', 'proxyid', 'created_at', 'created_by'];
	public const DECISION_KINDS = ['merge' => '0', 'not_same' => '1', 'accept_chassis' => '2', 'associate' => '3', 'no_host' => '4'];
	public const LINK_TEXT = ['discovered_via', 'linkid', 'src_portid', 'dst_portid', 'src_deviceid', 'dst_deviceid', 'type'];

	private static function notImplemented(): void {
		self::fail(ZBX_API_ERROR_PARAMETERS, _('Not implemented.'));
	}

	/** @return array|null  the ids of an id parameter as strings, null when it is not given */
	private static function ids(array $options, string $name): ?array {
		if (!array_key_exists($name, $options) || $options[$name] === null) {
			return null;
		}

		$value = (array) $options[$name];

		foreach ($value as $id) {
			if (!is_scalar($id) || !ctype_digit((string) $id)) {
				self::fail(ZBX_API_ERROR_PARAMETERS, _s('Invalid parameter "%1$s": %2$s.', '/'.$name, _('a number is expected')));
			}
		}

		return array_values(array_unique(array_map('strval', $value)));
	}

	/** The intersection of the candidate id lists (null = no restriction yet). */
	private static function intersect(?array $current, array $new): array {
		return $current === null ? $new : array_values(array_intersect($current, $new));
	}

	private static function column(string $sql, string $column): array {
		$ids = [];
		$result_set = DBselect($sql);

		while ($row = DBfetch($result_set)) {
			$ids[] = (string) $row[$column];
		}

		return array_values(array_unique($ids));
	}

	/** A select parameter: 'count', 'extend' or a list of fields. @return array [mode, fields] */
	private static function select($value, array $fields, string $name): array {
		if ($value === null || $value === false) {
			return ['none', []];
		}

		if ($value === 'count') {
			return ['count', []];
		}

		if ($value === 'extend' || $value === true) {
			return ['extend', $fields];
		}

		if (!is_array($value)) {
			self::fail(ZBX_API_ERROR_PARAMETERS, _s('Invalid parameter "%1$s": %2$s.', '/'.$name, _('an array is expected')));
		}

		foreach ($value as $field) {
			if (!in_array($field, $fields, true)) {
				self::fail(ZBX_API_ERROR_PARAMETERS, _s('Invalid parameter "%1$s": value must be one of %2$s.', '/'.$name, implode(', ', $fields)));
			}
		}

		return ['fields', $value];
	}

	private static function pick(array $object, array $fields): array {
		$out = [];

		foreach ($fields as $field) {
			$out[$field] = $object[$field];
		}

		return $out;
	}

	private static function attach(array $objects, string $mode, array $fields): array|string {
		if ($mode === 'count') {
			return (string) count($objects);
		}

		return array_map(static fn (array $object): array => self::pick($object, $fields), array_values($objects));
	}

	// --- topologydevice.get ---------------------------------------------------------------------------------------------------------------------------------------------------------

	public static function devices(array $user_data, array $options) {
		$options = CTopologyGetOptions::validate($options, ['deviceids', 'hostids', 'proxyids', 'groupids', 'portids', 'natural_keys', 'neighborsof', 'with_duplicates', 'selectPorts', 'selectLinks',
			'selectIdentityKeys', 'selectAddresses', 'selectDuplicateCandidates', 'selectDismissed'
		], 'topologydevice.get');

		$reader = new CTopologyReader(new CTopologyVisibility($user_data));
		$visibility = $reader->visibility();
		$ids = self::ids($options, 'deviceids');

		if (($portids = self::ids($options, 'portids')) !== null) {
			$ids = self::intersect($ids, $portids ? self::column('SELECT device_id FROM topo_nodes WHERE type='.zbx_dbstr('port').' AND '.dbConditionInt('id', $portids), 'device_id') : []);
		}

		foreach (['hostids' => 'host_ref', 'proxyids' => 'proxy_ref'] as $name => $column) {
			if (($list = self::ids($options, $name)) !== null) {
				$ids = self::intersect($ids, $list ? self::column('SELECT d.id FROM topo_nodes d JOIN topo_nodes h ON h.id=d.represented_by_node_id WHERE d.type='.zbx_dbstr('device').
					' AND '.dbConditionInt('h.'.$column, $list), 'id') : []);
			}
		}

		if (($neighbors_of = self::ids($options, 'neighborsof')) !== null) {
			$near = [];

			foreach ($reader->linkObjects(null, $neighbors_of) as $link) {
				foreach ($link['_visible_devices'] as $end) {
					if (!in_array($end, $neighbors_of, true)) {
						$near[$end] = true;
					}
				}
			}

			$ids = self::intersect($ids, array_keys($near));
		}

		if ($ids !== null && !$ids) {
			return CTopologyGetOptions::flag($options['countOutput']) ? '0' : [];
		}

		$visible = $reader->visibleDevices($ids);

		if (($groupids = self::ids($options, 'groupids')) !== null) {
			// the Devices whose evidence hosts include a host of these groups (access spec §3.2); a user counts only the hosts that the user can read
			$hosts = $groupids ? self::column('SELECT DISTINCT hostid FROM hosts_groups WHERE '.dbConditionInt('groupid', $groupids), 'hostid') : [];
			$readable = $visibility->readableHosts($hosts);
			$evidence = $visibility->evidence(array_keys($visible));
			$visible = array_filter($visible, static fn (array $device, $id): bool => (bool) array_intersect_key($evidence[(string) $id] ?? [], $readable), ARRAY_FILTER_USE_BOTH);
		}

		// in chunks: the objects of 14 000 Devices with their observations do not fit in the memory of a frontend request (128 MB); the rows that stay are small
		$rows = [];

		foreach (array_chunk($visible, 1500, true) as $chunk) {
			foreach ($reader->deviceObjects($chunk) as $id => $row) {
				if (CTopologyGetOptions::flag($options['editable']) && !$row['_editable']) {
					continue;
				}

				$rows[$id] = $row;
			}
		}

		if (($natural_keys = $options['natural_keys'] ?? null) !== null) {
			$natural_keys = array_map('strval', (array) $natural_keys);
			$rows = array_filter($rows, static fn (array $row): bool => $row['natural_key'] !== '' && in_array($row['natural_key'], $natural_keys, true));
		}

		$full_rows = $rows;
		$select_addresses = self::select($options['selectAddresses'] ?? null, ['address', 'family', 'management', 'link_local', 'not_reported_now', 'sources'], 'selectAddresses');
		$select_duplicates = self::select($options['selectDuplicateCandidates'] ?? null, ['deviceid', 'reason', 'key', 'value'], 'selectDuplicateCandidates');
		$select_dismissed = self::select($options['selectDismissed'] ?? null, ['deviceid', 'created_at', 'created_by'], 'selectDismissed');
		$with_duplicates = CTopologyGetOptions::flag($options['with_duplicates'] ?? false);
		$dups = [];

		if ($with_duplicates || $select_duplicates[0] !== 'none' || $select_dismissed[0] !== 'none') {
			// the pairs of two visible Devices only (access spec §3.9)
			$dups = CTopologyExtras::duplicates($reader, array_keys($rows));
		}

		if ($with_duplicates) {
			$rows = array_filter($rows, static fn (array $row, $id): bool => (bool) ($dups[(string) $id]['candidates'] ?? []), ARRAY_FILTER_USE_BOTH);
			$full_rows = $rows;
		}

		$select_ports = self::select($options['selectPorts'] ?? null, self::PORT_FIELDS, 'selectPorts');
		$select_links = self::select($options['selectLinks'] ?? null, self::LINK_FIELDS, 'selectLinks');
		$select_keys = self::select($options['selectIdentityKeys'] ?? null, ['key', 'kind', 'first_seen', 'replaced'], 'selectIdentityKeys');
		$rows = CTopologyGetOptions::apply($rows, array_merge($options, ['preservekeys' => true]), self::DEVICE_FIELDS, [], self::DEVICE_TEXT, 'deviceid');

		if (is_string($rows)) {
			return $rows;
		}

		$result = [];
		$keys_of = $select_keys[0] !== 'none' ? $reader->deviceKeys(array_keys($rows)) : [];
		$addresses_of = $select_addresses[0] !== 'none' ? CTopologyExtras::addresses($reader, array_intersect_key($full_rows, $rows)) : [];

		if ($rows && ($select_ports[0] !== 'none' || $select_links[0] !== 'none')) {
			// the visible Devices are known: no second derivation of the evidence, and no list of 14 000 ids in the query
			$links = $reader->linkObjects(null, count($rows) > 1000 ? null : array_keys($rows), null, $ids === null && $groupids === null && $neighbors_of === null ? $visible : null);
			$ports = $select_ports[0] === 'none' ? [] : $reader->portObjects(array_intersect_key($visible, $rows), $links);
		}

		$ports_of = $links_of = [];      // grouped once: a filter of all the Ports for each Device is quadratic

		foreach ($ports ?? [] as $port) {
			$ports_of[$port['deviceid']][] = $port;
		}

		foreach ($links ?? [] as $link) {
			foreach (array_unique($link['_visible_devices']) as $end) {
				$links_of[$end][] = $link;
			}
		}

		foreach ($rows as $id => $object) {
			if ($select_ports[0] !== 'none') {
				$object['ports'] = self::attach($ports_of[(string) $id] ?? [], $select_ports[0], $select_ports[1]);
			}

			if ($select_links[0] !== 'none') {
				$object['links'] = self::attach($links_of[(string) $id] ?? [], $select_links[0], $select_links[1]);
			}

			if ($select_addresses[0] !== 'none') {
				$object['addresses'] = self::attach($addresses_of[(string) $id] ?? [], $select_addresses[0], $select_addresses[1]);
			}

			if ($select_duplicates[0] !== 'none') {
				$object['duplicatecandidates'] = self::attach($dups[(string) $id]['candidates'] ?? [], $select_duplicates[0], $select_duplicates[1]);
			}

			if ($select_dismissed[0] !== 'none') {
				$object['dismissed'] = self::attach($dups[(string) $id]['dismissed'] ?? [], $select_dismissed[0], $select_dismissed[1]);
			}

			if ($select_keys[0] !== 'none') {
				$shown = [];

				foreach ($keys_of[(string) $id] ?? [] as $key) {
					$shown[] = ['key' => (string) $key['k'], 'kind' => (string) $key['kind'], 'first_seen' => (string) (int) $key['first_seen'], 'replaced' => (string) (int) $key['replaced']];
				}

				$object['identitykeys'] = $select_keys[0] === 'count' ? (string) count($shown) : array_map(static fn (array $k): array => self::pick($k, $select_keys[1]), $shown);
			}

			$result[$id] = $object;
		}

		return CTopologyGetOptions::flag($options['preservekeys']) ? $result : array_values($result);
	}

	// --- topologyport.get -----------------------------------------------------------------------------------------------------------------------------------------------------------

	public static function ports(array $user_data, array $options) {
		$options = CTopologyGetOptions::validate($options, ['portids', 'deviceids', 'hostids', 'linkids', 'if_indexes', 'with_links', 'selectDevice', 'selectLink', 'selectItems', 'selectLoad',
			'selectInterfaces'
		], 'topologyport.get');

		$reader = new CTopologyReader(new CTopologyVisibility($user_data));
		$portids = self::ids($options, 'portids');
		$deviceids = self::ids($options, 'deviceids');

		if ($portids !== null) {
			$deviceids = self::intersect($deviceids, $portids ? self::column('SELECT device_id FROM topo_nodes WHERE type='.zbx_dbstr('port').' AND '.dbConditionInt('id', $portids), 'device_id') : []);
		}

		if (($hostids = self::ids($options, 'hostids')) !== null) {
			$deviceids = self::intersect($deviceids, $hostids ? self::column('SELECT d.id FROM topo_nodes d JOIN topo_nodes h ON h.id=d.represented_by_node_id WHERE d.type='.zbx_dbstr('device').
				' AND '.dbConditionInt('h.host_ref', $hostids), 'id') : []);
		}

		if (($linkids = self::ids($options, 'linkids')) !== null) {
			$ends = [];

			foreach ($linkids ? $reader->linkObjects($linkids) : [] as $link) {
				$ends[$link['src_portid']] = true;

				if ($link['dst_portid'] !== '0') {
					$ends[$link['dst_portid']] = true;
				}
			}

			$portids = self::intersect($portids, array_keys($ends));
			$deviceids = self::intersect($deviceids, $portids ? self::column('SELECT device_id FROM topo_nodes WHERE type='.zbx_dbstr('port').' AND '.dbConditionInt('id', $portids), 'device_id') : []);
		}

		if (($deviceids !== null && !$deviceids) || ($portids !== null && !$portids)) {
			return CTopologyGetOptions::flag($options['countOutput']) ? '0' : [];
		}

		$visible = $reader->visibleDevices($deviceids);
		$links = $reader->linkObjects(null, $deviceids === null ? null : array_keys($visible), null);
		$rows = $reader->portObjects($visible, $links, $portids, $deviceids);

		if (CTopologyGetOptions::flag($options['editable'])) {
			$rows = array_filter($rows, static fn (array $row): bool => $visible[$row['deviceid']]['editable']);
		}

		if (($if_indexes = self::ids($options, 'if_indexes')) !== null) {
			$rows = array_filter($rows, static fn (array $row): bool => in_array($row['if_index'], $if_indexes, true));
		}

		if (CTopologyGetOptions::flag($options['with_links'] ?? false)) {
			$rows = array_filter($rows, static fn (array $row): bool => $row['has_link'] === '1');
		}

		$full_ports = $rows;
		$want_items = ($options['selectItems'] ?? null) !== null && $options['selectItems'] !== false;
		$want_load = ($options['selectLoad'] ?? null) !== null && $options['selectLoad'] !== false;
		$want_interfaces = ($options['selectInterfaces'] ?? null) !== null && $options['selectInterfaces'] !== false;
		$select_device = self::select($options['selectDevice'] ?? null, self::DEVICE_FIELDS, 'selectDevice');
		$select_link = self::select($options['selectLink'] ?? null, self::LINK_FIELDS, 'selectLink');
		$rows = CTopologyGetOptions::apply($rows, array_merge($options, ['preservekeys' => true]), self::PORT_FIELDS, [], self::PORT_TEXT, 'portid');

		if (is_string($rows)) {
			return $rows;
		}

		$devices = $select_device[0] !== 'none' ? $reader->deviceObjects(array_intersect_key($visible, array_flip(array_unique(array_column($reader->portObjects($visible, $links, array_keys($rows)), 'deviceid'))))) : [];
		$all_ports = $select_device[0] !== 'none' || $select_link[0] !== 'none' ? $reader->portObjects($visible, $links, array_keys($rows)) : [];
		$more = $want_items || $want_load || $want_interfaces ? CTopologyExtras::portReads($reader, array_intersect_key($full_ports, $rows), $visible, $want_items, $want_load, $want_interfaces) : [];
		$result = [];
		$link_of_port = [];      // the active link of each Port, indexed once

		if ($select_link[0] !== 'none') {
			foreach ($links as $link) {
				if ($link['superseded_at'] === '0') {
					$link_of_port[$link['src_portid']] ??= $link;
					$link_of_port[$link['dst_portid']] ??= $link;
				}
			}
		}

		foreach ($rows as $id => $object) {
			$device_id = $all_ports[(string) $id]['deviceid'] ?? null;

			if ($select_device[0] !== 'none') {
				$object['device'] = $device_id !== null && isset($devices[$device_id]) ? self::pick($devices[$device_id], $select_device[0] === 'count' ? ['deviceid'] : $select_device[1]) : null;
			}

			if ($select_link[0] !== 'none') {
				$linked = $link_of_port[(string) $id] ?? null;
				$object['link'] = $linked === null ? null : self::pick($linked, $select_link[0] === 'count' ? ['linkid'] : $select_link[1]);
			}

			if ($want_items) {
				$object['items'] = $more[(string) $id]['items'] ?? [];
				$object['items_reason'] = $object['items'] ? '' : (string) ($more[(string) $id]['reason'] ?? 'no_items');
			}

			if ($want_load) {
				$object['load'] = $more[(string) $id]['load'] ?? null;
			}

			if ($want_interfaces) {
				$object['interfaces'] = $more[(string) $id]['interfaces'] ?? null;
			}

			$result[$id] = $object;
		}

		return CTopologyGetOptions::flag($options['preservekeys']) ? $result : array_values($result);
	}

	// --- topologylink.get -----------------------------------------------------------------------------------------------------------------------------------------------------------

	public static function links(array $user_data, array $options) {
		$options = CTopologyGetOptions::validate($options, ['linkids', 'deviceids', 'portids', 'hostids', 'types', 'manual', 'discovered', 'active', 'contradicted', 'selectPorts', 'selectDevices',
			'selectSeverity', 'selectLoad', 'selectAcknowledgments', 'selectHiddenNeighbors', 'selectReplacedBy'
		], 'topologylink.get');

		$reader = new CTopologyReader(new CTopologyVisibility($user_data));
		$deviceids = self::ids($options, 'deviceids');

		if (($hostids = self::ids($options, 'hostids')) !== null) {
			$deviceids = self::intersect($deviceids, $hostids ? self::column('SELECT d.id FROM topo_nodes d JOIN topo_nodes h ON h.id=d.represented_by_node_id WHERE d.type='.zbx_dbstr('device').
				' AND '.dbConditionInt('h.host_ref', $hostids), 'id') : []);
		}

		$linkids = self::ids($options, 'linkids');
		$portids = self::ids($options, 'portids');

		if (($linkids !== null && !$linkids) || ($deviceids !== null && !$deviceids) || ($portids !== null && !$portids)) {
			return CTopologyGetOptions::flag($options['countOutput']) ? '0' : [];
		}

		$rows = $reader->linkObjects($linkids, $deviceids, $portids);

		if (($types = self::ids($options, 'types')) !== null) {
			$rows = array_filter($rows, static fn (array $row): bool => in_array($row['type'], $types, true));
		}

		if (CTopologyGetOptions::flag($options['manual'] ?? false)) {
			$rows = array_filter($rows, static fn (array $row): bool => $row['_manual']);
		}

		if (CTopologyGetOptions::flag($options['discovered'] ?? false)) {
			$rows = array_filter($rows, static fn (array $row): bool => !$row['_manual']);
		}

		if (CTopologyGetOptions::flag($options['active'] ?? false)) {
			$rows = array_filter($rows, static fn (array $row): bool => $row['superseded_at'] === '0');
		}

		if (CTopologyGetOptions::flag($options['editable'])) {
			$visible_all = $reader->visibleDevices(null);
			$rows = array_filter($rows, static fn (array $row): bool => $row['_manual'] || true);
			$rows = array_filter($rows, static fn (array $row): bool => ($visible_all[$row['src_deviceid']]['editable'] ?? false) && ($visible_all[$row['dst_deviceid']]['editable'] ?? false));
		}

		if (CTopologyGetOptions::flag($options['contradicted'] ?? false)) {
			// the manual links that the user sees contradicted: a shadow counts only when every Device that it names is visible (access spec §3.8)
			$rows = array_filter($rows, static fn (array $row): bool => $row['contradiction'] === '1');
		}

		$full_rows = $rows;
		$select_ports = self::select($options['selectPorts'] ?? null, self::PORT_FIELDS, 'selectPorts');
		$select_devices = self::select($options['selectDevices'] ?? null, self::DEVICE_FIELDS, 'selectDevices');
		$select_acks = self::select($options['selectAcknowledgments'] ?? null, ['deviceid', 'remote_key', 'created_at', 'created_by'], 'selectAcknowledgments');
		$select_hidden = self::select($options['selectHiddenNeighbors'] ?? null, ['deviceid', 'observationid', 'acknowledged'], 'selectHiddenNeighbors');
		$select_replaced = self::select($options['selectReplacedBy'] ?? null, self::LINK_FIELDS, 'selectReplacedBy');
		$want_severity = ($options['selectSeverity'] ?? null) !== null && $options['selectSeverity'] !== false;
		$select_load = self::select($options['selectLoad'] ?? null, ['bits_in', 'bits_out', 'speed', 'utilization'], 'selectLoad');
		$rows = CTopologyGetOptions::apply($rows, array_merge($options, ['preservekeys' => true]), self::LINK_FIELDS, [], self::LINK_TEXT, 'linkid');

		if (is_string($rows)) {
			return $rows;
		}

		$ends = array_intersect_key($full_rows, $rows);
		$device_objects = $port_objects = $port_reads = [];
		$replaced_by = [];

		if ($rows && ($select_ports[0] !== 'none' || $select_devices[0] !== 'none' || $want_severity || $select_load[0] !== 'none')) {
			$device_ids = array_unique(array_merge(...array_map(static fn (array $link): array => $link['_visible_devices'], $ends)));
			$visible = $reader->visibleDevices($device_ids);
			$device_objects = $select_devices[0] !== 'none' ? $reader->deviceObjects($visible) : [];
			$port_objects = $reader->portObjects($visible, $ends);

			if ($want_severity || $select_load[0] !== 'none') {
				// only the end Ports of the links of the answer: not every Port of their Devices (803 Ports took 13 s on R1, the 192 end Ports 0.13 s)
				$end_ports = [];

				foreach ($ends as $link) {
					$end_ports[$link['src_portid']] = true;
					$end_ports[$link['dst_portid']] = true;
				}

				$port_reads = CTopologyExtras::portReads($reader, array_intersect_key($port_objects, $end_ports), $visible, true, $select_load[0] !== 'none', false);
			}
		}

		$severity = [];

		if ($want_severity) {
			$by_link = [];

			foreach ($ends as $id => $link) {
				$by_link[(string) $id] = [];

				foreach ([$link['src_portid'], $link['dst_portid']] as $port_id) {
					foreach ($port_reads[$port_id]['items'] ?? [] as $item) {
						$by_link[(string) $id][] = $item['itemid'];
					}
				}
			}

			$severity = CTopologyPrototype::getMaxActiveSeverityByItemIds(array_filter($by_link));
		}

		if ($select_replaced[0] !== 'none') {
			// API §4.3 0.24: the link of `superseded_by` (already 0 when the user can't see it, access spec §3.4); a link superseded before the cause was written (model 2.159) has none: then the
			// active link on the same local Port that took the place of the superseded one, when the user sees it, as before
			$by_ids = array_filter(array_column($ends, 'superseded_by'), static fn (string $id): bool => $id !== '0');
			$by_links = $by_ids ? $reader->linkObjects(array_values(array_unique($by_ids))) : [];

			foreach ($ends as $id => $link) {
				if ($link['_cause'] && isset($by_links[$link['superseded_by']])) {
					$replaced_by[(string) $id] = $by_links[$link['superseded_by']];
				}
			}

			$port_ids = [];

			foreach ($ends as $link) {
				if ($link['superseded_at'] !== '0' && !$link['_cause']) {
					$port_ids[$link['src_portid']] = true;

					if ($link['dst_portid'] !== '0') {
						$port_ids[$link['dst_portid']] = true;
					}
				}
			}

			$active = $port_ids ? array_filter($reader->linkObjects(null, null, array_keys($port_ids)), static fn (array $link): bool => $link['superseded_at'] === '0') : [];

			foreach ($ends as $id => $link) {
				if ($link['superseded_at'] === '0' || $link['_cause']) {
					continue;
				}

				foreach ($active as $candidate) {
					if ($candidate['src_portid'] === $link['src_portid'] || $candidate['dst_portid'] === $link['src_portid']
							|| ($link['dst_portid'] !== '0' && ($candidate['src_portid'] === $link['dst_portid'] || $candidate['dst_portid'] === $link['dst_portid']))) {
						$replaced_by[(string) $id] = $candidate;
						break;
					}
				}
			}
		}

		$result = [];

		foreach ($rows as $id => $object) {
			$full = $ends[(string) $id] ?? null;

			if ($select_ports[0] !== 'none' && $full !== null) {
				$src = $port_objects[$full['src_portid']] ?? null;
				$dst = $full['dst_portid'] !== '0' ? ($port_objects[$full['dst_portid']] ?? null) : null;
				$object['ports'] = $select_ports[0] === 'count' ? (string) (($src !== null ? 1 : 0) + ($dst !== null ? 1 : 0))
					: ['src' => $src === null ? null : self::pick($src, $select_ports[1]), 'dst' => $dst === null ? null : self::pick($dst, $select_ports[1])];
			}

			if ($select_devices[0] !== 'none' && $full !== null) {
				$src = $device_objects[$full['src_deviceid']] ?? null;
				$dst = $device_objects[$full['dst_deviceid']] ?? null;
				$object['devices'] = $select_devices[0] === 'count' ? (string) (($src !== null ? 1 : 0) + ($dst !== null ? 1 : 0))
					: ['src' => $src === null ? null : self::pick($src, $select_devices[1]), 'dst' => $dst === null ? null : self::pick($dst, $select_devices[1])];
			}

			if ($want_severity && $full !== null) {
				// -1: no item of the link is visible (API §5.3); null: items are visible and no problem is active
				$has_items = (bool) ($port_reads[$full['src_portid']]['items'] ?? []) || (bool) ($port_reads[$full['dst_portid']]['items'] ?? []);
				$object['severity'] = !$has_items ? '-1' : (isset($severity[(string) $id]) ? (string) $severity[(string) $id] : null);
			}

			if ($select_load[0] !== 'none' && $full !== null) {
				$side = static fn (string $port_id): ?array => $port_id === '0' || !isset($port_reads[$port_id]['load']) ? null
					: ($select_load[0] === 'count' ? ['bits_in' => $port_reads[$port_id]['load']['bits_in']] : self::pick($port_reads[$port_id]['load'], $select_load[1]));
				$object['load'] = ['src' => $side($full['src_portid']), 'dst' => $side($full['dst_portid'])];
			}

			if ($select_acks[0] !== 'none' && $full !== null) {
				$object['acknowledgments'] = self::attach($full['_acknowledgments'], $select_acks[0], $select_acks[1]);
			}

			if ($select_hidden[0] !== 'none' && $full !== null) {
				$object['hiddenneighbors'] = self::attach($full['_hidden_neighbors'], $select_hidden[0], $select_hidden[1]);
			}

			if ($select_replaced[0] !== 'none' && $full !== null) {
				$object['replacedby'] = isset($replaced_by[(string) $id]) ? self::pick($replaced_by[(string) $id], $select_replaced[0] === 'count' ? ['linkid'] : $select_replaced[1]) : null;
			}

			$result[$id] = $object;
		}

		return CTopologyGetOptions::flag($options['preservekeys']) ? $result : array_values($result);
	}
	// --- topologyobservation.get ----------------------------------------------------------------------------------------------------------------------------------------------------

	public static function observations(array $user_data, array $options) {
		$options = CTopologyGetOptions::validate($options, ['observationids', 'hostids', 'itemids', 'deviceids', 'linkids', 'portids', 'outcomes', 'contradicted', 'precision', 'selectDevice', 'selectLink',
			'selectLocalPort'
		], 'topologyobservation.get');
		$reader = new CTopologyReader(new CTopologyVisibility($user_data));
		$visibility = $reader->visibility();
		$where = [];

		foreach (['observationids' => 'o.row_id', 'hostids' => 'i.hostid', 'itemids' => 'lr.itemid', 'deviceids' => 'o.device_id', 'portids' => 'o.local_port_id'] as $name => $column) {
			if (($list = self::ids($options, $name)) !== null) {
				if (!$list) {
					return CTopologyGetOptions::flag($options['countOutput']) ? '0' : [];
				}

				$where[] = dbConditionInt($column, $list);
			}
		}

		if (($linkids = self::ids($options, 'linkids')) !== null) {
			$where[] = $linkids ? dbConditionInt('o.edge_id', $linkids) : '1=0';
		}

		if (($outcomes = self::ids($options, 'outcomes')) !== null) {
			$names = array_keys(array_filter(self::OBSERVATION_OUTCOMES, static fn (string $number): bool => in_array($number, $outcomes, true)));
			$where[] = $names ? dbConditionString('o.outcome', $names) : '1=0';
		}

		if (CTopologyGetOptions::flag($options['contradicted'] ?? false)) {
			$where[] = 'o.outcome='.zbx_dbstr('shadowed');
		}

		if (($precision = $options['precision'] ?? null) !== null) {
			$where[] = dbConditionString('o.link_precision', array_map(static fn ($p): string => (string) $p === '1' ? 'port' : 'device', (array) $precision));
		}

		// only the observations of a rule that still has a usable snapshot (model §7.3 read side), of a reporter that the user can read
		$rows = [];
		$result_set = DBselect(
			'SELECT o.row_id AS id,lr.itemid,o.local_port_id,o.local_port_ref,o.remote_key,o.remote_attrs,o.outcome,o.edge_id,o.device_id,o.link_precision,o.far_port_reason,o.precision_lower,o.first_seen,o.last_seen,'.
				'i.hostid,port.device_id AS local_device'.
			' FROM topo_link_state o'.
			' JOIN topo_lld_row lr ON lr.topo_lld_rowid=o.row_id'.
			' JOIN items i ON i.itemid=lr.itemid AND i.status='.ITEM_STATUS_ACTIVE.
			' JOIN topo_lld_snapshot snapshot ON snapshot.itemid=lr.itemid AND '.CTopologyRunRow::RULE_IS_TOPOLOGY.
			' JOIN hosts h ON h.hostid=i.hostid AND h.status='.HOST_STATUS_MONITORED.
			' LEFT JOIN topo_nodes port ON port.id=o.local_port_id'.
			' WHERE '.$visibility->readableHostSql('i.hostid').($where ? ' AND '.implode(' AND ', $where) : '').' ORDER BY o.row_id'
		);

		while ($row = DBfetch($result_set, false)) {
			$rows[(string) $row['id']] = $row;
		}

		// the rows name a reporter (read), the reporter's Port and Device, the Device that the claim resolved to and the link of the verdict: every one must be visible (access spec §3.8, §3.10)
		$visible = [];
		$links = [];

		if (!$visibility->isSuper() && $rows) {
			$device_ids = [];
			$edge_ids = [];

			foreach ($rows as $row) {
				foreach (['local_device', 'device_id'] as $field) {
					if ($row[$field] !== null) {
						$device_ids[(string) $row[$field]] = true;
					}
				}

				if ($row['edge_id'] !== null) {
					$edge_ids[(string) $row['edge_id']] = true;
				}
			}

			$visible = $reader->visibleDevices(count($device_ids) > 1000 ? null : array_keys($device_ids));
			$links = $edge_ids ? $reader->linkObjects(count($edge_ids) > 1000 ? null : array_keys($edge_ids), null, null, $visible) : [];
		}

		$open_shadows = [];

		if (CTopologyGetOptions::flag($options['contradicted'] ?? false)) {
			foreach ($reader->linkObjects(null) as $link) {
				foreach ($link['_open_shadows'] ?? [] as $observation_id) {
					$open_shadows[(string) $observation_id] = true;
				}
			}
		}

		$objects = [];

		foreach ($rows as $id => $row) {
			if (!$visibility->isSuper()) {
				if (($row['local_device'] !== null && !isset($visible[(string) $row['local_device']])) || ($row['device_id'] !== null && !isset($visible[(string) $row['device_id']]))
						|| ($row['edge_id'] !== null && !isset($links[(string) $row['edge_id']]))) {
					continue;
				}
			}

			if (CTopologyGetOptions::flag($options['contradicted'] ?? false) && !isset($open_shadows[(string) $id])) {
				continue;
			}

			$remote = json_decode((string) $row['remote_attrs'], true) ?: [];
			$addresses = [];

			foreach (is_string($remote['rem_man_addrs'] ?? null) ? CTopologyAddress::decodeEntries($remote['rem_man_addrs']) : [] as $entry) {
				$addresses[] = (string) $entry['address'];
			}

			if (is_string($remote['rem_mgmt_ip'] ?? null) && $remote['rem_mgmt_ip'] !== '' && !in_array($remote['rem_mgmt_ip'], $addresses, true)) {
				$addresses[] = (string) $remote['rem_mgmt_ip'];
			}

			$key = (string) $row['remote_key'];
			$objects[(string) $id] = [
				'observationid' => (string) $id, 'hostid' => (string) $row['hostid'], 'unit' => '', 'itemid' => (string) $row['itemid'], 'local_port_ref' => (string) $row['local_port_ref'],
				'local_portid' => $row['local_port_id'] === null ? '0' : (string) $row['local_port_id'], 'remote_key' => $reader->keyHidden($key) ? '' : $key,
				'remote' => ['chassis_id' => (string) ($remote['rem_chassis'] ?? ''), 'chassis_subtype' => (string) ($remote['rem_chassis_type'] ?? ''), 'port_id' => (string) ($remote['rem_port'] ?? ''),
					'port_subtype' => (string) ($remote['rem_port_type'] ?? ''), 'port_desc' => (string) ($remote['rem_port_desc'] ?? ''), 'sysname' => (string) ($remote['rem_sysname'] ?? ''),
					'sysdesc' => (string) ($remote['rem_sysdesc'] ?? ''), 'mgmt_addresses' => $addresses, 'capabilities' => CTopologyDeviceClass::bitsOf(is_string($remote['rem_sys_cap'] ?? null) ? $remote['rem_sys_cap'] : null)
				],
				'source' => (string) ($remote['source'] ?? ''), 'outcome' => self::OBSERVATION_OUTCOMES[(string) $row['outcome']] ?? '0',
				'deviceid' => $row['device_id'] === null ? '0' : (string) $row['device_id'], 'linkid' => $row['edge_id'] === null ? '0' : (string) $row['edge_id'],
				'link_precision' => $row['link_precision'] === 'port' ? '1' : ($row['link_precision'] === 'device' ? '2' : '0'),
				'far_port_reason' => ['port_unmatched' => '1', 'port_shared_id' => '2', 'lag_ambiguous' => '3', 'lldp_cdp_ports_differ' => '4', 'manual' => '5', 'fdb_mac_only' => '6', 'port_not_advertised' => '7'][(string) $row['far_port_reason']] ?? '0',
				'precision_lower' => (string) (int) $row['precision_lower'], 'first_seen' => (string) (int) $row['first_seen'], 'last_seen' => (string) (int) $row['last_seen'],
				'_device' => $row['device_id'] === null ? null : (string) $row['device_id'], '_link' => $row['edge_id'] === null ? null : (string) $row['edge_id'], '_port' => $row['local_port_id'] === null ? null : (string) $row['local_port_id']
			];
		}

		if (CTopologyGetOptions::flag($options['editable'])) {
			$objects = [];      // observations are evidence, not objects that a user changes (API §7.2)
		}

		$full = $objects;
		$select_device = self::select($options['selectDevice'] ?? null, self::DEVICE_FIELDS, 'selectDevice');
		$select_link = self::select($options['selectLink'] ?? null, self::LINK_FIELDS, 'selectLink');
		$select_port = self::select($options['selectLocalPort'] ?? null, self::PORT_FIELDS, 'selectLocalPort');
		$objects = CTopologyGetOptions::apply($objects, array_merge($options, ['preservekeys' => true]), self::OBSERVATION_FIELDS, [], self::OBSERVATION_TEXT, 'observationid');

		if (is_string($objects)) {
			return $objects;
		}

		$dev_objects = $link_objects = $port_objects = [];

		if ($objects && $select_device[0] !== 'none') {
			$ids = array_filter(array_unique(array_column(array_intersect_key($full, $objects), '_device')));
			$vis = $ids ? $reader->visibleDevices($ids) : [];
			$dev_objects = $reader->deviceObjects($vis);
		}

		if ($objects && $select_link[0] !== 'none') {
			$ids = array_filter(array_unique(array_column(array_intersect_key($full, $objects), '_link')));
			$link_objects = $ids ? $reader->linkObjects($ids) : [];
		}

		if ($objects && $select_port[0] !== 'none') {
			$port_ids = array_filter(array_unique(array_column(array_intersect_key($full, $objects), '_port')));
			$dev_of = $port_ids ? self::column('SELECT device_id FROM topo_nodes WHERE type='.zbx_dbstr('port').' AND '.dbConditionInt('id', $port_ids), 'device_id') : [];
			$vis = $dev_of ? $reader->visibleDevices($dev_of) : [];
			$port_objects = $reader->portObjects($vis, $reader->linkObjects(null, array_keys($vis), null, $vis), $port_ids);
		}

		$result = [];

		foreach ($objects as $id => $object) {
			if ($select_device[0] !== 'none') {
				$d = $dev_objects[(string) ($full[(string) $id]['_device'] ?? '')] ?? null;
				$object['device'] = $d === null ? null : self::pick($d, $select_device[0] === 'count' ? ['deviceid'] : $select_device[1]);
			}

			if ($select_link[0] !== 'none') {
				$l = $link_objects[(string) ($full[(string) $id]['_link'] ?? '')] ?? null;
				$object['link'] = $l === null ? null : self::pick($l, $select_link[0] === 'count' ? ['linkid'] : $select_link[1]);
			}

			if ($select_port[0] !== 'none') {
				$pt = $port_objects[(string) ($full[(string) $id]['_port'] ?? '')] ?? null;
				$object['localport'] = $pt === null ? null : self::pick($pt, $select_port[0] === 'count' ? ['portid'] : $select_port[1]);
			}

			$result[$id] = $object;
		}

		return CTopologyGetOptions::flag($options['preservekeys']) ? $result : array_values($result);
	}

	// --- topologysnapshot.get (Super admin: ACCESS_RULES) ---------------------------------------------------------------------------------------------------------------------------

	public static function snapshots(array $user_data, array $options) {
		$options = CTopologyGetOptions::validate($options, ['itemids', 'hostids', 'states', 'topology_types', 'selectRows', 'limitSelects'], 'topologysnapshot.get');
		$select_rows = self::selectRows($options['selectRows'] ?? null);
		$limit_selects = self::limitSelects($options['limitSelects'] ?? null);
		$hostids = self::ids($options, 'hostids');
		$rows = [];
		$sections = [];
		$page = 1;

		do {
			$answer = CTopologyPrototype::getSnapshots(null, $hostids, $page, 1000);

			foreach ($answer['snapshots'] as $snapshot) {
				$rows[(string) $snapshot['itemid']] = [
					'itemid' => (string) $snapshot['itemid'], 'hostid' => (string) $snapshot['hostid'], 'unit' => '',
					// API 0.35 §4.5 (D121): the result of the native step per source (model §5.4 topo_lld_source), empty for a rule without the step
					'sources' => array_map(static fn(array $source): array => ['source' => $source['source'], 'mib_state' => (string) $source['mib_state'],
						'rows_dropped' => (string) $source['rows_dropped']], $snapshot['sources']),
					'clock' => $snapshot['clock'] === null ? '0' : (string) $snapshot['clock'], 'rows_valid' => $snapshot['rows_valid'] === null ? '0' : (string) $snapshot['rows_valid'],
					'state' => self::SNAPSHOT_STATES[(string) $snapshot['state']] ?? '3', 'allowed_age' => (string) (int) $snapshot['allowed_age'],
					'ignored_clock' => $snapshot['ignored_clock'] === null ? '0' : (string) $snapshot['ignored_clock'], 'ignored_reason' => (string) ($snapshot['ignored_reason'] ?? ''),
					// API 0.22 §4.5 (D56): the result of the collection, as model §5.4 (0 without a snapshot)
					'rows_total' => (string) (int) $snapshot['rows_total'], 'rows_received' => (string) (int) $snapshot['rows_received']
				];
				$sections[(string) $snapshot['itemid']] = array_map('strval', $snapshot['sections']);
			}

			$page++;
		} while ($answer['total'] > ($page - 1) * 1000);

		if (($itemids = self::ids($options, 'itemids')) !== null) {
			$rows = array_filter($rows, static fn (array $row): bool => in_array($row['itemid'], $itemids, true));
		}

		if (($states = self::ids($options, 'states')) !== null) {
			$rows = array_filter($rows, static fn (array $row): bool => in_array($row['state'], $states, true));
		}

		if (($types = self::ids($options, 'topology_types')) !== null) {
			// a rule with one of the named sections (API §5.5: the types of the rules' prototypes)
			$rows = array_filter($rows, static fn (array $row): bool => (bool) array_intersect($sections[$row['itemid']], $types));
		}

		$rows = CTopologyGetOptions::apply($rows, array_merge($options, ['preservekeys' => true]), self::SNAPSHOT_FIELDS, [], ['itemid', 'hostid', 'state'], 'itemid');

		if (is_string($rows)) {
			return $rows;
		}

		if ($select_rows !== 'none' && $rows) {
			// API 0.25 §5.5 (D62): the rows as stored (model §5.4: topo_lld_row since task 213, the field names of §5.3, the stored order), read only for the snapshots of the answer; a rule without a
			// snapshot, or a snapshot with no rows, gives []. The values are text from the network: the client escapes them (FR-C V-8)
			$stored = CTopologyRows::ofItems(array_keys($rows));      // task 213: the current rows of the rule (topo_lld_row), in the order LLD stores them in

			foreach ($rows as $itemid => $object) {
				$snapshot_rows = $stored[(string) $itemid] ?? [];
				$rows[$itemid]['rows'] = $select_rows === 'count'
					? (string) count($snapshot_rows)
					: ($limit_selects === null ? $snapshot_rows : array_slice($snapshot_rows, 0, $limit_selects));
			}
		}

		return CTopologyGetOptions::flag($options['preservekeys']) ? $rows : array_values($rows);
	}

	/** `selectRows` of topologysnapshot.get (API §5.5): the rows have no fixed fields, so "extend" (or true) and "count" only. */
	private static function selectRows($value): string {
		if ($value === null || $value === false) {
			return 'none';
		}

		if ($value === 'extend' || $value === true) {
			return 'extend';
		}

		if ($value === 'count') {
			return 'count';
		}

		self::fail(ZBX_API_ERROR_PARAMETERS, _s('Invalid parameter "%1$s": %2$s.', '/selectRows', _('value must be one of "extend", "count"')));
	}

	/** `limitSelects` (API §5.5, as the other subselects of the Zabbix API): the number of rows of each snapshot, a positive integer. */
	private static function limitSelects($value): ?int {
		if ($value === null) {
			return null;
		}

		if ((is_int($value) || (is_string($value) && ctype_digit($value))) && (int) $value > 0) {
			return (int) $value;
		}

		self::fail(ZBX_API_ERROR_PARAMETERS, _s('Invalid parameter "%1$s": %2$s.', '/limitSelects', _('an integer greater than 0 is expected')));
	}

	// --- topologyrun.get ------------------------------------------------------------------------------------------------------------------------------------------------------------

	/** The run object (API §4.6), not a list (API §5.6); `selectSummary` (the summary of model §6.11) for a Super admin only (access spec §3.10). */
	public static function run(array $user_data, array $options, ?ITopologyExecutor $executor = null): array {
		$executor ??= new CTopologyCliExecutor();
		$options = array_merge(['output' => 'extend', 'selectSummary' => null], $options);

		foreach (array_keys($options) as $name) {
			if (!in_array($name, ['output', 'selectSummary'], true)) {
				self::fail(ZBX_API_ERROR_PARAMETERS, _s('Invalid parameter "%1$s": unexpected parameter "%2$s".', '/', $name));
			}
		}

		$fields = ['status', 'requested_at', 'started_at', 'finished_at', 'requested_by', 'started_by', 'requested_reason', 'started_reason', 'executor_missing', 'error', 'automatic_runs_stopped', 'crash'];
		$run = $executor->getRun();      // the run row through the executor (task 168)
		$visibility = new CTopologyVisibility($user_data);
		$names = array_values(array_filter([(string) $run['requested_by']], static fn (string $n): bool => $n !== '' && $n !== 'Zabbix server'));
		$ids = [];

		if ($names) {
			$result_set = DBselect('SELECT userid,username FROM users WHERE '.dbConditionString('username', $names));

			while ($u = DBfetch($result_set)) {
				$ids[(string) $u['username']] = (string) $u['userid'];
			}
		}

		$seen = $visibility->isSuper() ? array_flip($ids) : [];

		if (!$visibility->isSuper() && $ids) {
			foreach (API::User()->get(['output' => ['userid'], 'userids' => array_values($ids)]) as $u) {
				$seen[(string) $u['userid']] = true;
			}
		}

		$user_id = static fn (string $name): string => $name !== '' && isset($ids[$name]) && ($visibility->isSuper() || isset($seen[$ids[$name]])) ? $ids[$name] : '0';
		$run_status = ['idle' => '0', 'requested' => '1', 'running' => '2', 'done' => '3', 'done with warnings' => '3', 'error' => '4', 'failed' => '4', 'interrupted' => '5'][(string) $run['status']] ?? '0';
		$object = [
			'status' => $run_status, 'requested_at' => (string) $run['requested_at'], 'started_at' => (string) $run['started_at'], 'finished_at' => (string) $run['finished_at'],
			'requested_by' => $run['requested_reason'] === 'user' && $run['requested_at'] > 0 ? $user_id((string) $run['requested_by']) : '0',
			'started_by' => $run['started_reason'] === 'user' ? '1' : '0',
			'requested_reason' => (string) $run['requested_reason'], 'started_reason' => (string) $run['started_reason'], 'executor_missing' => $run['executor_missing'] ? '1' : '0',
			'error' => (string) $run['error'], 'automatic_runs_stopped' => (string) $run['automatic_runs_stopped']
		];
		if (null !== $run['crash']) {
			$object['crash'] = $run['crash'];
		}

		if (!$visibility->isSuper()) {
			$object = self::hideCrashReporter($object, $visibility);
		}

		if (is_array($options['output'])) {
			foreach ($options['output'] as $field) {
				if (!in_array($field, $fields, true)) {
					self::fail(ZBX_API_ERROR_PARAMETERS, _s('Invalid parameter "%1$s": value must be one of %2$s.', '/output', implode(', ', $fields)));
				}
			}

			$object = self::pick($object, $options['output']);
		}

		if ($options['selectSummary'] !== null && $options['selectSummary'] !== false) {
			if (!$visibility->isSuper()) {
				self::fail(ZBX_API_ERROR_PERMISSIONS, _('No permissions to referred object or it does not exist!'));
			}

			$object['summary'] = $run['summary'];
		}

		return $object;
	}

	/**
	 * D111 item 5 (access §3.10, API §4.6, topology-12 §7.1 item 5): after a crash the reporter host and the rules of the mark are for a user who can read that host. Another user gets the stage only, with
	 * no host name, no host id and no placeholder for them. A crash in a global step names no host and does not change. An error that names a reporter and has no mark to check is hidden too.
	 */
	private static function hideCrashReporter(array $object, CTopologyVisibility $visibility): array {
		$mark = $object['crash']['mark'] ?? null;
		$hostid = is_array($mark) ? (string) ($mark['hostid'] ?? '') : '';
		$prefix = 'The run stopped in or after reporter ';
		$names_reporter = strncmp((string) ($object['error'] ?? ''), $prefix, strlen($prefix)) == 0;

		if ($hostid === '' && !$names_reporter) {
			return $object;
		}

		if ($hostid !== '' && array_key_exists($hostid, $visibility->readableHosts([$hostid]))) {
			return $object;
		}

		$stage = is_array($mark) ? (string) ($mark['stage'] ?? '') : '';

		if ($names_reporter) {
			$object['error'] = 'The run stopped in or after a reporter step'.($stage === '' ? '' : ', '.$stage);
		}

		if (array_key_exists('crash', $object)) {
			$object['crash'] = ['mark' => $stage === '' ? null : ['stage' => $stage]];
		}

		return $object;
	}

	// --- topologydecision.get -------------------------------------------------------------------------------------------------------------------------------------------------------

	/** The reasons of a row of topo_crawl_target (model §6.12 "Targets of the crawl"), in the order of the table, and `target` */
	public const CRAWL_REASONS = ['target', 'has_host', 'no_host', 'duplicate', 'no_address', 'not_routable', 'outside', 'in_use', 'other'];

	/**
	 * topologycrawl.get (API §5.9, model §6.12): the rows of topo_crawl_target of the rules that the user may read (drule.get decides, it gives nothing to a user below Admin) and of the Devices that
	 * the user may see (access §3.2). `countOutput` counts only those rows; with `groupCount` it gives one row {reason, rowscount} for each reason that has a row.
	 *
	 * @return array|string
	 */
	public static function crawl(array $user_data, array $options) {
		$options = CTopologyGetOptions::validate($options, ['druleids', 'deviceids', 'reasons', 'groupCount'], 'topologycrawl.get');

		if (!is_array($options['output']) && $options['output'] !== 'extend') {
			self::fail(ZBX_API_ERROR_PARAMETERS, _s('Invalid parameter "%1$s": %2$s.', '/output', _('an array is expected')));
		}

		$fields = ['druleid', 'deviceid', 'address', 'reason', 'clock'];

		foreach ((array) ($options['output'] === 'extend' ? [] : $options['output']) as $field) {
			if (!in_array($field, $fields, true)) {
				self::fail(ZBX_API_ERROR_PARAMETERS, _s('Invalid parameter "%1$s": value must be one of %2$s.', '/output', implode(', ', $fields)));
			}
		}

		$where = [];

		foreach (['druleids' => 'druleid', 'deviceids' => 'deviceid'] as $name => $column) {
			if (($list = self::ids($options, $name)) !== null) {
				$where[] = $list ? dbConditionInt($column, $list) : '1=0';
			}
		}

		if (($reasons = $options['reasons'] ?? null) !== null) {
			$reasons = array_map('strval', (array) $reasons);

			if (array_diff($reasons, self::CRAWL_REASONS)) {
				self::fail(ZBX_API_ERROR_PARAMETERS, _s('Invalid parameter "%1$s": value must be one of %2$s.', '/reasons', implode(', ', self::CRAWL_REASONS)));
			}

			$where[] = $reasons ? dbConditionString('reason', $reasons) : '1=0';
		}

		$count = CTopologyGetOptions::flag($options['countOutput']);
		$group = CTopologyGetOptions::flag($options['groupCount'] ?? false);
		$rows = [];
		$rules = [];
		$visible = null;
		$reader = new CTopologyReader(new CTopologyVisibility($user_data));
		$sql = 'SELECT druleid,deviceid,address,reason,clock FROM topo_crawl_target'.($where ? ' WHERE '.implode(' AND ', $where) : '').' ORDER BY druleid,deviceid';
		$result_set = DBselect($sql);

		while ($row = DBfetch($result_set, false)) {
			$rows[] = $row;
			$rules[(string) $row['druleid']] = true;
		}

		if (!$rows) {
			return $count && !$group ? '0' : [];
		}

		$readable = [];

		foreach (API::DRule()->get(['output' => ['druleid'], 'druleids' => array_keys($rules), 'preservekeys' => true]) as $id => $rule) {
			$readable[(string) $id] = true;
		}

		$rows = array_values(array_filter($rows, static fn (array $row): bool => isset($readable[(string) $row['druleid']])));
		$visible = [];

		foreach (array_chunk(array_values(array_unique(array_column($rows, 'deviceid'))), 1500) as $chunk) {
			$visible += $reader->visibleDevices($chunk);
		}

		$rows = array_values(array_filter($rows, static fn (array $row): bool => isset($visible[(string) $row['deviceid']])));

		if ($count) {
			if (!$group) {
				return (string) count($rows);
			}

			$counts = [];

			foreach ($rows as $row) {
				$counts[$row['reason']] = ($counts[$row['reason']] ?? 0) + 1;
			}

			return array_map(static fn (string $reason): array => ['reason' => $reason, 'rowscount' => (string) $counts[$reason]],
				array_values(array_filter(self::CRAWL_REASONS, static fn (string $reason): bool => isset($counts[$reason])))
			);
		}

		if ($options['limit'] !== null) {
			$rows = array_slice($rows, 0, max(0, (int) $options['limit']));
		}

		$output = $options['output'] === 'extend' ? $fields : $options['output'];

		return array_map(static function (array $row) use ($output): array {
			$object = ['druleid' => (string) $row['druleid'], 'deviceid' => (string) $row['deviceid'], 'address' => $row['address'] === null ? '' : (string) $row['address'], 'reason' => (string) $row['reason'],
				'clock' => (string) (int) $row['clock']
			];

			return array_intersect_key($object, array_flip($output));
		}, $rows);
	}

	/**
	 * API §5.7. A record is visible when every Device that its keys find now is visible; a record that finds no Device is for a Super admin only (no trace of a Device the user can't see). The keys
	 * find a Device through `topo_identity_keys` (a `port:` natural key, which is no identity key, finds none here). No $tableName: the table is not in include/schema.inc.php and the read is SQL.
	 */
	public static function decisions(array $user_data, array $options) {
		$options = CTopologyGetOptions::validate($options, ['decisionids', 'kinds', 'deviceids', 'hostids', 'proxyids'], 'topologydecision.get');
		$reader = new CTopologyReader(new CTopologyVisibility($user_data));
		$visibility = $reader->visibility();
		$where = [];

		foreach (['decisionids' => 'decisionid', 'hostids' => 'hostid', 'proxyids' => 'proxyid'] as $name => $column) {
			if (($list = self::ids($options, $name)) !== null) {
				$where[] = $list ? dbConditionInt($column, $list) : '1=0';
			}
		}

		if (($kinds = self::ids($options, 'kinds')) !== null) {
			$names = array_keys(array_filter(self::DECISION_KINDS, static fn (string $number): bool => in_array($number, $kinds, true)));
			$where[] = $names ? dbConditionString('kind', $names) : '1=0';
		}

		$records = [];
		$result_set = DBselect('SELECT decisionid,kind,key_a,key_b,hostid,proxyid,keys_b,created_at,created_by FROM topo_decision'.($where ? ' WHERE '.implode(' AND ', $where) : '').' ORDER BY decisionid');

		while ($row = DBfetch($result_set, false)) {
			$records[(string) $row['decisionid']] = $row;
		}

		// the Devices that the keys find now: the rule of the run (IngestDecisions::devicesOf, model §6.7.8), see devicesOfKeys()
		$found = self::devicesOfKeys($records);

		$device_ids = [];

		foreach ($found as $set) {
			$device_ids += $set;
		}

		$visible = $visibility->isSuper() || !$device_ids ? [] : $reader->visibleDevices(count($device_ids) > 1000 ? null : array_keys($device_ids));
		$deviceids = self::ids($options, 'deviceids');
		$creators = $reader->seeUsers(array_filter(array_column($records, 'created_by'), static fn ($id): bool => $id !== null));
		$objects = [];

		foreach ($records as $id => $row) {
			$record_keys = array_values(array_filter(array_merge([(string) $row['key_a'], (string) ($row['key_b'] ?? '')], json_decode((string) ($row['keys_b'] ?? ''), true) ?: []), static fn (string $k): bool => $k !== ''));
			$devices = [];

			foreach ($record_keys as $key) {
				$devices += $found[$key] ?? [];
			}

			if (!$visibility->isSuper()) {
				if (!$devices || array_diff_key($devices, $visible)) {
					continue;
				}
			}

			if ($deviceids !== null && !array_intersect($deviceids, array_keys($devices))) {
				continue;
			}

			$hide = static fn (string $key): string => $reader->keyHidden($key) ? '' : $key;
			$creator = $row['created_by'] === null ? '0' : (isset($creators[(string) $row['created_by']]) ? (string) $row['created_by'] : '0');      // access spec §3.11
			$keys_b = array_values(array_filter(array_map($hide, json_decode((string) ($row['keys_b'] ?? ''), true) ?: []), static fn (string $k): bool => $k !== ''));
			$objects[(string) $id] = ['decisionid' => (string) $id, 'kind' => self::DECISION_KINDS[(string) $row['kind']] ?? '0', 'key_a' => $hide((string) $row['key_a']),
				'key_b' => $hide((string) ($row['key_b'] ?? '')), 'keys_b' => $keys_b, 'hostid' => $row['hostid'] === null ? '0' : (string) $row['hostid'],
				'proxyid' => $row['proxyid'] === null ? '0' : (string) $row['proxyid'], 'created_at' => (string) (int) $row['created_at'], 'created_by' => $creator
			];
		}

		$objects = CTopologyGetOptions::apply($objects, array_merge($options, ['preservekeys' => true]), self::DECISION_FIELDS, [], ['decisionid', 'kind', 'key_a', 'key_b', 'hostid', 'proxyid'], 'decisionid');

		return is_string($objects) ? $objects : (CTopologyGetOptions::flag($options['preservekeys']) ? $objects : array_values($objects));
	}
	/**
	 * The Devices that the keys of the records find now, as the run finds them (`IngestDecisions::devicesOf`, model §6.7.8 "Effect in each run"):
	 *  - a `port:<hostid>:<port name key>:<name key>` key finds the Devices with no identity key at all whose scope Port is a Port of that reporter with that port name key and whose own name key is
	 *    the name key (2.126, §6.7.1);
	 *  - any other key finds the Devices that hold it (`topo_identity_keys`, a key that is not replaced) and the holders of the other named keys of its merge class (the `alias` of the run); a
	 *    `manual:<uuid>` key is such a key: createDevice stores it in `topo_identity_keys` with the kind `manual` (CTopologyPrototype.php:3960).
	 * Why not the code of the run: IngestDecisions works on the PDO connection and the structures that a run loads (IngestRun, IngestKeys data); the frontend has the Zabbix database layer and no
	 * run. The rule is the same; the check lab/api_stage3b_check.py and lab/api_stage3b_equal.py compare with what the run lists ("not applied", "ambiguous").
	 *
	 * @param array $records  decisionid => row of topo_decision
	 *
	 * @return array  key => [deviceid => true]
	 */
	public static function devicesOfKeys(array $records): array {      // public for the test that compares it with the run (test_decision_key_rule.php)
		$record_keys = [];

		foreach ($records as $row) {
			foreach (array_merge([(string) $row['key_a'], (string) ($row['key_b'] ?? '')], json_decode((string) ($row['keys_b'] ?? ''), true) ?: []) as $key) {
				if ($key !== '') {
					$record_keys[$key] = true;
				}
			}
		}

		if (!$record_keys) {
			return [];
		}

		// the merge classes are of ALL the records (a key finds the holders of the other keys of its class)
		$all = [];
		$result_set = DBselect('SELECT decisionid,kind,key_a,key_b,hostid,proxyid,keys_b,created_at,created_by FROM topo_decision ORDER BY decisionid');

		while ($row = DBfetch($result_set, false)) {
			$all[] = $row;
		}

		$classes = CTopologyDecisionRules::mergeClasses($all);
		$alias = [];

		foreach ($classes['keys'] as $keys) {
			$named = array_values(array_filter($keys, static fn (string $key): bool => !CTopologyDecisionRules::isPortKey($key)));

			if (count($named) < 2) {
				continue;
			}

			foreach ($named as $key) {
				$alias[$key] = array_values(array_diff($named, [$key]));
			}
		}

		$needed = [];

		foreach (array_keys($record_keys) as $key) {
			if (!CTopologyDecisionRules::isPortKey($key)) {
				$needed[$key] = true;

				foreach ($alias[$key] ?? [] as $other) {
					$needed[$other] = true;
				}
			}
		}

		$holders = [];

		foreach (array_chunk(array_keys($needed), 500) as $chunk) {
			$result_set = DBselect('SELECT device_id,key_ AS k FROM topo_identity_keys WHERE replaced=0 AND '.dbConditionString('key_', array_map('strval', $chunk)));

			while ($row = DBfetch($result_set)) {
				$holders[(string) $row['k']][(string) $row['device_id']] = true;
			}
		}

		$port_keyed = [];

		if (array_filter(array_keys($record_keys), static fn (string $key): bool => CTopologyDecisionRules::isPortKey($key))) {
			$port_keyed = self::portKeyedDevices();
		}

		$found = [];

		foreach (array_keys($record_keys) as $key) {
			if (CTopologyDecisionRules::isPortKey($key)) {
				foreach ($port_keyed[$key] ?? [] as $id) {
					$found[$key][(string) $id] = true;
				}

				continue;
			}

			$found[$key] = $holders[$key] ?? [];

			foreach ($alias[$key] ?? [] as $other) {
				$found[$key] += $holders[$other] ?? [];
			}
		}

		return $found;
	}

	/** The Devices with no identity key by their natural key `port:<reporter hostid>:<port name key>:<name key>` (every scope Port of a Device is a name of it): key => [deviceid, ...]. */
	private static function portKeyedDevices(): array {
		$ports = [];
		$result_set = DBselect('SELECT p.id,p.attrs,h.host_ref FROM topo_nodes p JOIN topo_nodes d ON d.id=p.device_id JOIN topo_nodes h ON h.id=d.represented_by_node_id AND h.type='.zbx_dbstr('host').
			' WHERE p.type='.zbx_dbstr('port')
		);

		while ($row = DBfetch($result_set)) {
			$ports[(string) $row['id']] = ['hostid' => (int) $row['host_ref'], 'name' => (string) ((json_decode((string) $row['attrs'], true) ?: [])['name'] ?? '')];
		}

		$keyed = [];
		$result_set = DBselect('SELECT d.id,d.attrs FROM topo_nodes d WHERE d.type='.zbx_dbstr('device').' AND NOT EXISTS (SELECT NULL FROM topo_identity_keys k WHERE k.device_id=d.id)');

		while ($row = DBfetch($result_set)) {
			$attrs = json_decode((string) $row['attrs'], true) ?: [];
			$name_key = CTopologyAddress::nameKey((string) ($attrs['sysname'] ?? ''));

			if ($name_key === '') {
				continue;
			}

			foreach (CTopologyAddress::scopePorts($attrs) as $port_id) {
				if (isset($ports[(string) $port_id]) && ($port_key = CTopologyAddress::nameKey($ports[(string) $port_id]['name'])) !== '') {
					$keyed['port:'.$ports[(string) $port_id]['hostid'].':'.$port_key.':'.$name_key][] = (string) $row['id'];
				}
			}
		}

		return $keyed;
	}
}
