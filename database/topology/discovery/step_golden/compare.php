#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * Golden test of the "SNMP walk to topology rows" step (topology-2-lld-delivery.md "Golden fixtures"): on every walk the C step must give the stored results of expected/.
 *
 *   compare.php [--from-step] [--results] [--topo-step=PATH]
 *
 * Default: runs the C driver (build.sh) on every fixtures/*.walk for every source and compares with the committed expected/<fixture>.<source>.json. The results of fdb and lag were written by
 * the reference JavaScript that the step was made from (removed by task 241; it is at the tag topology_prototypes_final) and are not rewritten. The rows of ports, lldp and cdp are the raw
 * contract of model §5.2 (LLD spec 2.4): --from-step rewrites them from the step, and the diff of that rewrite is the review.
 *
 * Rows are compared as sets: ingest sorts them again before hashing (topology-1-model.md "Snapshot rules"). Since LLD spec 2.34 (D121) the step gives the LLD object
 * {"data":[rows with {#TOPOLOGY.TYPE}],"topology":{"sources":[{"source":…,"mib":…,"dropped":N}]}} (single_source.inc.php): here the step runs with one source at a time (multi_source.py runs it with a
 * list). Since 2.25 (D56) the step gives a result next to the rows: it is compared with expected/results.json ("<walk> <source>" => {"source","dropped"}); --results rewrites that file from
 * the step. Every drop path of LLD spec §4.5 has a fixture with its count there.
 */

require_once __DIR__.'/single_source.inc.php';

$options = getopt('', ['from-step', 'results', 'topo-step::']);
$topo_step = $options['topo-step'] ?? __DIR__.'/topo_step';
$from_step = array_key_exists('from-step', $options);
$write_results = array_key_exists('results', $options);    // rewrite expected/results.json from the step      // rewrite the decided expectations (ports, lldp, cdp) from the step: the diff is the review
$fixtures = glob(__DIR__.'/fixtures/*.walk');
sort($fixtures);

// source => whether a walk without an expected file has no such data (the step gives no rows).
$sources = ['ports' => false, 'lldp' => false, 'fdb' => false, 'lag' => false, 'cdp' => true, 'device' => true, 'mndp' => true];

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

function run(array $command): array {
	$process = proc_open($command, [1 => ['pipe', 'w'], 2 => ['pipe', 'w']], $pipes);
	$out = stream_get_contents($pipes[1]);
	$err = stream_get_contents($pipes[2]);
	$code = proc_close($process);

	return ['code' => $code, 'out' => trim($out), 'err' => trim($err)];
}

function run_c(string $topo_step, string $walk_file, string $source, string $limit = ''): array {
	$result = run($limit === '' ? [$topo_step, $walk_file, $source] : [$topo_step, $walk_file, $source, $limit]);

	// a step with one source fails when the walk has not its MIB (LLD spec §4.2); in a list such a source gives no rows, and that is what the expected files hold
	if ($result['code'] !== 0 && str_contains($result['out'], 'holds no')) {
		return ['ok' => true, 'rows' => [], 'topology' => ['mib' => 'not_found', 'dropped' => 0], 'text' => $result['out']];
	}

	// the LLD object of LLD spec §4.3: exactly the two keys, one result of the source, {#TOPOLOGY.TYPE} on every row
	[$rows, $topology] = single_source(json_decode($result['out'], true), $source);
	$ok = $result['code'] === 0 && $rows !== null;

	return ['ok' => $ok, 'rows' => $rows, 'topology' => $topology, 'text' => $result['out']];
}

$results_file = __DIR__.'/expected/results.json';
$results = file_exists($results_file) ? json_decode((string) file_get_contents($results_file), true) : [];
$results_new = [];

if (!is_executable($topo_step)) {
	fwrite(STDERR, "topo_step not found at {$topo_step} — run build.sh (needs the built server tree).\n");
	exit(1);
}

/* The sources whose expected rows --from-step writes (LLD 2.4 §4.4: the raw contract of model §5.2). */
$decided_sources = ['ports', 'lldp', 'cdp', 'device', 'mndp'];

echo "\n=== the walks: the C step against the stored results ===\n";

foreach ($fixtures as $walk_file) {
	$name = basename($walk_file, '.walk');

	foreach ($sources as $source => $absent_is_empty) {
		$expected_file = __DIR__.'/expected/'.$name.'.'.$source.'.json';

		if ($from_step) {
			if (!in_array($source, $decided_sources, true)) {
				continue;
			}

			$c = run_c($topo_step, $walk_file, $source);

			if (!$c['ok'] || $c['rows'] === null) {
				echo "  skip: {$name} {$source}: the step answers ".trim($c['text'])."\n";
				continue;
			}

			$rows = $c['rows'];
			usort($rows, static fn ($a, $b) => strcmp(json_encode($a), json_encode($b)));
			file_put_contents($expected_file, json_encode(array_map(static function (array $row) {
				ksort($row);
				return $row;
			}, $rows), JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE)."\n");
			echo "  wrote: {$name} {$source} (".count($rows)." rows)\n";
			continue;
		}

		$c = run_c($topo_step, $walk_file, $source);

		if ($c['ok']) {
			$results_new[$name.' '.$source] = $c['topology'];

			if (!$write_results) {
				check(($results[$name.' '.$source] ?? null) === $c['topology'], "{$name} {$source}: the result of the step is "
					.json_encode($results[$name.' '.$source] ?? null), json_encode($c['topology']));
			}
		}

		// an expected error (LLD spec 2.12 §6.2: garbage text, a non-numeric index part): the step fails and its message holds the text of the file
		$error_file = __DIR__.'/expected/'.$name.'.'.$source.'.error';

		if (!file_exists($error_file)) {
			$error_file = __DIR__.'/expected/'.$name.'.error';			// one file for every source (the garbage fixtures)
		}

		if (file_exists($error_file)) {
			$want = trim((string) file_get_contents($error_file));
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

		check($c['ok'] && canonical($c['rows']) === canonical($expected),
			"{$name} {$source}: ".count($expected).' rows equal the expected output',
			$c['ok'] ? 'C:  '.implode("\n             ", array_diff(canonical($c['rows']), canonical($expected))).
				"\n        expected: ".implode("\n             ", array_diff(canonical($expected), canonical($c['rows']))) : $c['text']
		);

	}
}

if ($write_results) {
	ksort($results_new);
	file_put_contents($results_file, json_encode($results_new, JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES)."\n");
	echo "wrote expected/results.json (".count($results_new)." results)\n";
}
elseif (!$from_step) {
	echo "\n".($failures === 0 ? "OK: {$checks} checks\n" : "FAILED: {$failures} of {$checks} checks\n");
}

exit($failures === 0 ? 0 : 1);
