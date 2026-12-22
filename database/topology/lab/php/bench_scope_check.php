<?php

declare(strict_types=1);

/**
 * bench_scope_check.php — model 2.136 §12.1 "Too many nodes" on B1 (task 149 part 3): the data path of the graph (CTopologyPrototype::getGraph(), the method that topology.devices.get answers with) for the
 * host group of the bench (`lab-bench`) and for a focus host of the bench at depth 1, with the time of each request. The bench is made by `labsim bench` (stands/bench/bench-model61.yaml) and a full run.
 * The API facade is the lab stub (bootstrap.php): every host is visible, host.get applies `hostids` and `groupids`.
 *
 * Usage: php bench_scope_check.php            (prints JSON; exit 1 when the group does not give the message or the focus host does not draw)
 */

require_once __DIR__.'/bootstrap.php';

$group = DBfetch(DBselect('SELECT groupid FROM hstgrp WHERE name='.zbx_dbstr('lab-bench')));
if (!$group) {
	fwrite(STDERR, "no host group lab-bench: is the bench provisioned?\n");
	exit(2);
}
$host = DBfetch(DBselect('SELECT h.hostid FROM hosts h JOIN hosts_groups g ON g.hostid=h.hostid WHERE g.groupid='.zbx_dbstr($group['groupid']).' ORDER BY h.hostid LIMIT 1 OFFSET 100'));
$out = ['devices_in_topology' => (int) DBfetch(DBselect("SELECT COUNT(*) AS c FROM topo_nodes WHERE type='device'"), false)['c']];

$time = static function (callable $f): array {
	$t = microtime(true);
	$answer = $f();
	return [$answer, round(microtime(true) - $t, 3)];
};
[$g, $seconds] = $time(static fn (): array => CTopologyPrototype::getGraph([(string) $group['groupid']], '', 1));
$out['group'] = ['view_state' => $g['view_state'], 'devices_drawn' => count($g['devices']), 'relations_drawn' => count($g['relations']), 'seconds' => $seconds];
[$g2, $seconds2] = $time(static fn (): array => CTopologyPrototype::getGraph([], (string) $host['hostid'], 1));
$out['focus_host_depth_1'] = ['hostid' => (string) $host['hostid'], 'view_state' => $g2['view_state'], 'nodes' => CTopologyPrototype::viewNodeCount($g2), 'devices_drawn' => count($g2['devices']),
	'relations_drawn' => count($g2['relations']), 'seconds' => $seconds2];
[$g3, $seconds3] = $time(static fn (): array => CTopologyPrototype::getGraph([], '', null));
$out['empty_filter'] = ['view_state' => $g3['view_state'], 'devices_drawn' => count($g3['devices']), 'seconds' => $seconds3];
echo json_encode($out, JSON_PRETTY_PRINT), "\n";
$ok = ($g['view_state']['state'] ?? '') === 'too_many' && $g['devices'] === [] && ($g2['view_state']['state'] ?? '') === 'ok' && count($g2['devices']) > 0;
exit($ok ? 0 : 1);
