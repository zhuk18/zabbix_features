<?php

declare(strict_types=1);

/**
 * manual_unlinked_check.php — server/053 part 2, UI 0.15 §12.1 (D147, FR-C V-1 item 3): a manual Device without links is in every view that is not the empty start, outside the distance too;
 * with links it follows the scope; a discovered Device without links stays out; access spec §3.2: only a Super admin and the creator see a manual Device that has no evidence host.
 * On the stand in the `zabbix` database: the fixture nodes (ids 9100000000601 and up) are made in a transaction that is ROLLED BACK at the end (nothing is stored). Focus host: cap-9D.
 *
 * Usage: php manual_unlinked_check.php            (exit 1 when a check fails)
 */

require_once __DIR__.'/bootstrap.php';
require_once __DIR__.'/../../../../ui/include/classes/topology/CTopologyJson.php';

$failed = 0;
function check(bool $condition, string $description, string $detail = ''): void {
	global $failed;
	echo ($condition ? '  ok: ' : '  FAIL: ').$description.($condition || $detail === '' ? '' : ' '.$detail)."\n";
	$failed += $condition ? 0 : 1;
}

$host = DBfetch(DBselect("SELECT hostid FROM hosts WHERE host='cap-9D'"));
$far = DBfetch(DBselect("SELECT id FROM topo_nodes WHERE type='device' AND ".CTopologyJson::text('attrs', '$.sysname')."='Camera'"));
if (!$host || !$far) {
	fwrite(STDERR, "the stand of server/048 (host cap-9D, the Device Camera) is needed\n");
	exit(2);
}
$focus = (string) $host['hostid'];
$names = static function (array $view): array {
	return array_values(array_filter(array_map(static fn (array $node): string => $node['type'] === 'device' ? (string) ($node['label'] ?? '') : '', $view['devices'])));
};
$user = static function (string $userid, int $type): void {
	CApiService::$userData = ['userid' => $userid, 'type' => $type, 'username' => 'u'.$userid];
};

DBstart();
try {
	$now = time();
	$node = static function (int $id, string $type, array $attrs, ?int $device = null) use ($now): void {
		DBexecute('INSERT INTO topo_nodes (id,type,device_id,attrs,created_at,updated_at) VALUES ('.$id.','.zbx_dbstr($type).','.($device ?? 'NULL').','.zbx_dbstr(json_encode($attrs)).','.$now.','.$now.')');
	};
	$M = 9100000000601;      // manual, no links, created by user 5
	$M2 = 9100000000602;     // manual, a manual link to Camera (outside the distance)
	$P2 = 9100000000603;
	$D = 9100000000604;      // discovered, no links
	$node($M, 'device', ['sysname' => 'zz-manual-alone', 'source' => 'manual', 'created_by' => '5', 'last_seen' => $now]);
	$node($M2, 'device', ['sysname' => 'zz-manual-linked', 'source' => 'manual', 'created_by' => '5', 'last_seen' => $now]);
	$node($P2, 'port', ['name' => 'p1', 'pseudo' => false, 'if_type' => 'physical', 'source' => 'manual'], $M2);
	DBexecute('INSERT INTO topo_edges (id,type,src_id,dst_id,attrs,created_at) VALUES (9100000000605,'.zbx_dbstr('device_link').','.$P2.','.$far['id'].','.zbx_dbstr(json_encode(['discovered_via' => 'manual', 'created_by' => '5'])).','.$now.')');
	$node($D, 'device', ['sysname' => 'zz-discovered-alone', 'last_seen' => $now]);

	$user('5', USER_TYPE_ZABBIX_ADMIN);
	$view = CTopologyPrototype::getView([], $focus, 1);
	check(in_array('zz-manual-alone', $names($view), true), 'focus host, depth 1: the manual Device without links is in the view (the switch is the page\'s: the node is `manual`, isDrawn)');
	$entry = array_values(array_filter($view['devices'], static fn (array $n): bool => ($n['label'] ?? '') === 'zz-manual-alone'))[0] ?? [];
	check(!empty($entry['manual']), 'it is marked manual (so the page draws it with the switch off and on)');
	check(!in_array('zz-manual-linked', $names($view), true), 'a manual Device with a manual link to a Device outside the depth: not in the view (it follows the scope)');
	check(!in_array('zz-discovered-alone', $names($view), true), 'a discovered Device without links outside the depth: not in the view');

	$view = CTopologyPrototype::getView([], $focus, 2);
	check(in_array('zz-manual-alone', $names($view), true), 'depth 2: still in the view');

	$view = CTopologyPrototype::getView([], '0', null, false, [], [], true);
	check(!in_array('zz-manual-alone', $names($view), true), 'the empty start: not in the view');

	$view = CTopologyPrototype::getView([], $focus, 1, true);
	check(in_array('zz-manual-alone', $names($view), true), '"Possible duplicates only": in the view (a start node view)');

	$user('6', USER_TYPE_ZABBIX_ADMIN);
	$view = CTopologyPrototype::getView([], $focus, 1);
	check(!in_array('zz-manual-alone', $names($view), true), 'an Admin who did not create it and has no evidence host: not in the view (access §3.2)');
	$user('1', USER_TYPE_SUPER_ADMIN);
	$view = CTopologyPrototype::getView([], $focus, 1);
	check(in_array('zz-manual-alone', $names($view), true), 'a Super admin: in the view');
} finally {
	DBend(false);
}
check(DBfetch(DBselect('SELECT COUNT(*) AS c FROM topo_nodes WHERE id>=9100000000601'), false)['c'] === '0', 'the fixture is rolled back');

exit($failed ? 1 : 0);
