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
$php_path = $root.'/ui/include/classes/topology/CTopologyType.php';
$defines = $root.'/ui/include/defines.inc.php';

echo "== (1) the two sources ==\n";
$differences = contract_tables_differences($c_path, $php_path, $defines);
check($differences === [], 'lld_topology.c and CTopologyType.php say the same for every type, macro, required flag, "one of" group, numeric flag and the {#SNMPINDEX} fallback', $differences);

echo "== (2) it fails when it must ==\n";
$cases = json_decode((string) file_get_contents(__DIR__.'/contract_tables_cases.json'), true, 512, JSON_THROW_ON_ERROR)['cases'];
$scratch = sys_get_temp_dir().'/contract_tables_'.getmypid();
mkdir($scratch);
$kinds = [];

try {
	foreach ($cases as $case) {
		$copy = ['c' => $scratch.'/lld_topology.c', 'php' => $scratch.'/CTopologyType.php'];
		copy($c_path, $copy['c']);
		copy($php_path, $copy['php']);

		if ($case['kind'] !== 'none') {
			$text = (string) file_get_contents($copy[$case['file']]);
			check(substr_count($text, $case['search']) === 1, 'the text to change is in the source exactly once: '.$case['name']);
			file_put_contents($copy[$case['file']], str_replace($case['search'], $case['replace'], $text));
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
	foreach (['/lld_topology.c', '/CTopologyType.php'] as $file) {
		@unlink($scratch.$file);
	}
	@rmdir($scratch);
}

foreach (['topology type', 'macro', 'required', '"one of" group', 'numeric flag', 'SNMPINDEX fallback'] as $kind) {
	check(isset($kinds[$kind]), 'a case for the kind of difference: '.$kind);
}
echo "OK: all checks passed\n";
