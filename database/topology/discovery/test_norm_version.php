#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * test_norm_version.php — task 145 part 2, topology-1-model.md §6.7.8 "One version for the installation" (2.133; FR-0 decision 13.3): the version of the normalization rules is one value for the installation,
 * `topo_run.norm_version`, and the code has a constant. A run does not start while the stored value is not the constant (its status and error say so); normalization_upgrade.php converts the stored keys and
 * records from their reported values and writes the new value; with equal values it converts nothing. The decision records have no version of their own.
 *
 * Usage: test_norm_version.php <PDO DSN> <database user> [password]
 * Expects a THROWAWAY database (see test_old_snapshot.php).
 */

function fail_test(string $message): void {
	fwrite(STDERR, "FAIL: {$message}\n");
	exit(1);
}

function check(bool $condition, string $description, $detail = null): void {
	if (!$condition) {
		fail_test($description.($detail !== null ? " ".json_encode($detail) : ""));
	}
	echo "  ok: {$description}\n";
}

require_once __DIR__.'/../topology_json.inc.php';

$args = array_slice($argv, 1);
if (count($args) < 2 || count($args) > 3) {
	fwrite(STDERR, "Usage: {$argv[0]} <PDO DSN> <database user> [password]\n");
	exit(1);
}
[$dsn, $user] = $args;
$password = $args[2] ?? '';

$pdo = new PDO($dsn, $user, $password, [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
$pdo->exec('SET FOREIGN_KEY_CHECKS = 0');
foreach (['topo_identity_keys', 'topo_observations', 'topo_edges', 'topo_nodes', 'topo_lld_row', 'topology_prototype', 'topo_lld_snapshot', 'host_inventory', 'interface',
		'items', 'proxy', 'hosts', 'globalmacro'] as $table) {
	$pdo->exec("DROP TABLE IF EXISTS {$table}");
}
$pdo->exec('SET FOREIGN_KEY_CHECKS = 1');
$pdo->exec("CREATE TABLE hosts (hostid BIGINT UNSIGNED PRIMARY KEY, host VARCHAR(128) NOT NULL, name VARCHAR(128) NOT NULL DEFAULT '', status INT NOT NULL DEFAULT 0)");
$pdo->exec('CREATE TABLE proxy (proxyid BIGINT UNSIGNED PRIMARY KEY)');
$pdo->exec('CREATE TABLE globalmacro (globalmacroid BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT, macro VARCHAR(255) NOT NULL, value VARCHAR(2048) NOT NULL DEFAULT \'\')');
$pdo->exec('CREATE TABLE items (itemid BIGINT UNSIGNED PRIMARY KEY, hostid BIGINT UNSIGNED NOT NULL, status INT NOT NULL DEFAULT 0, topology_type INT NOT NULL DEFAULT 0, type INT NOT NULL DEFAULT 0)');
$pdo->exec("CREATE TABLE interface (interfaceid BIGINT UNSIGNED PRIMARY KEY, hostid BIGINT UNSIGNED NOT NULL, type INT NOT NULL, useip INT NOT NULL DEFAULT 1, ip VARCHAR(64) NOT NULL DEFAULT '', main INT NOT NULL DEFAULT 1)");
$pdo->exec("CREATE TABLE host_inventory (hostid BIGINT UNSIGNED PRIMARY KEY, macaddress_a VARCHAR(64) NOT NULL DEFAULT '', macaddress_b VARCHAR(64) NOT NULL DEFAULT '')");
$pdo->exec('CREATE TABLE topo_lld_snapshot (itemid BIGINT UNSIGNED PRIMARY KEY, hostid BIGINT UNSIGNED NOT NULL, topology_type INT NOT NULL DEFAULT 0,'.
	' clock INT NOT NULL DEFAULT 0, rows_hash VARCHAR(64) NOT NULL DEFAULT \'\', rows_json LONGTEXT NOT NULL, rows_total INT NOT NULL DEFAULT 0,'.
	' rows_valid INT NOT NULL DEFAULT 0, unit VARCHAR(255) NOT NULL DEFAULT \'\')');
require_once __DIR__.'/standin_rows.inc.php';
standin_create_row_tables($pdo);      // task 214 part 6: topo_lld_row and topology_prototype next to the stand-in tables
$pdo->exec(file_get_contents(__DIR__.'/../mysql_schema.sql'));

// ---- helpers ----

function add_host(PDO $pdo, int $hostid, string $host, string $name, ?string $ip): void {
	$pdo->prepare('INSERT INTO hosts (hostid, host, name) VALUES (?, ?, ?)')->execute([$hostid, $host, $name]);
	if ($ip !== null) {
		$pdo->prepare('INSERT INTO interface (interfaceid, hostid, type, useip, ip, main) VALUES (?, ?, 2, 1, ?, 1)')
			->execute([$hostid, $hostid, $ip]);
	}
}

function snapshot(PDO $pdo, int $itemid, int $hostid, int $topology_type, int $clock, array $rows, int $current_topology_type = null,
		int $status = 0): void {
	$pdo->prepare('REPLACE INTO items (itemid, hostid, status, topology_type) VALUES (?, ?, ?, ?)')
		->execute([$itemid, $hostid, $status, $current_topology_type ?? $topology_type]);
	$json = json_encode($rows, JSON_THROW_ON_ERROR);
	$pdo->prepare('REPLACE INTO topo_lld_snapshot (itemid, hostid, topology_type, clock, rows_hash, rows_json, rows_total, rows_valid)'.
		' VALUES (?, ?, ?, ?, ?, ?, ?, ?)')->execute([$itemid, $hostid, $topology_type, $clock, hash('sha256', $json), $json,
		count($rows), count($rows)]);
}

function run_ingest(string $dsn, string $user, string $password, array $extra = [], array $options = [], array $env = []): array {
	$cmd = [PHP_BINARY, __DIR__.'/ingest.php', '--pdo-dsn', $dsn, '--pdo-user', $user, '--pdo-password', $password];
	foreach ($options as $name => $value) {
		array_push($cmd, '--'.$name, $value);
	}
	foreach ($extra as $host) {
		array_push($cmd, '--zabbix-host', $host);
	}
	// A private temp dir keeps the run lock and status file away from any real ingest's.
	$tmp = sys_get_temp_dir().'/topology-snapshot-ingest-test';
	@mkdir($tmp);
	$process = proc_open($cmd, [1 => ['pipe', 'w'], 2 => ['pipe', 'w']], $pipes, null, ['TMPDIR' => $tmp] + $env);
	$stdout = stream_get_contents($pipes[1]);
	$stderr = stream_get_contents($pipes[2]);
	fclose($pipes[1]);
	fclose($pipes[2]);
	$code = proc_close($process);
	$status = json_decode((string) @file_get_contents($tmp.'/topology-ingest-status.json'), true);
	return ['code' => $code, 'out' => $stdout, 'err' => $stderr, 'summary' => $status['summary'] ?? [], 'status' => $status ?? []];
}

function scalar(PDO $pdo, string $sql, array $params = []) {
	$stmt = $pdo->prepare($sql);
	$stmt->execute($params);
	return $stmt->fetchColumn();
}



const OLD = 3600;
$NOW = time();
$C1 = 'a0:00:00:00:00:01';
$C2 = 'a0:00:00:00:00:02';
$C3 = 'a0:00:00:00:00:03';

function reset_all(PDO $pdo): void {
	// the clock of a scenario starts here, not at the start of the test: a scenario with a short threshold (the macro 60 s) must not see its fresh rows turn old because the machine was slow (task 116)
	global $NOW;
	$NOW = time();
	$pdo->exec('SET FOREIGN_KEY_CHECKS = 0');
	foreach (['topo_identity_keys', 'topo_observations', 'topo_edges', 'topo_nodes', 'topo_lld_snapshot', 'host_inventory', 'interface', 'items', 'hosts', 'globalmacro'] as $t) {
		$pdo->exec("DELETE FROM {$t}");
	}
	$pdo->exec('SET FOREIGN_KEY_CHECKS = 1');
}

function macro(PDO $pdo, ?string $value): void {
	$pdo->exec('DELETE FROM globalmacro');
	if ($value !== null) {
		$pdo->prepare('INSERT INTO globalmacro (macro, value) VALUES (?, ?)')->execute(['{$TOPOLOGY.LINK.FRESH.SECONDS}', $value]);
	}
}

/** A reporter with 4 ports: PORTS rule H*10+1 (a fresh clock), NEIGHBORS rule H*10+2 with the given rows and clock. */
function reporter(PDO $pdo, int $hostid, string $chassis, array $neighbors, int $clock): void {
	global $NOW;
	add_host($pdo, $hostid, 'SW'.$hostid, 'Switch '.$hostid, '10.0.0.'.$hostid);
	$ports = array_map(static fn (int $i): array => ['if_index' => $i, 'name' => 'Gi0/'.$i, 'loc_chassis' => $chassis, 'itemids' => [$hostid * 100 + $i]], range(1, 4));
	snapshot($pdo, $hostid * 10 + 1, $hostid, 1, $NOW, $ports);
	snapshot($pdo, $hostid * 10 + 2, $hostid, 2, $clock, array_map(static fn (array $r): array => $r + ['loc_chassis' => $chassis, 'source' => 'lldp'], $neighbors));
}

function sees(int $if, string $chassis, string $port): array {
	return ['if_index' => $if, 'rem_chassis' => $chassis, 'rem_chassis_type' => 'macAddress', 'rem_port' => $port, 'rem_port_type' => 'interfaceName'];
}

function links(PDO $pdo): array {
	$out = [];
	foreach ($pdo->query("SELECT e.id, e.attrs, a.device_id AS da, a.attrs AS pa, b.device_id AS db, b.attrs AS pb FROM topo_edges e JOIN topo_nodes a ON a.id = e.src_id JOIN topo_nodes b ON b.id = e.dst_id WHERE e.type = 'physical_link'")->fetchAll(PDO::FETCH_ASSOC) as $row) {
		$attrs = json_decode($row['attrs'], true);
		$name = static function ($device, $port_attrs) use ($pdo): string {
			$d = json_decode((string) $pdo->query('SELECT attrs FROM topo_nodes WHERE id = '.(int) $device)->fetchColumn(), true);
			return ($d['chassis_id'] ?? '?').'/'.(json_decode($port_attrs, true)['name'] ?? '?');
		};
		$out[] = ['id' => (int) $row['id'], 'ends' => [$name($row['da'], $row['pa']), $name($row['db'], $row['pb'])], 'superseded' => isset($attrs['superseded_at']), 'last_seen' => $attrs['last_seen'] ?? null];
	}
	return $out;
}

function active(PDO $pdo): array {
	$ends = [];
	foreach (links($pdo) as $link) {
		if (!$link['superseded']) {
			sort($link['ends']);
			$ends[] = implode(' - ', $link['ends']);
		}
	}
	sort($ends);
	return $ends;
}

function outcomes(PDO $pdo, int $itemid): array {
	$rows = $pdo->prepare('SELECT outcome FROM topo_observations WHERE itemid = ? ORDER BY id');
	$rows->execute([$itemid]);
	return array_values(array_unique($rows->fetchAll(PDO::FETCH_COLUMN)));
}

function fingerprint(PDO $pdo): string {
	$edges = $pdo->query('SELECT id, src_id, dst_id, attrs FROM topo_edges ORDER BY id')->fetchAll(PDO::FETCH_ASSOC);
	$obs = $pdo->query('SELECT id, itemid, local_port_id, remote_key, outcome, edge_id, device_id, first_seen, last_seen FROM topo_observations ORDER BY id')->fetchAll(PDO::FETCH_ASSOC);
	$nodes = $pdo->query('SELECT id, type, attrs FROM topo_nodes ORDER BY id')->fetchAll(PDO::FETCH_ASSOC);
	return md5(json_encode([$edges, $obs, $nodes]));
}


require_once __DIR__.'/../topology_run.inc.php';
require_once __DIR__.'/../../../ui/include/classes/topology/CTopologyDecisionRules.php';
require_once __DIR__.'/normalization_upgrade.php';

function keys_of(PDO $pdo): array {
	return array_map(static fn (array $r): string => $r[0].'|'.$r[1].'|'.$r[2], $pdo->query('SELECT device_id, `key`, kind FROM topo_identity_keys ORDER BY device_id, `key`')->fetchAll(PDO::FETCH_NUM));
}

function records_of(PDO $pdo): array {
	return $pdo->query('SELECT kind, key_a, key_b, keys_b FROM topo_decision ORDER BY decisionid')->fetchAll(PDO::FETCH_ASSOC);
}

function set_version(PDO $pdo, int $version): void {
	$pdo->exec('UPDATE topo_run SET norm_version = '.$version.' WHERE id = 1');
}

function two_devices(PDO $pdo, string $dsn, string $user, string $password): void {
	global $NOW, $C1, $C2;
	reset_all($pdo);
	$pdo->exec('DELETE FROM topo_decision');
	$pdo->exec("UPDATE topo_run SET norm_version = 1, owner = '', status = 'idle', error = NULL, summary = NULL, requested_at = 0 WHERE id = 1");
	reporter($pdo, 101, $C1, [sees(1, $C2, 'Gi0/1')], $NOW);
	reporter($pdo, 102, $C2, [sees(1, $C1, 'Gi0/1')], $NOW);
	$r = run_ingest($dsn, $user, $password);
	if (!in_array($r['code'], [0, 3], true)) {
		fail_test('the first run failed: '.$r['err'].$r['out']);
	}
}

echo "\n=== 1. the schema default is the constant of the code ===\n";
$schema = (string) file_get_contents(__DIR__.'/../mysql_schema.sql');
check(preg_match('/norm_version INT NOT NULL DEFAULT (\d+),/', $schema, $m) === 1 && (int) $m[1] === CTopologyDecisionRules::NORM_VERSION, 'topo_run.norm_version has the default of CTopologyDecisionRules::NORM_VERSION ('.CTopologyDecisionRules::NORM_VERSION.'): the day the constant is raised, the schema file says so too', $m[1] ?? null);
check((int) scalar($pdo, "SELECT COUNT(*) FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = 'topo_decision' AND column_name = 'norm_version'") === 0, 'a record has no version column');

echo "\n=== 2. equal values: the run goes and the upgrade converts nothing ===\n";
two_devices($pdo, $dsn, $user, $password);
$clean_keys = keys_of($pdo);
$clean_links = active($pdo);
check((int) scalar($pdo, 'SELECT norm_version FROM topo_run WHERE id = 1') === CTopologyDecisionRules::NORM_VERSION && count($clean_keys) >= 2, 'the stored version is the version of the code after a run; the Devices have their keys', $clean_keys);
// a key in an older form: with equal values nobody reads it
$pdo->exec("UPDATE topo_identity_keys SET `key` = UPPER(`key`) WHERE kind = 'chassis' AND `key` LIKE 'chassis:mac:%' LIMIT 1");
$before = keys_of($pdo);
$up = normalization_upgrade($pdo);
check($up['ok'] === true && $up['converted'] === false && $up['from'] === $up['to'] && keys_of($pdo) === $before, 'equal values: ok, converted false, no key read or changed', $up);
check((string) scalar($pdo, "SELECT owner FROM topo_run WHERE id = 1") === '', 'the lock is free after the upgrade');

echo "\n=== 3. an older stored value: the run does not start, and says so; nothing is touched ===\n";
two_devices($pdo, $dsn, $user, $password);
$mac_key = (string) scalar($pdo, "SELECT `key` FROM topo_identity_keys WHERE kind = 'chassis' AND `key` LIKE 'chassis:mac:%' ORDER BY device_id LIMIT 1");
$device_id = (int) scalar($pdo, "SELECT device_id FROM topo_identity_keys WHERE `key` = ?", [$mac_key]);
$old_form = 'chassis:mac:'.strtoupper(substr($mac_key, strlen('chassis:mac:')));
// the data as an older rule left it: a key and a record in upper case, and the version of that rule (0 here: the constant starts at 1)
$pdo->prepare('UPDATE topo_identity_keys SET `key` = ? WHERE `key` = ?')->execute([$old_form, $mac_key]);
$other = (string) scalar($pdo, "SELECT `key` FROM topo_identity_keys WHERE kind = 'chassis' AND `key` LIKE 'chassis:mac:%' AND `key` <> ? ORDER BY device_id LIMIT 1", [$old_form]);
$pdo->prepare("INSERT INTO topo_decision (kind, key_a, key_b, keys_b, created_at) VALUES ('merge', ?, ?, ?, 1)")->execute([$old_form, $other, json_encode([$other])]);
set_version($pdo, 0);
$fp = [keys_of($pdo), records_of($pdo), fingerprint($pdo)];
$r = run_ingest($dsn, $user, $password);
$row = $pdo->query('SELECT status, error, owner FROM topo_run WHERE id = 1')->fetch(PDO::FETCH_ASSOC);
check($r['code'] === 1 && str_contains($r['err'].$r['out'], 'normalization version 0; this code has '.CTopologyDecisionRules::NORM_VERSION), 'a full run refuses with exit 1 and the message', [$r['code'], $r['err']]);
check($row['status'] === 'error' && str_contains((string) $row['error'], 'normalization_upgrade.php') && $row['owner'] === '', 'the run row says it: status error, the error names the upgrade, the lock is free', $row);
check([keys_of($pdo), records_of($pdo), fingerprint($pdo)] === $fp, 'nothing of the data was touched by the refused run');
$r = run_ingest($dsn, $user, $password, ['SW101']);
check($r['code'] === 1 && str_contains($r['err'].$r['out'], 'normalization version 0'), 'a partial run refuses too');
set_version($pdo, 5);
$r = run_ingest($dsn, $user, $password);
check($r['code'] === 1 && str_contains($r['err'].$r['out'], 'newer than this code'), 'a stored version newer than the code: refused, with its own message');
set_version($pdo, 0);

echo "\n=== 4. the upgrade: keys and records converted from their reported values, the version written; the run goes and the result equals a run without the change ===\n";
$pdo->exec("UPDATE topo_run SET owner = 'someone:1:x', heartbeat = ".time().", status = 'running' WHERE id = 1");
$up = normalization_upgrade($pdo);
check($up['ok'] === false && str_contains((string) $up['error'], 'lock') && (int) scalar($pdo, 'SELECT norm_version FROM topo_run WHERE id = 1') === 0, 'a run holds the lock: the upgrade is refused and writes nothing', $up);
$pdo->exec("UPDATE topo_run SET owner = '', status = 'idle' WHERE id = 1");
$up = normalization_upgrade($pdo);
check($up['ok'] === true && $up['converted'] === true && $up['from'] === 0 && $up['to'] === CTopologyDecisionRules::NORM_VERSION && $up['keys'] === 1 && $up['records'] === 1 && $up['collisions'] === [], 'the upgrade converts one key and one record', $up);
$names = static fn (array $keys): array => array_map(static fn (string $k): string => substr($k, strpos($k, '|') + 1), $keys);
check($names(keys_of($pdo)) === $names($clean_keys), 'the keys are the keys of the clean state again (the ids of the Devices are new: the database was emptied between the cases)', [keys_of($pdo), $clean_keys]);
check(records_of($pdo)[0]['key_a'] === $mac_key, 'the record names the key in the form of the code', records_of($pdo));
check((int) scalar($pdo, 'SELECT norm_version FROM topo_run WHERE id = 1') === CTopologyDecisionRules::NORM_VERSION && (string) scalar($pdo, "SELECT owner FROM topo_run WHERE id = 1") === '', 'the version is written, the lock is free');
$r = run_ingest($dsn, $user, $password);
check(in_array($r['code'], [0, 3], true) && active($pdo) === $clean_links && $names(keys_of($pdo)) === $names($clean_keys), 'the run goes; the Devices, links and keys are those of a run without the change', [$r['code'], active($pdo), keys_of($pdo)]);
$again = normalization_upgrade($pdo);
check($again['ok'] === true && $again['converted'] === false, 'the upgrade can run again: nothing to do');

echo "\n=== 5. a key that becomes the key of another Device: a collision, nothing converted, the version stays ===\n";
two_devices($pdo, $dsn, $user, $password);
$keys = $pdo->query("SELECT device_id, `key` FROM topo_identity_keys WHERE kind = 'chassis' AND `key` LIKE 'chassis:mac:%' ORDER BY device_id")->fetchAll(PDO::FETCH_NUM);
$pdo->prepare('UPDATE topo_identity_keys SET `key` = ? WHERE device_id = ? AND `key` = ?')->execute(['chassis:mac:'.strtoupper(substr($keys[0][1], 12)), $keys[0][0], $keys[0][1]]);
$pdo->prepare('INSERT INTO topo_identity_keys (device_id, `key`, kind, first_seen, replaced) VALUES (?, ?, ?, 1, 0)')->execute([$keys[1][0], $keys[0][1], 'chassis']);
set_version($pdo, 0);
$before = keys_of($pdo);
$up = normalization_upgrade($pdo);
check($up['ok'] === false && count($up['collisions']) === 1 && $up['collisions'][0]['key'] === $keys[0][1] && keys_of($pdo) === $before && (int) scalar($pdo, 'SELECT norm_version FROM topo_run WHERE id = 1') === 0, 'one collision listed; the keys and the version are as they were', $up);

echo "\nAll normalization version tests passed.\n";
