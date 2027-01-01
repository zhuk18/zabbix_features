<?php declare(strict_types = 0);
/*
** Zabbix topology: the stored links (model §3.3 `topo_link`, `topo_link_ack`; D240: one kind of link, the far Port can be not known).
**/

/**
 * All reads and writes of `topo_link` and `topo_link_ack`.
 *
 * A link as this class gives it: `id`, `src_id` (the near Port), `dst_id` (the far Port; null = not known), `src_device`, `dst_device` (the far Device, always), `created_at`, and `attrs` with the
 * values of the columns under the names that the readers use: discovered_via, last_seen, faded, far_port_reason (text), far_port_hint, ports_differ, created_by, created_at, accepted_at,
 * accepted_by (user name), accepted_userid, shadow_ack [{device_id, remote_key, at, by (user name), userid}]. A value that the link does not have is not in `attrs`.
 */
class CTopologyLinks {

	/** API §4.3: far_port_reason by its number. */
	public const FAR_PORT_REASONS = ['', 'port_unmatched', 'port_shared_id', 'lag_ambiguous', 'lldp_cdp_ports_differ', 'manual', 'fdb_mac_only', 'port_not_advertised', 'several_far_ports'];

	private const HINT_COLUMNS = ['far_port' => 'rem_port', 'far_port_descr' => 'rem_port_desc', 'far_port_type' => 'rem_port_type', 'lldp_port' => 'lldp', 'cdp_port' => 'cdp'];

	public static function reasonNumber(string $reason): string {
		$number = array_search($reason, self::FAR_PORT_REASONS, true);

		return (string) ($number === false ? 0 : $number);
	}

	/**
	 * @param string $where  SQL on `l` (topo_link) and `sp` (the node of the near Port); '' = all links
	 *
	 * @return array  linkid => link, by id
	 */
	public static function find(string $where = ''): array {
		$links = [];
		$result = DBselect(
			'SELECT l.topo_linkid,l.src_portid,l.dst_deviceid,l.dst_portid,l.discovered_via,l.last_seen,l.faded,l.far_port_reason,l.far_port,l.far_port_descr,l.far_port_type,l.lldp_port,'.
				'l.cdp_port,l.accepted_at,l.accepted_by,l.created_at,l.created_by,sp.device_id AS src_device'.
			' FROM topo_link l JOIN topo_nodes sp ON sp.id=l.src_portid'.
			($where === '' ? '' : ' WHERE '.$where).
			' ORDER BY l.topo_linkid'
		);
		$users = [];

		while ($row = DBfetch($result, false)) {
			$manual = $row['discovered_via'] === 'manual';
			$attrs = ['discovered_via' => (string) $row['discovered_via']];
			$hint = [];

			foreach (self::HINT_COLUMNS as $column => $key) {
				if ((string) $row[$column] !== '') {
					$hint[$key] = (string) $row[$column];
				}
			}

			if ($row['dst_portid'] === null) {
				$attrs['far_port_reason'] = self::FAR_PORT_REASONS[(int) $row['far_port_reason']] ?? '';

				if ($hint) {
					$attrs['far_port_hint'] = $hint;
				}
			}
			elseif ($hint) {
				$attrs['ports_differ'] = $hint;
			}

			if (!$manual || (int) $row['last_seen'] > 0) {
				$attrs['last_seen'] = (int) $row['last_seen'];
			}

			if ((int) $row['faded'] !== 0) {
				$attrs['faded'] = true;
			}

			if ($manual && (int) $row['created_at'] > 0) {
				$attrs['created_at'] = (int) $row['created_at'];

				if ($row['created_by'] !== null) {
					$attrs['created_by'] = (string) $row['created_by'];
				}
			}

			if ((int) $row['accepted_at'] > 0) {
				$attrs['accepted_at'] = (int) $row['accepted_at'];
				$attrs['accepted_userid'] = $row['accepted_by'] === null ? null : (string) $row['accepted_by'];

				if ($row['accepted_by'] !== null) {
					$users[(string) $row['accepted_by']] = true;
				}
			}

			$id = (string) $row['topo_linkid'];
			$links[$id] = ['id' => $id, 'src_id' => (string) $row['src_portid'], 'dst_id' => $row['dst_portid'] === null ? null : (string) $row['dst_portid'],
				'src_device' => $row['src_device'] === null ? null : (string) $row['src_device'], 'dst_device' => (string) $row['dst_deviceid'], 'created_at' => (int) $row['created_at'],
				'attrs' => $attrs
			];
		}

		if (!$links) {
			return [];
		}

		$acks = [];
		// without a condition every link is read: so are the acknowledgments, without a list of ids
		$result = DBselect('SELECT topo_linkid,topo_deviceid,remote_key,clock,userid FROM topo_link_ack'.
			($where === '' ? '' : ' WHERE '.dbConditionId('topo_linkid', array_keys($links))).
			' ORDER BY topo_linkid,clock,topo_deviceid');

		while ($row = DBfetch($result, false)) {
			$acks[(string) $row['topo_linkid']][] = $row;

			if ($row['userid'] !== null) {
				$users[(string) $row['userid']] = true;
			}
		}

		$names = [];

		if ($users) {
			$result = DBselect('SELECT userid,username FROM users WHERE '.dbConditionId('userid', array_keys($users)));

			while ($row = DBfetch($result, false)) {
				$names[(string) $row['userid']] = (string) $row['username'];
			}
		}

		foreach ($links as $id => &$link) {
			if (array_key_exists('accepted_at', $link['attrs'])) {
				$link['attrs']['accepted_by'] = $names[(string) $link['attrs']['accepted_userid']] ?? '';
			}

			foreach ($acks[$id] ?? [] as $row) {
				$link['attrs']['shadow_ack'][] = ['device_id' => (string) $row['topo_deviceid'], 'remote_key' => (string) $row['remote_key'], 'at' => (int) $row['clock'],
					'by' => $names[(string) $row['userid']] ?? '', 'userid' => $row['userid'] === null ? null : (string) $row['userid']
				];
			}
		}
		unset($link);

		return $links;
	}

	public static function get(string $linkid): ?array {
		return self::find(dbConditionId('l.topo_linkid', [$linkid]))[$linkid] ?? null;
	}

	/** The links with one of these Ports at either end. */
	public static function onPorts(array $portids): array {
		return $portids ? self::find('('.dbConditionId('l.src_portid', $portids).' OR '.dbConditionId('l.dst_portid', $portids).')') : [];
	}

	/** The links with an end on one of these Devices. */
	public static function onDevices(array $deviceids): array {
		return $deviceids ? self::find('('.dbConditionId('sp.device_id', $deviceids).' OR '.dbConditionId('l.dst_deviceid', $deviceids).')') : [];
	}

	/** The columns of a manual link that the caller sets; the rest keep their defaults. */
	public static function insert(string $src_portid, string $dst_deviceid, ?string $dst_portid, array $values): string {
		$ids = DB::insert('topo_link', [['src_portid' => $src_portid, 'dst_deviceid' => $dst_deviceid, 'dst_portid' => $dst_portid] + $values]);

		return (string) $ids[0];
	}

	/** @param array $values  column => value */
	public static function update(string $linkid, array $values): void {
		DB::update('topo_link', [['values' => $values + ['updated_at' => time()], 'where' => ['topo_linkid' => $linkid]]]);
	}

	/** The acknowledgments of the links go with them (foreign key). */
	public static function delete(array $linkids): void {
		if ($linkids) {
			DBexecute('DELETE FROM topo_link WHERE '.dbConditionId('topo_linkid', array_values($linkids)));
		}
	}

	public static function addAck(string $linkid, string $deviceid, string $remote_key, int $clock, ?string $userid): void {
		DB::insert('topo_link_ack', [['topo_linkid' => $linkid, 'topo_deviceid' => $deviceid, 'remote_key' => mb_substr($remote_key, 0, 300), 'clock' => $clock, 'userid' => $userid]], false);
	}

	public static function deleteAck(string $linkid, string $deviceid): void {
		DBexecute('DELETE FROM topo_link_ack WHERE '.dbConditionId('topo_linkid', [$linkid]).' AND '.dbConditionId('topo_deviceid', [$deviceid]));
	}
}
