#!/usr/bin/env php
<?php

declare(strict_types=1);

require_once __DIR__.'/contract_tables.inc.php';

/**
 * test_contract_tables.php — task 141 (model 2.130 §5.2 "Two copies, one check"; LLD §3.2; FR-B D-14; cases C-117, C-120 to C-126).
 *
 * The row contract is in two copies, the table of src/zabbix_server/lld/lld_topology.c and CTopologySection.php. This test reads both from the sources and fails on any difference of: the topology
 * type, a macro, its required flag, its "one of" group, its numeric flag, the {#SNMPINDEX} fallback of {#IFINDEX} for PORTS. No server, no database, no UI login, no API token. It is in level 1.
 *
 * (1) The two real sources must say the same.
 * (3) (task 144) Every macro of the server tables is used in at least one case of row_contract_cases.json; the fixtures: a macro added to a table, and a table whose cases are removed.
 *
 * (2) It fails when it must: for each case of contract_tables_cases.json, one copy is changed in a scratch copy of its source (the repository is not touched) and the comparison must report the
 *     difference with the message of the case; the control case changes nothing and must report none.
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
$php_path = $root.'/ui/include/classes/topology/CTopologySection.php';
$defines = $root.'/ui/include/defines.inc.php';

echo "== (1) the two sources ==\n";
$differences = contract_tables_differences($c_path, $php_path, $defines);
check($differences === [], 'lld_topology.c and CTopologySection.php have the same topology types and say the same for every macro, required flag, "one of" group, numeric flag and the {#SNMPINDEX} fallback', $differences);

echo "== (1a) the type of a row (model 5.1) ==\n";
require_once $defines;
require_once $php_path;

preg_match('/signs\[\] = \{(.*?)\n\t\};/s', (string) file_get_contents($c_path), $block);
preg_match_all('/\{"(\{#[A-Z_]+\})", ZBX_TOPOLOGY_SECTION_([A-Z]+)\}/', $block[1] ?? '', $signs, PREG_SET_ORDER);
$server_signs = [];

foreach ($signs as $sign) {
	$server_signs[$sign[1]] = constant('ZBX_TOPOLOGY_SECTION_'.$sign[2]);
}

check($server_signs === (new ReflectionClassConstant('CTopologySection', 'TYPE_SIGNS'))->getValue(), 'the two copies find the type by the same macros, in the same order', $server_signs);

foreach ([
	'no macro' => [['{#X}' => '1'], 0],
	'an empty {#TOPOLOGY.TYPE}: the data decides' => [['{#TOPOLOGY.TYPE}' => '', '{#IFINDEX}' => '1'], ZBX_TOPOLOGY_SECTION_PORT],
	'an unknown value' => [['{#TOPOLOGY.TYPE}' => 'vlan', '{#IFINDEX}' => '1'], -1],
	'only {#SNMPINDEX}' => [['{#SNMPINDEX}' => '7'], 0],
	'a CDP row with {#IFINDEX} is a neighbor' => [['{#IFINDEX}' => '3', '{#REM_SYSNAME}' => 'sw'], ZBX_TOPOLOGY_SECTION_NEIGHBOR],
	'a device row' => [['{#LOC_CHASSIS}' => 'aa', '{#LOC_SYSNAME}' => 'sw'], ZBX_TOPOLOGY_SECTION_DEVICE]
] as $name => [$row, $type]) {
	check(CTopologySection::rowType($row) === $type, $name, CTopologySection::rowType($row));
}

echo "== (1b) a neighbor known only by the MAC of its port (model 5.2, D200) ==\n";
foreach ([
	'a port ID of the type macAddress meets the group of the remote identity' => [['{#REM_PORT}' => 'aa:bb:cc:dd:ee:02', '{#REM_PORT_TYPE}' => 'macAddress'], 1],
	'a port ID of another type does not' => [['{#REM_PORT}' => 'aa:bb:cc:dd:ee:02', '{#REM_PORT_TYPE}' => 'local'], 0],
	'the type without a port ID does not' => [['{#REM_PORT_TYPE}' => 'macAddress'], 0]
] as $name => [$row, $passed]) {
	$got = CTopologySection::checkRows(ZBX_TOPOLOGY_SECTION_NEIGHBOR, [['{#LOC_PORT_NUM}' => '1'] + $row], []);
	check($got['passed'] === $passed, $name, $got);
}

check(strpos((string) file_get_contents($c_path), '0 == group_ok[1] &&') !== false && strpos((string) file_get_contents($c_path), '"rem_port_type")),') !== false,
	'the server has the same exception');

echo "== (2) it fails when it must ==\n";
$cases = json_decode((string) file_get_contents(__DIR__.'/contract_tables_cases.json'), true, 512, JSON_THROW_ON_ERROR)['cases'];
$scratch = sys_get_temp_dir().'/contract_tables_'.getmypid();
mkdir($scratch);
$kinds = [];

try {
	foreach ($cases as $case) {
		$copy = ['c' => $scratch.'/lld_topology.c', 'php' => $scratch.'/CTopologySection.php'];
		copy($c_path, $copy['c']);
		copy($php_path, $copy['php']);

		foreach ($case['kind'] === 'none' ? [] : ($case['edits'] ?? [['file' => $case['file'], 'search' => $case['search'], 'replace' => $case['replace']]]) as $edit) {
			$text = (string) file_get_contents($copy[$edit['file']]);
			check(substr_count($text, $edit['search']) === 1, 'the text to change is in the source exactly once: '.$case['name']);
			file_put_contents($copy[$edit['file']], str_replace($edit['search'], $edit['replace'], $text));
		}

		try {
			$found = contract_tables_differences($copy['c'], $copy['php'], $defines);
		}
		catch (RuntimeException $exception) {
			$found = [$exception->getMessage()];
		}

		if ($case['expect'] === null) {
			check($found === [], 'control, nothing changed: no difference', $found);
			continue;
		}

		$matching = array_filter($found, static fn (string $line): bool => strpos($line, $case['expect']) !== false);
		check($matching !== [], $case['kind'].': '.$case['name'].' -> "'.($matching ? reset($matching) : '').'"', $found);
		$kinds[$case['kind']] = true;
	}
}
finally {
	foreach (['/lld_topology.c', '/CTopologySection.php'] as $file) {
		@unlink($scratch.$file);
	}
	@rmdir($scratch);
}

echo "== (3) every macro of the tables has a case ==\n";
$row_cases = json_decode((string) file_get_contents(__DIR__.'/row_contract_cases.json'), true, 512, JSON_THROW_ON_ERROR)['cases'];
check(contract_macros_without_case($c_path, $row_cases) === [], 'every macro of every server table is used in a case of row_contract_cases.json', contract_macros_without_case($c_path, $row_cases));
$scratch_c = $scratch.'/lld_topology.c';
mkdir($scratch, 0777, true);
try {
	$text = (string) file_get_contents($c_path);
	$search = "\t{\"{#IFALIAS}\",";
	check(substr_count($text, $search) === 1, 'the text to change is in the source exactly once: a macro added to the PORTS table');
	file_put_contents($scratch_c, str_replace($search, "\t{\"{#NEWMAC}\",\t\t\"new\",\t\t\t\tZBX_LLD_TOPO_STR,\t0, 0, NULL},\n".$search, $text));
	check(contract_macros_without_case($scratch_c, $row_cases) === ['PORT {#NEWMAC}'], 'fixture: a macro added to the PORT table has no case -> "PORT {#NEWMAC}"', contract_macros_without_case($scratch_c, $row_cases));
	$without_device = array_values(array_filter($row_cases, static fn (array $case): bool => (int) $case['type'] !== 5));
	check(count(contract_macros_without_case($c_path, $without_device)) === 5, 'fixture: the cases of the DEVICE type removed -> its 5 macros have no case', contract_macros_without_case($c_path, $without_device));
}
finally {
	@unlink($scratch_c);
	@rmdir($scratch);
}

foreach (['topology type', 'macro', 'required', '"one of" group', 'numeric flag', 'SNMPINDEX fallback'] as $kind) {
	check(isset($kinds[$kind]), 'a case for the kind of difference: '.$kind);
}
echo "OK: all checks passed\n";
