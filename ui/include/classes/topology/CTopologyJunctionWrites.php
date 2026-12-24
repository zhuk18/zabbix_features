<?php declare(strict_types = 0);
/*
** Zabbix topology: "Convert to device" on a Junction (FR-C O-20, FR-0 1.48, D161, D146; UI §12.6; model §9.7, §9.1; access spec §4).
**/

/**
 * `topologydevice.convertjunction`: in one call, in one transaction (the run lock and the transaction of CTopologyApiService::withRunLock), it makes
 *  1. a manual Device (class switch by default) with one Port for each anchor Port of the Junction,
 *  2. a manual link from each anchor Port to its Port of the new Device,
 *  2a. for each Device of the segment that has no anchor Port, one more Port of the new Device and a manual link from it to that Device (D179),
 *  3. "Keep manual" on each link of an anchor Port for every Device of the segment, at once: the acknowledgments are written here, not by keepManual(), which refuses a neighbor that the link does not hide
 *     yet (it is hidden only after the next run); the run reads `shadow_ack` by Device id, so the neighbor is acknowledged before it is hidden.
 * All or nothing: any refusal throws and the transaction is rolled back. The rights are the role rule (the service) and write evidence on the Device of every anchor Port and on every Device without one; one missing right refuses
 * the whole action (A-8, A-9). The caller sends the Junction as it was shown (the anchor Ports and the Devices behind each); when the data is not the same any more nothing is made. One audit record
 * for each object that is made (the Device, each Port, each link).
 */
class CTopologyJunctionWrites {

	private const DEVICE_CLASS_SWITCH = 2;

	/** @throws APIException */
	private static function fail(string $message, int $code = ZBX_API_ERROR_PARAMETERS): void {
		throw new APIException($code, $message);
	}

	private static function invalid(string $path, string $message): void {
		self::fail(_s('Invalid parameter "%1$s": %2$s.', $path, $message));
	}

	private static function isId($value): bool {
		return is_scalar($value) && !is_bool($value) && ctype_digit((string) $value) && (string) $value !== '0';
	}

	/**
	 * @param array $params  {sysname, device_class?, parts: [{portid, deviceids: [...]}, ...]}  the Junction as the page showed it
	 *
	 * @return array  {deviceids: [new Device], portids: [its Ports], linkids}: first in the order of the parts, then those of the Devices without an anchor Port in the order of their ids
	 */
	public static function convert(array $params, array $user): array {
		if (!is_array($params) || array_is_list($params) && $params !== []) {
			self::invalid('/', _('an object is expected'));
		}

		foreach (array_keys($params) as $field) {
			if (!in_array($field, ['sysname', 'device_class', 'parts'], true)) {
				self::invalid('/', _s('unexpected parameter "%1$s"', $field));
			}
		}

		if (!isset($params['sysname']) || !is_string($params['sysname']) || trim($params['sysname']) === '') {
			self::invalid('/sysname', _('a non-empty string is expected'));
		}

		$class = $params['device_class'] ?? self::DEVICE_CLASS_SWITCH;

		if (!is_scalar($class) || !ctype_digit((string) $class) || !array_key_exists((int) $class, CTopologyDeviceWrites::CLASS_NAMES)) {
			self::invalid('/device_class', _('value must be one of 0, 1, 2, 3, 4, 5'));
		}

		if (!isset($params['parts']) || !is_array($params['parts']) || !$params['parts'] || !array_is_list($params['parts'])) {
			self::invalid('/parts', _('a non-empty array is expected'));
		}

		$parts = [];

		foreach ($params['parts'] as $i => $part) {
			$path = '/parts/'.($i + 1);

			if (!is_array($part) || !isset($part['portid']) || !self::isId($part['portid'])) {
				self::invalid($path, _('the parameter "portid" is missing'));
			}

			if (!isset($part['deviceids']) || !is_array($part['deviceids']) || !$part['deviceids'] || !array_is_list($part['deviceids'])) {
				self::invalid($path.'/deviceids', _('a non-empty array is expected'));
			}

			foreach ($part['deviceids'] as $j => $id) {
				if (!self::isId($id)) {
					self::invalid($path.'/deviceids/'.($j + 1), _('a number is expected'));
				}
			}

			if (isset($parts[(string) $part['portid']])) {
				self::invalid($path.'/portid', _('the port is used twice'));
			}

			$device_ids = array_values(array_unique(array_map('strval', $part['deviceids'])));
			sort($device_ids, SORT_STRING);
			$parts[(string) $part['portid']] = $device_ids;
		}

		// the Device of each anchor Port and each Device without one: write evidence on every one of them, or nothing (A-9); an object that is not seen or not there is the permission error, no name (A-4)
		$reporters = [];
		$cursor = DBselect('SELECT id,device_id FROM topo_nodes WHERE type='.zbx_dbstr('port').' AND '.dbConditionInt('id', array_keys($parts)));

		while ($row = DBfetch($cursor, false)) {
			$reporters[(string) $row['id']] = (string) $row['device_id'];
		}

		$segment = array_values(array_unique(array_merge(...array_values($parts))));
		$silent = array_values(array_diff($segment, $reporters));
		sort($silent, SORT_NUMERIC);
		$visible = (new CTopologyVisibility($user))->devices(array_values(array_unique(array_merge(array_values($reporters), $silent))));

		foreach (array_keys($parts) as $port_id) {
			if (!isset($reporters[$port_id])) {
				self::fail(_('No permissions to referred object or it does not exist!'), ZBX_API_ERROR_PERMISSIONS);
			}
		}

		foreach (array_merge(array_values($reporters), $silent) as $device) {
			if (!isset($visible[$device]) || !$visible[$device]['editable']) {
				self::fail(_('No permissions to referred object or it does not exist!'), ZBX_API_ERROR_PERMISSIONS);
			}
		}

		self::assertSameJunction($parts);

		$userid = (string) $user['userid'];

		try {
			$created = CTopologyPrototype::createDevice(['name' => trim($params['sysname']), 'device_class' => CTopologyDeviceWrites::CLASS_NAMES[(int) $class],
				'ports' => array_map(static fn (int $n): array => ['name' => 'port '.$n], range(1, count($parts) + count($silent)))], $userid);
			$device_id = (string) $created['id'];
			$new_ports = array_column($created['ports'], 'id');
			// the links through the same method as topologylink.create: its rights, its refusals and its audit object (type, dst_deviceid, superseded_linkids) (D161 item 1)
			$rows = [];
			$n = 0;

			foreach (array_keys($parts) as $anchor) {
				$rows[] = ['src_portid' => $anchor, 'dst_portid' => (string) $new_ports[$n++]];
			}

			foreach ($silent as $id) {
				$rows[] = ['src_portid' => (string) $new_ports[$n++], 'dst_deviceid' => $id];
			}

			$link_ids = CTopologyLinkWrites::create($rows, $user)['linkids'];
			$before = CTopologyLinkWrites::auditFacts($link_ids);
			$n = 0;

			foreach (array_keys($parts) as $anchor) {
				self::acknowledge((string) $link_ids[$n++], $anchor, array_values(array_diff($segment, [$reporters[$anchor]])), (string) $user['username']);
			}

			// "Keep manual" is a change of the new links: one record "Topology link" (update) with the acknowledgments, as topologylink.keep writes it
			CTopologyLinkWrites::auditChanged($user, $before, CTopologyLinkWrites::auditFacts($link_ids));
		}
		catch (APIException $e) {
			throw $e;
		}
		catch (Exception $e) {
			self::fail($e->getMessage());
		}

		self::audit($user, $device_id, $new_ports);

		return ['deviceids' => [$device_id], 'portids' => array_map('strval', $new_ports), 'linkids' => $link_ids];
	}

	/**
	 * The Junction must be the one that was shown: a node of the current projection has exactly these anchor Ports and, behind each, exactly these Devices. When the data changed (a run, another
	 * action: the Junction is gone, or has an anchor or a Device more or less) nothing is made.
	 */
	private static function assertSameJunction(array $parts): void {
		$wanted = $parts;
		ksort($wanted, SORT_STRING);

		foreach (CTopologyPrototype::getJunctions(null) as $junction) {
			$current = [];

			foreach ($junction['parts'] ?? [['port_id' => $junction['port_id'], 'device_ids' => array_column($junction['devices'], 'id')]] as $part) {
				$ids = array_map('strval', $part['device_ids']);
				sort($ids, SORT_STRING);
				$current[(string) $part['port_id']] = $ids;
			}

			ksort($current, SORT_STRING);

			if ($current === $wanted) {
				return;
			}
		}

		self::fail(_('The Junction has changed since it was shown. Nothing was made; reload the page and try again.'));
	}

	/** The acknowledgments of "Keep manual" for each Device of the segment (the same entries as keepManual() writes: device_id, remote_key, at, by), without the check that the link hides the Device. */
	private static function acknowledge(string $link_id, string $anchor, array $device_ids, string $username): void {
		if (!$device_ids) {
			return;
		}

		$row = DBfetch(DBselect('SELECT attrs FROM topo_edges WHERE id='.zbx_dbstr($link_id)), false);
		$attrs = json_decode((string) $row['attrs'], true, 512, JSON_THROW_ON_ERROR);
		$keys = [];
		$cursor = DBselect('SELECT device_id,remote_key FROM topo_link_state WHERE local_port_id='.zbx_dbstr($anchor).' AND '.dbConditionInt('device_id', $device_ids).' AND remote_key IS NOT NULL ORDER BY row_id');

		while ($observation = DBfetch($cursor, false)) {
			$keys[(string) $observation['device_id']] ??= (string) $observation['remote_key'];
		}

		$cursor = DBselect('SELECT device_id,key_ AS identity_key FROM topo_identity_keys WHERE '.dbConditionInt('device_id', $device_ids).' AND replaced=0');

		while ($key = DBfetch($cursor, false)) {
			$keys[(string) $key['device_id']] ??= (string) $key['identity_key'];
		}

		$at = time();

		foreach ($device_ids as $id) {
			$attrs['shadow_ack'][] = ['device_id' => (int) $id, 'remote_key' => $keys[$id] ?? '', 'at' => $at, 'by' => $username];
		}

		DBexecute('UPDATE topo_edges SET attrs='.zbx_dbstr(json_encode($attrs)).' WHERE id='.zbx_dbstr($link_id));
	}

	/** One record for the Device and one for its Ports; the links are audited by CTopologyLinkWrites (create, then the acknowledgments as an update). */
	private static function audit(array $user, string $device_id, array $port_ids): void {
		$ip = (string) ($user['userip'] ?? '');
		$device = DBfetch(DBselect('SELECT attrs FROM topo_nodes WHERE id='.zbx_dbstr($device_id)), false);
		$attrs = json_decode((string) $device['attrs'], true) ?: [];
		CAudit::log($user['userid'], $ip, (string) $user['username'], CAudit::ACTION_ADD, CAudit::RESOURCE_TOPOLOGY_DEVICE, [$device_id => ['deviceid' => $device_id, 'name' => (string) ($attrs['sysname'] ?? ''),
			'sysname' => (string) ($attrs['sysname'] ?? ''), 'chassis_id' => '', 'mgmt_ip' => '', 'device_class' => (string) ($attrs['device_class'] ?? ''), 'source' => 'manual']], []);
		$ports = [];
		$cursor = DBselect('SELECT id,attrs FROM topo_nodes WHERE type='.zbx_dbstr('port').' AND '.dbConditionInt('id', $port_ids));

		while ($row = DBfetch($cursor, false)) {
			$port = json_decode((string) $row['attrs'], true) ?: [];
			$ports[(string) $row['id']] = ['portid' => (string) $row['id'], 'name' => (string) ($port['name'] ?? ''), 'description' => (string) ($port['description'] ?? ''), 'if_index' => '', 'interface' => ''];
		}

		CAudit::log($user['userid'], $ip, (string) $user['username'], CAudit::ACTION_ADD, CAudit::RESOURCE_TOPOLOGY_PORT, $ports, []);
	}
}
