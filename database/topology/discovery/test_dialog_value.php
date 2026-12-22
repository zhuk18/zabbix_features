#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * test_dialog_value.php — the value of the Test dialog of a rule with a topology type (task 174 part 4, task 179 part 3, task 223 part 4; LLD spec §2.7, §4.3; D56, D81, D121).
 *
 * The real native step (step_golden/topo_step) on the walks of the golden fixtures, its LLD object through CTopologySection::parseValue() and checkRows(), the functions
 * that the Test dialog (CControllerPopupItemTestSend::addTopologyCheck) calls: the rows come from "data", the result of the step (the MIB found or not, the
 * dropped rows) from "topology"; a bare array and an object without "topology" have rows and no result; a value that is not LLD JSON is refused. It needs no database
 * and writes nothing.
 *
 * Usage: php test_dialog_value.php [--topo-step=PATH]      Exit code 1 when a check fails.
 */

$root = realpath(__DIR__.'/../../..');
require_once $root.'/ui/include/defines.inc.php';
require_once $root.'/ui/include/classes/topology/CTopologySection.php';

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
$lab = __DIR__.'/step_golden/fixtures/';

echo "=== the step's LLD object in the Test dialog ===\n";
$cases = [
	// walk, source, missing_mib, topology type, expected mib, expected dropped, expected rows, what
	[$lab.'lab-switch1.walk', 'ports', 'error', ZBX_TOPOLOGY_SECTION_PORT, 'found', 0, null, 'ports of a lab switch: the MIB is found, nothing dropped'],
	[$fixtures.'synthetic-lldp-badindex.walk', 'lldp', 'error', ZBX_TOPOLOGY_SECTION_NEIGHBOR, 'found', 1, 2, 'an lldpRemTable row with a 1-part index (F14): 1 dropped, 2 rows'],
	[$fixtures.'synthetic-lldp-nolldp.walk', 'lldp', 'empty', ZBX_TOPOLOGY_SECTION_NEIGHBOR, 'not_found', 0, 0, 'no LLDP-MIB, Missing MIB = Empty result: the MIB is not found, no rows'],
	[$fixtures.'synthetic-lldp-empty.walk', 'lldp', 'error', ZBX_TOPOLOGY_SECTION_NEIGHBOR, 'found', 0, 0, 'LLDP-MIB without neighbors: the MIB is found, no rows'],
	[$fixtures.'synthetic-fdb-unmapped.walk', 'fdb', 'error', ZBX_TOPOLOGY_SECTION_LEARNED_MACS, 'found', 2, 1, 'two FDB entries on a bridge port without an ifIndex: 2 dropped, 1 row']
];

foreach ($cases as [$walk, $source, $missing, $type, $want_mib, $want_dropped, $want_rows, $what]) {
	$out = step($topo_step, $walk, $source, $missing);
	$parsed = CTopologySection::parseValue($out);
	$rows = json_decode($out, true)['data'] ?? null;
	$check = $parsed !== null ? CTopologySection::checkRows($type, $parsed['rows'], []) : null;

	check($parsed !== null && $parsed['sources'] === [['source' => $source, 'mib' => $want_mib, 'dropped' => $want_dropped]]
		&& $parsed['rows'] === $rows && ($want_rows === null || count($parsed['rows']) === $want_rows)
		&& $check['rows'] === count($rows) && $check['failed'] === 0,
		$what, ['parsed' => $parsed === null ? null : ['sources' => $parsed['sources'], 'rows' => count($parsed['rows'])],
			'check' => $check === null ? null : ['rows' => $check['rows'], 'failed' => $check['failed']], 'step' => substr($out, 0, 200)]
	);
}

echo "\n=== other values ===\n";
$row = ['{#IFINDEX}' => '1', '{#IFNAME}' => 'Gi0/1'];
$result = static fn (array $rows, array $sources = []): array => ['rows' => $rows, 'sources' => $sources];
$source = static fn (string $name, string $mib, int $dropped): array => ['source' => $name, 'mib' => $mib, 'dropped' => $dropped];
$values = [
	[json_encode([$row]), $result([$row]), 'a bare array (a rule without the native step, or the JavaScript template): rows, no result'],
	[json_encode(['data' => [$row]]), $result([$row]), 'an object with data and without topology: rows, no result'],
	['[]', $result([]), 'an empty array'],
	[json_encode(['data' => [], 'topology' => ['sources' => [['source' => 'lldp', 'mib' => 'other', 'dropped' => 1]]]]), $result([]), 'a source with an unknown mib is not a result'],
	[json_encode(['data' => [], 'topology' => ['mib' => 'found', 'dropped' => 2]]), $result([]), 'the form of one source without `sources` is not read (no release has it)'],
	[json_encode(['data' => [], 'topology' => ['sources' => [['source' => 'lldp', 'mib' => 'not_found', 'dropped' => -1]]]]), $result([], [$source('lldp', 'not_found', 0)]),
		'the MIB is not found in the walk; a negative count is 0'],
	[json_encode(['data' => [$row], 'topology' => ['sources' => [['source' => 'ports', 'mib' => 'found', 'dropped' => 0], ['source' => 'cdp', 'mib' => 'found', 'dropped' => 3]]]]),
		$result([$row], [$source('ports', 'found', 0), $source('cdp', 'found', 3)]), 'two sources, each with its result']
];

foreach ($values as [$value, $want, $what]) {
	check(CTopologySection::parseValue($value) === $want, $what, CTopologySection::parseValue($value));
}

echo "\n=== the rows of each section ===\n";
$rows = [['{#SECTION}' => 'port', '{#IFINDEX}' => '1'], ['{#SECTION}' => 'neighbor'], ['{#IFINDEX}' => '2'], ['{#SECTION}' => 'lag'], ['{#SECTION}' => 'device']];
$split = CTopologySection::splitBySection($rows, [ZBX_TOPOLOGY_SECTION_PORT, ZBX_TOPOLOGY_SECTION_NEIGHBOR]);
check(array_map('array_keys', $split['sections']) === [ZBX_TOPOLOGY_SECTION_PORT => [0], ZBX_TOPOLOGY_SECTION_NEIGHBOR => [1]] && $split['without'] === 1
	&& $split['unknown'] === ['lag' => 1, 'device' => 1], 'several sections: rows by {#SECTION}, one without it, two of sections that the prototype does not have', $split);
$split = CTopologySection::splitBySection($rows, [ZBX_TOPOLOGY_SECTION_PORT]);
check(array_keys($split['sections'][ZBX_TOPOLOGY_SECTION_PORT]) === [0, 2] && $split['without'] === 0 && $split['unknown'] === ['neighbor' => 1, 'lag' => 1, 'device' => 1],
	'one section: a row without {#SECTION} is its row', $split);
$check = CTopologySection::checkRows(ZBX_TOPOLOGY_SECTION_PORT, [3 => ['{#IFNAME}' => 'x']], []);
check($check['failures'] === ['{#IFINDEX}' => [3]], 'a failure names the row by its index in the value', $check);

echo "\n=== not LLD JSON ===\n";
foreach (['not json', '{"rows":[]}', '{"data":{"a":1}}', '"text"', '{"data":[],"topology":{}', '42'] as $value) {
	check(CTopologySection::parseValue($value) === null, 'not LLD JSON: '.$value.' -> refused', CTopologySection::parseValue($value));
}

echo "\n".($failures === 0 ? "OK: {$checks} checks\n" : "FAILED: {$failures} of {$checks} checks\n");
exit($failures === 0 ? 0 : 1);
