<?php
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
 * What the Topology page shows, put together from API methods only (task 265 Part B, API spec §11 item 4): no SQL here, so the page shows what the API gives the user.
 */
class CTopologyPageReads {

	/** The Addresses section of the panel of a Device (UI spec §12.5) and the addresses of the form of Create host. */
	public static function addresses(string $deviceid): array {
		$device = API::TopologyDevice()->get([
			'output' => ['sysname', 'chassis_id', 'chassis_text', 'sys_desc', 'mgmt_ip'],
			'selectAddresses' => 'extend',
			'deviceids' => [$deviceid]
		])[0] ?? null;

		if ($device === null) {
			return ['sysname' => null, 'chassis_id' => null, 'sys_desc' => null, 'mgmt_ip' => null, 'addresses' => []];
		}

		$value = static fn (string $text): ?string => $text !== '' ? $text : null;
		$sources = array_merge([], ...array_column($device['addresses'], 'sources'));
		$hosts = self::reporters(array_column($sources, 'hostid'));
		$portids = array_values(array_filter(array_unique(array_column($sources, 'portid'))));
		$port_names = $portids
			? array_column(API::TopologyPort()->get(['output' => ['portid', 'name'], 'portids' => $portids]), 'name', 'portid')
			: [];
		$addresses = [];
		$mgmt_ip = null;

		foreach ($device['addresses'] as $line) {
			$list = [];

			foreach ($line['sources'] as $source) {
				if (!array_key_exists($source['hostid'], $hosts)) {
					continue;
				}

				$list[] = [
					'reporter' => ['hostid' => (string) $source['hostid'], 'name' => $hosts[$source['hostid']]['name']],
					'local_port' => $port_names[$source['portid']] ?? null,
					'source' => $source['source'],
					'monitoring' => $hosts[$source['hostid']]['monitoring']
				];
			}

			usort($list, static fn (array $a, array $b): int => [$a['reporter']['name'], $a['local_port'], $a['source']] <=> [$b['reporter']['name'], $b['local_port'], $b['source']]);

			if ((int) $line['management'] === 1) {
				$mgmt_ip = $line['address'];
			}

			$addresses[] = [
				'address' => $line['address'],
				'family' => (int) $line['family'],
				'management' => (int) $line['management'] === 1,
				'link_local' => (int) $line['link_local'] === 1,
				'not_reported_now' => (int) $line['not_reported_now'] === 1,
				'sources' => $list
			];
		}

		return ['sysname' => $value($device['sysname']), 'chassis_id' => $value($device['chassis_id']) ?? $value($device['chassis_text']),
			'sys_desc' => $value($device['sys_desc']), 'mgmt_ip' => $mgmt_ip, 'addresses' => $addresses];
	}

	/**
	 * The hosts that report, with their names and what monitors them.
	 *
	 * @return array  hostid => ['name', 'monitoring' => ['mode', 'proxy', 'proxy_group']]
	 */
	private static function reporters(array $hostids): array {
		if (!$hostids) {
			return [];
		}

		$hosts = API::Host()->get([
			'output' => ['hostid', 'name', 'monitored_by', 'proxyid', 'proxy_groupid', 'assigned_proxyid'],
			'hostids' => array_values(array_unique($hostids))
		]);
		$proxyids = [];
		$groupids = [];

		foreach ($hosts as $host) {
			switch ((int) $host['monitored_by']) {
				case ZBX_MONITORED_BY_PROXY:
					$proxyids[$host['proxyid']] = true;
					break;

				case ZBX_MONITORED_BY_PROXY_GROUP:
					$groupids[$host['proxy_groupid']] = true;

					if (($host['assigned_proxyid'] ?? '0') !== '0' && ($host['assigned_proxyid'] ?? '') !== '') {
						$proxyids[$host['assigned_proxyid']] = true;
					}
					break;
			}
		}

		$proxy_names = $proxyids ? array_column(API::Proxy()->get(['output' => ['proxyid', 'name'], 'proxyids' => array_keys($proxyids)]), 'name', 'proxyid') : [];
		$group_names = $groupids ? array_column(API::ProxyGroup()->get(['output' => ['proxy_groupid', 'name'], 'proxy_groupids' => array_keys($groupids)]), 'name', 'proxy_groupid') : [];
		$proxy = static fn (?string $id): ?array => $id !== null && $id !== '0' && $id !== '' ? ['id' => $id, 'name' => $proxy_names[$id] ?? null] : null;
		$result = [];

		foreach ($hosts as $host) {
			$result[$host['hostid']] = ['name' => $host['name'], 'monitoring' => match ((int) $host['monitored_by']) {
				ZBX_MONITORED_BY_PROXY => ['mode' => 'proxy', 'proxy' => $proxy($host['proxyid']), 'proxy_group' => null],
				ZBX_MONITORED_BY_PROXY_GROUP => ['mode' => 'proxy_group', 'proxy' => $proxy($host['assigned_proxyid'] ?? null),
					'proxy_group' => ['id' => (string) $host['proxy_groupid'], 'name' => $group_names[$host['proxy_groupid']] ?? null]],
				default => ['mode' => 'server', 'proxy' => null, 'proxy_group' => null]
			}];
		}

		return $result;
	}
}
