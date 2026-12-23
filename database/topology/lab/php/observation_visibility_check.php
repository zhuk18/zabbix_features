<?php

declare(strict_types=1);

/**
 * Task 246 part 0: what the list Topology observations names for a user of type User (CTopologyObservationText). Run by test_observation_rows_api.py, which makes the user.
 *
 * Usage: php observation_visibility_check.php <userid> <ugsetid> <hostid that the user reads>
 */

require_once __DIR__.'/bootstrap.php';

[, $userid, $ugsetid, $hostid] = $argv;
$user = ['type' => USER_TYPE_ZABBIX_USER, 'userid' => $userid, 'ugsetid' => $ugsetid];
$failed = 0;

$check = static function (bool $condition, string $text, $detail = null) use (&$failed): void {
	echo ($condition ? '  ok: ' : '  FAIL: ').$text.($condition ? '' : '  '.json_encode($detail))."\n";
	$failed += $condition ? 0 : 1;
};

$visible = (new CTopologyVisibility($user))->devices();
$all = array_column(DBfetchArray(DBselect('SELECT id FROM topo_nodes WHERE type='.zbx_dbstr('device'))), 'id');
$hidden = array_values(array_diff(array_map('strval', $all), array_map('strval', array_keys($visible))));
$check($visible !== [] && $hidden !== [], 'the user sees some Devices and not others', [count($visible), count($hidden)]);

$seen_id = (string) array_key_first($visible);
$hidden_id = $hidden[0];
$check(CTopologyObservationText::deviceName($seen_id, $user) !== '#'.$seen_id, 'the filter "Device" names a Device that the user sees');
$check(CTopologyObservationText::deviceName($hidden_id, $user) === '#'.$hidden_id, 'and gives "#<id>" for one that the user does not see', CTopologyObservationText::deviceName($hidden_id, $user));

$port_of = static function (array $device_ids): ?string {
	$row = DBfetch(DBselect('SELECT id FROM topo_nodes WHERE type='.zbx_dbstr('port').' AND '.dbConditionInt('device_id', $device_ids), 1));

	return $row ? (string) $row['id'] : null;
};
$hidden_port = $port_of($hidden);
$check($hidden_port !== null && CTopologyObservationText::portName($hidden_port, $user) === '#'.$hidden_port, 'the filter "Port" gives "#<id>" for a port of a hidden Device', $hidden_port);
$own = DBfetch(DBselect('SELECT o.local_port_id FROM topo_observations o JOIN items i ON i.itemid=o.itemid WHERE o.local_port_id IS NOT NULL AND i.hostid='.zbx_dbstr($hostid), 1));
$name = CTopologyObservationText::portName((string) $own['local_port_id'], $user);
$check($name !== '#'.$own['local_port_id'], 'and names a port of the readable host', $name);

// the observations as getObservations() gives them, with a Device and a link of the hidden part
$link = DBfetch(DBselect('SELECT e.id FROM topo_edges e JOIN topo_nodes s ON s.id=e.src_id LEFT JOIN topo_nodes d ON d.id=e.dst_id WHERE '.dbConditionInt('s.device_id', $hidden).
	' AND (e.type='.zbx_dbstr('device_link').' AND '.dbConditionInt('e.dst_id', $hidden).' OR '.dbConditionInt('d.device_id', $hidden).')', 1));
$row = static fn (array $reason, ?string $device_id): array => ['id' => '0', 'outcome' => 'conflict', 'local_port' => ['id' => '0'],
	'remote_device' => $device_id === null ? null : ['id' => $device_id, 'name' => 'the name from the table'], 'reason' => $reason
];
[$a, $b] = CTopologyObservationText::restrict([
	$row(['type' => 'blocking_link', 'edge_id' => $link['id'], 'ends' => ['secret one', 'secret two']], $hidden_id),
	$row([], $seen_id)
], $user);
$check($a['remote_device'] === null, 'a hidden Device of a result is not named');
$check($a['reason']['ends'] === [] && CTopologyObservationText::reason($a, 'x') === 'Blocked by a link', 'a blocking link that the user does not see keeps no ends', $a['reason']);
$check(($b['remote_device']['id'] ?? null) === $seen_id, 'a visible Device stays');

exit($failed ? 1 : 0);
