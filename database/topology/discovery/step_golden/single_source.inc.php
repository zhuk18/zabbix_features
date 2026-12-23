<?php

declare(strict_types=1);

/**
 * The LLD object of LLD spec 2.34 §4.3 (D121) of a step with ONE source, in the terms of the golden tests: every row has the {#TOPOLOGY.TYPE} of the source (none for the sources of
 * release 3, fdb and lag), which is taken off so that the rows compare with the expected output of the source; `topology` is {mib, dropped} of the one entry of "sources".
 * Returns [rows, topology], null for what is not as the spec says.
 */
function single_source(?array $object, string $source): array {
	$section = ['device' => 'device', 'ports' => 'port', 'lldp' => 'neighbor', 'cdp' => 'neighbor', 'mndp' => 'neighbor'][$source] ?? null;
	$rows = is_array($object) && array_key_exists('data', $object) && is_array($object['data']) ? $object['data'] : null;
	$topology = is_array($object) && array_key_exists('topology', $object) && is_array($object['topology']) ? $object['topology'] : null;

	if ($rows === null || $topology === null || count($object) != 2 || array_keys($topology) !== ['sources'] || !is_array($topology['sources'])
			|| count($topology['sources']) != 1) {
		return [null, null];
	}

	$result = $topology['sources'][0];

	if (!is_array($result) || array_keys($result) !== ['source', 'mib', 'dropped'] || $result['source'] !== $source
			|| !in_array($result['mib'], ['found', 'not_found'], true) || !is_int($result['dropped'])) {
		return [null, null];
	}

	foreach ($rows as &$row) {
		if (($row['{#TOPOLOGY.TYPE}'] ?? null) !== $section) {
			return [null, null];
		}

		unset($row['{#TOPOLOGY.TYPE}']);
	}
	unset($row);

	return [$rows, ['mib' => $result['mib'], 'dropped' => $result['dropped']]];
}
