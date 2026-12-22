#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * normalization_upgrade.php — the conversion of the stored identity keys and decision records to the normalization rules of the code (topology-1-model.md §6.7.8 "One version for the
 * installation", 2.133; FR-0 decision 13.3; task 145).
 *
 * The version of the rules is one value for the installation (`topo_run.norm_version`) and the code has a constant (`CTopologyDecisionRules::NORM_VERSION`). A run does not start while the stored value
 * is older than the constant (ingest.php says so in its status and error). This function converts the stored keys and records from their reported values, all at once, and writes the new value:
 *   - equal values: nothing is read or written (`converted` false);
 *   - a stored value older than the code: every key `chassis:mac:<value>` (the table of identity keys, the keys of the decision records `key_a`, `key_b`, `keys_b`, and the lists `merged_keys`
 *     and `replaced_chassis` of the Devices) is made again from its reported value by the rules of the code (a MAC in its normal form: six octets of two lower-case hexadecimal digits). Two keys of one
 *     Device that become one are one key; a key that becomes the key of ANOTHER Device is a collision: nothing is converted, the collisions are listed, the version stays (the operator decides, not
 *     the upgrade: two Devices that become one would be a merge). A key that is not a MAC in any form is listed as unconvertible and stays.
 *   The other kinds of keys (`chassis:<subtype>:`, `cdp:`, `ip:`, `sysname:`, `port:`, `manual:`) have no rule that differs between versions yet. When a change of the rules needs one, it is added here
 *   with the constant (the rule of model §5.2 for the contract tables: the change, its case, and the test).
 * The function takes the run lock for its work (a run holds it: the upgrade is refused) and frees it.
 *
 * Usage: normalization_upgrade.php --pdo-dsn <dsn> --pdo-user <user> [--pdo-password <password>]
 * Prints one JSON object: {ok, converted, from, to, keys, records, lists, collisions, unconvertible, error}; exit code 0 ok, 1 not ok.
 */

require_once __DIR__.'/../../../ui/include/classes/topology/CTopologyAddress.php';
require_once __DIR__.'/../../../ui/include/classes/topology/CTopologyDecisionRules.php';
require_once __DIR__.'/../topology_json.inc.php';
require_once __DIR__.'/../topology_run.inc.php';

/** A key `chassis:mac:<value>` by the rules of the code; null when the key is not of that kind, the same key when it is in its normal form, false when the value is no MAC. */
function normalization_upgrade_key(string $key) {
	if (!str_starts_with($key, 'chassis:mac:')) {
		return null;
	}
	$octets = CTopologyAddress::macOctets(substr($key, strlen('chassis:mac:')));
	if ($octets === null || count($octets) !== 6) {
		return false;
	}

	return 'chassis:mac:'.strtolower(implode(':', array_map(static fn (string $o): string => str_pad($o, 2, '0', STR_PAD_LEFT), $octets)));
}

/**
 * @return array  ['ok', 'converted', 'from', 'to', 'keys', 'records', 'lists', 'collisions' => [[key, device_id, other_device_id]], 'unconvertible' => [key], 'error']
 */
function normalization_upgrade(PDO $pdo): array {
	$out = ['ok' => false, 'converted' => false, 'from' => null, 'to' => CTopologyDecisionRules::NORM_VERSION, 'keys' => 0, 'records' => 0, 'lists' => 0, 'collisions' => [], 'unconvertible' => [], 'error' => null];
	$owner = 'upgrade:'.(gethostname() ?: 'host').':'.getmypid().':'.bin2hex(random_bytes(4));
	if (!TopologyRunRow::lock($pdo, $owner, time())) {
		$out['error'] = 'A run or an action holds the run lock. Try again when it ends.';

		return $out;
	}
	// D101: the token goes into the fence before the first write, and the transaction of the conversion starts with the check of it
	if (!TopologyRunRow::fence($pdo, $owner, (int) (getenv('TOPOLOGY_FENCE_WAIT') ?: TOPOLOGY_FENCE_WAIT))) {
		TopologyRunRow::release($pdo, $owner);
		$out['error'] = 'A step of a run is still open (the write of the fence timed out). Try again when it ends.';

		return $out;
	}

	try {
		$q_key = $pdo->getAttribute(PDO::ATTR_DRIVER_NAME) === 'pgsql' ? '"key"' : '`key`';
		$out['from'] = TopologyRunRow::normVersion($pdo);
		if ($out['from'] === CTopologyDecisionRules::NORM_VERSION) {
			$out['ok'] = true;

			return $out;
		}
		if ($out['from'] > CTopologyDecisionRules::NORM_VERSION) {
			$out['error'] = 'The stored version '.$out['from'].' is newer than this code ('.CTopologyDecisionRules::NORM_VERSION.').';

			return $out;
		}

		$pdo->beginTransaction();
		if ((string) $pdo->query('SELECT owner FROM topo_run_mark WHERE id = 1 FOR UPDATE')->fetchColumn() !== $owner) {
			$pdo->rollBack();
			$out['error'] = 'The run lock was lost at the fence; nothing was converted.';

			return $out;
		}
		$unconvertible = [];
		$map = static function (string $key) use (&$unconvertible): string {
			$new = normalization_upgrade_key($key);
			if ($new === false) {
				$unconvertible[$key] = true;

				return $key;
			}

			return $new ?? $key;
		};

		// the identity keys: the key as reported, in its normal form; a key that another Device holds is a collision
		$held = [];
		foreach ($pdo->query("SELECT device_id, {$q_key} AS k FROM topo_identity_keys")->fetchAll(PDO::FETCH_ASSOC) as $row) {
			$held[$row['k']][(int) $row['device_id']] = true;
		}
		$delete = $pdo->prepare("DELETE FROM topo_identity_keys WHERE device_id = ? AND {$q_key} = ?");
		$rename = $pdo->prepare("UPDATE topo_identity_keys SET {$q_key} = ? WHERE device_id = ? AND {$q_key} = ?");
		foreach ($pdo->query("SELECT device_id, {$q_key} AS k FROM topo_identity_keys ORDER BY device_id, {$q_key}")->fetchAll(PDO::FETCH_ASSOC) as $row) {
			$new = $map($row['k']);
			if ($new === $row['k']) {
				continue;
			}
			$device_id = (int) $row['device_id'];
			$others = array_diff(array_keys($held[$new] ?? []), [$device_id]);
			if ($others) {
				$out['collisions'][] = ['key' => $new, 'device_id' => $device_id, 'other_device_id' => (int) reset($others)];
				continue;
			}
			if (isset($held[$new][$device_id])) {
				$delete->execute([$device_id, $row['k']]);      // the Device has the normal form already: the old form is the same key
			}
			else {
				$rename->execute([$new, $device_id, $row['k']]);
				$held[$new][$device_id] = true;
			}
			$out['keys']++;
		}
		if ($out['collisions']) {
			$pdo->rollBack();
			$out['unconvertible'] = array_keys($unconvertible);
			$out['error'] = count($out['collisions']).' key(s) would become the key of another Device: nothing was converted (two Devices that become one are a merge, the operator decides).';

			return $out;
		}

		// the decision records: the keys they name
		$update = $pdo->prepare('UPDATE topo_decision SET key_a = ?, key_b = ?, keys_b = ? WHERE decisionid = ?');
		foreach ($pdo->query('SELECT decisionid, key_a, key_b, keys_b FROM topo_decision')->fetchAll(PDO::FETCH_ASSOC) as $row) {
			$key_a = $map($row['key_a']);
			$key_b = $row['key_b'] === null ? null : $map($row['key_b']);
			$keys_b = null;
			if ($row['keys_b'] !== null) {
				$decoded = json_decode($row['keys_b'], true);
				$keys_b = is_array($decoded) ? json_encode(array_values(array_unique(array_map(static fn ($k): string => is_string($k) ? $map($k) : (string) $k, $decoded)))) : $row['keys_b'];
			}
			if ($key_a !== $row['key_a'] || $key_b !== $row['key_b'] || $keys_b !== $row['keys_b']) {
				$update->execute([$key_a, $key_b, $keys_b, (int) $row['decisionid']]);
				$out['records']++;
			}
		}

		// the lists of keys that the Devices keep in attrs
		$set_attrs = $pdo->prepare('UPDATE topo_nodes SET attrs = ? WHERE id = ?');
		foreach ($pdo->query("SELECT id, attrs FROM topo_nodes WHERE type = 'device' AND (".TopologyJson::exists('attrs', '$.merged_keys').' OR '.TopologyJson::exists('attrs', '$.replaced_chassis').')')->fetchAll(PDO::FETCH_ASSOC) as $row) {
			$attrs = json_decode($row['attrs'], true) ?: [];
			$changed = false;
			foreach (['merged_keys', 'replaced_chassis'] as $name) {
				if (!isset($attrs[$name]) || !is_array($attrs[$name])) {
					continue;
				}
				$new = array_values(array_unique(array_map(static fn ($k): string => is_string($k) ? $map($k) : (string) $k, $attrs[$name])));
				if ($new !== array_values($attrs[$name])) {
					$attrs[$name] = $new;
					$changed = true;
				}
			}
			if ($changed) {
				$set_attrs->execute([json_encode($attrs, JSON_THROW_ON_ERROR), (int) $row['id']]);
				$out['lists']++;
			}
		}

		if (!TopologyRunRow::setNormVersion($pdo, $owner, CTopologyDecisionRules::NORM_VERSION)) {
			$pdo->rollBack();
			$out['error'] = 'The run lock was lost during the conversion; nothing was converted.';

			return $out;
		}
		$pdo->commit();
		$out['converted'] = true;
		$out['ok'] = true;
		$out['unconvertible'] = array_keys($unconvertible);

		return $out;
	}
	catch (Throwable $exception) {
		if ($pdo->inTransaction()) {
			$pdo->rollBack();
		}
		$out['error'] = $exception->getMessage();

		return $out;
	}
	finally {
		TopologyRunRow::release($pdo, $owner);
	}
}

if (PHP_SAPI === 'cli' && isset($argv[0]) && realpath($argv[0]) === __FILE__) {
	$options = getopt('', ['pdo-dsn:', 'pdo-user:', 'pdo-password::']);
	if (!isset($options['pdo-dsn'], $options['pdo-user'])) {
		fwrite(STDERR, "Usage: {$argv[0]} --pdo-dsn <dsn> --pdo-user <user> [--pdo-password <password>]\n");
		exit(2);
	}
	$pdo = new PDO($options['pdo-dsn'], $options['pdo-user'], $options['pdo-password'] ?? '', [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
	$result = normalization_upgrade($pdo);
	echo json_encode($result, JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES), "\n";
	exit($result['ok'] ? 0 : 1);
}
