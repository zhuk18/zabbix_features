<?php declare(strict_types = 0);
/*
** Zabbix topology: the write methods of Devices (task 170, plan D18 stage 4 part 2; API spec §6.1, §7.2, §8, §9; access spec §2.4, §4, §5).
**/

/**
 * `topologydevice.create`, `update`, `delete`, `merge`, `dismissduplicate`, `revokedismissal`, `acceptchassis`. Each method checks the rights of API §7.2 (write evidence of access spec §4: a Device that the
 * user sees and has a read-write evidence host for; read-write on the host for the association and for Accept new chassis; a proxy only for a Super admin), then calls THE SAME functions of
 * CTopologyPrototype that the page's controllers call (no second copy of the domain code: the refusals and the changes are theirs), and writes the audit records of API §9 with the old and the new values.
 * The service runs each call in `withRunLock` (the run lock and one transaction: a batch is all or nothing).
 *
 * An id that the user can't see, or can't change, gives the same error as an id that does not exist (API §2 item 5); a refusal never names a Device that the user can't see (access spec §2.4, API §8).
 */
class CTopologyDeviceWrites {

	public const CLASS_NAMES = [0 => 'other', 1 => 'router', 2 => 'switch', 3 => 'access_point', 4 => 'phone', 5 => 'station'];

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

	/** The ids of a parameter as a list of strings of digits. */
	private static function ids($value, string $path, int $min = 1): array {
		if (!is_array($value) || count($value) < $min) {
			self::invalid($path, _('an array is expected'));
		}

		$ids = [];

		foreach ($value as $i => $id) {
			if (!is_scalar($id) || !ctype_digit((string) $id) || (string) $id === '0') {
				self::invalid($path.'/'.($i + 1), _('a number is expected'));
			}

			$ids[] = (string) $id;
		}

		return array_values(array_unique($ids));
	}

	/**
	 * The Devices that the user may change: seen, and with write evidence (CTopologyVisibility::devices: `editable`). Anything else is the "no permissions or does not exist" error.
	 *
	 * @return array  deviceid => the flags of CTopologyVisibility::devices
	 */
	private static function writable(CTopologyVisibility $visibility, array $ids): array {
		$found = $visibility->devices($ids);

		foreach ($ids as $id) {
			if (!isset($found[$id]) || !$found[$id]['editable']) {
				self::noRights();
			}
		}

		return $found;
	}

	/** The facts of the Devices for the audit log, read with no restriction (the audit log is for Super admins): deviceid => the object of API §4.1. */
	private static function facts(array $ids): array {
		$super = new CTopologyVisibility(['type' => USER_TYPE_SUPER_ADMIN, 'userid' => '0', 'ugsetid' => 0]);
		$reader = new CTopologyReader($super);

		return $ids ? $reader->deviceObjects($super->devices($ids)) : [];
	}

	private static function auditObject(array $device): array {
		return array_intersect_key($device, array_flip(['deviceid', 'name', 'sysname', 'chassis_id', 'mgmt_ip', 'device_class', 'source', 'hostid', 'proxyid']));
	}

	private static function audit(array $user, int $action, array $objects, array $old = []): void {
		// CAudit takes the deleted objects as the objects of the call (the way every Zabbix delete method calls it)
		if ($action === CAudit::ACTION_DELETE) {
			[$objects, $old] = [$old, []];
		}

		if ($objects) {
			CAudit::log($user['userid'], (string) ($user['userip'] ?? ''), (string) $user['username'], $action, CAudit::RESOURCE_TOPOLOGY_DEVICE, $objects, $old);
		}
	}

	/**
	 * Runs a function of the prototype and turns its exception into an API error. A refusal that names a Device by its hardware ID ("<Device> has this hardware ID (Device N).") gives
	 * "This hardware ID is already used" when the user can't see that Device (API §8, access spec §2.4).
	 */
	private static function call(CTopologyVisibility $visibility, callable $function) {
		try {
			return $function();
		}
		catch (APIException $e) {
			throw $e;
		}
		catch (Exception $e) {
			if (preg_match('/ has this hardware ID \(Device (\d+)\)\.$/', $e->getMessage(), $m) === 1 && !isset($visibility->devices([$m[1]])[$m[1]])) {
				self::fail(_('This hardware ID is already used'));
			}

			self::fail($e->getMessage());
		}
	}

	// --- topologydevice.create ------------------------------------------------------------------------------------------------------------------------------------------------

	/** @param array $params  [{sysname, device_class, chassis_id?, mgmt_ip?, ports?: [{name, description?}]}, ...] */
	public static function create(array $params, array $user): array {
		if (!$params || array_keys($params) !== range(0, count($params) - 1)) {
			self::invalid('/', _('a non-empty array is expected'));
		}

		$visibility = new CTopologyVisibility($user);
		$ids = [];

		foreach ($params as $i => $row) {
			$path = '/'.($i + 1);

			if (!is_array($row)) {
				self::invalid($path, _('an array is expected'));
			}

			foreach (array_keys($row) as $field) {
				if (!in_array($field, ['sysname', 'device_class', 'chassis_id', 'mgmt_ip', 'ports'], true)) {
					self::invalid($path, _s('unexpected parameter "%1$s"', $field));
				}
			}

			foreach (['sysname', 'device_class'] as $field) {
				if (!array_key_exists($field, $row)) {
					self::invalid($path, _s('the parameter "%1$s" is missing', $field));
				}
			}

			if (!is_scalar($row['device_class']) || !array_key_exists((int) $row['device_class'], self::CLASS_NAMES) || !ctype_digit((string) $row['device_class'])) {
				self::invalid($path.'/device_class', _('value must be one of 0, 1, 2, 3, 4, 5'));
			}

			$input = ['name' => (string) $row['sysname'], 'device_class' => self::CLASS_NAMES[(int) $row['device_class']], 'chassis_id' => (string) ($row['chassis_id'] ?? ''),
				'mgmt_ip' => (string) ($row['mgmt_ip'] ?? ''), 'ports' => $row['ports'] ?? []
			];
			$created = self::call($visibility, static fn (): array => CTopologyPrototype::createDevice($input, (string) $user['userid']));
			$ids[] = (string) $created['id'];
		}

		foreach (self::facts($ids) as $device) {
			self::audit($user, CAudit::ACTION_ADD, [self::auditObject($device)]);
		}

		return ['deviceids' => $ids];
	}

	// --- topologydevice.update ------------------------------------------------------------------------------------------------------------------------------------------------

	/** @param array $params  [{deviceid, sysname?, device_class?, chassis_id?, mgmt_ip?, hostid?, proxyid?}, ...] */
	public static function update(array $params, array $user): array {
		if (!$params || array_keys($params) !== range(0, count($params) - 1)) {
			self::invalid('/', _('a non-empty array is expected'));
		}

		$visibility = new CTopologyVisibility($user);
		$super = $visibility->isSuper();
		$ids = [];

		foreach ($params as $i => $row) {
			$path = '/'.($i + 1);

			if (!is_array($row) || !isset($row['deviceid']) || !is_scalar($row['deviceid']) || !ctype_digit((string) $row['deviceid'])) {
				self::invalid($path, _('the parameter "deviceid" is missing'));
			}

			foreach (array_keys($row) as $field) {
				if (!in_array($field, ['deviceid', 'sysname', 'device_class', 'chassis_id', 'mgmt_ip', 'hostid', 'proxyid'], true)) {
					self::invalid($path, _s('unexpected parameter "%1$s"', $field));
				}
			}

			if (array_key_exists('hostid', $row) && array_key_exists('proxyid', $row)) {
				self::invalid($path, _('a Device has at most one association: "hostid" and "proxyid" together are refused'));
			}

			$ids[] = (string) $row['deviceid'];
		}

		$ids = array_values(array_unique($ids));
		$flags = self::writable($visibility, $ids);      // write evidence on every Device of the call
		$before = self::facts($ids);

		foreach ($params as $i => $row) {
			$path = '/'.($i + 1);
			$id = (string) $row['deviceid'];
			$fields = array_intersect_key($row, array_flip(['sysname', 'device_class', 'chassis_id', 'mgmt_ip']));

			if ($fields) {
				if (!$flags[$id]['manual']) {
					self::fail(_('Only a manual Device can be changed.'));
				}

				$input = [];

				if (array_key_exists('sysname', $fields)) {
					$input['name'] = (string) $fields['sysname'];
				}

				if (array_key_exists('device_class', $fields)) {
					if (!is_scalar($fields['device_class']) || !ctype_digit((string) $fields['device_class']) || !array_key_exists((int) $fields['device_class'], self::CLASS_NAMES)) {
						self::invalid($path.'/device_class', _('value must be one of 0, 1, 2, 3, 4, 5'));
					}

					$input['device_class'] = self::CLASS_NAMES[(int) $fields['device_class']];
				}

				foreach (['chassis_id', 'mgmt_ip'] as $field) {
					if (array_key_exists($field, $fields)) {
						$input[$field] = (string) $fields[$field];
					}
				}

				self::call($visibility, static fn () => CTopologyPrototype::updateDevice($id, $input, (string) $user['userid']));
			}

			if (array_key_exists('hostid', $row)) {
				if (!is_scalar($row['hostid']) || !ctype_digit((string) $row['hostid'])) {
					self::invalid($path.'/hostid', _('a number is expected'));
				}

				$hostid = (string) $row['hostid'];
				// the rights follow the field: read-write on the host that is set, or on the host that is removed (and the write evidence checked above)
				$target = $hostid !== '0' ? $hostid : (string) ($flags[$id]['represented_hostid'] ?? '');

				if ($target !== '' && !isset($visibility->readableHosts([$target], true)[$target])) {
					self::noRights();
				}

				if ($hostid === '0') {
					if ($flags[$id]['represented_hostid'] === null) {
						self::fail(_('This Device is not associated with a host.'));
					}

					self::call($visibility, static fn () => CTopologyPrototype::depromote($id));
				}
				else {
					self::call($visibility, static fn () => CTopologyPrototype::promote($id, 'host', $hostid));
				}
			}

			if (array_key_exists('proxyid', $row)) {
				if (!$super) {
					self::noRights();
				}

				if (!is_scalar($row['proxyid']) || !ctype_digit((string) $row['proxyid'])) {
					self::invalid($path.'/proxyid', _('a number is expected'));
				}

				$proxyid = (string) $row['proxyid'];

				if ($proxyid === '0') {
					if ($flags[$id]['represented_proxyid'] === null) {
						self::fail(_('This Device is not associated with a proxy.'));
					}

					self::call($visibility, static fn () => CTopologyPrototype::depromote($id));
				}
				else {
					self::call($visibility, static fn () => CTopologyPrototype::promote($id, 'proxy', $proxyid));
				}
			}
		}

		$after = self::facts($ids);
		$new = $old = [];

		foreach ($ids as $id) {
			if (isset($before[$id], $after[$id])) {
				$new[] = self::auditObject($after[$id]);
				$old[$id] = self::auditObject($before[$id]);
			}
		}

		self::audit($user, CAudit::ACTION_UPDATE, $new, $old);

		return ['deviceids' => $ids];
	}

	// --- topologydevice.delete ------------------------------------------------------------------------------------------------------------------------------------------------

	/** @param array $params  [deviceid, ...] */
	public static function delete(array $params, array $user): array {
		$ids = self::ids($params, '/');
		$visibility = new CTopologyVisibility($user);
		self::writable($visibility, $ids);
		$before = self::facts($ids);

		// D162: a manual Device takes its manual links (with their acknowledgments) along; the rights of topologylink.delete on each, checked before anything is removed
		$links = CTopologyLinkWrites::requireDeletable(self::call($visibility, static fn () => CTopologyPrototype::manualLinksDeletedWith($ids)), $user);

		foreach ($ids as $id) {
			// refused: an associated Device (a discovered Device with a manual link is refused above; model §6.7.5, FR-C O-13)
			self::call($visibility, static fn () => CTopologyPrototype::deleteDevice($id, (string) $user['username']));
		}

		CTopologyLinkWrites::auditDeleted($user, $links);

		$old = [];

		foreach ($before as $id => $device) {
			$old[$id] = self::auditObject($device);
		}

		self::audit($user, CAudit::ACTION_DELETE, [], $old);

		return ['deviceids' => $ids];
	}

	// --- topologydevice.allowhost ---------------------------------------------------------------------------------------------------------------------------------------------

	/**
	 * Task 232 (D133 item 4, API §6.1, access §3 "Allow creating the host again"): removes the `no_host` records whose keys find the Devices, so that discovery may create their hosts again. Write evidence on every
	 * Device of the call; a Device without such a record: no error, nothing changes. The audit record is the one of the decision write (CTopologyPrototype::removeNoHost), as for the other decision writes.
	 *
	 * @param array $params  {deviceids: [...]}
	 */
	public static function allowHost(array $params, array $user): array {
		if (!isset($params['deviceids']) || array_diff(array_keys($params), ['deviceids'])) {
			self::invalid('/', _('the parameter "deviceids" is expected'));
		}

		$ids = self::ids($params['deviceids'], '/deviceids');
		self::writable(new CTopologyVisibility($user), $ids);
		$visibility = new CTopologyVisibility($user);

		foreach ($ids as $id) {
			self::call($visibility, static fn () => CTopologyPrototype::removeNoHost($id));
		}

		return ['deviceids' => $ids];
	}

	/**
	 * topologydevice.denyhost (API 0.41 §6.1, D140 item 3): the `no_host` record of each Device (the opposite of allowhost). A Device with the record: no error, no change.
	 * Refused with an error that names the Device: no natural key, or represented by a host.
	 *
	 * @param array $params  {deviceids: [...]}
	 */
	public static function denyHost(array $params, array $user): array {
		if (!isset($params['deviceids']) || array_diff(array_keys($params), ['deviceids'])) {
			self::invalid('/', _('the parameter "deviceids" is expected'));
		}

		$ids = self::ids($params['deviceids'], '/deviceids');
		self::writable(new CTopologyVisibility($user), $ids);
		$visibility = new CTopologyVisibility($user);

		foreach ($ids as $id) {
			self::call($visibility, static fn () => CTopologyPrototype::addNoHost($id));
		}

		return ['deviceids' => $ids];
	}

	// --- topologydevice.merge -------------------------------------------------------------------------------------------------------------------------------------------------

	/** @param array $params  {deviceid, removeids: [...]} */
	public static function merge(array $params, array $user): array {
		if (!isset($params['deviceid'], $params['removeids']) || !is_array($params['removeids']) || array_diff(array_keys($params), ['deviceid', 'removeids'])) {
			self::invalid('/', _('the parameters "deviceid" and "removeids" are expected'));
		}

		$keep = self::ids([$params['deviceid']], '/deviceid')[0];
		$remove = array_values(array_diff(self::ids($params['removeids'], '/removeids'), [$keep]));

		if (!$remove) {
			self::invalid('/removeids', _('at least one Device other than "deviceid" is expected'));
		}

		$visibility = new CTopologyVisibility($user);
		self::writable($visibility, array_merge([$keep], $remove));      // write evidence on the kept and on every removed Device
		$before = self::facts(array_merge([$keep], $remove));
		self::call($visibility, static fn () => count($remove) === 1
			? CTopologyPrototype::mergeDevices($keep, $remove[0], (string) $user['username'])
			: CTopologyPrototype::mergeGroup($keep, $remove, (string) $user['username']));
		$after = self::facts([$keep]);

		// an update of the kept Device and a delete of each removed one, with the kept Device in the details (API §9; no new audit action)
		if (isset($after[$keep], $before[$keep])) {
			self::audit($user, CAudit::ACTION_UPDATE, [self::auditObject($after[$keep]) + ['merged_deviceids' => implode(',', $remove)]],
				[$keep => self::auditObject($before[$keep]) + ['merged_deviceids' => '']]);
		}

		$old = [];

		foreach ($remove as $id) {
			if (isset($before[$id])) {
				$old[$id] = self::auditObject($before[$id]) + ['merged_into' => $keep];
			}
		}

		self::audit($user, CAudit::ACTION_DELETE, [], $old);

		return ['deviceids' => [$keep]];
	}

	// --- topologydevice.dismissduplicate, revokedismissal ---------------------------------------------------------------------------------------------------------------------

	/** @param array $params  {deviceids: [2 or more]} */
	public static function dismissDuplicate(array $params, array $user): array {
		if (!isset($params['deviceids']) || array_diff(array_keys($params), ['deviceids'])) {
			self::invalid('/', _('the parameter "deviceids" is expected'));
		}

		$ids = self::ids($params['deviceids'], '/deviceids', 2);

		if (count($ids) < 2) {
			self::invalid('/deviceids', _('at least two different Devices are expected'));
		}

		$visibility = new CTopologyVisibility($user);
		self::writable($visibility, $ids);
		$before = self::dismissed($ids);
		self::call($visibility, static fn () => CTopologyPrototype::dismissGroup($ids, (string) $user['username']));
		self::auditDismissed($user, $ids, $before);

		return ['deviceids' => $ids];
	}

	/** @param array $params  {deviceids: [a, b]} */
	public static function revokeDismissal(array $params, array $user): array {
		if (!isset($params['deviceids']) || array_diff(array_keys($params), ['deviceids'])) {
			self::invalid('/', _('the parameter "deviceids" is expected'));
		}

		$ids = self::ids($params['deviceids'], '/deviceids', 2);

		if (count($ids) !== 2) {
			self::invalid('/deviceids', _('two different Devices are expected'));
		}

		$visibility = new CTopologyVisibility($user);
		self::writable($visibility, $ids);
		$before = self::dismissed($ids);
		self::call($visibility, static fn () => CTopologyPrototype::revokeDismissal($ids[0], $ids[1]));
		self::auditDismissed($user, $ids, $before);

		return ['deviceids' => $ids];
	}

	/** The "Not the same device" entries of the Devices (attrs.duplicate_dismissed): deviceid => [other deviceid, ...]. */
	private static function dismissed(array $ids): array {
		$result = array_fill_keys($ids, []);
		$result_set = DBselect('SELECT id,attrs FROM topo_nodes WHERE type='.zbx_dbstr('device').' AND '.dbConditionInt('id', $ids));

		while ($row = DBfetch($result_set)) {
			$attrs = json_decode((string) $row['attrs'], true) ?: [];

			foreach ($attrs['duplicate_dismissed'] ?? [] as $entry) {
				$result[(string) $row['id']][] = (string) ($entry['device_id'] ?? '');
			}

			sort($result[(string) $row['id']]);
		}

		return $result;
	}

	/**
	 * The audit records of "Not the same device" and its revocation: an UPDATE of each Device whose list of dismissed pairs changed (the field `duplicate_dismissed`, the Devices of the pairs), because the
	 * action changes the state of the two Devices (attrs.duplicate_dismissed) and writes the `not_same` decision record; Zabbix has no audit action of its own for it.
	 */
	private static function auditDismissed(array $user, array $ids, array $before): void {
		$after = self::dismissed($ids);
		$facts = self::facts($ids);
		$new = $old = [];

		foreach ($ids as $id) {
			if ($before[$id] !== $after[$id] && isset($facts[$id])) {
				$new[] = self::auditObject($facts[$id]) + ['duplicate_dismissed' => implode(',', $after[$id])];
				$old[$id] = self::auditObject($facts[$id]) + ['duplicate_dismissed' => implode(',', $before[$id])];
			}
		}

		self::audit($user, CAudit::ACTION_UPDATE, $new, $old);
	}

	// --- topologydevice.acceptchassis -----------------------------------------------------------------------------------------------------------------------------------------

	/** @param array $params  {deviceid} */
	public static function acceptChassis(array $params, array $user): array {
		if (!isset($params['deviceid']) || array_diff(array_keys($params), ['deviceid'])) {
			self::invalid('/', _('the parameter "deviceid" is expected'));
		}

		$id = self::ids([$params['deviceid']], '/deviceid')[0];
		$visibility = new CTopologyVisibility($user);
		$flags = $visibility->devices([$id]);

		if (!isset($flags[$id])) {
			self::noRights();
		}

		// API 0.26 §6.1 (D65, task 178): a Device that the user sees and that has no chassis change: the page's answer, before the check of the rights on the reporter host (a Device that the
		// user can't see got the permission error above, the same as an id that does not exist, access spec §2.4)
		if (!CTopologyPrototype::hasChassisChange($id)) {
			self::fail(_('This Device has no chassis change to accept.'));
		}

		// access spec §4: Manage topology + read-write on the REPORTER host (the host that the Device represents)
		$host = $flags[$id]['represented_hostid'];

		if ($host === null || !isset($visibility->readableHosts([$host], true)[$host])) {
			self::noRights();
		}

		$before = self::facts([$id]);
		self::call($visibility, static fn () => CTopologyPrototype::acceptChassis($id, (string) $user['username']));
		$after = self::facts([$id]);

		if (isset($before[$id], $after[$id])) {
			self::audit($user, CAudit::ACTION_UPDATE, [self::auditObject($after[$id])], [$id => self::auditObject($before[$id])]);
		}

		return ['deviceids' => [$id]];
	}
}
