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
 * The texts of the results of the observations, one place for the list Topology observations (UI spec §12.11) and the window Last run (§12.7). All of them are plain text: the values that a
 * neighbor announced are data, and the caller puts them into tags that escape them.
 *
 * The list is open to every user type, so what names a Device or a link goes through restrict() first: CTopologyPrototype::getObservations() checks only the host of the rule.
 */
final class CTopologyObservationText {

	/**
	 * @return array  outcome name => label, in the order of CTopologyRunSummary::OUTCOMES
	 */
	public static function outcomes(): array {
		return [
			'applied' => _('Applied'), 'device_only' => _('Device only'), 'shadowed' => _('Shadowed'), 'conflict' => _('Conflict'), 'ambiguous' => _('Ambiguous'), 'old_snapshot' => _('Old data'),
			'port_limit' => _('Too many neighbors'), 'local_port_unresolved' => _('Local port unresolved'), 'duplicate_claim' => _('Duplicate claim')
		];
	}

	/**
	 * The observations with only what the user may see (access spec §3.4, §3.8, §3.12). A Device that the user can't see is left out (`remote_device` null: the caller shows the values of the row);
	 * a blocking link that the user can't see keeps no ends; the other neighbors of an ambiguous port are named as the user sees them.
	 *
	 * @param array $observations  rows of CTopologyPrototype::getObservations()
	 * @param array $user_data     type, userid, ugsetid
	 */
	public static function restrict(array $observations, array $user_data): array {
		$visibility = new CTopologyVisibility($user_data);

		if ($visibility->isSuper() || !$observations) {
			return $observations;
		}

		$reader = new CTopologyReader($visibility);
		$edge_ids = $port_ids = $device_ids = [];

		foreach ($observations as $observation) {
			if ($observation['remote_device'] !== null) {
				$device_ids[] = (string) $observation['remote_device']['id'];
			}

			if (($observation['reason']['type'] ?? null) === 'blocking_link') {
				$edge_ids[] = (string) $observation['reason']['edge_id'];
			}
			elseif (($observation['reason']['type'] ?? null) === 'other_neighbors') {
				$port_ids[] = (string) $observation['local_port']['id'];
			}
		}

		$links = $edge_ids ? $reader->linkObjects(array_values(array_unique($edge_ids)), null, null, null, false) : [];

		foreach ($links as $link) {
			$device_ids[] = $link['src_deviceid'];
			$device_ids[] = $link['dst_deviceid'];
		}

		$others = [];

		if ($port_ids) {
			$cursor = DBselect('SELECT o.id,o.local_port_id,o.remote_key,o.remote_attrs,o.device_id FROM topo_observations o WHERE '.
				dbConditionId('o.local_port_id', array_values(array_unique($port_ids))).' AND o.outcome='.zbx_dbstr('ambiguous'));

			while ($other = DBfetch($cursor, false)) {
				$others[$other['local_port_id']][$other['id']] = $other;

				if ($other['device_id'] !== null) {
					$device_ids[] = (string) $other['device_id'];
				}
			}
		}

		// the Devices that the user sees, with the names that the user may read
		$devices = $reader->deviceObjects($reader->visibleDevices(array_values(array_unique($device_ids))));
		$ports = [];

		if ($links) {
			$end_ids = array_merge(array_column($links, 'src_portid'), array_column($links, 'dst_portid'));
			$cursor = DBselect('SELECT id,attrs FROM topo_nodes WHERE '.dbConditionId('id', array_values(array_unique($end_ids))));

			while ($port = DBfetch($cursor, false)) {
				$ports[$port['id']] = (string) (json_decode((string) $port['attrs'], true)['name'] ?? '?');
			}
		}

		foreach ($observations as &$observation) {
			if ($observation['remote_device'] !== null) {
				$id = (string) $observation['remote_device']['id'];
				$observation['remote_device'] = array_key_exists($id, $devices) ? ['id' => $id, 'name' => $devices[$id]['name']] : null;
			}

			if (($observation['reason']['type'] ?? null) === 'blocking_link') {
				$link = $links[$observation['reason']['edge_id']] ?? null;
				$ends = [];

				if ($link !== null) {
					foreach ([['src_deviceid', 'src_portid'], ['dst_deviceid', 'dst_portid']] as [$device, $port]) {
						$ends[] = trim(($devices[$link[$device]]['name'] ?? '?').' '.($ports[$link[$port]] ?? ''));
					}
				}

				$observation['reason']['ends'] = $ends;
			}
			elseif (($observation['reason']['type'] ?? null) === 'other_neighbors') {
				$names = [];

				foreach ($others[$observation['local_port']['id']] ?? [] as $id => $other) {
					if ((string) $id !== (string) $observation['id']) {
						$names[] = $devices[$other['device_id']]['name'] ?? self::claimedName((string) $other['remote_attrs'], (string) $other['remote_key']);
					}
				}

				$observation['reason']['neighbors'] = $names;
			}
		}
		unset($observation);

		return $observations;
	}

	/** The name of the Device for the filter "Device" of the list; "#<id>" when the user can't see it. */
	public static function deviceName(string $deviceid, array $user_data): string {
		$reader = new CTopologyReader(new CTopologyVisibility($user_data));
		$devices = $reader->deviceObjects($reader->visibleDevices([$deviceid]));

		return $devices[$deviceid]['name'] ?? '#'.$deviceid;
	}

	/** The name of the Port with its Device for the filter "Port" of the list; "#<id>" when the user can't see it. */
	public static function portName(string $portid, array $user_data): string {
		$port = DBfetch(DBselect('SELECT device_id FROM topo_nodes WHERE type='.zbx_dbstr('port').' AND id='.zbx_dbstr($portid)), false);

		if (!$port || $port['device_id'] === null) {
			return '#'.$portid;
		}

		$reader = new CTopologyReader(new CTopologyVisibility($user_data));
		$visible = $reader->visibleDevices([(string) $port['device_id']]);
		$ports = $reader->portObjects($visible, $reader->linkObjects(null, null, [$portid], null, false), [$portid]);

		if (!array_key_exists($portid, $ports)) {
			return '#'.$portid;
		}

		$devices = $reader->deviceObjects($visible);

		return $devices[$port['device_id']]['name'].' '.($ports[$portid]['name'] !== '' ? $ports[$portid]['name'] : '#'.$portid);
	}

	/** What a row says about its neighbor: its name, else its hardware ID or address. */
	private static function claimedName(string $remote_attrs, string $remote_key): string {
		$attrs = json_decode($remote_attrs, true) ?: [];

		foreach (['rem_sysname', 'rem_chassis', 'rem_mgmt_ip'] as $name) {
			if (($attrs[$name] ?? '') !== '') {
				return (string) $attrs[$name];
			}
		}

		return $remote_key;
	}

	/**
	 * Why a result is what it is; '' when there is nothing to add.
	 *
	 * @param array  $observation  a row of CTopologyPrototype::getObservations()
	 * @param string $neighbor     the name of the neighbor as the caller shows it
	 */
	public static function reason(array $observation, string $neighbor): string {
		if (($observation['reason']['type'] ?? null) === 'blocking_link') {
			return $observation['reason']['ends']
				? _s('Blocked by the link %1$s', implode(' – ', $observation['reason']['ends']))
				: _('Blocked by a link');
		}

		if (($observation['reason']['type'] ?? null) === 'other_neighbors') {
			return $observation['reason']['neighbors']
				? _s('Other neighbors on the port: %1$s', implode(', ', $observation['reason']['neighbors']))
				: _('Several claims on the port');
		}

		switch ($observation['outcome']) {
			case 'old_snapshot':
				return _('The snapshot is older than the freshness threshold: the row is used for no link and no Device');

			case 'local_port_unresolved':
				$reasons = ['name_on_several_ports' => _('The name of the local port is on several ports of the reporter'),
					'if_index_missing' => _('The local port number is no ifIndex of the reporter and no name matches'),
					'no_ports' => _('The reporter has no Ports snapshot'), 'name_not_found' => _('No port of the reporter has this name')
				];

				return ($reasons[$observation['reason']['reason'] ?? ''] ?? (string) ($observation['reason']['reason'] ?? '')).'. '.
					_('The row is used for no link and no Device.');

			case 'port_limit':
				return _('The reporter port has more neighbors than the limit: the row finds no Device, so none is made and no link');
		}

		if (($observation['far_port_reason'] ?? null) === 'port_not_advertised') {
			// 2.181 (D129, §4)
			return _s('%1$s does not advertise its port to %2$s. The link is drawn to the device.', $neighbor, $observation['reporter']['name']);
		}

		return $observation['outcome'] === 'device_only' ? _('No far port in the claim: no link') : '';
	}
}
