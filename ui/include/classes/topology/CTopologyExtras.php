<?php declare(strict_types = 0);
/*
** Zabbix topology: the selects of row "144c" (task 166, plan D18 stage 3 part 2; API spec §4.1 to §4.3, §5.1 to §5.3, §7.1; access spec §3.3, §3.5, §3.8, §3.9, §3.12).
**/

/**
 * The selects of the Device, the Port and the link that need more than the objects of CTopologyReader: addresses, duplicate candidates, the items, the load and the interfaces of a Port, the
 * severity, the load, the acknowledgments and the hidden neighbors of a link. Each reads with the rights of the user of the call (the API::Item, API::Trigger, API::Problem and the visibility of
 * CTopologyVisibility): an object that the user can't see is not in the answer and leaves no count.
 */
class CTopologyExtras {

	public const DUPLICATE_REASONS = ['same_address' => '0', 'same_name' => '1', 'reporters_share_key' => '2', 'reporter_key_shared' => '3', 'key_shared' => '4', 'reporter_cdp_key' => '5',
		'reporter_chassis_change' => '6'
	];

	/** The attrs of the Devices: deviceid => attrs. */
	private static function attrsOf(array $device_ids): array {
		$result = [];

		foreach (array_chunk(array_values(array_unique(array_map('strval', $device_ids))), 2000) as $chunk) {
			$result_set = DBselect('SELECT id,attrs FROM topo_nodes WHERE type='.zbx_dbstr('device').' AND '.dbConditionInt('id', $chunk));

			while ($row = DBfetch($result_set)) {
				$result[(string) $row['id']] = json_decode((string) $row['attrs'], true) ?: [];
			}
		}

		return $result;
	}

	/**
	 * API §5.1 `selectAddresses` (model §11 `addresses`): `{address, family, management, link_local, not_reported_now, sources: [{hostid, portid, source}]}`. Only sources whose reporter the user can
	 * read; the management address is the one the user sees as `mgmt_ip` of the Device (access spec §3.12).
	 *
	 * @param array $rows  deviceid => the object of CTopologyReader::deviceObjects
	 *
	 * @return array  deviceid => the lines
	 */
	public static function addresses(CTopologyReader $reader, array $rows): array {
		$result = [];
		$lines = [];

		foreach (array_chunk(array_keys($rows), 2000) as $chunk) {
			$observations = [];
			$result_set = DBselect('SELECT o.device_id,o.local_port_id,o.remote_attrs,i.hostid FROM topo_link_state o JOIN topo_lld_row lr ON lr.topo_lld_rowid=o.row_id JOIN items i ON i.itemid=lr.itemid WHERE lr.status=0 AND '.dbConditionInt('o.device_id', $chunk));

			while ($row = DBfetch($result_set)) {
				$observations[] = $row;
			}

			$readable = $reader->visibility()->readableHosts(array_unique(array_column($observations, 'hostid')));

			foreach ($observations as $row) {
				if (!isset($readable[(string) $row['hostid']])) {
					continue;
				}

				$remote = json_decode((string) $row['remote_attrs'], true) ?: [];
				$found = [];

				if (is_string($remote['rem_man_addrs'] ?? null)) {
					$found = CTopologyAddress::decodeEntries($remote['rem_man_addrs']);
				}

				if (is_string($remote['rem_mgmt_ip'] ?? null) && ($text = CTopologyAddress::ipText($remote['rem_mgmt_ip'])) !== null) {
					$found[] = ['address' => $text, 'family' => str_contains($text, ':') ? 6 : 4];
				}

				foreach ($found as $entry) {
					if (!CTopologyAddress::isHidden($entry['address'])) {
						$id = (string) $row['device_id'];
						$lines[$id][$entry['address']]['family'] = (int) $entry['family'];
						$lines[$id][$entry['address']]['sources'][$row['hostid'].'|'.$row['local_port_id'].'|'.($remote['source'] ?? 'lldp')] = [
							'hostid' => (string) $row['hostid'], 'portid' => (string) (int) $row['local_port_id'], 'source' => (string) ($remote['source'] ?? 'lldp')
						];
					}
				}
			}
		}

		foreach ($rows as $id => $row) {
			$mgmt = (string) $row['mgmt_ip'];
			$mgmt = $mgmt !== '' && CTopologyAddress::ipText($mgmt) !== null && !CTopologyAddress::isHidden($mgmt) ? $mgmt : null;
			$mine = $lines[(string) $id] ?? [];

			if ($mgmt !== null && !isset($mine[$mgmt])) {
				$mine[$mgmt] = ['family' => str_contains($mgmt, ':') ? 6 : 4, 'sources' => []];
			}

			uksort($mine, static function (string $a, string $b) use ($mgmt): int {
				return [$a === $mgmt ? 0 : 1, CTopologyAddress::sortKey($a)] <=> [$b === $mgmt ? 0 : 1, CTopologyAddress::sortKey($b)];
			});

			$list = [];

			foreach ($mine as $address => $line) {
				$sources = array_values($line['sources']);
				usort($sources, static fn (array $a, array $b): int => [$a['hostid'], $a['portid'], $a['source']] <=> [$b['hostid'], $b['portid'], $b['source']]);
				$list[] = ['address' => (string) $address, 'family' => (string) $line['family'], 'management' => $address === $mgmt ? '1' : '0',
					'link_local' => CTopologyAddress::isLinkLocal((string) $address) ? '1' : '0', 'not_reported_now' => $address === $mgmt && !$sources ? '1' : '0', 'sources' => $sources
				];
			}

			$result[(string) $id] = $list;
		}

		return $result;
	}

	/**
	 * API §5.1 `selectDuplicateCandidates` and `selectDismissed`, and the filter `with_duplicates`: the pairs that the ingest stored on the Device (`attrs.duplicate_candidates`,
	 * `attrs.duplicate_dismissed`), only when both Devices of the pair are visible (access spec §3.9). A candidate whose key or value is a key that API §7.1 hides is given without them.
	 *
	 * @param array $device_ids  the Devices of the answer (all visible)
	 *
	 * @return array  deviceid => ['candidates' => [{deviceid, reason, key, value}], 'dismissed' => [{deviceid, created_at, created_by}]]
	 */
	public static function duplicates(CTopologyReader $reader, array $device_ids): array {
		$attrs = self::attrsOf($device_ids);
		$others = [];

		foreach ($attrs as $a) {
			foreach ($a['duplicate_candidates'] ?? [] as $candidate) {
				$others[(string) ($candidate['device_id'] ?? '')] = true;
			}

			foreach ($a['duplicate_dismissed'] ?? [] as $entry) {
				$others[(string) ($entry['device_id'] ?? '')] = true;
			}
		}

		unset($others['']);
		$visible = $others ? $reader->visibleDevices(array_keys($others)) : [];
		$users = [];

		foreach ($attrs as $a) {
			foreach ($a['duplicate_dismissed'] ?? [] as $entry) {
				if (($entry['by'] ?? '') !== '') {
					$users[(string) $entry['by']] = true;
				}
			}
		}

		$user_ids = $reader->userIdsByName(array_keys($users));      // the entries store the user NAME; the API gives the userid, 0 for a user the viewer can't see (access spec §3.11, C-270)
		$result = [];

		foreach ($attrs as $id => $a) {
			$candidates = $dismissed = [];

			foreach ($a['duplicate_candidates'] ?? [] as $candidate) {
				$other = (string) ($candidate['device_id'] ?? '');

				if ($other !== '' && isset($visible[$other])) {
					$value = (string) ($candidate['value'] ?? '');
					$hidden = $reader->keyHidden($value);
					$candidates[] = ['deviceid' => $other, 'reason' => self::DUPLICATE_REASONS[(string) ($candidate['reason'] ?? '')] ?? '0',
						'key' => $hidden ? '' : (string) ($candidate['key'] ?? ''), 'value' => $hidden ? '' : $value
					];
				}
			}

			foreach ($a['duplicate_dismissed'] ?? [] as $entry) {
				$other = (string) ($entry['device_id'] ?? '');

				if ($other !== '' && isset($visible[$other])) {
					$dismissed[] = ['deviceid' => $other, 'created_at' => (string) (int) ($entry['at'] ?? 0), 'created_by' => $user_ids[(string) ($entry['by'] ?? '')] ?? '0'];
				}
			}

			$result[(string) $id] = ['candidates' => $candidates, 'dismissed' => $dismissed];
		}

		return $result;
	}

	/**
	 * API §5.2 `selectItems`, `selectLoad`, `selectInterfaces` of Ports. The items are those that the user can read (API::Item); a Port of a Device whose host the user can't read, or that has no host,
	 * has none (API §7.1, access spec §3.12).
	 *
	 * @param array $ports    portid => the object of CTopologyReader::portObjects
	 * @param array $visible  deviceid => the flags of CTopologyVisibility::devices
	 *
	 * @return array  portid => ['items' => [{itemid, key_}], 'reason' => ?string, 'load' => ?array, 'interfaces' => ?array]
	 */
	public static function portReads(CTopologyReader $reader, array $ports, array $visible, bool $items, bool $load, bool $interfaces): array {
		$super = $reader->visibility()->isSuper();
		$result = [];
		$open = [];

		foreach ($ports as $id => $port) {
			$device = $visible[$port['deviceid']] ?? null;
			$restricted = !$super && ($device === null || (!$device['host_readable'] && !$device['manual']));
			$result[(string) $id] = ['items' => [], 'reason' => $restricted ? 'no_items' : null, 'load' => null, 'interfaces' => null, 'restricted' => $restricted];

			if (!$restricted) {
				$open[] = (string) $id;
			}
		}

		if (($items || $load) && $open) {
			$found = CTopologyPrototype::portItems($open);
			$all = [];

			foreach ($found as $entry) {
				$all = array_merge($all, $entry['itemids']);
			}

			$readable = [];

			foreach (array_chunk(array_values(array_unique($all)), 2000) as $chunk) {
				foreach (API::Item()->get(['output' => ['itemid', 'key_'], 'itemids' => $chunk, 'preservekeys' => true]) as $item) {
					$readable[(string) $item['itemid']] = (string) $item['key_'];
				}
			}

			$itemids_by_port = [];

			foreach ($found as $id => $entry) {
				$mine = array_values(array_filter(array_map('strval', $entry['itemids']), static fn (string $itemid): bool => isset($readable[$itemid])));
				$result[(string) $id]['items'] = array_map(static fn (string $itemid): array => ['itemid' => $itemid, 'key_' => $readable[$itemid]], $mine);
				$result[(string) $id]['reason'] = $mine ? null : ($entry['reason'] ?? 'no_items');
				$itemids_by_port[(string) $id] = $mine;
			}

			if ($load) {
				// model §4.8: a Port with no known speed, or with no value of its items in the window, has no load: null (not an object of zeros); a value that is known and 0 stays "0"
				foreach (CTopologyPrototype::getPortLoads(array_filter($itemids_by_port)) as $id => $l) {
					if ($l['percent'] === null) {
						continue;
					}

					$result[(string) $id]['load'] = ['bits_in' => $l['in'] === null ? null : (string) $l['in'], 'bits_out' => $l['out'] === null ? null : (string) $l['out'],
						'speed' => (string) $l['speed'], 'utilization' => (string) $l['percent']
					];
				}
			}
		}

		if ($interfaces) {
			foreach ($open as $id) {
				if ($ports[$id]['source'] === '0') {
					continue;
				}

				try {
					$list = CTopologyPrototype::portInterfaces((string) $id);
				}
				catch (Throwable $e) {
					// 2.180 (D128): a pseudo port that may not be bound (a reporter's, or of a Device with no host) has no list
					if ($ports[$id]['source'] === '1') {
						continue;
					}

					$list = [];
				}

				$result[(string) $id]['interfaces'] = array_map(static fn (array $i): array => ['if_index' => (string) (int) ($i['if_index'] ?? 0), 'name' => (string) ($i['name'] ?? ''),
					'itemids' => array_map('strval', $i['itemids'] ?? []), 'portid' => (string) ($i['port']['id'] ?? '0')
				], $list);
			}
		}

		return $result;
	}
}
