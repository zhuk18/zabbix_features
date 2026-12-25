#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * test_dialog_value.php — the value of the Test dialog of a rule with a topology type (task 174 part 4, task 179 part 3, task 223 part 4; LLD spec §2.7, §4.3; D56, D81, D121).
 *
 * The two preprocessing steps of the template (step_golden/topo_rows, template_steps.inc.php) on the walks of the golden fixtures, its LLD object through CTopologySection::parseValue() and checkRows(), the functions
 * that the Test dialog (CControllerPopupItemTestSend::addTopologyCheck) calls: the rows come from "data", the result of the step (the MIB found or not, the
 * dropped rows) from "topology"; a bare array and an object without "topology" have rows and no result; a value that is not LLD JSON is refused. It needs no database
 * and writes nothing.
 *
 * Usage: php test_dialog_value.php [--topo-rows=PATH]      Exit code 1 when a check fails.
 */

$root = realpath(__DIR__.'/../../..');
require_once $root.'/ui/include/defines.inc.php';
require_once $root.'/ui/include/classes/topology/CTopologySection.php';
require_once __DIR__.'/step_golden/template_steps.inc.php';

$options = getopt('', ['topo-rows::']);
$topo_rows = $options['topo-rows'] ?? __DIR__.'/step_golden/topo_rows';

if (!is_executable($topo_rows)) {
	fwrite(STDERR, "topo_rows not found at {$topo_rows} — run step_golden/build.sh.\n");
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

/** The LLD object of the steps on a fixture. The script needs ifType; a fixture without one gets one interface. */
function steps(string $topo_rows, string $walk_file): string {
	$walk = preg_replace('/\A(?:#[^\n]*\n)+/', '', (string) file_get_contents($walk_file));

	if (!str_contains($walk, '.1.3.6.1.2.1.2.2.1.3.')) {
		$walk = '.1.3.6.1.2.1.2.2.1.3.999999999 = INTEGER: 6'."\n".$walk;
	}

	$file = tempnam(sys_get_temp_dir(), 'walk');
	file_put_contents($file, $walk);
	[, $out] = run_template_steps($topo_rows, $file);
	unlink($file);

	return $out;
}

$fixtures = __DIR__.'/step_golden/fixtures/';

echo "=== the LLD object of the steps in the Test dialog ===\n";
$cases = [
	// walk, source, row type, expected mib, expected dropped, expected rows of the source, what
	[$fixtures.'lab-switch1.walk', 'ports', ZBX_TOPOLOGY_SECTION_PORT, 'found', 0, null, 'ports of a lab switch: the MIB is found, nothing dropped'],
	[$fixtures.'synthetic-lldp-badindex.walk', 'lldp', ZBX_TOPOLOGY_SECTION_NEIGHBOR, 'found', 1, 2, 'an lldpRemTable row with a 1-part index (F14): 1 dropped, 2 rows'],
	[$fixtures.'synthetic-lldp-empty.walk', 'lldp', ZBX_TOPOLOGY_SECTION_NEIGHBOR, 'found', 0, 0, 'LLDP-MIB without neighbors: the MIB is found, no rows'],
	[$fixtures.'synthetic-mndp.walk', 'mndp', ZBX_TOPOLOGY_SECTION_NEIGHBOR, 'found', 0, 3, 'MikroTik neighbors: 3 rows']
];

foreach ($cases as [$walk, $source, $type, $want_mib, $want_dropped, $want_rows, $what]) {
	$out = steps($topo_rows, $walk);
	$parsed = CTopologySection::parseValue($out);
	$data = json_decode($out, true)['data'] ?? [];
	$rows = array_values(array_filter($data, static fn (array $row): bool => CTopologySection::rowType($row) === $type
		&& ($type !== ZBX_TOPOLOGY_SECTION_NEIGHBOR || $row['{#SOURCE}'] === $source)));
	$results = $parsed === null ? [] : array_column($parsed['sources'], null, 'source');
	$check = CTopologySection::checkRows($type, $rows, []);

	check($parsed !== null && ($results[$source] ?? null) === ['source' => $source, 'mib' => $want_mib, 'dropped' => $want_dropped] && count($results) === 5
		&& $parsed['rows'] === $data && ($want_rows === null || count($rows) === $want_rows) && $check['rows'] === count($rows) && $check['failed'] === 0,
		$what, ['sources' => $results, 'rows' => count($rows), 'failed' => $check['failed'], 'output' => substr($out, 0, 200)]
	);
}

echo "\n=== other values ===\n";
$row = ['{#IFINDEX}' => '1', '{#IFNAME}' => 'Gi0/1'];
$result = static fn (array $rows, array $sources = []): array => ['rows' => $rows, 'sources' => $sources];
$source = static fn (string $name, string $mib, int $dropped): array => ['source' => $name, 'mib' => $mib, 'dropped' => $dropped];
$values = [
	[json_encode([$row]), $result([$row]), 'a bare array (a rule of another kind): rows, no result'],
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

echo "\n=== the type of a row ===\n";
foreach ([[['{#TOPOLOGY.TYPE}' => 'port'], ZBX_TOPOLOGY_SECTION_PORT], [['{#REM_PORT}' => 'x', '{#IFINDEX}' => '1'], ZBX_TOPOLOGY_SECTION_NEIGHBOR],
		[['{#TOPOLOGY.TYPE}' => 'lag'], -1], [['{#IFNAME}' => 'x'], 0]] as [$row, $type]) {
	check(CTopologySection::rowType($row) === $type, 'the type of '.json_encode($row), CTopologySection::rowType($row));
}
$check = CTopologySection::checkRows(ZBX_TOPOLOGY_SECTION_PORT, [3 => ['{#IFNAME}' => 'x']], []);
check($check['failures'] === ['{#IFINDEX}' => [3]], 'a failure names the row by its index in the value', $check);

echo "\n=== not LLD JSON ===\n";
foreach (['not json', '{"rows":[]}', '{"data":{"a":1}}', '"text"', '{"data":[],"topology":{}', '42'] as $value) {
	check(CTopologySection::parseValue($value) === null, 'not LLD JSON: '.$value.' -> refused', CTopologySection::parseValue($value));
}

echo "\n".($failures === 0 ? "OK: {$checks} checks\n" : "FAILED: {$failures} of {$checks} checks\n");
exit($failures === 0 ? 0 : 1);
