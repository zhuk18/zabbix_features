<?php

declare(strict_types=1);

/**
 * json_compare.inc.php — the comparison of JSON values read from the database, for the tests (task 182, D86, report server/014 part 4).
 *
 * MariaDB keeps the text of a JSON column as it was stored, so the keys of an object come back in the order that PHP wrote them. MySQL 8.4 stores JSON in a binary form and returns the keys of an
 * object in its own order (shorter keys first, then by their bytes: `key, value, reason, device_id`, not `device_id, reason, key, value`). PHP `===` on two arrays also compares the order of
 * their keys, so a test that decodes a JSON column and compares it with a literal object passes on MariaDB and fails on MySQL.
 *
 * json_same() compares two decoded JSON values with the keys of every object sorted (at every depth): the order of the keys is not a value, the order of the items of a list is, and the
 * types stay strict as with `===` (1 is not '1', null is not false). Use it for every JSON object that comes from a column (`attrs`, `remote_attrs`).
 */

/** The value with the keys of every object sorted; a list (keys 0, 1, 2, ...) keeps its order. */
function json_sorted(mixed $value): mixed {
	if (!is_array($value)) {
		return $value;
	}

	$sorted = array_map('json_sorted', $value);

	if (!array_is_list($sorted)) {
		ksort($sorted, SORT_STRING);
	}

	return $sorted;
}

/** True when two decoded JSON values are equal apart from the order of the keys of their objects. */
function json_same(mixed $a, mixed $b): bool {
	return json_sorted($a) === json_sorted($b);
}
