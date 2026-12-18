#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * row_contract_frontend.php — the frontend side of the row contract (task 128 part 1; model §5.2, FR-B D-14).
 *
 * Reads discovery/row_contract_cases.json and prints one JSON object:
 *   cases:  case name -> the rows that CTopologySection::checkRows() (the check of the Test dialog, the one place of the frontend that validates rows) passes: `passed`, `failed`;
 *   tables: the differences between the contract table of the server (src/zabbix_server/lld/lld_topology.c) and CTopologySection, read from the sources (contract_tables.inc.php; since task 141 the
 *           level 1 test test_contract_tables.php compares them without the stand); an empty list means the two tables say the same.
 * It needs no database and writes nothing.
 *
 * Usage: php row_contract_frontend.php
 */

$root = realpath(__DIR__.'/../../../..');
require_once $root.'/ui/include/defines.inc.php';
require_once $root.'/ui/include/classes/topology/CTopologySection.php';
require_once __DIR__.'/../../discovery/contract_tables.inc.php';

$table = json_decode((string) file_get_contents(__DIR__.'/../../discovery/row_contract_cases.json'), true, 512, JSON_THROW_ON_ERROR);
$cases = [];

foreach ($table['cases'] as $case) {
	$check = CTopologySection::checkRows((int) $case['type'], $case['rows'], []);
	$cases[$case['name']] = ['passed' => $check['passed'], 'failed' => $check['failed'], 'snmpindex_fallback_rows' => $check['snmpindex_fallback_rows']];
}

// the two contract tables compared from the sources: the comparison is discovery/contract_tables.inc.php, which the level 1 test discovery/test_contract_tables.php runs on every commit (task 141)
$differences = contract_tables_differences($root.'/src/zabbix_server/lld/lld_topology.c', $root.'/ui/include/classes/topology/CTopologySection.php', $root.'/ui/include/defines.inc.php');

echo json_encode(['cases' => $cases, 'tables' => $differences], JSON_UNESCAPED_SLASHES), "\n";
