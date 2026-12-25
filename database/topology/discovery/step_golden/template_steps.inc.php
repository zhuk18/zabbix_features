<?php

declare(strict_types=1);

/**
 * The parameters of the two preprocessing steps of "Topology by SNMP", read from the template file itself (LLD spec §6.1:
 * the tests run the template, not a copy of it). The file is the one that build_template.php writes; PHP has no YAML
 * reader here, so this reads its layout and fails on anything else.
 *
 * Returns ['columns' => the parameters of "SNMP walk to JSON" joined by line feeds (as the database holds them),
 * 'script' => the JavaScript].
 */
function template_steps(string $file = __DIR__.'/../../../../templates/net/topology_snmp/template_net_topology_snmp.yaml'): array {
	$yaml = (string) file_get_contents($file);
	$columns = preg_match('/^ +- type: SNMP_WALK_TO_JSON\n +parameters:\n((?: +- .*\n)+?)(?= +- type: JAVASCRIPT\n)/m', $yaml, $match);

	if (!$columns) {
		throw new RuntimeException("{$file}: no step SNMP_WALK_TO_JSON followed by JAVASCRIPT");
	}

	$parameters = [];

	foreach (explode("\n", rtrim($match[1], "\n")) as $line) {
		$value = substr(ltrim($line), 2);
		$parameters[] = str_starts_with($value, "'") ? str_replace("''", "'", substr($value, 1, -1)) : $value;
	}

	if (!preg_match('/^ +- type: JAVASCRIPT\n +parameters:\n +- \|\n((?:(?: {18}.*)?\n)+)/m', $yaml, $match)) {
		throw new RuntimeException("{$file}: no script of the step JAVASCRIPT");
	}

	return [
		'columns' => implode("\n", $parameters),
		'script' => rtrim(preg_replace('/^ {18}/m', '', $match[1]), "\n")
	];
}

/**
 * Runs the two steps of the template on a walk file with the driver topo_rows (build.sh).
 * Returns [exit code, output]: the LLD object, or "ERROR: <message>".
 */
function run_template_steps(string $topo_rows, string $walk_file): array {
	static $files = null;

	if ($files === null) {
		$steps = template_steps();
		$files = [tempnam(sys_get_temp_dir(), 'columns'), tempnam(sys_get_temp_dir(), 'script')];
		file_put_contents($files[0], $steps['columns']);
		file_put_contents($files[1], $steps['script']);
		register_shutdown_function(static function () use (&$files): void {
			array_map('unlink', $files);
		});
	}

	$process = proc_open([$topo_rows, $walk_file, ...$files], [1 => ['pipe', 'w'], 2 => ['pipe', 'w']], $pipes);
	$out = trim((string) stream_get_contents($pipes[1]));
	stream_get_contents($pipes[2]);

	return [proc_close($process), $out];
}
