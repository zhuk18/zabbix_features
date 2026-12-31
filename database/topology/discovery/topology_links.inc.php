<?php

declare(strict_types=1);

/**
 * The stored links of a stand-in database of the PHP tests (model §3.3 `topo_link`, `topo_link_ack`; D240: one kind of link).
 *
 * A test writes and reads a link as two ends and a list of values: 'device_link' = the far Port is not known (the second end is the far Device), 'physical_link' = both Ports are known.
 */

const TEST_REASONS = ['', 'port_unmatched', 'port_shared_id', 'lag_ambiguous', 'lldp_cdp_ports_differ', 'manual', 'fdb_mac_only', 'port_not_advertised', 'several_far_ports'];
const TEST_HINT = ['far_port' => 'rem_port', 'far_port_descr' => 'rem_port_desc', 'far_port_type' => 'rem_port_type', 'lldp_port' => 'lldp', 'cdp_port' => 'cdp'];

function test_link(PDO $pdo, string $type, int $src, int $dst, array $attrs): int {
	$known = $type === 'physical_link';
	$device = $known ? (int) $pdo->query('SELECT device_id FROM topo_nodes WHERE id = '.$dst)->fetchColumn() : $dst;
	$hint = $attrs['far_port_hint'] ?? $attrs['ports_differ'] ?? [];
	$row = ['topo_linkid' => (int) DB::reserveIds('topo_link', 1), 'src_portid' => $src, 'dst_deviceid' => $device, 'dst_portid' => $known ? $dst : null,
		'discovered_via' => $attrs['discovered_via'] ?? '', 'last_seen' => $attrs['last_seen'] ?? 0, 'faded' => empty($attrs['faded']) ? 0 : 1,
		'far_port_reason' => (int) array_search($attrs['far_port_reason'] ?? '', TEST_REASONS, true), 'created_at' => $attrs['created_at'] ?? 0,
		'created_by' => ctype_digit((string) ($attrs['created_by'] ?? '')) ? $attrs['created_by'] : null
	];

	foreach (TEST_HINT as $column => $key) {
		$row[$column] = (string) ($hint[$key] ?? '');
	}

	$pdo->prepare('INSERT INTO topo_link ('.implode(',', array_keys($row)).') VALUES ('.implode(',', array_fill(0, count($row), '?')).')')->execute(array_values($row));

	return $row['topo_linkid'];
}

/** @return array linkid => ['id', 'type', 'src', 'dst' (the far Port, or the far Device when the far Port is not known)] + the values that the link has */
function test_link_rows(PDO $pdo, string $where = '1=1'): array {
	$rows = [];

	foreach ($pdo->query('SELECT * FROM topo_link WHERE '.$where.' ORDER BY topo_linkid')->fetchAll(PDO::FETCH_ASSOC) as $link) {
		$known = $link['dst_portid'] !== null;
		$row = ['id' => (int) $link['topo_linkid'], 'type' => $known ? 'physical_link' : 'device_link', 'src' => (int) $link['src_portid'],
			'dst' => (int) ($known ? $link['dst_portid'] : $link['dst_deviceid']), 'discovered_via' => $link['discovered_via']
		];
		$hint = [];

		foreach (TEST_HINT as $column => $key) {
			if ($link[$column] !== '') {
				$hint[$key] = $link[$column];
			}
		}

		if (!$known) {
			$row['far_port_reason'] = TEST_REASONS[(int) $link['far_port_reason']];
		}

		if ($hint) {
			$row[$known ? 'ports_differ' : 'far_port_hint'] = $hint;
		}

		if ((int) $link['last_seen'] !== 0) {
			$row['last_seen'] = (int) $link['last_seen'];
		}

		if ($link['created_by'] !== null) {
			$row['created_by'] = (string) $link['created_by'];
		}

		if ((int) $link['faded'] !== 0) {
			$row['faded'] = true;
		}

		foreach ($pdo->query('SELECT topo_deviceid, remote_key, clock FROM topo_link_ack WHERE topo_linkid = '.$row['id'].' ORDER BY clock, topo_deviceid')->fetchAll(PDO::FETCH_ASSOC) as $ack) {
			$row['shadow_ack'][] = ['device_id' => (int) $ack['topo_deviceid'], 'remote_key' => $ack['remote_key'], 'at' => (int) $ack['clock']];
		}

		$rows[$row['id']] = $row;
	}

	return $rows;
}

function test_link_row(PDO $pdo, int $id): ?array {
	return test_link_rows($pdo, 'topo_linkid = '.$id)[$id] ?? null;
}

function test_link_count(PDO $pdo): int {
	return (int) $pdo->query('SELECT COUNT(*) FROM topo_link')->fetchColumn();
}
