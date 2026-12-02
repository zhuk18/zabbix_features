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


	public const DEVICE_FIELDS = ['deviceid', 'natural_key', 'name', 'sysname', 'chassis_id', 'chassis_text', 'mgmt_ip', 'vendor', 'device_class', 'source', 'hostid', 'proxyid', 'association_type',
		'associated_at', 'last_seen', 'stale', 'created_at', 'created_by', 'updated_by', 'updated_at'
	];
	public const DEVICE_TEXT = ['natural_key', 'name', 'sysname', 'chassis_id', 'chassis_text', 'mgmt_ip', 'vendor', 'device_class', 'source', 'hostid', 'proxyid', 'association_type', 'deviceid'];
	public const PORT_FIELDS = ['portid', 'deviceid', 'name', 'description', 'alias', 'if_index', 'if_type', 'lag_portid', 'mac', 'speed', 'admin_status', 'oper_status', 'source', 'learned_mac_count',
		'binding', 'has_link'
	];
	public const PORT_TEXT = ['name', 'description', 'alias', 'mac', 'speed', 'portid', 'deviceid'];
	public const LINK_FIELDS = ['linkid', 'type', 'src_portid', 'dst_portid', 'dst_deviceid', 'src_deviceid', 'discovered_via', 'far_port_reason', 'far_port_hint', 'last_seen', 'last_seen_src',
		'last_seen_dst', 'last_seen_port', 'superseded_at', 'stale', 'contradiction', 'ports_differ', 'created_at', 'created_by'
	];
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
				$port_reads = CTopologyExtras::portReads($reader, $port_objects, $visible, true, $select_load[0] !== 'none', false);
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
			// the active link on the same local Port that took the place of a superseded one, when the user sees it (access spec §3.4)
			$port_ids = [];

			foreach ($ends as $link) {
				if ($link['superseded_at'] !== '0') {
					$port_ids[$link['src_portid']] = true;

					if ($link['dst_portid'] !== '0') {
						$port_ids[$link['dst_portid']] = true;
					}
				}
			}

			$active = $port_ids ? array_filter($reader->linkObjects(null, null, array_keys($port_ids)), static fn (array $link): bool => $link['superseded_at'] === '0') : [];

			foreach ($ends as $id => $link) {
				if ($link['superseded_at'] === '0') {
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
}
