#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * Golden test of the two preprocessing steps of "Topology by SNMP" (topology-2-lld-delivery.md §4, §6.1): on every walk of fixtures/ "SNMP walk to JSON" and the JavaScript of the template, run by the
 * C function and the script engine of Zabbix with the parameters of the template file (template_steps.inc.php), must give the stored results of expected/.
 *
 *   compare.php [--write] [--results] [--topo-rows=PATH]
 *
 * Default: runs the driver (build.sh) on every fixtures/*.walk and compares each source with the committed expected/<fixture>.<source>.json. --write rewrites the expected rows from the steps, --results
 * rewrites expected/results.json; the diff of a rewrite is the review.
 *
 * Rows are compared as sets: ingest sorts them again before hashing (topology-1-model.md "Snapshot rules"). The steps give the LLD object
 * {"data":[rows with {#TOPOLOGY.TYPE}],"topology":{"sources":[{"source":…,"mib":…,"dropped":N}]}} of all five sources; here each source is taken out of it and compared alone. expected/results.json holds
 * {mib, dropped} of each "<walk> <source>". Every drop path of LLD spec §4.5 has a fixture with its count there.
 *
 * The expected files of the sources fdb and lag stay for release 3; no step reads them now.
 */

require_once __DIR__.'/template_steps.inc.php';

$options = getopt('', ['write', 'results', 'topo-rows::']);
$topo_rows = $options['topo-rows'] ?? __DIR__.'/topo_rows';
$write = array_key_exists('write', $options);
$write_results = array_key_exists('results', $options);
$fixtures = glob(__DIR__.'/fixtures/*.walk');
sort($fixtures);

// source => whether a walk without an expected file has no such data (no rows).
$sources = ['ports' => false, 'lldp' => false, 'cdp' => true, 'device' => true, 'mndp' => true];

// Where the text of a walk can't say what step 31 read from it, so the expected file differs from the script: the lab fixture gives the capabilities as INTEGER, a type that "SNMP walk to JSON" does not
// keep, and the script reads "16" as the octet 0x16.
$known = ['lab-switch1 lldp' => '{#REM_SYS_CAP}'];

$failures = 0;
$checks = 0;

function check(bool $ok, string $what, string $detail = ''): void {
	global $failures, $checks;

	$checks++;
	$failures += $ok ? 0 : 1;
	echo ($ok ? '  ok: ' : '  FAIL: ').$what.($ok || $detail === '' ? '' : "\n        ".$detail)."\n";
}

function canonical(array $rows): array {
	$out = [];

	foreach ($rows as $row) {
		ksort($row);
		$out[] = json_encode($row, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE);
	}

	sort($out);

	return $out;
}

/**
 * The rows and the result of one source: ['ok', 'rows', 'topology', 'text'].
 *
 * The script needs IF-MIB (LLD spec §4.2: a walk without ifType is broken). Some walks here test one source and have none; for the sources other than ports they get one interface, which gives a row of
 * the source ports only.
 */
function run_source(string $topo_rows, string $walk_file, string $source): array {
	static $last = [];

	// The comment lines at the start of a synthetic fixture say what it is; "SNMP walk to JSON" knows no comments, and no walk of a device has them.
	$walk = preg_replace('/\A(?:#[^\n]*\n)+/', '', (string) file_get_contents($walk_file));
	$has_iftype = str_contains($walk, '.1.3.6.1.2.1.2.2.1.3.');
	$added = !$has_iftype && $source !== 'ports';
	$key = $walk_file.($added ? ' +ifType' : '');

	if (!array_key_exists($key, $last)) {
		$file = tempnam(sys_get_temp_dir(), 'walk');
		file_put_contents($file, ($added ? '.1.3.6.1.2.1.2.2.1.3.999999999 = INTEGER: 6'."\n" : '').$walk);
		$last = [$key => run_template_steps($topo_rows, $file)];
		unlink($file);
	}

	[$code, $out] = $last[$key];
	$object = json_decode($out, true);

	// a walk without IF-MIB, tested for the ports: no rows
	if ($code !== 0 && !$has_iftype && $source === 'ports' && preg_match('/no ifType|no data was found/', $out)) {
		return ['ok' => true, 'rows' => [], 'topology' => ['mib' => 'not_found', 'dropped' => 0], 'text' => $out];
	}

	if ($code !== 0 || !is_array($object)) {
		return ['ok' => false, 'rows' => null, 'topology' => null, 'text' => $out];
	}

	$type = ['device' => 'device', 'ports' => 'port'][$source] ?? 'neighbor';
	$rows = [];

	foreach ($object['data'] as $row) {
		if ($row['{#TOPOLOGY.TYPE}'] === $type && ($type !== 'neighbor' || $row['{#SOURCE}'] === $source)) {
			unset($row['{#TOPOLOGY.TYPE}']);
			$rows[] = $row;
		}
	}

	$result = array_column($object['topology']['sources'], null, 'source')[$source] ?? null;

	return ['ok' => true, 'rows' => $rows, 'topology' => $result === null ? null : ['mib' => $result['mib'], 'dropped' => $result['dropped']],
		'text' => $out
	];
}

$results_file = __DIR__.'/expected/results.json';
$results = file_exists($results_file) ? json_decode((string) file_get_contents($results_file), true) : [];
$results_new = [];

if (!is_executable($topo_rows)) {
	fwrite(STDERR, "topo_rows not found at {$topo_rows} — run build.sh (needs the built server tree).\n");
	exit(1);
}

echo "\n=== the walks: the steps of the template against the stored results ===\n";

foreach ($fixtures as $walk_file) {
	$name = basename($walk_file, '.walk');

	foreach ($sources as $source => $absent_is_empty) {
		$expected_file = __DIR__.'/expected/'.$name.'.'.$source.'.json';
		$c = run_source($topo_rows, $walk_file, $source);

		if ($write) {
			if (!$c['ok']) {
				echo "  skip: {$name} {$source}: ".trim($c['text'])."\n";
			}
			elseif (!array_key_exists($name.' '.$source, $known) && (file_exists($expected_file) || $c['rows'] !== [])) {
				$rows = $c['rows'];
				usort($rows, static fn ($a, $b) => strcmp(json_encode($a), json_encode($b)));
				file_put_contents($expected_file, json_encode(array_map(static function (array $row) {
					ksort($row);
					return $row;
				}, $rows), JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE)."\n");
				echo "  wrote: {$name} {$source} (".count($rows)." rows)\n";
			}

			continue;
		}

		if ($c['ok']) {
			$results_new[$name.' '.$source] = $c['topology'];

			if (!$write_results) {
				check(($results[$name.' '.$source] ?? null) === $c['topology'], "{$name} {$source}: the result of the source is "
					.json_encode($results[$name.' '.$source] ?? null), json_encode($c['topology']));
			}
		}

		// an expected error (LLD spec 2.12 §6.2: garbage text, a non-numeric index part): the step fails and its message holds the text of the file
		$error_file = __DIR__.'/expected/'.$name.'.'.$source.'.error';

		if (!file_exists($error_file)) {
			$error_file = __DIR__.'/expected/'.$name.'.error';			// one file for every source (the garbage fixtures)
		}

		if (file_exists($error_file)) {
			// the message of the walk parser; the text before it in the file was the prefix of the step 31
			$want = str_replace('cannot parse the SNMP walk: ', '', trim((string) file_get_contents($error_file)));
			$want = $want === 'cannot parse the SNMP walk' ? 'ERROR' : $want;
			check(!$c['ok'] && str_contains($c['text'], $want), "{$name} {$source}: the step fails with \"{$want}…\" (garbage text, never a drop or an empty result)", $c['text']);
			continue;
		}

		if (!file_exists($expected_file) && $absent_is_empty) {
			// CDP, device and mndp are reviewed by hand: a walk without an expectation has no such data and must yield no rows
			check($c['ok'] && $c['rows'] === [], "{$name} {$source}: no {$source} data, no rows", $c['text']);
			continue;
		}

		if (!file_exists($expected_file)) {
			// where the reference JavaScript gave up, the step must give rows
			check($c['ok'], "{$name} {$source}: no expectation (the reference rejected the walk), the step must not crash", $c['text']);
			continue;
		}

		$expected = json_decode(file_get_contents($expected_file), true);

		if (array_key_exists($name.' '.$source, $known) && $c['ok']) {
			$macro = $known[$name.' '.$source];
			$strip = static fn (array $row): array => array_diff_key($row, [$macro => true]);
			$expected = array_map($strip, $expected);
			$c['rows'] = array_map($strip, $c['rows']);
		}

		check($c['ok'] && canonical($c['rows']) === canonical($expected),
			"{$name} {$source}: ".count($expected).' rows equal the expected output',
			$c['ok'] ? 'steps:  '.implode("\n             ", array_diff(canonical($c['rows']), canonical($expected))).
				"\n        expected: ".implode("\n             ", array_diff(canonical($expected), canonical($c['rows']))) : $c['text']
		);

	}
}

if ($write_results) {
	ksort($results_new);
	file_put_contents($results_file, json_encode($results_new, JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES)."\n");
	echo "wrote expected/results.json (".count($results_new)." results)\n";
}
elseif (!$write) {
	echo "\n".($failures === 0 ? "OK: {$checks} checks\n" : "FAILED: {$failures} of {$checks} checks\n");
}

exit($failures === 0 ? 0 : 1);
