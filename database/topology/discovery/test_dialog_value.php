#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * test_dialog_value.php — the value of the Test dialog of a rule with a topology type (task 174 part 4, task 179 part 3; LLD spec 2.27 §2.7, §4.3; D56, D81).
 *
 * The real native step (step_golden/topo_step) on the walks of the golden fixtures, its LLD object through CTopologyType::parseValue() and checkRows(), the functions
 * that the Test dialog (CControllerPopupItemTestSend::addTopologyCheck) calls: the rows come from "data", the result of the step (the MIB found or not, the
 * dropped rows) from "topology"; a bare array and an object without "topology" have rows and no result; a value that is not LLD JSON is refused. It needs no database
 * and writes nothing.
 *
 * Usage: php test_dialog_value.php [--topo-step=PATH]      Exit code 1 when a check fails.
 */

$root = realpath(__DIR__.'/../../..');
require_once $root.'/ui/include/defines.inc.php';
require_once $root.'/ui/include/classes/topology/CTopologyType.php';

$options = getopt('', ['topo-step::']);
$topo_step = $options['topo-step'] ?? __DIR__.'/step_golden/topo_step';

if (!is_executable($topo_step)) {
	fwrite(STDERR, "topo_step not found at {$topo_step} — run step_golden/build.sh.\n");
	exit(1);
}

$failures = 0;
$checks = 0;

function check(bool $ok, string $what, $detail = null): void {
	global $failures, $checks;

	$checks++;
	$failures += $ok ? 0 : 1;
	echo ($ok ? '  ok: ' : '  FAIL: ').$what.(!$ok && $detail !== null ? "\n        ".json_encode($detail) : '')."\n";
}

function step(string $topo_step, string $walk, string $source, string $missing): string {
	$process = proc_open([$topo_step, $walk, $source, $missing], [1 => ['pipe', 'w'], 2 => ['pipe', 'w']], $pipes);
	$out = trim(stream_get_contents($pipes[1]));
	stream_get_contents($pipes[2]);
	proc_close($process);

	return $out;
}

$fixtures = __DIR__.'/step_golden/fixtures/';
$lab = __DIR__.'/lld_js/fixtures/';

echo "=== the step's LLD object in the Test dialog ===\n";
$cases = [
	// walk, source, missing_mib, topology type, expected mib, expected dropped, expected rows, what
	[$lab.'lab-switch1.walk', 'ports', 'error', ZBX_TOPOLOGY_TYPE_PORTS, 'found', 0, null, 'ports of a lab switch: the MIB is found, nothing dropped'],
	[$fixtures.'synthetic-lldp-badindex.walk', 'lldp', 'error', ZBX_TOPOLOGY_TYPE_NEIGHBORS, 'found', 1, 2, 'an lldpRemTable row with a 1-part index (F14): 1 dropped, 2 rows'],
	[$fixtures.'synthetic-lldp-nolldp.walk', 'lldp', 'empty', ZBX_TOPOLOGY_TYPE_NEIGHBORS, 'not_found', 0, 0, 'no LLDP-MIB, Missing MIB = Empty result: the MIB is not found, no rows'],
	[$fixtures.'synthetic-lldp-empty.walk', 'lldp', 'error', ZBX_TOPOLOGY_TYPE_NEIGHBORS, 'found', 0, 0, 'LLDP-MIB without neighbors: the MIB is found, no rows'],
	[$fixtures.'synthetic-fdb-unmapped.walk', 'fdb', 'error', ZBX_TOPOLOGY_TYPE_LEARNED_MACS, 'found', 2, 1, 'two FDB entries on a bridge port without an ifIndex: 2 dropped, 1 row']
];

foreach ($cases as [$walk, $source, $missing, $type, $want_mib, $want_dropped, $want_rows, $what]) {
	$out = step($topo_step, $walk, $source, $missing);
	$parsed = CTopologyType::parseValue($out);
	$rows = json_decode($out, true)['data'] ?? null;
	$check = $parsed !== null ? CTopologyType::checkRows($type, $parsed['rows'], []) : null;

	check($parsed !== null && $parsed['mib'] === $want_mib && $parsed['dropped'] === $want_dropped
		&& $parsed['rows'] === $rows && ($want_rows === null || count($parsed['rows']) === $want_rows)
		&& $check['rows'] === count($rows) && $check['failed'] === 0,
		$what, ['parsed' => $parsed === null ? null : ['mib' => $parsed['mib'], 'dropped' => $parsed['dropped'], 'rows' => count($parsed['rows'])],
			'check' => $check === null ? null : ['rows' => $check['rows'], 'failed' => $check['failed']], 'step' => substr($out, 0, 200)]
	);
}

echo "\n=== other values ===\n";
$row = ['{#IFINDEX}' => '1', '{#IFNAME}' => 'Gi0/1'];
$values = [
	[json_encode([$row]), ['rows' => [$row], 'mib' => null, 'dropped' => null], 'a bare array (a rule without the native step, or the JavaScript template): rows, no result'],
	[json_encode(['data' => [$row]]), ['rows' => [$row], 'mib' => null, 'dropped' => null], 'an object with data and without topology: rows, no result'],
	['[]', ['rows' => [], 'mib' => null, 'dropped' => null], 'an empty array'],
	[json_encode(['data' => [], 'topology' => ['mib' => 'other', 'dropped' => -1]]), ['rows' => [], 'mib' => null, 'dropped' => null],
		'an unknown mib and a negative count are not a result'],
	[json_encode(['data' => [], 'topology' => ['source' => 'present', 'dropped' => 2]]), ['rows' => [], 'mib' => null, 'dropped' => null],
		'the old key "source" is not read (D81: no release has it); nor is the count (as the server: 0 and 0)'],
	[json_encode(['data' => [], 'topology' => ['mib' => 'not_found', 'dropped' => 0]]), ['rows' => [], 'mib' => 'not_found', 'dropped' => 0], 'the MIB is not found in the walk'],
	[json_encode(['data' => [$row], 'topology' => ['mib' => 'found', 'dropped' => 3]]), ['rows' => [$row], 'mib' => 'found', 'dropped' => 3], 'the MIB is found, 3 rows dropped']
];

foreach ($values as [$value, $want, $what]) {
	check(CTopologyType::parseValue($value) === $want, $what, CTopologyType::parseValue($value));
}

echo "\n=== the source of the step, for \"The walk has no <source> MIB\" ===\n";
$step = static fn ($params, int $type = ZBX_PREPROC_SNMP_WALK_TO_TOPOLOGY): array => ['type' => $type, 'params' => $params];
$sources = [
	[[$step("lldp\nempty\n1000")], 'lldp', 'a step with its parameters as the form saves them'],
	[[$step(['LLDP', 'empty', '1000'])], 'lldp', 'the parameters as an array, the case ignored'],
	[[['type' => ZBX_PREPROC_REGSUB, 'params' => "a\nb"], $step("cdp\nerror")], 'cdp', 'the step is found among others'],
	[[$step("")], null, 'no source in the step'],
	[[['type' => ZBX_PREPROC_REGSUB, 'params' => "lldp\nx"]], null, 'no step of the topology'],
	[[], null, 'no steps']
];

foreach ($sources as [$steps, $want, $what]) {
	check(CTopologyType::stepSource($steps) === $want, 'stepSource: '.$what, CTopologyType::stepSource($steps));
}

foreach (['not json', '{"rows":[]}', '{"data":{"a":1}}', '"text"', '{"data":[],"topology":{}', '42'] as $value) {
	check(CTopologyType::parseValue($value) === null, 'not LLD JSON: '.$value.' -> refused', CTopologyType::parseValue($value));
}

echo "\n".($failures === 0 ? "OK: {$checks} checks\n" : "FAILED: {$failures} of {$checks} checks\n");
exit($failures === 0 ? 0 : 1);
