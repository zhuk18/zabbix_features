#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * test_agent_interface_keys.php — task 242 part 3: the frontend knows the keys of the interface items that the templates "Linux by Zabbix agent" and "... active" make (`net.if.get.in["{#IFNAME}"]` and the
 * like) as it knows `net.if.in[...]`. The keys are read from the template files, not written here.
 */

require_once __DIR__.'/../../ui/include/classes/topology/CTopologyPrototype.php';

function check(bool $condition, string $description, $detail = null): void {
	if (!$condition) {
		fwrite(STDERR, "FAIL: {$description}".($detail !== null ? ' '.json_encode($detail) : '')."\n");
		exit(1);
	}
	echo "  ok: {$description}\n";
}

function call(string $method, ...$args) {
	return (new ReflectionMethod(CTopologyPrototype::class, $method))->invoke(null, ...$args);
}

/** The keys of the item prototypes of a template that have {#IFNAME}, and their units. */
function prototypes(string $file): array {
	$result = [];
	$lines = file($file, FILE_IGNORE_NEW_LINES);
	foreach ($lines as $i => $line) {
		if (preg_match("/^              key: '(net\\.if\\.get\\..*\\{#IFNAME\\}.*)'$/", $line, $m)) {
			$units = null;
			for ($j = $i + 1; $j < count($lines) && !preg_match('/^            - /', $lines[$j]); $j++) {
				if (preg_match('/^              units: (.+)$/', $lines[$j], $u)) {
					$units = $u[1];
				}
			}
			$result[$m[1]] = $units;
		}
	}

	return $result;
}

$prefixes = (new ReflectionClass(CTopologyPrototype::class))->getConstant('INTERFACE_KEYS');
$known = static fn (string $key): bool => (bool) array_filter($prefixes, static fn (string $prefix): bool => str_starts_with($key, $prefix));

foreach (['linux/template_os_linux.yaml', 'linux_active/template_os_linux_active.yaml'] as $file) {
	echo "\n=== {$file} ===\n";
	$keys = prototypes(__DIR__.'/../../templates/os/'.$file);

	foreach (['in' => 'in', 'out' => 'out', 'speed' => 'speed'] as $part => $kind) {
		$key = 'net.if.get.'.$part.'["{#IFNAME}"]';
		check(array_key_exists($key, $keys), "the template has {$key}", array_keys($keys));
		check($keys[$key] === 'bps', "{$key} is in bit/s, what the load is shown in", $keys[$key]);
		$item = str_replace('{#IFNAME}', 'eth0', $key);
		check($known($item) && call('loadKind', $item) === $kind, "{$item} is the '{$kind}' of the load", [$known($item), call('loadKind', $item)]);
		check(preg_match((string) call('lldPattern', $key), $item, $match) === 1 && $match[1] === 'eth0', "{$item} is the item of the interface eth0");
	}

	$status = 'net.if.get.operstate["eth0"]';
	check(array_key_exists('net.if.get.operstate["{#IFNAME}"]', $keys) && $known($status) && call('loadKind', $status) === null,
		"{$status} is an item of the interface and not a part of the load"
	);

	foreach (['in.errors', 'out.errors', 'in.dropped', 'out.dropped'] as $part) {
		$item = 'net.if.get.'.$part.'["eth0"]';
		check(!$known($item) && call('loadKind', $item) === null, "{$item} is not taken as load");
	}
}

echo "\n=== the old keys stay ===\n";
check(call('loadKind', 'net.if.in["eth0"]') === 'in' && call('loadKind', 'net.if.out[ifHCOutOctets.3]') === 'out' && call('loadKind', 'net.if.speed[ifHighSpeed.3]') === 'speed',
	'net.if.in, net.if.out and net.if.speed are the load'
);
check(call('loadKind', 'net.if.in["eth0",errors]') === null && call('loadKind', 'vfs.file.contents["/sys/class/net/eth0/speed"]') === 'speed',
	'the errors mode is not the load, the speed file is the speed'
);

echo "\nOK\n";
