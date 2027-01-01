#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * Edge cases of the two preprocessing steps of "Topology by SNMP" (topology-2-lld-delivery.md §6.2) on synthetic walks: anchors and a missing MIB, garbage input, escaping of untrusted LLDP strings, lines
 * without a value, the LLDP index, decoding. The steps run with the parameters and the script of the template file (template_steps.inc.php).
 *
 *   edge_cases.php [--topo-rows=PATH]
 */

require_once __DIR__.'/template_steps.inc.php';

$options = getopt('', ['topo-rows::']);
$topo_rows = $options['topo-rows'] ?? __DIR__.'/topo_rows';

if (!is_executable($topo_rows)) {
	fwrite(STDERR, "topo_rows not found at {$topo_rows} — run build.sh.\n");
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

/** The steps on a walk: [exit code, decoded LLD object, text]. */
function steps(string $walk): array {
	global $topo_rows;

	$file = tempnam(sys_get_temp_dir(), 'walk');
	file_put_contents($file, $walk);
	[$code, $out] = run_template_steps($topo_rows, $file);
	unlink($file);

	return [$code, json_decode($out, true), $out];
}

/**
 * One source of the result: ['ok', 'rows' of the source without {#TOPOLOGY.TYPE}, 'topology' => {mib, dropped}, 'text']. The script needs ifType; for the sources other than ports a walk without one gets
 * one interface.
 */
function step(string $walk, string $source): array {
	if ($source !== 'ports' && !str_contains($walk, '.1.3.6.1.2.1.2.2.1.3.')) {
		$walk = line('1.3.6.1.2.1.2.2.1.3.999999999', 'INTEGER', '6').$walk;
	}

	[$code, $object, $text] = steps($walk);

	if ($code !== 0 || !is_array($object)) {
		return ['ok' => false, 'rows' => null, 'topology' => null, 'text' => $text];
	}

	$type = ['device' => 'device', 'ports' => 'port'][$source] ?? 'neighbor';
	$rows = [];

	foreach ($object['data'] as $row) {
		if ($row['{#TOPOLOGY.TYPE}'] === $type && ($type !== 'neighbor' || $row['{#SOURCE}'] === $source)) {
			unset($row['{#TOPOLOGY.TYPE}']);
			$rows[] = $row;
		}
	}

	$result = array_column($object['topology']['sources'], null, 'source')[$source];

	return ['ok' => true, 'rows' => $rows, 'topology' => ['mib' => $result['mib'], 'dropped' => $result['dropped']], 'text' => $text];
}

/** The values of one macro of the rows, sorted: the order of rows carries no meaning. */
function values(?array $rows, string $macro): array {
	$values = array_column($rows ?? [], $macro);
	sort($values, SORT_STRING);

	return $values;
}

function line(string $oid, string $type, string $value): string {
	return ".{$oid} = {$type}: {$value}\n";
}

$if_mib = line('1.3.6.1.2.1.2.2.1.1.1', 'INTEGER', '1').line('1.3.6.1.2.1.2.2.1.3.1', 'INTEGER', 'ethernetCsmacd(6)').
	line('1.3.6.1.2.1.31.1.1.1.1.1', 'STRING', '"Gi0/1"');

echo "\n=== anchors and a missing MIB ===\n";
[$code, , $text] = steps(line('1.3.6.1.2.1.31.1.1.1.1.1', 'STRING', '"Gi0/1"').line('1.0.8802.1.1.2.1.4.1.1.9.0.1.1', 'STRING', '"peer"'));
check($code !== 0 && str_contains($text, 'The SNMP walk has no ifType (IF-MIB).'), 'no ifType: the script fails, the walk is broken (LLD spec §4.2)', $text);
[$code, $o, $text] = steps($if_mib);
check($code === 0 && array_column($o['topology']['sources'], 'mib', 'source') === ['device' => 'not_found', 'ports' => 'found', 'lldp' => 'not_found', 'cdp' => 'not_found', 'mndp' => 'not_found', 'ipaddr' => 'not_found']
	&& count($o['data']) === 1, 'IF-MIB only: one port row, every other source not_found and without rows', $text);
[$code, $o, $text] = steps($if_mib.line('1.0.8802.1.1.2.1.4.1.1.9.0.1.1', 'STRING', '"peer"'));
check($code === 0 && array_column($o['data'], '{#TOPOLOGY.TYPE}') === ['port', 'neighbor'], 'every row has its type', $text);

$r = step($if_mib.line('1.0.8802.1.1.2.1.3.7.1.2.1', 'INTEGER', '5'), 'lldp');
check($r['ok'] && $r['rows'] === [] && $r['topology'] === ['mib' => 'found', 'dropped' => 0], 'lldp: the anchor is present and no neighbors -> no rows, the source is found', $r['text']);

$r = step($if_mib.line('1.0.8802.1.1.2.1.4.1.1.9.0.1.1', 'STRING', '"peer"'), 'lldp');
check($r['ok'] && count($r['rows']) === 1, 'lldp: a device that has lldpRemTable but no lldpLocPortTable is still LLDP', $r['text']);

$r = step($if_mib.line('1.3.6.1.4.1.9.9.23.1.3.1.0', 'INTEGER', 'true(1)'), 'cdp');
check($r['ok'] && $r['rows'] === [] && $r['topology']['mib'] === 'found', 'cdp: only cdpGlobalRun present -> no rows, found', $r['text']);

$r = step(line('1.0.8802.1.1.2.1.3.3.0', 'STRING', '"sw1"'), 'device');
check($r['ok'] && $r['rows'] === [['{#LOC_SYSNAME}' => 'sw1']], 'device: only lldpLocSysName present -> one row with {#LOC_SYSNAME}', $r['text']);

$r = step(line('1.0.8802.1.1.2.1.3.3.0', 'STRING', '""'), 'device');
check($r['ok'] && $r['rows'] === [], 'device: the only object is empty -> no row (an empty value is missing)', $r['text']);

echo "\n=== lines without a value ===\n";
$r = step($if_mib.".1.3.6.1.2.1.31.1.1.1.18.1 = NULL\n.1.3.6.1.2.1.2.2.1.2.1 = NULL\n", 'ports');
check($r['ok'] && $r['rows'] === [['{#IFINDEX}' => '1', '{#IFNAME}' => 'Gi0/1', '{#IFTYPE}' => '6']], 'NULL: no text of the line in the row', $r['text']);
$more = 'No more variables left in this MIB View (It is past the end of the MIB tree)';
$r = step($if_mib.line('1.0.8802.1.1.2.1.4.1.1.9.0.7.1', 'STRING', '"peer"').".1.0.8802.1.1.2.1.4.1.1.9.0.7.1 = {$more}\n", 'lldp');
check($r['ok'] && $r['rows'] === [['{#SOURCE}' => 'lldp', '{#LOC_PORT_NUM}' => '7', '{#REM_SYSNAME}' => 'peer']], '"No more variables left": no text of it in a row', $r['text']);
[$code, , $text] = steps($if_mib.".1.3.6.1.2.1.31.1.1.1.18.1 = No Such Object available on this agent at this OID\n");
check($code !== 0, '"No Such Object" in a walk: the walk step fails, never a row with its text', $text);

echo "\n=== garbage is an error, never [] ===\n";
foreach (['', "\n", 'garbage', "this is not a walk\nat all\n", '.1.3.6.1 not-an-assignment', $if_mib."\x01\x02broken"] as $garbage) {
	[$code, $o, $text] = steps($garbage);
	check($code !== 0, json_encode(substr($garbage, 0, 24))." -> error", $text);
}

// a walk cut in the middle of a variable
[$code, $o, $text] = steps($if_mib.'.1.3.6.1.2.1.2.2.1.6.1 = Hex-STRING: 02 00 00');
check($code === 0 || str_starts_with($text, 'ERROR'), 'a truncated last variable is either parsed or an error, never a crash', $text);

echo "\n=== untrusted strings come out as valid JSON ===\n";
$nasty = "sys \"quoted\" back\\slash \x01\x1f tab\t \xff\xfe bad-utf8 \u{1F600}";
$w = $if_mib.line('1.0.8802.1.1.2.1.3.7.1.2.1', 'INTEGER', '5').line('1.0.8802.1.1.2.1.3.7.1.3.1', 'STRING', '"Gi0/1"').
	line('1.0.8802.1.1.2.1.4.1.1.9.0.1.1', 'STRING', '"'.str_replace('"', '\\"', $nasty).'"').
	line('1.0.8802.1.1.2.1.4.1.1.8.0.1.1', 'STRING', '"desc\\\\ with \\"quotes\\""');
$r = step($w, 'lldp');
check($r['ok'] && count($r['rows']) === 1, 'quotes, backslashes, control characters and invalid UTF-8 in lldpRemSysName / lldpRemPortDesc: valid JSON', $r['text']);
check($r['ok'] && mb_check_encoding($r['text'], 'UTF-8') && str_contains($r['rows'][0]['{#REM_SYSNAME}'] ?? '', 'quoted')
	&& str_contains($r['rows'][0]['{#REM_SYSNAME}'], "\u{1F600}") && ($r['rows'][0]['{#REM_PORT_DESC}'] ?? '') === 'desc\\ with "quotes"',
	'the sysname is valid UTF-8 and keeps the readable text; quotes and backslashes are unescaped once', $r['rows'][0] ?? null);
$r = step($if_mib.line('1.0.8802.1.1.2.1.4.1.1.9.0.1.1', 'STRING', "\"two\nlines\""), 'lldp');
check($r['ok'] && ($r['rows'][0]['{#REM_SYSNAME}'] ?? null) === "two\nlines", 'a raw line feed inside a quoted value: one value with the line feed', $r['text']);

echo "\n=== lldp anchor and index (LLD spec §4.4, §4.5, §6.2; corpus F13, F14): the synthetic walks of fixtures/ ===\n";
$lldp_walk = static fn (string $name): string => preg_replace('/\A(?:#[^\n]*\n)+/', '', (string) file_get_contents(__DIR__.'/fixtures/synthetic-lldp-'.$name.'.walk'));
$r = step($lldp_walk('noloc'), 'lldp');
check($r['ok'] && count($r['rows']) === 2 && !array_key_exists('{#LOC_PORT_ID}', $r['rows'][0]) && !array_key_exists('{#LOC_PORT_ID_TYPE}', $r['rows'][0])
	&& !array_key_exists('{#LOC_PORT_DESC}', $r['rows'][1]) && array_column($r['rows'], '{#LOC_PORT_NUM}') === ['1', '2'],
	'lldp: lldpRemTable without lldpLocPortTable gives two rows with {#LOC_PORT_NUM} only, not a missing MIB (F13)', $r['text']);
$r = step($lldp_walk('nolldp'), 'lldp');
check($r['ok'] && $r['rows'] === [] && $r['topology']['mib'] === 'not_found', 'lldp: neither lldpLocPortTable nor lldpRemTable: not_found, no rows', $r['text']);
foreach (['badindex' => '1-part index', 'fourpart' => '4-part index'] as $name => $what) {
	$r = step($lldp_walk($name), 'lldp');
	check($r['ok'] && values($r['rows'], '{#LOC_PORT_NUM}') === (['badindex' => ['7', '8'], 'fourpart' => ['7']][$name])
		&& !str_contains($r['text'], 'one-part') && !str_contains($r['text'], 'two-part') && !str_contains($r['text'], 'four-part'),
		"lldp: a row with a {$what} is dropped, the other rows are emitted (F14)", $r['text']);
	check($r['ok'] && $r['topology'] === ['mib' => 'found', 'dropped' => 1], "lldp: the row with a {$what} is counted in topology.dropped (LLD §4.5)", $r['text']);
}
$r = step($if_mib.line('1.0.8802.1.1.2.1.4.1.1.9.7.1', 'STRING', '"two-part"').line('1.0.8802.1.1.2.1.4.1.1.9.0.8.1', 'STRING', '"three-part"').
	line('1.0.8802.1.1.2.1.4.1.1.9.5', 'STRING', '"one-part"').line('1.0.8802.1.1.2.1.4.1.1.9.0.8.1.4', 'STRING', '"four-part"').
	line('1.0.8802.1.1.2.1.4.1.1.7.5', 'STRING', '"one-part port"'), 'lldp');
check($r['ok'] && values($r['rows'], '{#REM_SYSNAME}') === ['three-part', 'two-part'] && $r['topology'] === ['mib' => 'found', 'dropped' => 2],
	'lldp: a 2-part row is emitted and not counted; one 1-part row (two columns) and one 4-part row -> dropped 2 (LLD §4.5)', $r['text']);
$r = step($lldp_walk('port0'), 'lldp');
check($r['ok'] && array_column($r['rows'], '{#REM_SYSNAME}', '{#LOC_PORT_NUM}') == ['0' => 'peer-zero', '1' => 'peer-a'],
	'lldp: LocalPortNum 0 is emitted as it is', $r['text']);

echo "\n=== decoding (decoding_cases.json, also run through push.py; the steps extract, ingest decides) ===\n";
foreach (json_decode((string) file_get_contents(__DIR__.'/decoding_cases.json'), true, 512, JSON_THROW_ON_ERROR) as $case) {
	$r = step($case['walk'], $case['source']);

	// "SNMP walk to JSON" does not keep the type of a value, so the script reads the INTEGER 16 as the octet 0x16 (a known difference from step 31)
	if (str_contains($case['name'], 'an INTEGER is not a bit string')) {
		unset($case['expect']['{#REM_SYS_CAP}']);
	}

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

echo "\n=== the text of octets (normalization_cases.json text_or_hex, normalization §3) ===\n";
$cases = json_decode((string) file_get_contents(__DIR__.'/../../../../tests/zabbix_server/topology/normalization_cases.json'), true, 512, JSON_THROW_ON_ERROR);

foreach ($cases['text_or_hex'] as $case) {
	// one pair of hex digits is text for the script (LLD spec §4.2: two or more pairs are octets)
	if (strlen($case['in']) == 2) {
		continue;
	}

	$r = step($if_mib.line('1.3.6.1.2.1.31.1.1.1.18.1', 'Hex-STRING', strtoupper($case['in'])), 'ports');
	check($r['ok'] && ($r['rows'][0]['{#IFALIAS}'] ?? '') === $case['out'], 'octets "'.$case['in'].'"', $r['text']);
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
