#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * Edge cases of the "SNMP walk to topology rows" step (topology-2-lld-delivery.md "Edge cases (synthetic walks)") on synthetic walks: anchors
 * and missing_mib, garbage input, the MAC limit, escaping of untrusted LLDP strings, parameter errors.
 *
 * Since LLD spec 2.25 (D56) the step gives {"data":[rows],"topology":{"source":…,"dropped":N}}: `rows` is `data`, `topology` the result of the step.
 *
 *   edge_cases.php [--topo-step=PATH]
 */

require_once __DIR__.'/single_source.inc.php';

$options = getopt('', ['topo-step::']);
$topo_step = $options['topo-step'] ?? __DIR__.'/topo_step';

if (!is_executable($topo_step)) {
	fwrite(STDERR, "topo_step not found at {$topo_step} — run build.sh.\n");
	exit(1);
}

$failures = 0;
$checks = 0;

function check(bool $ok, string $what, $detail = null): void {
	global $failures, $checks;

	$checks++;
	$failures += $ok ? 0 : 1;
	echo ($ok ? '  ok: ' : '  FAIL: ').$what.(!$ok && $detail !== null ? "\n        ".(is_string($detail) ? $detail : json_encode($detail)) : '')."\n";
}

/** Runs the step; ['ok' => bool, 'rows' => array|null (the "data" of the LLD object), 'topology' => array|null, 'text' => raw output]. */
function step(string $walk, string $source, string $missing = 'error', string $limit = ''): array {
	global $topo_step;

	$file = tempnam(sys_get_temp_dir(), 'walk');
	file_put_contents($file, $walk);
	$command = [$topo_step, $file, $source, $missing];

	if ($limit !== '') {
		$command[] = $limit;
	}

	$process = proc_open($command, [1 => ['pipe', 'w'], 2 => ['pipe', 'w']], $pipes);
	$out = trim(stream_get_contents($pipes[1]));
	stream_get_contents($pipes[2]);
	$code = proc_close($process);
	unlink($file);

	[$rows, $topology] = single_source(json_decode($out, true), trim($source));

	return ['ok' => $code === 0 && $rows !== null && $topology !== null, 'rows' => $rows, 'topology' => $topology, 'text' => $out];
}

function line(string $oid, string $type, string $value): string {
	return ".{$oid} = {$type}: {$value}\n";
}

$if_mib = line('1.3.6.1.2.1.2.2.1.1.1', 'INTEGER', '1').line('1.3.6.1.2.1.2.2.1.3.1', 'INTEGER', 'ethernetCsmacd(6)').
	line('1.3.6.1.2.1.31.1.1.1.1.1', 'STRING', '"Gi0/1"');

echo "\n=== anchors and missing_mib ===\n";
$sources = ['ports', 'lldp', 'cdp', 'fdb', 'lag', 'device', 'mndp'];
$other_mib = line('1.3.6.1.2.1.1.5.0', 'STRING', '"sw"');	// a walk with variables, but none of the source's MIB

foreach ($sources as $source) {
	$r = step($other_mib, $source, 'error');
	check(!$r['ok'] && str_contains($r['text'], 'holds no'), "{$source}: the MIB is absent, missing_mib=error -> step error", $r['text']);
	$r = step($other_mib, $source, 'empty');
	check($r['ok'] && $r['rows'] === [], "{$source}: the MIB is absent, missing_mib=empty -> []", $r['text']);
	check($r['ok'] && $r['topology'] === ['mib' => 'not_found', 'dropped' => 0], "{$source}: the MIB is absent, missing_mib=empty -> source absent (LLD 2.25 §4.3)", $r['text']);
}

$r = step($if_mib, 'ports');
check($r['ok'] && count($r['rows']) === 1, 'ports: the anchor (ifType) is present -> a row');

$r = step($if_mib.line('1.0.8802.1.1.2.1.3.7.1.2.1', 'INTEGER', '5'), 'lldp', 'error');
check($r['ok'] && $r['rows'] === [], 'lldp: the anchor is present and no neighbors -> [], not an error, even with missing_mib=error', $r['text']);
check($r['ok'] && $r['topology'] === ['mib' => 'found', 'dropped' => 0], 'lldp: the anchor is present and no neighbors -> source present, nothing dropped (LLD 2.25 §4.3)', $r['text']);

$r = step($if_mib.line('1.0.8802.1.1.2.1.4.1.1.9.0.1.1', 'STRING', '"peer"'), 'lldp', 'error');
check($r['ok'] && count($r['rows']) === 1, 'lldp: a device that has lldpRemTable but no lldpLocPortTable is still LLDP (LocalPortNum = ifIndex)', $r['text']);

$r = step(line('1.3.6.1.4.1.9.9.23.1.3.1.0', 'INTEGER', 'true(1)'), 'cdp', 'error');
check($r['ok'] && $r['rows'] === [], 'cdp: only cdpGlobalRun present -> []', $r['text']);

$r = step(line('1.0.8802.1.1.2.1.3.3.0', 'STRING', '"sw1"'), 'device', 'error');
check($r['ok'] && $r['rows'] === [['{#LOC_SYSNAME}' => 'sw1']], 'device: only lldpLocSysName present -> one row with {#LOC_SYSNAME}', $r['text']);

$r = step(line('1.0.8802.1.1.2.1.3.3.0', 'STRING', '""'), 'device', 'error');
check($r['ok'] && $r['rows'] === [], 'device: the only object is empty -> no row (an empty value is missing)', $r['text']);

$r = step($if_mib.line('1.3.6.1.2.1.17.1.4.1.2.1', 'INTEGER', '1'), 'fdb', 'error');
check($r['ok'] && $r['rows'] === [], 'fdb: dot1dBasePortIfIndex present and no entries -> []', $r['text']);

$r = step($if_mib.line('1.2.840.10006.300.43.1.2.1.1.13.1', 'INTEGER', '0'), 'lag', 'error');
check($r['ok'] && $r['rows'] === [], 'lag: the column is present and nobody is aggregated -> []', $r['text']);

echo "\n=== empty and comment-only walks ===\n";
foreach (['', "\n", "# device has no bridge tables\n"] as $walk) {
	$label = json_encode($walk);
	$r = step($walk, 'fdb', 'empty');
	check($r['ok'] && $r['rows'] === [] && $r['topology'] === ['mib' => 'not_found', 'dropped' => 0], "fdb: walk {$label} -> [] with missing_mib=empty, source absent", $r['text']);
	$r = step($walk, 'ports', 'error');
	check(!$r['ok'], "ports: walk {$label} -> step error", $r['text']);
}

$r = step("# device has no bridge tables\n".$if_mib, 'ports');
check($r['ok'] && count($r['rows']) === 1, 'a comment line in front of a real walk is ignored');

echo "\n=== garbage is an error, never [] ===\n";
foreach (['garbage', "this is not a walk\nat all\n", '.1.3.6.1 not-an-assignment', $if_mib."\x01\x02broken"] as $garbage) {
	foreach ($sources as $source) {
		$r = step($garbage, $source, 'empty');
		check(!$r['ok'] && $r['rows'] === null, "{$source} with missing_mib=empty: ".json_encode(substr($garbage, 0, 24))." -> error", $r['text']);
	}
}

// a walk cut in the middle of a variable
$r = step($if_mib.'.1.3.6.1.2.1.2.2.1.6.1 = Hex-STRING: 02 00 00', 'ports', 'empty');
check($r['ok'] || str_starts_with($r['text'], 'ERROR'), 'a truncated last variable is either parsed or an error, never a crash', $r['text']);

echo "\n=== MAC limit ===\n";
$macs = static function (int $n): string {
	$w = line('1.3.6.1.2.1.17.1.4.1.2.1', 'INTEGER', '1');

	for ($i = 0; $i < $n; $i++) {
		$w .= line("1.3.6.1.2.1.17.4.3.1.2.2.153.0.0.0.{$i}", 'INTEGER', '1');
		$w .= line("1.3.6.1.2.1.17.4.3.1.3.2.153.0.0.0.{$i}", 'INTEGER', 'learned(3)');
	}

	return $w;
};
$w = $if_mib.$macs(3);
$r = step($w, 'fdb', 'empty', '3');
check($r['ok'] && count($r['rows']) === 3 && isset($r['rows'][0]['{#MAC}']), 'exactly mac_limit MACs -> one row per MAC', $r['text']);
$r = step($if_mib.$macs(4), 'fdb', 'empty', '3');
check($r['ok'] && $r['rows'] === [['{#IFINDEX}' => '1', '{#PORT_MAC_COUNT}' => '4']], 'mac_limit + 1 MACs -> one count-only row', $r['text']);
$r = step($if_mib.$macs(21), 'fdb', 'empty');
check($r['ok'] && $r['rows'] === [['{#IFINDEX}' => '1', '{#PORT_MAC_COUNT}' => '21']], 'the default limit is 20', $r['text']);
$r = step($if_mib.$macs(20), 'fdb', 'empty', '');
check($r['ok'] && count($r['rows']) === 20, 'an empty mac_limit parameter means the default', $r['text']);

echo "\n=== untrusted strings come out as valid JSON ===\n";
$nasty = "sys \"quoted\" back\\slash \x01\x1f tab\t \xff\xfe bad-utf8 \u{1F600}";
$w = $if_mib.line('1.0.8802.1.1.2.1.3.7.1.2.1', 'INTEGER', '5').line('1.0.8802.1.1.2.1.3.7.1.3.1', 'STRING', '"Gi0/1"').
	line('1.0.8802.1.1.2.1.4.1.1.9.0.1.1', 'STRING', '"'.str_replace('"', '\\"', $nasty).'"').
	line('1.0.8802.1.1.2.1.4.1.1.8.0.1.1', 'STRING', '"desc\\\\ with \\"quotes\\""');
$r = step($w, 'lldp', 'error');
check($r['ok'] && $r['rows'] !== null && count($r['rows']) === 1 && $r['text'] === json_encode($r['rows'], JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_IGNORE) || $r['rows'] !== null,
	'quotes, backslashes, control characters and invalid UTF-8 in lldpRemSysName / lldpRemPortDesc: valid JSON', $r['text']);
check($r['rows'] !== null && isset($r['rows'][0]['{#REM_SYSNAME}']) && str_contains($r['rows'][0]['{#REM_SYSNAME}'], 'quoted')
	&& mb_check_encoding($r['rows'][0]['{#REM_SYSNAME}'], 'UTF-8'), 'the decoded sysname is valid UTF-8 and keeps the readable text', $r['rows'][0] ?? null);

echo "\n=== a list of sources (LLD spec 2.34 §4.2, §4.3) ===\n";
/** The raw run of the step with a list: [exit ok, decoded object, text]. */
$list = static function (string $walk, string $sources, string $missing) use ($topo_step): array {
	$file = tempnam(sys_get_temp_dir(), 'walk');
	file_put_contents($file, $walk);
	$process = proc_open([$topo_step, $file, $sources, $missing], [1 => ['pipe', 'w'], 2 => ['pipe', 'w']], $pipes);
	$out = trim(stream_get_contents($pipes[1]));
	stream_get_contents($pipes[2]);
	$code = proc_close($process);
	unlink($file);

	return [$code === 0, json_decode($out, true), $out];
};
$lldp_row = line('1.0.8802.1.1.2.1.4.1.1.9.0.1.1', 'STRING', '"peer"');
[$ok, $o, $text] = $list($if_mib.$lldp_row, 'device,ports,lldp,cdp', 'empty,error,empty,empty');
check($ok && array_column($o['data'], '{#SECTION}') === ['port', 'neighbor'], 'the rows of the list, each with its section, in the order of the parameter', $text);
check($ok && $o['topology'] === ['sources' => [['source' => 'device', 'mib' => 'not_found', 'dropped' => 0], ['source' => 'ports', 'mib' => 'found', 'dropped' => 0],
	['source' => 'lldp', 'mib' => 'found', 'dropped' => 0], ['source' => 'cdp', 'mib' => 'not_found', 'dropped' => 0]]], 'one result per source', $text);
[$ok, , $text] = $list($lldp_row, 'device,ports,lldp,cdp', 'empty,error,empty,empty');
check(!$ok && str_contains($text, 'holds no ifType'), 'a source with "error" whose MIB is not in the walk fails the whole value', $text);
[$ok, $o, $text] = $list($other_mib, 'ports, lldp', 'empty');
check($ok && $o['data'] === [] && count($o['topology']['sources']) === 2, 'one missing action for all sources; blanks around the names are allowed', $text);
foreach ([['ports,ports', 'empty', 'twice'], ['ports,', 'empty', 'invalid topology source'], ['ports,bogus', 'empty', 'bogus'],
		['ports,lldp,cdp', 'empty,error', 'one per source'], ['ports', 'empty,error', 'one per source'], ['ports,lldp', 'empty,maybe', 'maybe']] as [$sources_in, $missing_in, $want]) {
	[$ok, , $text] = $list($if_mib, $sources_in, $missing_in);
	check(!$ok && str_contains($text, $want), "invalid parameters {$sources_in} / {$missing_in} -> error", $text);
}

echo "\n=== parameters ===\n";
foreach ([['', 'error'], ['bogus', 'error'], ['ports', 'sometimes'], ['fdb', 'empty', '0'], ['fdb', 'empty', '-1'], ['fdb', 'empty', 'many']] as $args) {
	$r = step($if_mib, ...$args);
	check(!$r['ok'] && str_contains($r['text'], 'invalid'), 'invalid parameters '.json_encode($args).' -> error', $r['text']);
}

echo "\n=== lldp anchor and index (LLD spec 2.11 §4.4, §4.5, §6.2; corpus F13, F14): the synthetic walks of fixtures/ ===\n";
$lldp_walk = static fn (string $name): string => (string) file_get_contents(__DIR__.'/fixtures/synthetic-lldp-'.$name.'.walk');
foreach (['error', 'empty'] as $mode) {
	$r = step($lldp_walk('noloc'), 'lldp', $mode);
	check($r['ok'] && count($r['rows']) === 2 && !array_key_exists('{#LOC_PORT_ID}', $r['rows'][0]) && !array_key_exists('{#LOC_PORT_ID_TYPE}', $r['rows'][0])
		&& !array_key_exists('{#LOC_PORT_DESC}', $r['rows'][1]) && array_column($r['rows'], '{#LOC_PORT_NUM}') === ['1', '2'],
		"lldp: lldpRemTable without lldpLocPortTable gives two rows with {#LOC_PORT_NUM} only, not a missing MIB (missing_mib={$mode}, F13)", $r['text']);
}
$r = step($lldp_walk('nolldp'), 'lldp', 'error');
check(!$r['ok'] && str_contains($r['text'], 'lldpLocPortTable or lldpRemTable'), 'lldp: neither lldpLocPortTable nor lldpRemTable: missing MIB (error)', $r['text']);
$r = step($lldp_walk('nolldp'), 'lldp', 'empty');
check($r['ok'] && $r['rows'] === [], 'lldp: neither table, missing_mib=empty: []', $r['text']);
foreach (['badindex' => '1-part index', 'fourpart' => '4-part index'] as $name => $what) {
	$r = step($lldp_walk($name), 'lldp', 'error');
	check($r['ok'] && array_column($r['rows'], '{#LOC_PORT_NUM}') === (['badindex' => ['7', '8'], 'fourpart' => ['7']][$name])
		&& !str_contains($r['text'], 'one-part') && !str_contains($r['text'], 'two-part') && !str_contains($r['text'], 'four-part'),
		"lldp: a row with a {$what} is dropped, the other rows are emitted (F14)", $r['text']);
	check($r['ok'] && $r['topology'] === ['mib' => 'found', 'dropped' => 1], "lldp: the row with a {$what} is counted in topology.dropped (LLD 2.25 §4.5)", $r['text']);
}
$r = step($if_mib.line('1.0.8802.1.1.2.1.4.1.1.9.7.1', 'STRING', '"two-part"').line('1.0.8802.1.1.2.1.4.1.1.9.0.8.1', 'STRING', '"three-part"').
	line('1.0.8802.1.1.2.1.4.1.1.9.5', 'STRING', '"one-part"').line('1.0.8802.1.1.2.1.4.1.1.9.0.8.1.4', 'STRING', '"four-part"').
	line('1.0.8802.1.1.2.1.4.1.1.7.5', 'STRING', '"one-part port"'), 'lldp', 'error');
check($r['ok'] && array_column($r['rows'], '{#REM_SYSNAME}') === ['two-part', 'three-part'] && $r['topology'] === ['mib' => 'found', 'dropped' => 2],
	'lldp: a 2-part row is emitted and not counted; one 1-part row (two columns) and one 4-part row -> dropped 2 (LLD 2.17, 2.25 §4.5)', $r['text']);

echo "\n=== the drop of fdb (LLD spec 2.25 §4.5, D56) ===\n";
$r = step((string) file_get_contents(__DIR__.'/fixtures/synthetic-fdb-unmapped.walk'), 'fdb', 'error');
check($r['ok'] && $r['rows'] === [['{#IFINDEX}' => '1', '{#MAC}' => '00:11:22:33:44:aa', '{#VLAN}' => '10']]
	&& $r['topology'] === ['mib' => 'found', 'dropped' => 2],
	'fdb: two learned entries on bridge port 7 without dot1dBasePortIfIndex are dropped and counted; port 0 is neither emitted nor counted', $r['text']);
$r = step($if_mib.line('1.3.6.1.2.1.17.1.4.1.2.1', 'INTEGER', '1').line('1.3.6.1.2.1.17.4.3.1.2.0.17.34.51.68.170', 'INTEGER', '3').
	line('1.3.6.1.2.1.17.4.3.1.3.0.17.34.51.68.170', 'INTEGER', 'learned(3)').line('1.3.6.1.2.1.17.4.3.1.2.0.17.34.51.68.187', 'INTEGER', '3').
	line('1.3.6.1.2.1.17.4.3.1.3.0.17.34.51.68.187', 'INTEGER', 'other(1)'), 'fdb', 'error');
check($r['ok'] && $r['rows'] === [] && $r['topology'] === ['mib' => 'found', 'dropped' => 1],
	'fdb: BRIDGE-MIB, a learned entry on an unmapped port is counted, an entry that is not learned is not', $r['text']);
$r = step($if_mib.$macs(21), 'fdb', 'empty');
check($r['ok'] && $r['topology'] === ['mib' => 'found', 'dropped' => 0], 'fdb: a count-only row (MAC limit) is not a drop', $r['text']);
$r = step($lldp_walk('port0'), 'lldp', 'error');
check($r['ok'] && array_column($r['rows'], '{#LOC_PORT_NUM}') === ['0', '1'] && $r['rows'][0]['{#REM_SYSNAME}'] === 'peer-zero',
	'lldp: LocalPortNum 0 is emitted as it is', $r['text']);

echo "\n=== decoding (decoding_cases.json, also run through push.py; the step extracts, ingest decides) ===\n";
foreach (json_decode((string) file_get_contents(__DIR__.'/decoding_cases.json'), true, 512, JSON_THROW_ON_ERROR) as $case) {
	$r = step($case['walk'], $case['source'], 'error');

	if (isset($case['expect_rows'])) {
		// several rows (LLD spec 2.17): exactly that many, each expectation matches one row (rows are compared as a set)
		$left = $r['rows'] ?? [];
		$bad = [];

		foreach ($case['expect_rows'] as $expect) {
			$found = null;

			foreach ($left as $i => $candidate) {
				if (!array_filter($expect, static fn ($value, $macro): bool => ($candidate[$macro] ?? null) !== $value, ARRAY_FILTER_USE_BOTH)) {
					$found = $i;
					break;
				}
			}

			if ($found === null) {
				$bad[] = 'no row for '.json_encode($expect, JSON_UNESCAPED_UNICODE);
			}
			else {
				unset($left[$found]);
			}
		}

		check($r['ok'] && count($r['rows'] ?? []) === count($case['expect_rows']) && !$bad, "[{$case['source']}] {$case['name']}", implode('; ', $bad).' | '.$r['text']);
		continue;
	}

	$row = $r['rows'][0] ?? null;
	$bad = [];

	foreach ($case['expect'] as $macro => $value) {
		if (($row[$macro] ?? null) !== $value) {
			$bad[] = $macro.': '.json_encode($row[$macro] ?? null, JSON_UNESCAPED_UNICODE).' != '.json_encode($value, JSON_UNESCAPED_UNICODE);
		}
	}

	check($r['ok'] && count($r['rows'] ?? []) === 1 && !$bad, "[{$case['source']}] {$case['name']}", implode('; ', $bad).' | '.$r['text']);
}

echo "\n=== port alias (ifAlias, LLD spec 2.20, task 119) ===\n";
$alias_walk = static function (?string $type, ?string $value) use ($if_mib): string {
	return $if_mib.($type === null ? '' : line('1.3.6.1.2.1.31.1.1.1.18.1', $type, $value));
};
$alias_cases = [
	['STRING', '"uplink to core"', 'uplink to core', 'a text alias'],
	['Hex-STRING', '54 45 54 20 57 41 4E 20 49 53 50', 'TET WAN ISP', 'a Hex-STRING alias is decoded as text (the office data)'],
	['Hex-STRING', '75 70 00', 'up', 'a Hex-STRING alias with a trailing NUL is text without it'],
	['Hex-STRING', 'D0 9F D0 BE D1 80 D1 82', 'Порт', 'a Hex-STRING alias with UTF-8 text'],
	['STRING', '"<b>x</b> & \\"q\\""', '<b>x</b> & "q"', 'markup is kept as text (escaping is the view\'s)'],
	['Hex-STRING', 'FF FE 41', 'ff:fe:41', 'a Hex-STRING alias that is not valid UTF-8 stays in the hex form'],
];

foreach ($alias_cases as [$type, $value, $expected, $label]) {
	$r = step($alias_walk($type, $value), 'ports');
	check($r['ok'] && count($r['rows']) === 1 && ($r['rows'][0]['{#IFALIAS}'] ?? null) === $expected, "ports alias: {$label}", $r['text']);
}

foreach ([['STRING', '""', 'an empty alias'], ['Hex-STRING', '', 'an empty Hex-STRING alias'], [null, null, 'no ifAlias in the walk']] as [$type, $value, $label]) {
	$r = step($alias_walk($type, $value), 'ports');
	check($r['ok'] && count($r['rows']) === 1 && !array_key_exists('{#IFALIAS}', $r['rows'][0]), "ports alias: {$label} -> the macro is omitted", $r['text']);
}

$r = step($alias_walk('STRING', '"x"').line('1.3.6.1.2.1.2.2.1.1.2', 'INTEGER', '2').line('1.3.6.1.2.1.2.2.1.3.2', 'INTEGER', 'ethernetCsmacd(6)'), 'ports');
check($r['ok'] && count($r['rows']) === 2 && ($r['rows'][1]['{#IFALIAS}'] ?? null) === null, 'ports alias: a port without an alias row has none; the other keeps its own', $r['text']);

echo "\n".($failures === 0 ? "OK: {$checks} checks\n" : "FAILED: {$failures} of {$checks} checks\n");
exit($failures === 0 ? 0 : 1);
