<?php

/** The global names of CTopologyFreshness for ingest.php and the tests. */
require_once __DIR__.'/../../ui/include/classes/topology/CTopologyFreshness.php';

const TOPOLOGY_FRESH_MACRO = CTopologyFreshness::FRESH_MACRO;
const TOPOLOGY_FRESH_DEFAULT = CTopologyFreshness::FRESH_DEFAULT;
const TOPOLOGY_FRESH_MIN = CTopologyFreshness::FRESH_MIN;
const TOPOLOGY_PORT_NEIGHBORS_MACRO = CTopologyFreshness::PORT_NEIGHBORS_MACRO;
const TOPOLOGY_PORT_NEIGHBORS_DEFAULT = CTopologyFreshness::PORT_NEIGHBORS_DEFAULT;
const TOPOLOGY_PORT_NEIGHBORS_MIN = CTopologyFreshness::PORT_NEIGHBORS_MIN;
const TOPOLOGY_AGE_INTERVALS = CTopologyFreshness::AGE_INTERVALS;
const TOPOLOGY_AGE_MIN = CTopologyFreshness::AGE_MIN;

function topology_fresh_seconds(?string $raw): array {
	return CTopologyFreshness::freshSeconds($raw);
}

function topology_port_neighbors_max(?string $raw): array {
	return CTopologyFreshness::portNeighborsMax($raw);
}

function topology_interval_seconds(?string $text): ?int {
	return CTopologyFreshness::intervalSeconds($text);
}

function topology_allowed_age(?int $base, int $threshold): int {
	return CTopologyFreshness::allowedAge($base, $threshold);
}

function topology_rule_base(callable $select, int $itemid): ?int {
	return CTopologyFreshness::ruleBase($select, $itemid);
}
