#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * test_json_compare.php — json_compare.inc.php (task 182): two decoded JSON values are the same apart from the order of the keys of their objects, at every depth; the order of the items of
 * a list and the types are not ignored. No database. Usage: php test_json_compare.php     Exit code 1 when a check fails.
 */

require_once __DIR__.'/json_compare.inc.php';

$failures = 0;
$checks = 0;

function check(bool $ok, string $what): void {
	global $failures, $checks;

	$checks++;
	$failures += $ok ? 0 : 1;
	echo ($ok ? '  ok: ' : '  FAIL: ').$what."\n";
}

// the order of MariaDB and the order of MySQL 8.4 for the same candidate (report server/014)
$maria = [['device_id' => 5, 'reason' => 'same_address', 'key' => 'address', 'value' => '10.0.0.1']];
$mysql = [['key' => 'address', 'value' => '10.0.0.1', 'reason' => 'same_address', 'device_id' => 5]];
check($maria !== $mysql && json_encode($maria) !== json_encode($mysql), 'the two orders are different values to === and as text (the problem)');
check(json_same($maria, $mysql), 'the same candidate in the two orders is the same JSON value');
check(json_same(['lldp' => 'Gi0/1', 'cdp' => 'Gi0/2'], ['cdp' => 'Gi0/2', 'lldp' => 'Gi0/1']), 'the hint: lldp and cdp in either order');
check(json_same(['a' => ['y' => 1, 'x' => ['q' => 1, 'p' => 2]]], ['a' => ['x' => ['p' => 2, 'q' => 1], 'y' => 1]]), 'nested objects: the keys are sorted at every depth');
check(json_same([['b' => 1, 'a' => 2], ['d' => 3, 'c' => 4]], [['a' => 2, 'b' => 1], ['c' => 4, 'd' => 3]]), 'a list of objects: the keys of each object are sorted');
check(!json_same([['a' => 1], ['b' => 2]], [['b' => 2], ['a' => 1]]), 'a list is not sorted: the order of its items is a value');
check(!json_same(['a' => 1, 'b' => 2], ['a' => 1, 'b' => 3]), 'a different value is a difference');
check(!json_same(['a' => 1, 'b' => 2], ['a' => 1]), 'a missing key is a difference');
check(!json_same(['a' => 1], ['a' => 1, 'b' => null]), 'an extra key with null is a difference');
check(!json_same(['a' => 1], ['a' => '1']), 'the types are strict: 1 is not "1"');
check(!json_same(['a' => null], ['a' => false]), 'the types are strict: null is not false');
check(json_same(['a' => []], ['a' => []]) && !json_same(['a' => []], ['a' => [0]]), 'an empty list is the same as an empty list and not as a list with an item');
check(json_same([], []) && json_same(null, null) && json_same('x', 'x') && !json_same([], null), 'empty values, scalars');
check(json_same(['10' => 'a', '9' => 'b'], ['9' => 'b', '10' => 'a']), 'numeric keys of an object that is not a list are sorted as text too (the same for both sides)');
check(json_same(json_decode('{"b":1,"a":{"d":2,"c":3}}', true), json_decode('{"a":{"c":3,"d":2},"b":1}', true)), 'decoded JSON texts with the keys in another order');

echo "\n".($failures === 0 ? "OK: {$checks} checks\n" : "FAILED: {$failures} of {$checks} checks\n");
exit($failures === 0 ? 0 : 1);
