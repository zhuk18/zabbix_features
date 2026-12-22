<?php declare(strict_types = 0);
/*
** Zabbix topology: the write methods of Links (task 234, D17, D134 item 11; API spec §6.3, §7.2, §8, §9; model §9.1, §9.6; access spec §2.4, §4).
**/

/**
 * `topologylink.create`, `.update`, `.delete`, `.acceptdiscovery`, `.keep`, `.revoke`. Each method checks the rights of API §7.2 (write evidence on the Devices of both ends of the link), then calls THE SAME functions of
 * CTopologyPrototype that the page's controllers call (linkPorts, linkPortToDevice, convertManualLink, removeLink, acceptDiscovery, keepManual, revokeAcknowledgment: one copy of the rules, the refusals are
 * theirs), and writes the audit record "Topology link" (add, update, delete) with the old and the new values. The service runs each call in `withRunLock` (all or nothing, API §6, §8).
 *
 * A link that the user can't see or can't change gives the same error as a link that does not exist (API §2 item 5).
 */
class CTopologyLinkWrites {

	private const TYPES = ['physical_link', 'device_link'];

	/** @throws APIException */
	private static function fail(string $message, int $code = ZBX_API_ERROR_PARAMETERS): void {
		throw new APIException($code, $message);
	}

	private static function noRights(): void {
		self::fail(_('No permissions to referred object or it does not exist!'), ZBX_API_ERROR_PERMISSIONS);
	}

	private static function invalid(string $path, string $message): void {
		self::fail(_s('Invalid parameter "%1$s": %2$s.', $path, $message));
	}

	private static function isId($value): bool {
		return is_scalar($value) && !is_bool($value) && ctype_digit((string) $value) && (string) $value !== '0';
	}

	/**
	 * The facts of the links for the rights and the audit log, read with no restriction: linkid => ['linkid', 'type', 'src_portid', 'dst_portid', 'dst_deviceid', 'discovered_via', 'accepted', 'acks', 'devices' => [deviceid, ...]].
	 */
	private static function facts(array $ids): array {
		$result = [];

		if (!$ids) {
			return $result;
		}

		$cursor = DBselect(
			'SELECT e.id,e.type,e.src_id,e.dst_id,e.attrs,ps.device_id AS src_device,pd.device_id AS dst_device'.
			' FROM topo_edges e LEFT JOIN topo_nodes ps ON ps.id=e.src_id LEFT JOIN topo_nodes pd ON pd.id=e.dst_id'.
			' WHERE '.dbConditionString('e.type', self::TYPES).' AND '.dbConditionInt('e.id', $ids)
		);

		while ($row = DBfetch($cursor, false)) {
			$attrs = json_decode((string) $row['attrs'], true) ?: [];
			$device_link = $row['type'] === 'device_link';
			$devices = [];

			foreach ([$row['src_device'], $device_link ? $row['dst_id'] : $row['dst_device']] as $device) {
				if ($device !== null && (string) $device !== '' && (string) $device !== '0') {
					$devices[] = (string) $device;
				}
			}

			$acks = [];

			foreach ($attrs['shadow_ack'] ?? [] as $ack) {
				$acks[] = (string) ($ack['device_id'] ?? '');
			}

			sort($acks);
			$result[(string) $row['id']] = ['linkid' => (string) $row['id'], 'type' => $device_link ? '1' : '0', 'src_portid' => (string) $row['src_id'],
				// API §4.3 (the values `topologylink.get` returns, task 239 part 3): type is the integer 0 physical_link, 1 device_link; dst_portid is 0 for a device_link; dst_deviceid is the Device of dst_portid
				'dst_portid' => $device_link ? '0' : (string) $row['dst_id'], 'dst_deviceid' => $device_link ? (string) $row['dst_id'] : (string) ($row['dst_device'] ?? ''),
				'discovered_via' => (string) ($attrs['discovered_via'] ?? 'manual'), 'accepted' => isset($attrs['accepted_at']) ? '1' : '0', 'acks' => implode(',', $acks),
				'superseded' => isset($attrs['superseded_at']) ? '1' : '0', 'devices' => array_values(array_unique($devices))
			];
		}

		return $result;
	}

	private static function auditObject(array $link): array {
		return array_diff_key($link, ['devices' => 1]);
	}

	private static function audit(array $user, int $action, array $objects, array $old = []): void {
		// CAudit takes the deleted objects as the objects of the call (the way every Zabbix delete method calls it)
		if ($action === CAudit::ACTION_DELETE) {
			[$objects, $old] = [$old, []];
		}

		if ($objects) {
			CAudit::log($user['userid'], (string) ($user['userip'] ?? ''), (string) $user['username'], $action, CAudit::RESOURCE_TOPOLOGY_LINK, $objects, $old);
		}
	}

	/** For the other writers of links (CTopologyJunctionWrites): the audit objects of the links as they are now, linkid => object (the same object as the record "Topology link" of create and keep). */
	public static function auditFacts(array $ids): array {
		$objects = [];

		foreach (self::facts($ids) as $id => $link) {
			$objects[$id] = self::auditObject($link);
		}

		return $objects;
	}

	/** The record "Topology link" (update) of a writer outside this class, with the objects of auditFacts() before and after. */
	public static function auditChanged(array $user, array $old, array $new): void {
		self::audit($user, CAudit::ACTION_UPDATE, $new, $old);
	}

	/**
	 * For a writer that removes links with something else (D162, topologydevice.delete): the rights of topologylink.delete on them (write evidence on the Devices of both ends), and their audit
	 * objects, linkid => object, to read before the removal and to give to auditDeleted() after it.
	 */
	public static function requireDeletable(array $ids, array $user): array {
		return array_map([self::class, 'auditObject'], self::requireLinks($ids, $user));
	}

	/** The record "Topology link" (delete) of each link of requireDeletable(). */
	public static function auditDeleted(array $user, array $objects): void {
		self::audit($user, CAudit::ACTION_DELETE, [], $objects);
	}

	/** Write evidence on every Device given (API §7.2); a Device that the user can't see or change gives the permission error. */
	private static function requireWrite(array $device_ids, array $user): void {
		$device_ids = array_values(array_unique(array_map('strval', $device_ids)));
		$found = (new CTopologyVisibility($user))->devices($device_ids);

		foreach ($device_ids as $id) {
			if ($id === '' || !isset($found[$id]) || !$found[$id]['editable']) {
				self::noRights();
			}
		}
	}

	/** The links must exist; the Devices of both ends of each need write evidence. Returns the facts. */
	private static function requireLinks(array $ids, array $user): array {
		$before = self::facts($ids);
		$devices = [];

		foreach ($ids as $id) {
			if (!isset($before[$id])) {
				self::noRights();
			}

			$devices = array_merge($devices, $before[$id]['devices']);
		}

		self::requireWrite($devices, $user);

		return $before;
	}

	/** The Device of a Port; null when the Port does not exist. */
	private static function deviceOfPort(string $port_id): ?string {
		$row = DBfetch(DBselect('SELECT device_id FROM topo_nodes WHERE id='.zbx_dbstr($port_id).' AND type='.zbx_dbstr('port')), false);

		return $row && $row['device_id'] !== null && (string) $row['device_id'] !== '' ? (string) $row['device_id'] : null;
	}

	/** Runs a function of the prototype and turns its exception into an API error. */
	private static function call(callable $function) {
		try {
			return $function();
		}
		catch (APIException $e) {
			throw $e;
		}
		catch (Exception $e) {
			self::fail($e->getMessage());
		}
	}

	private static function requireList(array $params): void {
		if (!$params || array_keys($params) !== range(0, count($params) - 1)) {
			self::invalid('/', _('a non-empty array is expected'));
		}
	}

	/** @param array $params  [{src_portid, dst_portid} or {src_portid, dst_deviceid}, ...] */
	public static function create(array $params, array $user): array {
		self::requireList($params);

		foreach ($params as $i => $row) {
			$path = '/'.($i + 1);

			if (!is_array($row) || !isset($row['src_portid']) || !self::isId($row['src_portid'])) {
				self::invalid($path, _('the parameter "src_portid" is missing'));
			}

			foreach (array_keys($row) as $field) {
				if (!in_array($field, ['src_portid', 'dst_portid', 'dst_deviceid'], true)) {
					self::invalid($path, _s('unexpected parameter "%1$s"', $field));
				}
			}

			if (array_key_exists('dst_portid', $row) === array_key_exists('dst_deviceid', $row)) {
				self::invalid($path, _('exactly one of "dst_portid" and "dst_deviceid" is expected'));
			}

			foreach (['dst_portid', 'dst_deviceid'] as $field) {
				if (array_key_exists($field, $row) && !self::isId($row[$field])) {
					self::invalid($path.'/'.$field, _('a number is expected'));
				}
			}
		}

		// write evidence on the Devices of both ends (API §7.2): a Port or a Device that does not exist gives the permission error
		$devices = [];

		foreach ($params as $row) {
			$src = self::deviceOfPort((string) $row['src_portid']);
			$dst = array_key_exists('dst_portid', $row) ? self::deviceOfPort((string) $row['dst_portid']) : (string) $row['dst_deviceid'];

			if ($src === null || $dst === null) {
				self::noRights();
			}

			$devices[] = $src;
			$devices[] = $dst;
		}

		self::requireWrite($devices, $user);

		// the links on the Ports of the call before it: a link that the call returns and that is there already with the same values (the same ends already discovered) is not a change
		$ports = [];

		foreach ($params as $row) {
			$ports[] = (string) $row['src_portid'];

			if (array_key_exists('dst_portid', $row)) {
				$ports[] = (string) $row['dst_portid'];
			}
		}

		$known = [];
		$cursor = DBselect('SELECT id FROM topo_edges WHERE '.dbConditionString('type', self::TYPES).' AND ('.dbConditionInt('src_id', array_unique($ports)).' OR '.dbConditionInt('dst_id', array_unique($ports)).')');

		while ($edge = DBfetch($cursor, false)) {
			$known[] = (string) $edge['id'];
		}

		$before = self::facts($known);
		$ids = [];

		foreach ($params as $row) {
			$id = array_key_exists('dst_portid', $row)
				? self::call(static fn () => CTopologyPrototype::linkPorts((string) $row['src_portid'], (string) $row['dst_portid'], (string) $user['userid']))
				: self::call(static fn () => CTopologyPrototype::linkPortToDevice((string) $row['src_portid'], (string) $row['dst_deviceid'], (string) $user['userid']));

			$ids[] = (string) $id;
		}

		$ids = array_values(array_unique($ids));
		$added = [];
		$changed = [];
		$old = [];

		// task 235 (D141 item 5, API §9): the discovered links that were active before and are superseded now are listed in the record of the link that took their Port
		$after_known = self::facts($known);
		$superseded = [];

		foreach ($before as $id => $link) {
			if ($link['superseded'] === '0' && $link['discovered_via'] !== 'manual' && isset($after_known[$id]) && $after_known[$id]['superseded'] === '1') {
				$superseded[$id] = $link;
			}
		}

		foreach (self::facts($ids) as $id => $link) {
			if (!isset($before[$id])) {
				$added[$id] = self::auditObject($link);
				$taken = [];

				foreach ($superseded as $old_id => $old_link) {
					$ends = array_filter([$old_link['src_portid'], $old_link['dst_portid']], static fn (string $port): bool => $port !== '' && $port !== '0');
					$mine = array_filter([$link['src_portid'], $link['dst_portid']], static fn (string $port): bool => $port !== '' && $port !== '0');

					if (array_intersect($ends, $mine) !== []) {
						$taken[] = (string) $old_id;
					}
				}

				if ($taken) {
					$added[$id]['superseded_linkids'] = implode(',', $taken);
				}
			}
			elseif (self::auditObject($before[$id]) !== self::auditObject($link)) {
				$changed[$id] = self::auditObject($link);
				$old[$id] = self::auditObject($before[$id]);
			}
		}

		self::audit($user, CAudit::ACTION_ADD, $added);
		self::audit($user, CAudit::ACTION_UPDATE, $changed, $old);

		return ['linkids' => $ids];
	}

	/** @param array $params  [{linkid, dst_portid} (to physical_link) or {linkid, dst_portid: 0, keep_portid?} (to device_link), ...] */
	public static function update(array $params, array $user): array {
		self::requireList($params);
		$ids = [];

		foreach ($params as $i => $row) {
			$path = '/'.($i + 1);

			if (!is_array($row) || !isset($row['linkid']) || !self::isId($row['linkid'])) {
				self::invalid($path, _('the parameter "linkid" is missing'));
			}

			if (!array_key_exists('dst_portid', $row)) {
				self::invalid($path, _('the parameter "dst_portid" is missing'));
			}

			foreach (array_keys($row) as $field) {
				if (!in_array($field, ['linkid', 'dst_portid', 'keep_portid'], true)) {
					self::invalid($path, _s('unexpected parameter "%1$s"', $field));
				}
			}

			if (!is_scalar($row['dst_portid']) || !ctype_digit((string) $row['dst_portid'])) {
				self::invalid($path.'/dst_portid', _('a number is expected'));
			}

			if (array_key_exists('keep_portid', $row) && (!self::isId($row['keep_portid']) || (string) $row['dst_portid'] !== '0')) {
				self::invalid($path.'/keep_portid', _('a number is expected, with "dst_portid" 0'));
			}

			$ids[] = (string) $row['linkid'];
		}

		$ids = array_values(array_unique($ids));
		$before = self::requireLinks($ids, $user);

		// the new far Port belongs to a Device that the user needs write evidence on too
		foreach ($params as $row) {
			if ((string) $row['dst_portid'] !== '0') {
				$device = self::deviceOfPort((string) $row['dst_portid']);

				if ($device === null) {
					self::noRights();
				}

				self::requireWrite([$device], $user);
			}
		}

		foreach ($params as $row) {
			$far = (string) $row['dst_portid'] !== '0' ? (string) $row['dst_portid'] : null;
			$keep = array_key_exists('keep_portid', $row) ? (string) $row['keep_portid'] : null;

			self::call(static fn () => CTopologyPrototype::convertManualLink((string) $row['linkid'], $far, $keep));
		}

		$new = [];
		$old = [];

		foreach (self::facts($ids) as $id => $link) {
			$new[$id] = self::auditObject($link);
			$old[$id] = self::auditObject($before[$id]);
		}

		self::audit($user, CAudit::ACTION_UPDATE, $new, $old);

		return ['linkids' => $ids];
	}

	/** @param array $params  [linkid, ...] */
	public static function delete(array $params, array $user): array {
		self::requireList($params);
		$ids = [];

		foreach ($params as $i => $id) {
			if (!self::isId($id)) {
				self::invalid('/'.($i + 1), _('a number is expected'));
			}

			$ids[] = (string) $id;
		}

		$ids = array_values(array_unique($ids));
		$before = self::requireLinks($ids, $user);

		foreach ($ids as $id) {
			self::call(static fn () => CTopologyPrototype::removeLink($id));
		}

		$old = [];

		foreach ($before as $id => $link) {
			$old[$id] = self::auditObject($link);
		}

		self::audit($user, CAudit::ACTION_DELETE, [], $old);

		return ['linkids' => $ids];
	}

	/** @param array $params  [linkid, ...] */
	public static function acceptdiscovery(array $params, array $user): array {
		self::requireList($params);
		$ids = [];

		foreach ($params as $i => $id) {
			if (!self::isId($id)) {
				self::invalid('/'.($i + 1), _('a number is expected'));
			}

			$ids[] = (string) $id;
		}

		$ids = array_values(array_unique($ids));
		$before = self::requireLinks($ids, $user);
		$answer = self::call(static fn () => CTopologyPrototype::acceptDiscovery($ids, (string) $user['username'], (int) $user['type']));
		$new = [];
		$old = [];

		foreach (self::facts($ids) as $id => $link) {
			$new[$id] = self::auditObject($link);
			$old[$id] = self::auditObject($before[$id]);
		}

		self::audit($user, CAudit::ACTION_UPDATE, $new, $old);

		return $answer;
	}

	/** Keep and revoke: {linkid, deviceids: [...]}, an ack per hidden neighbor (idempotent). */
	private static function acks(array $params, array $user, bool $keep): array {
		if (!is_array($params) || array_is_list($params) && $params !== [] || !isset($params['linkid']) || !self::isId($params['linkid'])) {
			self::invalid('/', _('the parameter "linkid" is missing'));
		}

		foreach (array_keys($params) as $field) {
			if (!in_array($field, ['linkid', 'deviceids'], true)) {
				self::invalid('/', _s('unexpected parameter "%1$s"', $field));
			}
		}

		if (!isset($params['deviceids']) || !is_array($params['deviceids']) || !$params['deviceids'] || array_keys($params['deviceids']) !== range(0, count($params['deviceids']) - 1)) {
			self::invalid('/deviceids', _('a non-empty array is expected'));
		}

		foreach ($params['deviceids'] as $i => $id) {
			if (!self::isId($id)) {
				self::invalid('/deviceids/'.($i + 1), _('a number is expected'));
			}
		}

		$id = (string) $params['linkid'];
		$before = self::requireLinks([$id], $user);

		foreach (array_unique(array_map('strval', $params['deviceids'])) as $device) {
			if ($keep) {
				self::call(static fn () => CTopologyPrototype::keepManual($id, $device, (string) $user['username']));
			}
			else {
				self::call(static fn () => CTopologyPrototype::revokeAcknowledgment($id, $device));
			}
		}

		$after = self::facts([$id]);
		self::audit($user, CAudit::ACTION_UPDATE, [$id => self::auditObject($after[$id])], [$id => self::auditObject($before[$id])]);

		return ['linkids' => [$id]];
	}

	public static function keep(array $params, array $user): array {
		return self::acks($params, $user, true);
	}

	public static function revoke(array $params, array $user): array {
		return self::acks($params, $user, false);
	}
}
