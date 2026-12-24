<?php

declare(strict_types=1);

/**
 * view_scope_check.php — topology-1-model.md §12.1 "View scope" on the data path of the view page: CTopologyPrototype::getView(), the method that
 * topology.devices.get (CControllerTopologyDevicesGet) answers with. On the office stand in the `zabbix` database (task 040 section 1). Task 112 (model 2.95): reading the scope writes nothing, a host without a Host node is a transient node of the answer; the check asserts that the row counts of all topo_* tables are the same
 * before and after, and the transient node.
 * The API facade is the lab stub (bootstrap.php): every host is visible, host.get applies `hostids` and `groupids`.
 *
 * Usage: php view_scope_check.php            (exit 1 when a check fails; prints the nodes and links of each case)
 */

require_once __DIR__.'/bootstrap.php';
// task 112 (model 2.95 §12.1): a read request writes nothing; the row counts of all topo_* tables are the same before and after
$tables = array_map(static fn (array $row): string => (string) reset($row), DBfetchArray(DBselect("SHOW TABLES LIKE 'topo\\_%'")));
$state = static function () use ($tables): array {
	$counts = [];
	foreach ($tables as $table) {
		$counts[$table] = (int) DBfetch(DBselect('SELECT COUNT(*) AS c FROM '.$table), false)['c'];
	}
	return $counts;
};
$before_state = $state();

$failed = 0;
function check(bool $condition, string $description, string $detail = ''): void {
	global $failed;
	echo ($condition ? '  ok: ' : '  FAIL: ').$description.($condition || $detail === '' ? '' : ' '.$detail)."\n";
	$failed += $condition ? 0 : 1;
}

function hostid(string $prefix): string {
	$row = DBfetch(DBselect('SELECT hostid FROM hosts WHERE host LIKE '.zbx_dbstr($prefix.'%')));
	if (!$row) {
		fwrite(STDERR, "no host {$prefix}: is the office stand provisioned?\n");
		exit(2);
	}
	return (string) $row['hostid'];
}

/** The view as the page draws it: a Device with represented_by is drawn as its Host/Proxy; a link attaches to the drawn node. */
function drawn(array $view): array {
	$draw_as = [];
	$label = [];
	foreach ($view['devices'] as $node) {
		$label[(string) $node['id']] = ($node['type'] === 'device' ? 'Device ' : ucfirst($node['type']).' ').$node['label'];
	}
	foreach ($view['relations'] as $relation) {
		if ($relation['type'] === 'represented_by') {
			$draw_as[(string) $relation['source']] = (string) $relation['target'];
		}
	}
	$nodes = [];
	foreach ($view['devices'] as $node) {
		$id = (string) $node['id'];
		if (!isset($draw_as[$id])) {
			$nodes[$id] = $label[$id];
		}
	}
	$links = [];
	foreach ($view['relations'] as $relation) {
		if ($relation['type'] === 'represented_by') {
			continue;
		}
		$a = $draw_as[(string) $relation['source']] ?? (string) $relation['source'];
		$b = $draw_as[(string) $relation['target']] ?? (string) $relation['target'];
		$pair = [$nodes[$a] ?? "missing #{$a}", $nodes[$b] ?? "missing #{$b}"];
		sort($pair);
		$links[] = $relation['type'].' '.implode(' — ', $pair);
	}
	sort($links);
	$names = array_values($nodes);
	sort($names);
	return ['nodes' => $names, 'links' => $links, 'represented_devices_shown_bare' => array_values(array_filter($view['devices'],
		static fn (array $node): bool => $node['type'] === 'device' && !empty($node['represented']) && !isset($draw_as[(string) $node['id']])))];
}

function show(string $title, array $d): void {
	echo "\n=== {$title}: ".count($d['nodes']).' nodes, '.count($d['links'])." links\n";
	echo '  nodes: '.implode(', ', $d['nodes'])."\n";
	echo "  links:\n    ".implode("\n    ", $d['links'])."\n";
}

$sw13 = hostid('SW13-');
$sw12 = hostid('SW12-');

// Device neighbors of a Device node (physical_link or device_link), from the tables, for the expected sets
function neighbor_devices(string $device_id): array {
	$out = [];
	foreach (DBfetchArray(DBselect('SELECT sp.device_id AS a,dp.device_id AS b FROM topo_edges e JOIN topo_nodes sp ON sp.id=e.src_id'.
			' JOIN topo_nodes dp ON dp.id=e.dst_id WHERE e.type='.zbx_dbstr('physical_link'))) as $row) {
		if ((string) $row['a'] === $device_id) { $out[] = (string) $row['b']; }
		if ((string) $row['b'] === $device_id) { $out[] = (string) $row['a']; }
	}
	foreach (DBfetchArray(DBselect('SELECT sp.device_id AS a,e.dst_id AS b FROM topo_edges e JOIN topo_nodes sp ON sp.id=e.src_id'.
			' WHERE e.type='.zbx_dbstr('device_link'))) as $row) {
		if ((string) $row['a'] === $device_id) { $out[] = (string) $row['b']; }
		if ((string) $row['b'] === $device_id) { $out[] = (string) $row['a']; }
	}
	return array_values(array_unique($out));
}
function device_of_host(string $hostid): string {
	return (string) DBfetch(DBselect('SELECT d.id FROM topo_nodes d JOIN topo_nodes h ON h.id=d.represented_by_node_id WHERE h.host_ref='.zbx_dbstr($hostid)))['id'];
}
function drawn_name(string $device_id): string {
	$row = DBfetch(DBselect('SELECT d.attrs,COALESCE(ho.name,'.zbx_dbstr('').') AS name FROM topo_nodes d LEFT JOIN topo_nodes h ON h.id=d.represented_by_node_id'.
		' LEFT JOIN hosts ho ON ho.hostid=h.host_ref WHERE d.id='.zbx_dbstr($device_id)));
	if ($row['name'] !== '') {
		return 'Host '.$row['name'];
	}
	$a = json_decode($row['attrs'], true);
	return 'Device '.CTopologyPrototype::nodeLabel('device', null, $a['sysname'] ?? null, $a['chassis_id'] ?? null, $a['mgmt_ip'] ?? null);
}

/** §12.6 (task 104): the Devices behind a Junction projection are drawn with the reporter of its Port (they have no link of their own), so they belong to the scope of a view that has the reporter. */
function junction_members(array $reporter_ids): array {
	$out = [];
	foreach (CTopologyPrototype::getJunctions(array_values(array_unique(array_map('strval', $reporter_ids)))) as $junction) {
		foreach ($junction['devices'] as $device) {
			$out[] = (string) $device['id'];
		}
	}

	return $out;
}

$d13 = device_of_host($sw13);
$d12 = device_of_host($sw12);
$n13 = neighbor_devices($d13);
$n12 = neighbor_devices($d12);

// focus SW13, depth 1
$d = drawn(CTopologyPrototype::getView([], $sw13, 1));
show('focus SW13, depth 1', $d);
$expected = array_map('drawn_name', array_merge([$d13], $n13));
sort($expected);
$expected = array_values(array_unique($expected));
sort($expected);
check($d['nodes'] === $expected, 'SW13 and its direct neighbors only, each as its Host when it has one'.($d['nodes'] === $expected ? '' : ': expected '.json_encode($expected)));
check(in_array('Host SW12-10-CORE-6000-48G', $d['nodes'], true) && in_array('Host SW13-10-ACC-6000-48G', $d['nodes'], true), 'SW12 and SW13 are Hosts');
check(!array_filter($d['links'], static fn (string $l): bool => str_contains($l, 'missing')), 'only links with both ends in the view');
check(!array_filter($d['nodes'], static fn (string $n): bool => str_contains($n, 'SW14') || str_contains($n, 'gw1')), 'no neighbor of SW12 (2 links away)');
check(!$d['represented_devices_shown_bare'], 'no represented Device drawn bare');

// focus SW13, depth 2
$d = drawn(CTopologyPrototype::getView([], $sw13, 2));
show('focus SW13, depth 2', $d);
$n2 = $n13;
foreach ($n13 as $n) {
	$n2 = array_merge($n2, neighbor_devices($n));
}
$expected = array_map('drawn_name', array_values(array_unique(array_merge([$d13], $n2, junction_members(array_merge([$d13], $n2))))));
sort($expected);
check($d['nodes'] === $expected, 'also the direct neighbors of SW12 (and of the other neighbors of SW13), as Hosts where they have one');
foreach (['SW14-10-ACC-6000-48G', 'SW15-10-POE-6000-24G', 'SW18-09-ACC-2530-48G', 'SW20-07-ACC-2530-48G', 'zbx-office-gw1', 'zbx-office-gw2'] as $h) {
	check(in_array('Host '.$h, $d['nodes'], true), "{$h} is a Host");
}
check(!array_filter($d['links'], static fn (string $l): bool => str_contains($l, 'missing')) && !$d['represented_devices_shown_bare'], 'links inside, no bare represented Device');

// focus SW12, depth 1
$d = drawn(CTopologyPrototype::getView([], $sw12, 1));
show('focus SW12, depth 1', $d);
$want = ['Host SW12-10-CORE-6000-48G', 'Host SW13-10-ACC-6000-48G', 'Host SW14-10-ACC-6000-48G', 'Host SW15-10-POE-6000-24G', 'Host SW18-09-ACC-2530-48G',
	'Host SW20-07-ACC-2530-48G', 'Host zbx-office-gw1', 'Host zbx-office-gw2'];
check(!array_diff($want, $d['nodes']), 'SW13, SW14, SW15, SW18, SW20, gw1, gw2 as Hosts');
$extra = array_values(array_diff($d['nodes'], $want));
$expected = array_map('drawn_name', array_values(array_unique(array_merge([$d12], $n12, junction_members(array_merge([$d12], $n12))))));
sort($expected);
check($d['nodes'] === $expected, 'and the other direct neighbors of SW12 (Devices without a Host): '.json_encode($extra));
check(in_array('physical_link Host zbx-office-gw1 — Host zbx-office-gw2', $d['links'], true), 'the gw1–gw2 link');
check(!array_filter($d['links'], static fn (string $l): bool => str_contains($l, 'missing')) && !$d['represented_devices_shown_bare'], 'links inside, no bare represented Device');

// a host group as the start: every Host of the group is a start node
$group = DBfetch(DBselect('SELECT g.groupid,g.name FROM hstgrp g JOIN hosts_groups hg ON hg.groupid=g.groupid JOIN hosts h ON h.hostid=hg.hostid'.
	' WHERE h.hostid='.zbx_dbstr($sw13)));
$group_hosts = array_column(DBfetchArray(DBselect('SELECT h.name FROM hosts h JOIN hosts_groups hg ON hg.hostid=h.hostid JOIN topo_nodes n ON n.host_ref=h.hostid'.
	' WHERE hg.groupid='.zbx_dbstr($group['groupid']))), 'name');
$d = drawn(CTopologyPrototype::getView([$group['groupid']], '', 1));
echo "\n=== group {$group['name']}, depth 1: ".count($d['nodes']).' nodes, '.count($d['links'])." links\n";
check(!array_diff(array_map(static fn (string $h): string => 'Host '.$h, $group_hosts), $d['nodes']), 'every Host of the group ('.count($group_hosts).') is in the view');
check(!array_filter($d['links'], static fn (string $l): bool => str_contains($l, 'missing')) && !$d['represented_devices_shown_bare'], 'links inside, no bare represented Device');
// groups and focus host together
$solo = drawn(CTopologyPrototype::getView([], $sw13, 1));
$both = drawn(CTopologyPrototype::getView([$group['groupid']], $sw13, 1));
check(!array_diff($solo['nodes'], $both['nodes']) && !array_diff(array_map(static fn (string $h): string => 'Host '.$h, $group_hosts), $both['nodes']),
	'group and focus host together: both are start nodes (the focus host does not replace the group)');
// no selection: every node
check(CTopologyPrototype::resolveScope([], '', 1) === null, 'nothing selected: no scope (every node)');

// task 112 (model 2.95 §12.1): a host of the scope without a Host node is a transient node `host:<hostid>` of the answer, with no Device and no link; nothing is stored
$bare = DBfetch(DBselect('SELECT h.hostid,h.name FROM hosts h WHERE h.status=0 AND h.flags=0 AND NOT EXISTS (SELECT 1 FROM topo_nodes n WHERE n.type='.zbx_dbstr('host').' AND n.host_ref=h.hostid) ORDER BY h.hostid'));
check($bare !== false, 'set-up: a monitored host without a Host node exists (the stand has one)');
if ($bare) {
	$view = CTopologyPrototype::getView([], (string) $bare['hostid'], 1);
	$ids = array_column($view['devices'], 'id');
	check($ids === ['host:'.$bare['hostid']], 'the focus host without a Host node is the one transient node host:'.$bare['hostid'], json_encode($ids));
	$node = $view['devices'][0] ?? [];
	check(($node['type'] ?? null) === 'host' && ($node['hostid'] ?? null) === (string) $bare['hostid'] && ($node['name'] ?? null) === $bare['name'] && !$view['relations'], 'it has the live host data and no link');
	$group = DBfetch(DBselect('SELECT groupid FROM hosts_groups WHERE hostid='.zbx_dbstr($bare['hostid'])));
	$view = CTopologyPrototype::getView([(string) $group['groupid']], '', 1);
	check(in_array('host:'.$bare['hostid'], array_column($view['devices'], 'id'), true), 'the host group of that host draws it too');
	$view = CTopologyPrototype::getView([(string) $group['groupid']], '', 1, true);
	check(!in_array('host:'.$bare['hostid'], array_column($view['devices'], 'id'), true), 'the filter "Possible duplicates only" does not draw it');
	check(is_array(CTopologyPrototype::getProblems('host:'.$bare['hostid'])), 'topology.problems.get takes the transient id (the problems of the live host)');
	check(CTopologyPrototype::getProblems('host:x') === [], 'a malformed transient id gives no problems');
}

// task 150 part 1 (model 2.138 §12.1, §12.3; FR-C V-5): on R1 the old NA12501003431 (R1 step 3: the box came back with a new chassis MAC; the link of its old Device on SW15 1/1/1 is superseded) is not
// drawn with the default filter of SW15, and no superseded link is in the graph data
$sw15 = hostid('SW15');
$graph = CTopologyPrototype::getGraph([], $sw15, 1);
$na = array_values(array_filter($graph['devices'], static fn (array $node): bool => $node['type'] === 'device' && ($node['label'] ?? '') === 'NA12501003431'));
check(count($na) === 1, 'SW15, depth 1: one NA12501003431 (the one that the active link names), the old Device is not in the view', json_encode(array_column($na, 'id')));
check(array_filter($graph['relations'], static fn (array $relation): bool => ($relation['superseded_at'] ?? null) !== null) === [], 'SW15, depth 1: no superseded link in the graph data');
$all = CTopologyPrototype::getGraph([], $sw15, null);
check(array_filter($all['relations'], static fn (array $relation): bool => ($relation['superseded_at'] ?? null) !== null) === [], 'SW15, no depth limit: no superseded link either');
$context = CTopologyPrototype::getRelations(null, true);
check(count(array_filter($context, static fn (array $relation): bool => ($relation['superseded_at'] ?? null) !== null)) >= 1, 'the superseded links of R1 can be read for the context of a selected node (at least the one of the old NA12501003431)');

// 2026-12-18: a Device behind a Junction projection that has a Host is drawn as that Host (§12.1: the two ends of an association are in a view together). The Devices of a projection were added to the
// scope without their Host, so the page had no node to draw them as and showed a Device that the operator had just associated. In a transaction that is rolled back: two other observations of the rule
// of a Port of SW13 are moved to that Port and given the Devices of SW12 and SW15 (each has a Host), which makes them the members of its projection; the view of SW13 with no hop has them, drawn as their Hosts.
DBstart();
try {
	$a = device_of_host($sw13);
	$obs = DBfetch(DBselect('SELECT o.row_id,w.itemid,o.local_port_id FROM topo_link_state o JOIN topo_lld_row w ON w.topo_lld_rowid=o.row_id JOIN topo_nodes p ON p.id=o.local_port_id WHERE p.device_id='.zbx_dbstr($a).
		' AND o.device_id IS NOT NULL AND o.outcome='.zbx_dbstr('applied').' ORDER BY o.row_id', 1));
	$others = $obs === false ? [] : array_column(DBfetchArray(DBselect('SELECT o.row_id FROM topo_link_state o JOIN topo_lld_row w ON w.topo_lld_rowid=o.row_id WHERE w.itemid='.zbx_dbstr($obs['itemid']).' AND o.row_id<>'.zbx_dbstr($obs['row_id']).
		' AND o.local_port_id<>'.zbx_dbstr($obs['local_port_id']).' ORDER BY o.row_id', 2)), 'row_id');
	check($obs !== false && count($others) === 2, 'a Port of SW13 with an observation, and two more rows of its rule, to build the projection on');
	if ($obs !== false && count($others) === 2) {
		$members = [device_of_host($sw12), device_of_host($sw15)];
		foreach ($members as $n => $member) {
			DBexecute('UPDATE topo_link_state SET local_port_id='.zbx_dbstr($obs['local_port_id']).',device_id='.zbx_dbstr($member).',outcome='.zbx_dbstr('applied').' WHERE row_id='.zbx_dbstr($others[$n]));
		}
		$behind = junction_members([$a]);
		check(count(array_intersect($members, $behind)) === 2, 'the projection of the Port has the Devices of SW12 and SW15 (the case is built)', json_encode($behind));
		$view = CTopologyPrototype::getView([], $sw13, 0);
		$host_nodes = array_column(array_filter($view['devices'], static fn (array $node): bool => $node['type'] === 'host'), 'label');
		check(count(array_filter($host_nodes, static fn (string $label): bool => strpos($label, 'SW12') === 0)) === 1
				&& count(array_filter($host_nodes, static fn (string $label): bool => strpos($label, 'SW15') === 0)) === 1,
			'SW13, no hop: the Hosts of the Devices behind the projection are in the view', json_encode($host_nodes));
		$nodes = drawn($view)['nodes'];
		check(array_filter($nodes, static fn (string $name): bool => strpos($name, 'Device SW12') === 0 || strpos($name, 'Device SW15') === 0) === [],
			'and the Devices are drawn as their Hosts, not as Devices', json_encode($nodes));
		check(count(array_filter($view['relations'], static fn (array $relation): bool => $relation['type'] === 'represented_by' && in_array((string) $relation['source'], $members, true))) === 2,
			'and the view has their represented_by relations');
	}
}
finally {
	DBend(false);
}
$after_state = $state();
check($before_state === $after_state, 'the reads wrote nothing to topo_*: the row counts of all '.count($tables).' tables are the same before and after');
echo $failed ? "\n{$failed} FAILED\n" : "\nALL OK\n";
exit($failed ? 1 : 0);
