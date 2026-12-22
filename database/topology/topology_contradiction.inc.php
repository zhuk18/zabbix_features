<?php

/** The global names of CTopologyContradiction for ingest.php and the tests. */
require_once __DIR__.'/../../ui/include/classes/topology/CTopologyContradiction.php';

function topo_hidden_neighbor(int $local_port_id, ?int $local_device_id, ?int $remote_device_id, array $end_port_ids, array $end_device_ids): array {
	return CTopologyContradiction::hiddenNeighbor($local_port_id, $local_device_id, $remote_device_id, $end_port_ids, $end_device_ids);
}

function topo_reporter_port_key(array $device_attrs, ?int $if_index): string {
	return CTopologyContradiction::reporterPortKey($device_attrs, $if_index);
}
