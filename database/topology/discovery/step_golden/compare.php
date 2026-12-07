#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * Golden test of the "SNMP walk to topology rows" step (topology-2-lld-delivery.md "Golden fixtures"): the C step must produce
 * exactly what the reference JavaScript of the temporary JS template (../lld_js) produces on the same walk.
 *
 *   compare.php [--generate] [--topo-step=PATH] [--zabbix-js=PATH]
 *
 * Default: runs the C driver (build.sh) on every fixtures/*.walk for every source and compares with the committed
 * expected/<fixture>.<source>.json. --generate rewrites the expected files from the JavaScript (zabbix_js) instead;
 * the JS is the reference, the diff of that rewrite is the review.
 *
 * Since LLD spec 2.4 ("the step extracts, ingest decides") the rows of ports, lldp and cdp are the raw contract of model §5.2 (new fields, no local port
 * resolution, no name fallback, no normalization): the JS does not produce them, so those expectations are decided differences from the JS and are
 * written with --from-step (the diff of that rewrite is the review). fdb and lag stay the JS output.
 *
 * Rows are compared as sets: the JS and the C step order rows differently, and ingest sorts them again before
 * hashing (topology-1-model.md "Snapshot rules"). Every fixture is also compared live against the JS when zabbix_js is available.
 *
 * Since LLD spec 2.25 (D56) the step gives the LLD object {"data":[rows],"topology":{"source":…,"dropped":N}}: the rows are compared as above, the
 * result of every walk and source with expected/results.json ("<walk> <source>" => {"source","dropped"}); --results rewrites that file from the step
 * (the diff of that rewrite is the review). Every drop path of LLD spec §4.5 has a fixture with its count there.
 */

$root = dirname(__DIR__, 4);
$options = getopt('', ['generate', 'from-step', 'results', 'topo-step::', 'zabbix-js::']);
$topo_step = $options['topo-step'] ?? __DIR__.'/topo_step';
$zabbix_js = $options['zabbix-js'] ?? $root.'/src/zabbix_js/zabbix_js';
$generate = array_key_exists('generate', $options);
$from_step = array_key_exists('from-step', $options);
$write_results = array_key_exists('results', $options);    // rewrite expected/results.json from the step      // rewrite the decided expectations (ports, lldp, cdp) from the step: the diff is the review
$js_dir = dirname(__DIR__).'/lld_js';
$fixtures = array_merge(glob(dirname(__DIR__).'/lld_js/fixtures/*.walk'), glob(__DIR__.'/fixtures/*.walk'));
sort($fixtures);

// source => JS rule file. The C step runs with missing_mib=empty: a source the device does not have is an empty
// result, which is what the JS returns for it. cdp has no JS: its expected/*.cdp.json files are written by hand.
$sources = ['ports' => 'ports', 'lldp' => 'neighbors', 'fdb' => 'learned_macs', 'lag' => 'lag', 'cdp' => null, 'device' => null];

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

function run_js(string $zabbix_js, string $js_dir, string $rule, string $walk_file): ?array {
	$script = tempnam(sys_get_temp_dir(), 'rule');
	file_put_contents($script, file_get_contents($js_dir.'/common.js')."\n".file_get_contents($js_dir.'/'.$rule.'.js'));
	$result = run([$zabbix_js, '-s', $script, '-i', $walk_file]);
	unlink($script);

	// a thrown error is a failed step: the caller treats it as "no expectation"
	$rows = json_decode($result['out'], true);

	return $result['code'] === 0 && is_array($rows) ? $rows : null;
}

function run_c(string $topo_step, string $walk_file, string $source, string $missing = 'empty', string $limit = ''): array {
	$result = run($limit === '' ? [$topo_step, $walk_file, $source, $missing] : [$topo_step, $walk_file, $source, $missing, $limit]);
	$object = json_decode($result['out'], true);
	$rows = is_array($object) && array_key_exists('data', $object) && is_array($object['data']) ? $object['data'] : null;
	$topology = is_array($object) && array_key_exists('topology', $object) && is_array($object['topology']) ? $object['topology'] : null;

	// the LLD object of LLD spec 2.27 §4.3 (D81): exactly the two keys, mib found or not_found, dropped an integer
	$ok = $result['code'] === 0 && $rows !== null && $topology !== null && count($object) == 2
		&& in_array($topology['mib'] ?? null, ['found', 'not_found'], true) && is_int($topology['dropped'] ?? null)
		&& count($topology) == 2;

	return ['ok' => $ok, 'rows' => $rows, 'topology' => $topology, 'text' => $result['out']];
}

$results_file = __DIR__.'/expected/results.json';
$results = file_exists($results_file) ? json_decode((string) file_get_contents($results_file), true) : [];
$results_new = [];

if (!is_executable($topo_step)) {
	fwrite(STDERR, "topo_step not found at {$topo_step} — run build.sh (needs the built server tree).\n");
	exit(1);
}

$have_js = is_executable($zabbix_js);

/* Expected outputs that follow the spec where it was decided against the temporary JS (the JS stays the reference everywhere else). */
$decided_sources = ['ports', 'lldp', 'cdp', 'device'];
$decided_note = 'LLD 2.4 §4.4: the raw contract of model §5.2; the JS has the old rows (handoff 025)';

if ($generate && !$from_step && !$have_js) {
	fwrite(STDERR, "--generate needs zabbix_js ({$zabbix_js}).\n");
	exit(1);
}

echo "\n=== lab fixtures: C step against the reference JS ===\n";

foreach ($fixtures as $walk_file) {
	$name = basename($walk_file, '.walk');

	foreach ($sources as $source => $rule) {
		$expected_file = __DIR__.'/expected/'.$name.'.'.$source.'.json';
		$js_rows = $have_js && $rule !== null ? run_js($zabbix_js, $js_dir, $rule, $walk_file) : null;

		if ($generate && $from_step) {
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

		if ($generate) {
			if ($rule === null || in_array($source, $decided_sources, true)) {
				continue;	// hand-reviewed expectation, never overwritten
			}

			if ($js_rows === null) {
				// the JS refuses this walk (no such MIB in it): nothing to compare, and nothing to commit
				if (file_exists($expected_file)) {
					unlink($expected_file);
				}

				echo "  skip: {$name} {$source}: the JS rejects this walk\n";
				continue;
			}

			@mkdir(__DIR__.'/expected');
			usort($js_rows, static fn ($a, $b) => strcmp(json_encode($a), json_encode($b)));
			file_put_contents($expected_file, json_encode(array_map(static function (array $row) {
				ksort($row);
				return $row;
			}, $js_rows), JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE)."\n");
			echo "  wrote: {$name} {$source} (".count($js_rows)." rows)\n";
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

		if (!file_exists($expected_file) && $rule === null) {
			// CDP and device are reviewed by hand: a walk without an expectation has no such data and must yield no rows
			check($c['ok'] && $c['rows'] === [], "{$name} {$source}: no {$source} data, no rows", $c['text']);
			continue;
		}

		if (!file_exists($expected_file)) {
			// where the JS gives up, the step may be an error or an empty result depending on missing_mib
			check($c['ok'], "{$name} {$source}: no expectation (JS rejects the walk), the step must not crash", $c['text']);
			continue;
		}

		$expected = json_decode(file_get_contents($expected_file), true);

		check($c['ok'] && canonical($c['rows']) === canonical($expected),
			"{$name} {$source}: ".count($expected).' rows equal the expected output',
			$c['ok'] ? 'C:  '.implode("\n             ", array_diff(canonical($c['rows']), canonical($expected))).
				"\n        JS: ".implode("\n             ", array_diff(canonical($expected), canonical($c['rows']))) : $c['text']
		);

		if (in_array($source, $decided_sources, true)) {
			// not compared with the JS (see the header)
		}
		elseif ($js_rows !== null && $rule !== null) {
			check(canonical($js_rows) === canonical($expected), "{$name} {$source}: the committed expected output is the JS output");
		}
	}
}

if ($write_results) {
	ksort($results_new);
	file_put_contents($results_file, json_encode($results_new, JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES)."\n");
	echo "wrote expected/results.json (".count($results_new)." results)\n";
}
elseif (!$generate) {
	echo "\n".($failures === 0 ? "OK: {$checks} checks\n" : "FAILED: {$failures} of {$checks} checks\n");
}

exit($failures === 0 ? 0 : 1);
