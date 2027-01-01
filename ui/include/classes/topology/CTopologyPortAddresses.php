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
 * The IP addresses of Ports (model §5.1 "Address rows", D253): the current `address` rows of the rules of a host, on the Port of the host's Device with the same ifIndex. The run does not read
 * these rows. Only the rows of hosts that the user can read are given.
 */
class CTopologyPortAddresses {

	/**
	 * @param array $device_ids  Devices of the answer.
	 *
	 * @return array  deviceid => portid => [['address' => .., 'prefix_len' => int (-1: not known)], ...], IPv4 first, then in the order of the address
	 */
	public static function ofDevices(CTopologyVisibility $visibility, array $device_ids): array {
		$hosts = [];      // hostid => [deviceid => true]

		foreach (array_chunk(array_values(array_unique(array_map('strval', $device_ids))), 2000) as $chunk) {
			$result = DBselect('SELECT d.id,h.host_ref FROM topo_nodes d JOIN topo_nodes h ON h.id=d.represented_by_node_id AND h.type='.zbx_dbstr('host').
				' WHERE d.type='.zbx_dbstr('device').' AND '.dbConditionInt('d.id', $chunk)
			);

			while ($row = DBfetch($result, false)) {
				$hosts[(string) $row['host_ref']][(string) $row['id']] = true;
			}
		}

		if (!$hosts) {
			return [];
		}

		$rows = self::rowsOfHosts(array_keys($visibility->readableHosts(array_keys($hosts))));

		if (!$rows) {
			return [];
		}

		$device_of_host = [];

		foreach (array_intersect_key($hosts, $rows) as $hostid => $devices) {
			foreach ($devices as $deviceid => $unused) {
				$device_of_host[$deviceid] = (string) $hostid;
			}
		}

		$found = [];

		foreach (array_chunk(array_keys($device_of_host), 2000) as $chunk) {
			$result = DBselect('SELECT id,device_id,attrs FROM topo_nodes WHERE type='.zbx_dbstr('port').' AND '.dbConditionInt('device_id', $chunk));

			while ($row = DBfetch($result, false)) {
				$if_index = self::ifIndex(json_decode((string) $row['attrs'], true) ?: []);
				$list = $if_index !== 0 ? ($rows[$device_of_host[(string) $row['device_id']]][$if_index] ?? []) : [];

				if ($list) {
					$found[(string) $row['device_id']][(string) $row['id']] = $list;
				}
			}
		}

		return $found;
	}

	/** The ifIndex of a Port that the reporter's walk made; a manual Port has none. */
	public static function ifIndex(array $port_attrs): int {
		return ($port_attrs['source'] ?? null) === 'manual' ? 0 : (int) ($port_attrs['if_index'] ?? 0);
	}

	/** `10.0.0.1/24`; the address alone when the prefix length is not known. */
	public static function text(array $address): string {
		return $address['address'].($address['prefix_len'] >= 0 ? '/'.$address['prefix_len'] : '');
	}

	/** hostid => ifIndex => the addresses. */
	private static function rowsOfHosts(array $hostids): array {
		$result_rows = [];

		foreach (array_chunk($hostids, 1000) as $chunk) {
			$result = DBselect('SELECT i.hostid,r.if_index,r.row_json FROM topo_lld_row r JOIN items i ON i.itemid=r.itemid WHERE r.section='.ZBX_TOPOLOGY_SECTION_ADDRESS.
				' AND r.status=0 AND '.dbConditionId('i.hostid', $chunk)
			);

			while ($row = DBfetch($result, false)) {
				$values = json_decode((string) $row['row_json'], true) ?: [];
				$address = (string) ($values['ip_address'] ?? '');

				if ($address !== '') {
					// the same address from two rules is one
					$result_rows[(string) $row['hostid']][(int) $row['if_index']][$address] = ['address' => $address,
						'prefix_len' => array_key_exists('ip_prefix', $values) ? (int) $values['ip_prefix'] : -1
					];
				}
			}
		}

		foreach ($result_rows as $hostid => $ports) {
			foreach ($ports as $if_index => $list) {
				uksort($list, static fn(string $a, string $b): int => CTopologyAddress::sortKey($a) <=> CTopologyAddress::sortKey($b));
				$result_rows[$hostid][$if_index] = array_values($list);
			}
		}

		return $result_rows;
	}
}
