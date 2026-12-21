<?php declare(strict_types = 0);
/*
** Zabbix topology: the write method of Ports (task 232, D131 item 4; API spec §6.2, §7.2, §8, §9; access spec §2.4, §4).
**/

/**
 * Task 234 (D17): `topologyport.create` ({deviceid, name, description?}: a manual Port of a manual Device) and `topologyport.delete` (a manual Port without a link), on the same domain code as the page's controllers
 * `topology.ports.create` and `.delete`; the rights of API §7.2 (write evidence on the Device), the audit record "Topology port" (add, delete), `{portids}`.
 *
 * `topologyport.update`: `name`, `description` (a manual Port only; a rename is refused with a link) and `binding` (`{if_index}` or `{name}` binds a manual Port of an associated Device, or, D128, a pseudo Port
 * of an associated Device that is not a reporter; `null` unbinds). The method checks the rights of API §7.2 (write evidence on the Device of the Port; the read on the items of the interface is checked by the
 * domain code that finds the interface, as for the page), then calls THE SAME functions of CTopologyPrototype that the page's controllers call (updatePort, bindPort, unbindPort: no second copy of the rules, the
 * refusals are theirs), and writes the audit record of API §9 ("Topology port") with the old and the new values. The service runs each call in `withRunLock` (all or nothing).
 *
 * A Port that the user can't see or can't change gives the same error as a Port that does not exist (API §2 item 5).
 */
class CTopologyPortWrites {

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

	/**
	 * The facts of the Ports for the audit log and the rights, read with no restriction: portid => ['portid', 'deviceid', 'name', 'description', 'if_index', 'interface'].
	 */
	private static function facts(array $ids): array {
		$result = [];

		if (!$ids) {
			return $result;
		}

		$cursor = DBselect('SELECT id,device_id,attrs FROM topo_nodes WHERE type='.zbx_dbstr('port').' AND '.dbConditionInt('id', $ids));

		while ($row = DBfetch($cursor, false)) {
			$attrs = json_decode((string) $row['attrs'], true) ?: [];
			$pseudo = !empty($attrs['pseudo']) && ($attrs['source'] ?? null) !== 'manual';
			$index = $pseudo ? ($attrs['bind_if_index'] ?? null) : ($attrs['if_index'] ?? null);
			$result[(string) $row['id']] = ['portid' => (string) $row['id'], 'deviceid' => $row['device_id'] === null ? '' : (string) $row['device_id'], 'name' => (string) ($attrs['name'] ?? ''),
				'description' => (string) ($attrs['description'] ?? ''), 'if_index' => $index === null ? '' : (string) $index, 'interface' => (string) ($attrs['interface_name'] ?? '')
			];
		}

		return $result;
	}

	private static function auditObject(array $port): array {
		return array_intersect_key($port, array_flip(['portid', 'name', 'description', 'if_index', 'interface']));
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

	/** @param array $params  [{portid, name?, description?, binding?}, ...] */
	public static function update(array $params, array $user): array {
		if (!$params || array_keys($params) !== range(0, count($params) - 1)) {
			self::invalid('/', _('a non-empty array is expected'));
		}

		$ids = [];

		foreach ($params as $i => $row) {
			$path = '/'.($i + 1);

			if (!is_array($row) || !isset($row['portid']) || !is_scalar($row['portid']) || !ctype_digit((string) $row['portid']) || (string) $row['portid'] === '0') {
				self::invalid($path, _('the parameter "portid" is missing'));
			}

			foreach (array_keys($row) as $field) {
				if (!in_array($field, ['portid', 'name', 'description', 'binding'], true)) {
					self::invalid($path, _s('unexpected parameter "%1$s"', $field));
				}
			}

			if (!array_intersect(['name', 'description', 'binding'], array_keys($row))) {
				self::invalid($path, _('at least one of "name", "description" and "binding" is expected'));
			}

			foreach (['name', 'description'] as $field) {
				if (array_key_exists($field, $row) && !is_string($row[$field])) {
					self::invalid($path.'/'.$field, _('a character string is expected'));
				}
			}

			if (array_key_exists('binding', $row) && $row['binding'] !== null) {
				$binding = $row['binding'];

				if (!is_array($binding) || count($binding) != 1 || !(array_key_exists('if_index', $binding) xor array_key_exists('name', $binding))) {
					self::invalid($path.'/binding', _('null, or an object with "if_index" or "name" is expected'));
				}

				if (array_key_exists('if_index', $binding) && (!is_scalar($binding['if_index']) || !ctype_digit((string) $binding['if_index']))) {
					self::invalid($path.'/binding/if_index', _('a number is expected'));
				}

				if (array_key_exists('name', $binding) && (!is_string($binding['name']) || $binding['name'] === '')) {
					self::invalid($path.'/binding/name', _('a non-empty character string is expected'));
				}
			}

			$ids[] = (string) $row['portid'];
		}

		$ids = array_values(array_unique($ids));
		$before = self::facts($ids);
		$devices = array_values(array_unique(array_filter(array_column($before, 'deviceid'))));
		$visibility = new CTopologyVisibility($user);
		$found = $visibility->devices($devices);

		// write evidence on the Device of every Port of the call (API §7.2)
		foreach ($ids as $id) {
			if (!isset($before[$id]) || $before[$id]['deviceid'] === '' || !isset($found[$before[$id]['deviceid']]) || !$found[$before[$id]['deviceid']]['editable']) {
				self::noRights();
			}
		}

		foreach ($params as $row) {
			$id = (string) $row['portid'];

			if (array_key_exists('name', $row) || array_key_exists('description', $row)) {
				$input = array_intersect_key($row, array_flip(['name', 'description']));
				self::call(static fn () => CTopologyPrototype::updatePort($id, $input, (string) $user['userid']));
			}

			if (array_key_exists('binding', $row)) {
				$binding = $row['binding'];

				if ($binding === null) {
					self::call(static fn () => CTopologyPrototype::unbindPort($id, (string) $user['userid']));
				}
				else {
					self::call(static fn () => CTopologyPrototype::bindPort($id, array_key_exists('if_index', $binding) ? (int) $binding['if_index'] : null,
						(string) $user['userid'], array_key_exists('name', $binding) ? (string) $binding['name'] : null
					));
				}
			}
		}

		$new = [];
		$old = [];

		foreach (self::facts($ids) as $id => $port) {
			$new[$id] = self::auditObject($port);
			$old[$id] = self::auditObject($before[$id]);
		}

		if ($new) {
			CAudit::log($user['userid'], (string) ($user['userip'] ?? ''), (string) $user['username'], CAudit::ACTION_UPDATE, CAudit::RESOURCE_TOPOLOGY_PORT, $new, $old);
		}

		return ['portids' => $ids];
	}

	/** The rows of create and delete are checked for shape; the Devices of the call need write evidence (API §7.2). */
	private static function requireWrite(array $device_ids, array $user): void {
		$found = (new CTopologyVisibility($user))->devices(array_values(array_unique($device_ids)));

		foreach ($device_ids as $id) {
			if ($id === '' || !isset($found[$id]) || !$found[$id]['editable']) {
				self::noRights();
			}
		}
	}

	/** @param array $params  [{deviceid, name, description?}, ...] */
	public static function create(array $params, array $user): array {
		if (!$params || array_keys($params) !== range(0, count($params) - 1)) {
			self::invalid('/', _('a non-empty array is expected'));
		}

		foreach ($params as $i => $row) {
			$path = '/'.($i + 1);

			if (!is_array($row) || !isset($row['deviceid']) || !is_scalar($row['deviceid']) || !ctype_digit((string) $row['deviceid']) || (string) $row['deviceid'] === '0') {
				self::invalid($path, _('the parameter "deviceid" is missing'));
			}

			if (!array_key_exists('name', $row)) {
				self::invalid($path, _('the parameter "name" is missing'));
			}

			foreach (array_keys($row) as $field) {
				if (!in_array($field, ['deviceid', 'name', 'description'], true)) {
					self::invalid($path, _s('unexpected parameter "%1$s"', $field));
				}
			}

			foreach (['name', 'description'] as $field) {
				if (array_key_exists($field, $row) && !is_string($row[$field])) {
					self::invalid($path.'/'.$field, _('a character string is expected'));
				}
			}
		}

		self::requireWrite(array_map(static fn (array $row): string => (string) $row['deviceid'], $params), $user);

		$ids = [];

		foreach ($params as $row) {
			$input = array_intersect_key($row, array_flip(['name', 'description']));
			$made = self::call(static fn () => CTopologyPrototype::createPort((string) $row['deviceid'], $input, (string) $user['userid']));
			$ids[] = (string) $made['id'];
		}

		$new = [];

		foreach (self::facts($ids) as $id => $port) {
			$new[$id] = self::auditObject($port);
		}

		if ($new) {
			CAudit::log($user['userid'], (string) ($user['userip'] ?? ''), (string) $user['username'], CAudit::ACTION_ADD, CAudit::RESOURCE_TOPOLOGY_PORT, $new, []);
		}

		return ['portids' => $ids];
	}

	/** @param array $params  [portid, ...] */
	public static function delete(array $params, array $user): array {
		if (!$params || array_keys($params) !== range(0, count($params) - 1)) {
			self::invalid('/', _('a non-empty array is expected'));
		}

		$ids = [];

		foreach ($params as $i => $id) {
			if (!is_scalar($id) || !ctype_digit((string) $id) || (string) $id === '0') {
				self::invalid('/'.($i + 1), _('a number is expected'));
			}

			$ids[] = (string) $id;
		}

		$ids = array_values(array_unique($ids));
		$before = self::facts($ids);

		foreach ($ids as $id) {
			if (!isset($before[$id]) || $before[$id]['deviceid'] === '') {
				self::noRights();
			}
		}

		self::requireWrite(array_map(static fn (string $id): string => $before[$id]['deviceid'], $ids), $user);

		foreach ($ids as $id) {
			self::call(static fn () => CTopologyPrototype::deletePort($id, (string) $user['userid']));
		}

		$old = [];

		foreach ($before as $id => $port) {
			$old[$id] = self::auditObject($port);
		}

		// CAudit takes the deleted objects as the objects of the call (the way every Zabbix delete method calls it)
		CAudit::log($user['userid'], (string) ($user['userip'] ?? ''), (string) $user['username'], CAudit::ACTION_DELETE, CAudit::RESOURCE_TOPOLOGY_PORT, $old, []);

		return ['portids' => $ids];
	}
}
