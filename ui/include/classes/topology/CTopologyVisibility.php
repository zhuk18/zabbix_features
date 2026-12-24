<?php declare(strict_types = 0);
/*
** Zabbix topology: the visibility core of the API reads (task 165, plan D18 stage 3, row "144b"; access spec §3.1 to §3.4, §3.12; API spec §7.1).
**/


/**
 * Who sees what, by the rules of access spec §3, for one user (the `userData` of the API service):
 *  - a Device is visible when the user can read one of its evidence hosts (§3.2) and the host that it represents is not denied; a manual Device with no evidence host is visible to its creator;
 *    a Super admin sees every Device and no evidence is derived for them (API §7.1);
 *  - a discovered link is visible when both ends are and a readable reporter confirmed it (§3.4); a manual link when both ends are;
 *  - the values of a Device whose host the user can't read, or that has no host, come from the observations of the readable reporters only (§3.12).
 * The rights of the hosts are a join through the `ugsetid` of the user inside the query, the way CHost::get does it (D26 item 5); a short list of host ids is filtered by the same join.
 * The class reads `topo_*` and writes nothing. The evidence is derived for the Devices asked for only (a read by `deviceids`), never stored (F-4 stays after the freeze).
 */
class CTopologyVisibility {

	private bool $super;
	private int $ugsetid;
	private string $userid;
	private array $readable_cache = [];
	private array $denied_cache = [];

	/** @param array $user_data  CApiService::$userData: type, userid, ugsetid */
	public function __construct(array $user_data) {
		$this->super = (int) $user_data['type'] === USER_TYPE_SUPER_ADMIN;
		$this->ugsetid = (int) ($user_data['ugsetid'] ?? 0);
		$this->userid = (string) ($user_data['userid'] ?? '0');
	}

	/** An id column as the string of the id, null for NULL (DBfetch gives "0"). */
	private static function id($value): ?string {
		return $value === null || (string) $value === '' || (string) $value === '0' ? null : (string) $value;
	}

	public function isSuper(): bool {
		return $this->super;
	}

	public function userid(): string {
		return $this->userid;
	}

	/** SQL: the host ids that the user can read (read-write when $editable): the join of CHost::get; an empty set for a user with no user group rights. */
	public function readableHostSql(string $column, bool $editable = false): string {
		if ($this->super) {
			return '1=1';
		}

		if ($this->ugsetid == 0) {
			return '1=0';
		}

		return $column.' IN (SELECT hh.hostid FROM host_hgset hh JOIN permission p ON p.hgsetid=hh.hgsetid WHERE p.ugsetid='.$this->ugsetid.
			($editable ? ' AND p.permission='.PERM_READ_WRITE : '').')';
	}

	/** @return array  hostid => true for the hosts of the list that the user can read (read-write when $editable) */
	public function readableHosts(array $hostids, bool $editable = false): array {
		$hostids = array_values(array_unique(array_map('strval', $hostids)));
		$result = [];

		if (!$hostids) {
			return $result;
		}

		if ($this->super) {
			return array_fill_keys($hostids, true);
		}

		$cache_key = $editable ? 'w' : 'r';
		$missing = array_values(array_filter($hostids, fn ($id) => !array_key_exists($id, $this->readable_cache[$cache_key] ?? [])));

		if ($missing) {
			$found = [];
			$result_set = DBselect('SELECT h.hostid FROM hosts h WHERE '.dbConditionInt('h.hostid', $missing).' AND '.$this->readableHostSql('h.hostid', $editable));

			while ($row = DBfetch($result_set)) {
				$found[(string) $row['hostid']] = true;
			}

			foreach ($missing as $id) {
				$this->readable_cache[$cache_key][$id] = isset($found[$id]);
			}
		}

		foreach ($hostids as $id) {
			if ($this->readable_cache[$cache_key][$id]) {
				$result[$id] = true;
			}
		}

		return $result;
	}

	/**
	 * The hosts of the list that the user is denied: a host group of the host has the right "deny" (a row of `rights`) in a user group of the user. Deny wins over read (access spec §3.2).
	 * The tree does the same when it fills `permission` (CUser::addUgSetPermissions and createPermissions, CUser.php:1892 to 1966: per group the strongest right of the user groups of the
	 * user, deny first; a host set with a deny right has no row): there is NO inheritance from a parent group at read time. The rights of the subgroups are written when the user group is
	 * saved or when "Include subgroups" is used (CHostGroup::propagate, CHostGroup.php:1181 and inheritPermissions :1242, called by CControllerHostGroupUpdate.php:88): the topology reads the same rows
	 * and so follows them; a deny on the parent group alone does not hide a host of a child group (task 166 part 2, D51 item 5).
	 * "Not readable" is not "denied": the Device that such a host represents is visible, as a Device without a host, when an evidence host is readable.
	 *
	 * @return array  hostid => true
	 */
	public function deniedHosts(array $hostids): array {
		$hostids = array_values(array_unique(array_map('strval', $hostids)));

		if ($this->super || !$hostids) {
			return [];
		}

		$missing = array_values(array_filter($hostids, fn ($id) => !array_key_exists($id, $this->denied_cache)));

		if ($missing) {
			$found = [];
			$result_set = DBselect(
				'SELECT DISTINCT hg.hostid FROM hosts_groups hg'.
				' JOIN rights r ON r.id=hg.groupid AND r.permission='.PERM_DENY.
				' JOIN users_groups ug ON ug.usrgrpid=r.groupid AND ug.userid='.zbx_dbstr($this->userid).
				' WHERE '.dbConditionInt('hg.hostid', $missing)
			);

			while ($row = DBfetch($result_set)) {
				$found[(string) $row['hostid']] = true;
			}

			foreach ($missing as $id) {
				$this->denied_cache[$id] = isset($found[$id]);
			}
		}

		$result = [];

		foreach ($hostids as $id) {
			if ($this->denied_cache[$id]) {
				$result[$id] = true;
			}
		}

		return $result;
	}

	/** @return array  proxyid => true for the proxies of the list that the user can read (access spec §1: proxy.get by the proxy rights of the user groups, usrgrp_proxy) */
	public function readableProxies(array $proxyids): array {
		return $this->readableObjects($proxyids, 'proxy', static fn (array $ids): array => API::Proxy()->get(['output' => ['proxyid'], 'proxyids' => $ids, 'preservekeys' => true]));
	}

	/** @return array  proxy_groupid => true for the proxy groups of the list that the user can read (proxygroup.get, usrgrp_proxy_group) */
	public function readableProxyGroups(array $groupids): array {
		return $this->readableObjects($groupids, 'proxy_group', static fn (array $ids): array => API::ProxyGroup()->get(['output' => ['proxy_groupid'], 'proxy_groupids' => $ids, 'preservekeys' => true]));
	}

	private function readableObjects(array $ids, string $kind, callable $get): array {
		$ids = array_values(array_unique(array_map('strval', $ids)));

		if (!$ids) {
			return [];
		}

		if ($this->super) {
			return array_fill_keys($ids, true);
		}

		$missing = array_values(array_filter($ids, fn ($id) => !array_key_exists($id, $this->readable_cache[$kind] ?? [])));

		if ($missing) {
			$found = $get($missing);

			foreach ($missing as $id) {
				$this->readable_cache[$kind][$id] = array_key_exists($id, $found);
			}
		}

		$result = [];

		foreach ($ids as $id) {
			if ($this->readable_cache[$kind][$id]) {
				$result[$id] = true;
			}
		}

		return $result;
	}

	/**
	 * The Devices that the user sees, among $device_ids (null: every Device).
	 *
	 * @return array  deviceid => ['represented_hostid' => ?string, 'host_readable' => bool, 'evidence' => [hostid => true], 'manual' => bool, 'editable' => bool]
	 */
	public function devices(?array $device_ids = null): array {
		$device_ids = $device_ids === null ? null : array_values(array_unique(array_map('strval', $device_ids)));
		$where = $device_ids === null ? '' : ' AND '.dbConditionInt('d.id', $device_ids);

		if ($device_ids !== null && !$device_ids) {
			return [];
		}

		$devices = [];
		$result_set = DBselect(
			'SELECT d.id,d.attrs,h.host_ref AS represented_hostid,h.proxy_ref AS represented_proxyid'.
			' FROM topo_nodes d LEFT JOIN topo_nodes h ON h.id=d.represented_by_node_id WHERE d.type='.zbx_dbstr('device').$where
		);

		while ($row = DBfetch($result_set)) {
			$attrs = json_decode((string) $row['attrs'], true) ?: [];
			$devices[(string) $row['id']] = [
				// DBfetch gives a NULL column as "0": a Device that represents no host has no represented_hostid
				'represented_hostid' => self::id($row['represented_hostid']),
				'represented_proxyid' => self::id($row['represented_proxyid']),
				'manual' => ($attrs['source'] ?? null) === 'manual', 'created_by' => (string) ($attrs['created_by'] ?? ''),
				'host_readable' => true, 'evidence' => [], 'editable' => true
			];
		}

		if ($this->super) {
			return $devices;
		}

		$evidence = $this->evidence($device_ids);      // null: every Device, with no list of ids in the queries
		$all_hosts = [];

		foreach ($devices as $id => $device) {
			$devices[$id]['evidence'] = $evidence[$id] ?? [];
			$all_hosts = array_merge($all_hosts, array_keys($devices[$id]['evidence']));

			if ($device['represented_hostid'] !== null) {
				$all_hosts[] = $device['represented_hostid'];
			}
		}

		$readable = $this->readableHosts($all_hosts);
		$writable = $this->readableHosts($all_hosts, true);
		$denied = $this->deniedHosts(array_filter(array_column($devices, 'represented_hostid')));
		$visible = [];

		foreach ($devices as $id => $device) {
			$represented = $device['represented_hostid'];

			if ($represented !== null && isset($denied[$represented])) {
				continue;
			}

			$readable_evidence = array_intersect_key($device['evidence'], $readable);
			$sees = (bool) $readable_evidence || ($device['manual'] && !$device['evidence'] && $device['created_by'] === $this->userid);

			if (!$sees) {
				continue;
			}

			// access spec §4 write evidence: read-write on the host that it represents; else on at least one evidence host; a manual Device with no evidence host: its creator
			$device['host_readable'] = $represented !== null && isset($readable[$represented]);
			$device['editable'] = $represented !== null
				? isset($writable[$represented])
				: ((bool) array_intersect_key($device['evidence'], $writable) || ($device['manual'] && !$device['evidence'] && $device['created_by'] === $this->userid));
			$visible[$id] = $device;
		}

		return $visible;
	}

	/**
	 * Access spec §3.2: the evidence hosts of the Devices (not filtered by the rights of the user): the host that the Device represents; the reporter of every observation that names the Device;
	 * the reporters of the other end of every link of the Device that the reporter of the other end confirmed (a non-null side value); and, for a manual Device, the evidence hosts of the
	 * discovered Devices that its group of manual Devices is joined to by manual links (0.13).
	 *
	 * @return array  deviceid => [hostid => true]
	 */
	public function evidence(?array $device_ids): array {
		if ($device_ids === null) {
			$ids = null;
		}
		else {
			$ids = array_values(array_unique(array_map('strval', $device_ids)));

			if (!$ids) {
				return [];
			}
		}

		return $this->addManualGroups($this->evidenceBase($ids));
	}

	/** SQL: the column is in the list of ids; no condition for null (every Device: a list of 14 000 ids is a query of its own that the frontend keeps in memory). */
	private static function in(string $column, ?array $ids): string {
		return $ids === null ? '1=1' : dbConditionInt($column, $ids);
	}

	/** The hosts that report on the Devices (they are the "reporter" of a side value): the host that the Device represents and the host of every observation that is made on a port of the Device. */
	public function reportersOf(?array $device_ids): array {
		$device_ids = $device_ids === null ? null : array_values(array_unique(array_map('strval', $device_ids)));
		$result = [];

		if ($device_ids !== null && !$device_ids) {
			return $result;
		}

		$result_set = DBselect(
			'SELECT d.id,h.host_ref FROM topo_nodes d JOIN topo_nodes h ON h.id=d.represented_by_node_id'.
			' WHERE d.type='.zbx_dbstr('device').' AND h.type='.zbx_dbstr('host').' AND '.self::in('d.id', $device_ids)
		);

		while ($row = DBfetch($result_set)) {
			$result[(string) $row['id']][(string) $row['host_ref']] = true;
		}

		$result_set = DBselect(
			'SELECT DISTINCT p.device_id,i.hostid FROM topo_link_state o JOIN topo_lld_row lr ON lr.topo_lld_rowid=o.row_id JOIN items i ON i.itemid=lr.itemid JOIN topo_nodes p ON p.id=o.local_port_id'.
			' WHERE '.self::in('p.device_id', $device_ids)
		);

		while ($row = DBfetch($result_set)) {
			$result[(string) $row['device_id']][(string) $row['hostid']] = true;
		}

		return $result;
	}

	/** Access spec §3.2 (0.13): the manual Devices joined by manual links share the evidence hosts of the discovered Devices that the group is joined to by a manual link. */
	private function addManualGroups(array $ev): array {
		$manual = [];
		$all_manual = [];
		$result_set = DBselect('SELECT d.id FROM topo_nodes d WHERE d.type='.zbx_dbstr('device').' AND '.CTopologyJson::text('d.attrs', '$.source').'='.zbx_dbstr('manual'));

		while ($row = DBfetch($result_set)) {
			$all_manual[(string) $row['id']] = true;

			if (isset($ev[(string) $row['id']])) {
				$manual[(string) $row['id']] = true;
			}
		}

		if (!$manual) {
			return $ev;
		}

		// the manual links of the manual Devices (both ends are Devices: a manual link is a physical_link between Ports or a device_link)
		$edges = [];
		$result_set = DBselect(
			'SELECT sp.device_id AS d1,CASE WHEN e.type='.zbx_dbstr('device_link').' THEN e.dst_id ELSE dp.device_id END AS d2'.
			' FROM topo_edges e JOIN topo_nodes sp ON sp.id=e.src_id LEFT JOIN topo_nodes dp ON dp.id=e.dst_id'.
			' WHERE e.type IN ('.zbx_dbstr('physical_link').','.zbx_dbstr('device_link').') AND '.CTopologyJson::text('e.attrs', '$.discovered_via').'='.zbx_dbstr('manual')
		);

		while ($row = DBfetch($result_set)) {
			if ($row['d1'] !== null && $row['d2'] !== null) {
				$edges[] = [(string) $row['d1'], (string) $row['d2']];
			}
		}

		// components of the manual Devices joined by manual links, and the discovered Devices that they touch
		$neighbors = [];

		foreach ($edges as [$a, $b]) {
			$neighbors[$a][$b] = true;
			$neighbors[$b][$a] = true;
		}

		$seen = [];

		foreach (array_keys($manual) as $start) {
			if (isset($seen[$start])) {
				continue;
			}

			$group = [];
			$touched = [];
			$queue = [$start];
			$seen[$start] = true;

			while ($queue) {
				$current = array_pop($queue);
				$group[] = $current;

				foreach (array_keys($neighbors[$current] ?? []) as $other) {
					if (isset($all_manual[$other])) {
						if (!isset($seen[$other])) {
							$seen[$other] = true;
							$queue[] = $other;
						}
					}
					else {
						$touched[$other] = true;
					}
				}
			}

			if ($touched) {
				$touched_evidence = $this->evidenceWithoutGroups(array_keys($touched));
				$hosts = [];

				foreach ($touched_evidence as $set) {
					$hosts += $set;
				}

				foreach ($group as $member) {
					if (isset($ev[$member])) {
						$ev[$member] += $hosts;
					}
				}
			}
		}

		return $ev;
	}

	/** The evidence of discovered Devices by the first three rules of §3.2 only (a discovered Device gets none through a manual link). */
	private function evidenceWithoutGroups(array $device_ids): array {
		return $this->evidenceBase(array_map('strval', $device_ids));
	}

	private function evidenceBase(?array $ids): array {
		if ($ids === null) {
			$ids_all = [];
			$result_set = DBselect('SELECT d.id FROM topo_nodes d WHERE d.type='.zbx_dbstr('device'));

			while ($row = DBfetch($result_set)) {
				$ids_all[] = (string) $row['id'];
			}

			$ev = array_fill_keys($ids_all, []);
		}
		else {
			$ev = array_fill_keys($ids, []);
		}

		$result_set = DBselect(
			'SELECT d.id,h.host_ref FROM topo_nodes d JOIN topo_nodes h ON h.id=d.represented_by_node_id'.
			' WHERE d.type='.zbx_dbstr('device').' AND h.type='.zbx_dbstr('host').' AND '.self::in('d.id', $ids)
		);

		while ($row = DBfetch($result_set)) {
			$ev[(string) $row['id']][(string) $row['host_ref']] = true;
		}

		$result_set = DBselect('SELECT DISTINCT o.device_id,i.hostid FROM topo_link_state o JOIN topo_lld_row lr ON lr.topo_lld_rowid=o.row_id JOIN items i ON i.itemid=lr.itemid WHERE '.self::in('o.device_id', $ids));

		while ($row = DBfetch($result_set)) {
			$ev[(string) $row['device_id']][(string) $row['hostid']] = true;
		}

		$end_sql = 'CASE WHEN e.type='.zbx_dbstr('device_link').' THEN e.dst_id ELSE dp.device_id END';
		$result_set = DBselect(
			'SELECT e.attrs,sp.device_id AS d1,'.$end_sql.' AS d2'.
			' FROM topo_edges e JOIN topo_nodes sp ON sp.id=e.src_id LEFT JOIN topo_nodes dp ON dp.id=e.dst_id'.
			' WHERE e.type IN ('.zbx_dbstr('physical_link').','.zbx_dbstr('device_link').')'.
			($ids === null ? '' : ' AND ('.dbConditionInt('sp.device_id', $ids).' OR '.dbConditionInt($end_sql, $ids).')')
		);
		$links = [];

		while ($row = DBfetch($result_set)) {
			$attrs = json_decode((string) $row['attrs'], true) ?: [];

			if ($row['d1'] !== null && $row['d2'] !== null && ($attrs['discovered_via'] ?? '') !== 'manual') {
				$links[] = [(string) $row['d1'], (string) $row['d2'], ($attrs['last_seen_src'] ?? null) !== null, ($attrs['last_seen_dst'] ?? null) !== null];
			}
		}

		$reporters = null;

		if ($ids === null) {
			$reporters = $this->reportersOf(null);
		}
		else {
			$ends = [];

			foreach ($links as [$d1, $d2]) {
				$ends[$d1] = $ends[$d2] = true;
			}

			$reporters = $this->reportersOf(array_keys($ends));
		}

		foreach ($links as [$d1, $d2, $src, $dst]) {
			if ($src && isset($ev[$d2])) {
				$ev[$d2] += $reporters[$d1] ?? [];
			}

			if ($dst && isset($ev[$d1])) {
				$ev[$d1] += $reporters[$d2] ?? [];
			}
		}

		return $ev;
	}
}
