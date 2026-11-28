#!/usr/bin/env php
<?php

declare(strict_types=1);

require_once __DIR__.'/contract_tables.inc.php';

/**
 * test_contract_tables.php — task 141 (model 2.130 §5.2 "Two copies, one check"; LLD §3.2; FR-B D-14; cases C-117, C-120 to C-126).
 *
 * The row contract is in two copies, the table of src/zabbix_server/lld/lld_topology.c and CTopologyType.php. This test reads both from the sources and fails on any difference of: the topology
 * type, a macro, its required flag, its "one of" group, its numeric flag, the {#SNMPINDEX} fallback of {#IFINDEX} for PORTS. No server, no database, no UI login, no API token. It is in level 1.
 *
 * (1) The two real sources must say the same.
 *
 * Usage: test_contract_tables.php
 */

function fail_test(string $message): void {
	fwrite(STDERR, "FAIL: {$message}\n");
	exit(1);
}

function check(bool $condition, string $description, $detail = null): void {
	if (!$condition) {
		fail_test($description.($detail !== null ? ' '.json_encode($detail) : ''));
	}
	echo "  ok: {$description}\n";
}

$root = realpath(__DIR__.'/../../..');
$c_path = $root.'/src/zabbix_server/lld/lld_topology.c';
$php_path = $root.'/ui/include/classes/topology/CTopologyType.php';
$defines = $root.'/ui/include/defines.inc.php';

echo "== (1) the two sources ==\n";
$differences = contract_tables_differences($c_path, $php_path, $defines);
check($differences === [], 'lld_topology.c and CTopologyType.php say the same for every type, macro, required flag, "one of" group, numeric flag and the {#SNMPINDEX} fallback', $differences);

echo "OK: all checks passed\n";
