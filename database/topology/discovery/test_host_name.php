#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * test_host_name.php — the host name of Create host from the system name of a Device (task 175 part 5; model 2.158 §10.3; D58 item 2), on the page
 * (CTopologyPrototype::hostNameFromSysname, used by CControllerTopologyHostForm) and in lab/create_hosts.py (lab/host_name.py, API spec §10.1): the same cases, both sides.
 *
 * The rule: the characters that a host name can't have (anything but 0-9 a-z A-Z _ . - and the space) are removed, not replaced; the spaces that the removal leaves double
 * become one, and the spaces at the ends are removed (a host name of Zabbix has none); empty when nothing is left (the page then leaves the field empty; create_hosts.py
 * uses topo-<deviceid>). No database, no server.
 *
 * Usage: php test_host_name.php     Exit code 1 when a check fails.
 */

$root = realpath(__DIR__.'/../../..');
require_once $root.'/ui/include/defines.inc.php';
require_once $root.'/ui/include/classes/topology/CTopologyPrototype.php';

$cases = [
	['CH172 Alpha (x)', 'CH172 Alpha x', 'the brackets are removed (was "CH172 Alpha -x", report 172)'],
	['SW12-10-CORE-6000-48G', 'SW12-10-CORE-6000-48G', 'a valid name stays'],
	['core.lab_1', 'core.lab_1', 'dots and underscores stay'],
	['a (b) c', 'a b c', 'a removal between two spaces leaves one space'],
	['(x) name', 'x name', 'at the start'],
	['name (x)', 'name x', 'at the end'],
	['  padded  ', 'padded', 'spaces at the ends are removed'],
	['a  b', 'a b', 'double spaces become one'],
	['-lead.', '-lead.', 'a hyphen or a dot at an end is valid: kept'],
	['Порт-1', '-1', 'letters that are not ASCII are removed'],
	['()', '', 'nothing is left: empty'],
	['', '', 'no system name: empty'],
	["tab\tname", 'tabname', 'a tab is not a space: removed'],
	['a@b#c', 'abc', 'other signs are removed']
];

$failures = 0;
$checks = 0;

function check(bool $ok, string $what, $detail = null): void {
	global $failures, $checks;

	$checks++;
	$failures += $ok ? 0 : 1;
	echo ($ok ? '  ok: ' : '  FAIL: ').$what.(!$ok && $detail !== null ? "\n        ".json_encode($detail, JSON_UNESCAPED_UNICODE) : '')."\n";
}

$process = proc_open(['python3', '-I', '-c', 'import json, sys; sys.path.insert(0, sys.argv[1]); import host_name; '.
	'print(json.dumps([host_name.from_sysname(s) for s in json.load(sys.stdin)]))', __DIR__.'/../lab'],
	[0 => ['pipe', 'r'], 1 => ['pipe', 'w'], 2 => ['pipe', 'w']], $pipes);
fwrite($pipes[0], json_encode(array_column($cases, 0)));
fclose($pipes[0]);
$python = json_decode((string) stream_get_contents($pipes[1]), true);
$error = stream_get_contents($pipes[2]);
proc_close($process);

check(is_array($python), 'lab/host_name.py answers', $error);

foreach ($cases as $i => [$sysname, $want, $what]) {
	$page = CTopologyPrototype::hostNameFromSysname($sysname);
	check($page === $want, 'page: '.json_encode($sysname, JSON_UNESCAPED_UNICODE).' -> '.json_encode($want).' ('.$what.')', $page);
	check(($python[$i] ?? null) === $want, 'create_hosts.py: the same', $python[$i] ?? null);
}

echo "\n".($failures === 0 ? "OK: {$checks} checks\n" : "FAILED: {$failures} of {$checks} checks\n");
exit($failures === 0 ? 0 : 1);
