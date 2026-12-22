<?php
// read only (task 150): what topology.devices.get (the default scope of a host) and topology.links.superseded (the node selected) answer on the live R1, for the offline page check
require_once __DIR__.'/../lab/php/bootstrap.php';
DBexecute('SET SESSION TRANSACTION READ ONLY');
$flags = JSON_HEX_TAG | JSON_HEX_AMP | JSON_HEX_APOS | JSON_HEX_QUOT | JSON_INVALID_UTF8_SUBSTITUTE | JSON_PARTIAL_OUTPUT_ON_ERROR;
$host = DBfetch(DBselect('SELECT hostid FROM hosts WHERE host LIKE '.zbx_dbstr(($argv[1] ?? 'SW15').'%').' ORDER BY hostid LIMIT 1'));
$node = DBfetch(DBselect("SELECT id FROM topo_nodes WHERE type='host' AND host_ref=".zbx_dbstr($host['hostid'])));
$device = DBfetch(DBselect('SELECT id FROM topo_nodes WHERE type=\'device\' AND represented_by_node_id='.zbx_dbstr($node['id'])));
$ports = ['groups' => CTopologyPrototype::getPorts((string) $device['id']), 'replaced' => CTopologyPrototype::getReplacedLinks((string) $device['id'])];
echo json_encode(['hostid' => (string) $host['hostid'], 'host_node' => (string) $node['id'], 'graph' => CTopologyPrototype::getGraph([], (string) $host['hostid'], 1),
	'superseded' => CTopologyPrototype::getSupersededContext((string) $node['id']), 'ports' => $ports], $flags), "\n";
