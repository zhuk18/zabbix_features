<?php

declare(strict_types=1);

/**
 * Task 246 part 0: what the list Topology observations names for a user of type User (CTopologyDiscoveredLinkText). Run by test_observation_rows_api.py, which makes the user.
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

// the observations as getObservations() gives them, with a Device and a link of the hidden part
$link = DBfetch(DBselect('SELECT e.id FROM topo_edges e JOIN topo_nodes s ON s.id=e.src_id LEFT JOIN topo_nodes d ON d.id=e.dst_id WHERE '.dbConditionInt('s.device_id', $hidden).
	' AND (e.type='.zbx_dbstr('device_link').' AND '.dbConditionInt('e.dst_id', $hidden).' OR '.dbConditionInt('d.device_id', $hidden).')', 1));
$row = static fn (array $reason, ?string $device_id): array => ['id' => '0', 'outcome' => 'conflict', 'local_port' => ['id' => '0'],
	'remote_device' => $device_id === null ? null : ['id' => $device_id, 'name' => 'the name from the table'], 'reason' => $reason
];
[$a, $b] = CTopologyDiscoveredLinkText::restrict([
	$row(['type' => 'blocking_link', 'edge_id' => $link['id'], 'ends' => ['secret one', 'secret two']], $hidden_id),
	$row([], $seen_id)
], $user);
$check($a['remote_device'] === null, 'a hidden Device of a result is not named');
$check($a['reason']['ends'] === [] && CTopologyDiscoveredLinkText::reason($a, 'x') === 'Blocked by a link', 'a blocking link that the user does not see keeps no ends', $a['reason']);
$check(($b['remote_device']['id'] ?? null) === $seen_id, 'a visible Device stays');

exit($failed ? 1 : 0);
