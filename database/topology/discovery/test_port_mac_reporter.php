#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * test_port_mac_reporter.php — topology-1-model.md §6.7.1 row 1 (2.169, D99, task 191): a claim whose chassis is a port MAC of exactly one other reporter finds that reporter's Device.
 * The stand of 2026-12-11: two MikroTik cAP ac, no lldpLocChassisId, the chassis of a claim is the MAC of the sending port.
 *
 * Same method as test_shared_identifier.php: rows straight into topo_lld_snapshot, the real ingest.php as a subprocess; every case also checks that five runs over the
 * same snapshots change nothing (P1) and, where two reporters take part, that the reporter order does not matter (P2).
 *
 * Usage: test_port_mac_reporter.php <PDO DSN> <database user> [password]
 * Expects a THROWAWAY database (drops and recreates the topology tables and the stand-ins of the Zabbix tables).
 */

function fail_test(string $message): void {
	fwrite(STDERR, "FAIL: {$message}\n");
	exit(1);
}

function check(bool $condition, string $description): void {
	if (!$condition) {
		fail_test($description);
	}
	echo "  ok: {$description}\n";
}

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
		'items', 'proxy', 'hosts'] as $table) {
	$pdo->exec("DROP TABLE IF EXISTS {$table}");
}
$pdo->exec('SET FOREIGN_KEY_CHECKS = 1');
$pdo->exec("CREATE TABLE hosts (hostid BIGINT UNSIGNED PRIMARY KEY, host VARCHAR(128) NOT NULL, name VARCHAR(128) NOT NULL DEFAULT '', status INT NOT NULL DEFAULT 0)");
$pdo->exec('CREATE TABLE proxy (proxyid BIGINT UNSIGNED PRIMARY KEY)');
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

function run_ingest(string $dsn, string $user, string $password, array $extra = [], ?string $order = null): array {
	$cmd = [PHP_BINARY, __DIR__.'/ingest.php', '--pdo-dsn', $dsn, '--pdo-user', $user, '--pdo-password', $password];
	foreach ($extra as $host) {
		array_push($cmd, '--zabbix-host', $host);
	}
	if ($order !== null) {
		array_push($cmd, '--reporter-order', $order);
	}
	// A private temp dir keeps the run lock and status file away from any real ingest's.
	$tmp = sys_get_temp_dir().'/topology-snapshot-ingest-test';
	@mkdir($tmp);
	$process = proc_open($cmd, [1 => ['pipe', 'w'], 2 => ['pipe', 'w']], $pipes, null, ['TMPDIR' => $tmp]);
	$stdout = stream_get_contents($pipes[1]);
	$stderr = stream_get_contents($pipes[2]);
	fclose($pipes[1]);
	fclose($pipes[2]);
	$code = proc_close($process);
	$status = json_decode((string) @file_get_contents($tmp.'/topology-ingest-status.json'), true);
	return ['code' => $code, 'out' => $stdout, 'err' => $stderr, 'summary' => $status['summary'] ?? []];
}

function scalar(PDO $pdo, string $sql, array $params = []) {
	$stmt = $pdo->prepare($sql);
	$stmt->execute($params);
	return $stmt->fetchColumn();
}

function device_id(PDO $pdo, string $chassis): ?int {
	$id = scalar($pdo, "SELECT id FROM topo_nodes WHERE type='device' AND JSON_UNQUOTE(JSON_EXTRACT(attrs, '\$.chassis_id')) = ?", [$chassis]);
	return $id === false ? null : (int) $id;
}

function port_id(PDO $pdo, int $device_id, int $if_index): ?int {
	$id = scalar($pdo, "SELECT id FROM topo_nodes WHERE device_id=? AND type='port' AND JSON_EXTRACT(attrs, '\$.if_index') = ?", [$device_id, $if_index]);
	return $id === false ? null : (int) $id;
}

function attrs(PDO $pdo, int $node_id): array {
	return json_decode((string) scalar($pdo, 'SELECT attrs FROM topo_nodes WHERE id=?', [$node_id]), true);
}

function edges(PDO $pdo): array {
	return $pdo->query("SELECT id, src_id, dst_id, attrs FROM topo_edges WHERE type='physical_link' ORDER BY id")
		->fetchAll(PDO::FETCH_ASSOC);
}

/** Every node/edge id and every last_seen value, for "nothing changed between two runs" comparisons. */
function fingerprint(PDO $pdo): string {
	$nodes = $pdo->query('SELECT id, type, device_id, lag_id, represented_by_node_id, attrs, updated_at FROM topo_nodes ORDER BY id')
		->fetchAll(PDO::FETCH_ASSOC);
	$edges = $pdo->query('SELECT id, src_id, dst_id, attrs FROM topo_edges ORDER BY id')->fetchAll(PDO::FETCH_ASSOC);
	$obs = $pdo->query('SELECT id, itemid, local_port_id, remote_key, outcome, edge_id, device_id, first_seen, last_seen FROM topo_observations ORDER BY id')
		->fetchAll(PDO::FETCH_ASSOC);
	return md5(json_encode([$nodes, $edges, $obs]));
}

const CLOCK = 1_800_000_000;

function reset_all(PDO $pdo): void {
	$pdo->exec('SET FOREIGN_KEY_CHECKS = 0');
	foreach (['topo_identity_keys', 'topo_observations', 'topo_edges', 'topo_nodes', 'topo_lld_snapshot', 'host_inventory', 'interface', 'items', 'hosts'] as $t) {
		$pdo->exec("DELETE FROM {$t}");
	}
	$pdo->exec('SET FOREIGN_KEY_CHECKS = 1');
}

/** A Device created by hand: old data, or a Device another reporter found first. */
function device(PDO $pdo, ?string $chassis, ?string $ip, string $sysname = ''): int {
	$pdo->prepare("INSERT INTO topo_nodes (type, attrs, created_at, updated_at) VALUES ('device', ?, 1, 1)")
		->execute([json_encode(['mac' => null, 'chassis_id' => $chassis, 'mgmt_ip' => $ip, 'sysname' => $sysname, 'vendor' => 'unknown',
			'last_seen' => 1])]);
	$id = (int) $pdo->lastInsertId();
	// the identity keys of a Device made earlier in segment `server` (topology-1-model.md section 6.7.0)
	if ($chassis !== null && $chassis !== '') {
		$pdo->prepare("INSERT INTO topo_identity_keys (device_id, `key`, kind, first_seen, replaced) VALUES (?, ?, 'chassis', 1, 0)")
			->execute([$id, preg_match('/^([0-9a-f]{2}:){5}[0-9a-f]{2}$/i', $chassis) ? 'chassis:mac:'.strtolower($chassis) : 'chassis:local:server:'.$chassis]);
	}
	if ($ip !== null && $ip !== '') {
		$pdo->prepare("INSERT INTO topo_identity_keys (device_id, `key`, kind, first_seen, replaced) VALUES (?, ?, 'ip', 1, 0)")->execute([$id, 'ip:server:'.$ip]);
	}
	return $id;
}

function dev_count(PDO $pdo): int {
	return (int) scalar($pdo, "SELECT COUNT(*) FROM topo_nodes WHERE type='device'");
}

function dev_attr(PDO $pdo, int $id, string $key) {
	return attrs($pdo, $id)[$key] ?? null;
}

/** The reporter R (host 101, chassis $R) with ports 1..4 and the given NEIGHBORS rows. */
function reporter_rows(PDO $pdo, string $R, array $rows, string $role_source = 'lldp', int $clock = CLOCK): void {
	snapshot($pdo, 1001, 101, 1, $clock, array_map(static fn (int $i): array => ['if_index' => $i, 'name' => 'Gi0/'.$i, 'if_type' => '6',
		'admin_status' => '1', 'oper_status' => '1', 'loc_chassis' => $R], [1, 2, 3, 4]));
	snapshot($pdo, 1002, 101, 2, $clock + 10, array_map(static fn (array $r): array => $r + ['loc_chassis' => $R, 'source' => $role_source,
		'rem_port' => 'Gi0/24', 'rem_port_type' => 'interfaceName'], $rows));
}

function observation_of(PDO $pdo, int $if_index): ?array {
	$stmt = $pdo->prepare("SELECT o.outcome, o.device_id, o.edge_id FROM topo_observations o JOIN topo_nodes p ON p.id=o.local_port_id".
		" WHERE o.itemid=1002 AND JSON_EXTRACT(p.attrs,'\$.if_index')=?");
	$stmt->execute([$if_index]);
	return $stmt->fetch(PDO::FETCH_ASSOC) ?: null;
}

function shared_list(array $summary): array {
	return $summary['identity_keys_shared']['list'] ?? [];
}


$R = 'a0:00:00:00:00:01';
$C = 'c0:00:00:00:00:0c';

/** Reporter R (host 101, ports 1..4) with a LLDP rule (item 1002) and a CDP rule (item 1003); $lldp / $cdp = the neighbor rows (if_index, rem_*). */
function two_rules(PDO $pdo, string $R, array $lldp, array $cdp, int $clock = CLOCK): void {
	reporter_rows($pdo, $R, [], 'lldp', $clock);
	$fill = static fn (array $rows, string $source): array => array_map(static fn (array $r): array => $r + ['loc_chassis' => $R, 'source' => $source, 'rem_port' => 'Gi0/24', 'rem_port_type' => 'interfaceName'], $rows);
	snapshot($pdo, 1002, 101, 2, $clock + 10, $fill($lldp, 'lldp'));
	snapshot($pdo, 1003, 101, 2, $clock + 10, $fill($cdp, 'cdp'));
}

function lldp_c(string $C, array $extra = []): array {
	return ['if_index' => 1, 'rem_chassis' => $C, 'rem_chassis_type' => 'macAddress'] + $extra;
}

/** What a case is judged by, without ids: the Devices (name, chassis, scope_port set), the observations (item, port, outcome, Device name). */
function lookup_state(PDO $pdo): array {
	$names = [];
	$devices = [];
	foreach ($pdo->query("SELECT id, attrs, represented_by_node_id FROM topo_nodes WHERE type = 'device' ORDER BY id")->fetchAll(PDO::FETCH_ASSOC) as $d) {
		$a = json_decode($d['attrs'], true);
		$names[(int) $d['id']] = ($a['sysname'] ?? '').'/'.($a['chassis_id'] ?? '-');
		$devices[] = $names[(int) $d['id']].(isset($a['scope_ports']) ? ' scope_ports' : '').($d['represented_by_node_id'] !== null ? ' reporter' : '');
	}
	sort($devices);
	$obs = [];
	foreach ($pdo->query('SELECT itemid, remote_key, outcome, device_id FROM topo_observations ORDER BY itemid, remote_key')->fetchAll(PDO::FETCH_ASSOC) as $o) {
		$obs[] = $o['itemid'].' '.$o['remote_key'].' '.$o['outcome'].' -> '.($o['device_id'] === null ? '-' : $names[(int) $o['device_id']]);
	}
	return ['devices' => $devices, 'obs' => $obs];
}

/** Runs ingest five times; every run after the first must change nothing (P1). */
function five_runs(PDO $pdo, string $dsn, string $user, string $password, string $label): array {
	$r = run_ingest($dsn, $user, $password);
	check(in_array($r['code'], [0, 3], true), "{$label}: run 1 ok");
	$fp = fingerprint($pdo);
	$tables = md5(json_encode([$pdo->query('SELECT device_id, `key`, kind, first_seen, replaced FROM topo_identity_keys ORDER BY device_id, `key`')->fetchAll(PDO::FETCH_ASSOC)]));
	for ($i = 2; $i <= 5; $i++) {
		run_ingest($dsn, $user, $password);
	}
	check(fingerprint($pdo) === $fp, "{$label}: five runs give the same topo_nodes, topo_edges and topo_observations (P1)");
	check(md5(json_encode([$pdo->query('SELECT device_id, `key`, kind, first_seen, replaced FROM topo_identity_keys ORDER BY device_id, `key`')->fetchAll(PDO::FETCH_ASSOC)])) === $tables, "{$label}: and the same topo_identity_keys (P1)");
	return $r['summary'];
}


// ---- the stand ----
$M = ['9d1' => '78:9a:18:aa:7d:9d', '9d2' => '78:9a:18:aa:7d:9e', '7a1' => '48:8f:5a:f2:77:79', '7a2' => '48:8f:5a:f2:77:7a'];      // cap-9D ether1, ether2; cap-7A ether1, ether2

function fresh(PDO $pdo): void {
	reset_all($pdo);
	$pdo->exec('DELETE FROM topo_decision');
	add_host($pdo, 101, 'cap-9D', 'cap-9D', '10.88.0.11');
	add_host($pdo, 102, 'cap-7A', 'cap-7A', '10.88.0.12');
}

/** A MikroTik-like reporter: no loc_chassis; PORTS with the MACs ($ports = [name => mac]; the bridge has the MAC of its first port), NEIGHBORS = $rows. Items: base+1 PORTS, base+2 NEIGHBORS. */
function mikrotik(PDO $pdo, int $hostid, int $base, array $ports, array $rows, int $clock = CLOCK, bool $bridge = true): void {
	$if = 0;
	$port_rows = [];
	foreach ($ports as $name => $mac) {
		$port_rows[] = ['if_index' => ++$if, 'name' => $name, 'if_type' => '6', 'admin_status' => '1', 'oper_status' => '1', 'mac' => $mac];
	}
	if ($bridge) {
		$port_rows[] = ['if_index' => ++$if, 'name' => 'bridge1', 'if_type' => '6', 'admin_status' => '1', 'oper_status' => '1', 'mac' => array_values($ports)[0]];
	}
	snapshot($pdo, $base + 1, $hostid, 1, $clock, $port_rows);
	snapshot($pdo, $base + 2, $hostid, 2, $clock + 10, array_map(static fn (array $r): array => $r + ['source' => 'lldp', 'rem_chassis_type' => 'macAddress', 'rem_port_type' => 'interfaceName'], $rows));
}

function dev_by_ip(PDO $pdo, string $ip): ?int {
	$id = scalar($pdo, "SELECT id FROM topo_nodes WHERE type='device' AND JSON_UNQUOTE(JSON_EXTRACT(attrs,'\$.mgmt_ip')) = ?", [$ip]);
	return $id === false ? null : (int) $id;
}

function obs_device(PDO $pdo, int $itemid): ?int {
	$v = scalar($pdo, 'SELECT device_id FROM topo_observations WHERE itemid = ?', [$itemid]);
	return $v === false || $v === null ? null : (int) $v;
}

function links(PDO $pdo): int {
	return (int) scalar($pdo, "SELECT COUNT(*) FROM topo_edges WHERE type='physical_link'");
}

function chassis_keys(PDO $pdo, string $mac): int {
	return (int) scalar($pdo, 'SELECT COUNT(*) FROM topo_identity_keys WHERE `key` = ?', ['chassis:mac:'.$mac]);
}

function stand(PDO $pdo, array $M, array $extra_9d = [], array $extra_7a = []): void {
	// cap-9D sees cap-7A as the MAC of cap-7A's ether1; cap-7A sees cap-9D as the MAC of cap-9D's ether2 (the sending ports)
	mikrotik($pdo, 101, 1000, ['ether1' => $M['9d1'], 'ether2' => $M['9d2']], [['if_index' => 2, 'rem_chassis' => $M['7a1'], 'rem_port' => 'ether1', 'rem_sysname' => 'cap-7A'] + $extra_9d]);
	mikrotik($pdo, 102, 2000, ['ether1' => $M['7a1'], 'ether2' => $M['7a2']], [['if_index' => 1, 'rem_chassis' => $M['9d2'], 'rem_port' => 'ether2', 'rem_sysname' => 'cap-9D'] + $extra_7a]);
}

echo "\n=== the stand: two reporters, the chassis of each claim is the port MAC of the sender; a bridge has the same MAC as its first port ===\n";
fresh($pdo);
stand($pdo, $M);
five_runs($pdo, $dsn, $user, $password, 'two MikroTik reporters');
$d9 = dev_by_ip($pdo, '10.88.0.11');
$d7 = dev_by_ip($pdo, '10.88.0.12');
check($d9 !== null && $d7 !== null && dev_count($pdo) === 2, 'two Devices, those of the two hosts, no Device for a port MAC: '.json_encode(lookup_state($pdo)['devices']));
check(obs_device($pdo, 1002) === $d7 && obs_device($pdo, 2002) === $d9, 'each claim resolves to the Device of the other reporter');
check(links($pdo) === 1, 'one link between the two Devices');
check(chassis_keys($pdo, $M['7a1']) === 0 && chassis_keys($pdo, $M['9d2']) === 0, 'the port MAC is no key of the reporter\'s Device (R-26)');
check(dev_attr($pdo, $d7, 'chassis_id') === null && dev_attr($pdo, $d9, 'mac') === null, 'and no attribute chassis_id or mac');
$same = lookup_state($pdo);
// the reverse order of the reporters gives the same state (P2)
run_ingest($dsn, $user, $password, [], '102,101');
check(lookup_state($pdo) === $same, 'the reporters walked in the reverse order: the same state (P2)');

echo "\n=== only one side reports: the claim finds the reporter, the other side has no claim ===\n";
fresh($pdo);
mikrotik($pdo, 101, 1000, ['ether1' => $M['9d1'], 'ether2' => $M['9d2']], [['if_index' => 2, 'rem_chassis' => $M['7a1'], 'rem_port' => 'ether1', 'rem_sysname' => 'cap-7A']]);
mikrotik($pdo, 102, 2000, ['ether1' => $M['7a1'], 'ether2' => $M['7a2']], []);
five_runs($pdo, $dsn, $user, $password, 'one side');
check(dev_count($pdo) === 2 && obs_device($pdo, 1002) === dev_by_ip($pdo, '10.88.0.12'), 'the claim of cap-9D finds cap-7A\'s Device');

echo "\n=== the key is on a reporter's Device: it wins (the normal lookup decides) ===\n";
fresh($pdo);
// R3: a reporter with its own chassis $M['7a1'] (loc_chassis); cap-7A (102) has the same MAC as a port MAC. The key is on a reporter's Device: the claim finds R3, not cap-7A.
snapshot($pdo, 3001, 103, 1, CLOCK, [['if_index' => 1, 'name' => 'ether1', 'if_type' => '6', 'admin_status' => '1', 'oper_status' => '1', 'loc_chassis' => $M['7a1'], 'mac' => $M['7a1']]]);
add_host($pdo, 103, 'R3', 'R3', '10.88.0.13');
mikrotik($pdo, 101, 1000, ['ether1' => $M['9d1'], 'ether2' => $M['9d2']], [['if_index' => 2, 'rem_chassis' => $M['7a1'], 'rem_port' => 'ether1']]);
mikrotik($pdo, 102, 2000, ['ether1' => $M['7a1'], 'ether2' => $M['7a2']], []);
five_runs($pdo, $dsn, $user, $password, 'key on a reporter');
check(obs_device($pdo, 1002) === device_id($pdo, $M['7a1']) && scalar($pdo, 'SELECT represented_by_node_id FROM topo_nodes WHERE id = ?', [device_id($pdo, $M['7a1'])]) !== null,
	'the key on the Device of R3 finds R3, whatever the port MACs of cap-7A');

echo "\n=== the MAC is in the port MACs of two reporters: it matches nothing (a virtual MAC) ===\n";
fresh($pdo);
add_host($pdo, 103, 'cap-X', 'cap-X', '10.88.0.13');
mikrotik($pdo, 101, 1000, ['ether1' => $M['9d1'], 'ether2' => $M['9d2']], [['if_index' => 2, 'rem_chassis' => $M['7a1'], 'rem_port' => 'ether1', 'rem_sysname' => 'cap-7A']]);
mikrotik($pdo, 102, 2000, ['ether1' => $M['7a1']], []);
mikrotik($pdo, 103, 3000, ['ether1' => $M['7a1']], []);
five_runs($pdo, $dsn, $user, $password, 'two reporters');
$o = obs_device($pdo, 1002);
check($o !== null && $o !== dev_by_ip($pdo, '10.88.0.12') && $o !== dev_by_ip($pdo, '10.88.0.13') && dev_count($pdo) === 4, 'a Device of its own for the claim: '.json_encode(lookup_state($pdo)['devices']));
check(chassis_keys($pdo, $M['7a1']) === 1, 'with the MAC as its key');

echo "\n=== the MAC is only in the port MACs of the claim's own reporter: it matches nothing (no link to itself) ===\n";
fresh($pdo);
mikrotik($pdo, 101, 1000, ['ether1' => $M['9d1'], 'ether2' => $M['9d2']], [['if_index' => 1, 'rem_chassis' => $M['9d2'], 'rem_port' => 'ether2', 'rem_sysname' => 'loop']]);
mikrotik($pdo, 102, 2000, ['ether1' => $M['7a1']], []);
five_runs($pdo, $dsn, $user, $password, 'own port MAC');
$o = obs_device($pdo, 1002);
check($o !== null && $o !== dev_by_ip($pdo, '10.88.0.11') && dev_count($pdo) === 3, 'the claim has a Device of its own, not the reporter\'s Device (no link to itself)');

echo "\n=== a placeholder MAC never matches ===\n";
fresh($pdo);
$P = 'ff:ff:ff:ff:ff:ff';
mikrotik($pdo, 101, 1000, ['ether1' => $M['9d1'], 'ether2' => $M['9d2']], [['if_index' => 2, 'rem_chassis' => $P, 'rem_port' => 'ether1', 'rem_sysname' => 'cap-7A']]);
mikrotik($pdo, 102, 2000, ['ether1' => $P, 'ether2' => $M['7a2']], []);
five_runs($pdo, $dsn, $user, $password, 'placeholder');
$o = obs_device($pdo, 1002);
check($o !== dev_by_ip($pdo, '10.88.0.12') && chassis_keys($pdo, $P) === 0, 'the claim does not find cap-7A by a placeholder MAC');

echo "\n=== a key that an operator merge record names wins (§6.7.8) ===\n";
fresh($pdo);
$old = device($pdo, $M['7a1'], null, 'old');      // a Device that an earlier run made for the key, no host
$other = device($pdo, 'ee:ee:ee:ee:ee:01', null, 'other');
$pdo->prepare("INSERT INTO topo_decision (kind, key_a, key_b, keys_b, created_at, created_by) VALUES ('merge', ?, ?, NULL, 1, NULL)")->execute(['chassis:mac:'.$M['7a1'], 'chassis:mac:ee:ee:ee:ee:ee:01']);
stand($pdo, $M);
five_runs($pdo, $dsn, $user, $password, 'operator merge');
check(obs_device($pdo, 1002) === $old || obs_device($pdo, 1002) === $other, 'the record names the key: the claim finds the merged Device, not cap-7A: '.json_encode(lookup_state($pdo)['devices']));
check(obs_device($pdo, 1002) !== dev_by_ip($pdo, '10.88.0.12'), 'not the Device of cap-7A');

echo "\n=== a Device that an earlier run made for the key, without a host, gets no observation (C-307, C-308) ===\n";
fresh($pdo);
$old = device($pdo, $M['7a1'], null, 'old');
$old2 = device($pdo, $M['9d2'], null, 'old2');
$pdo->exec('UPDATE topo_nodes SET attrs = JSON_SET(attrs, "\$.last_seen", '.(CLOCK - 3600).') WHERE id IN ('.$old.', '.$old2.')');      // seen an hour ago, fresh: the housekeeping of old Devices does not take them
stand($pdo, $M);
five_runs($pdo, $dsn, $user, $password, 'upgrade');
check(obs_device($pdo, 1002) === dev_by_ip($pdo, '10.88.0.12') && obs_device($pdo, 2002) === dev_by_ip($pdo, '10.88.0.11'), 'the claims find the reporters\' Devices');
check((int) scalar($pdo, 'SELECT COUNT(*) FROM topo_observations WHERE device_id IN (?, ?)', [$old, $old2]) === 0, 'the old Devices get no observation');
check((int) scalar($pdo, 'SELECT COUNT(*) FROM topo_nodes WHERE id IN ('.$old.','.$old2.')') === 2, 'and they are not deleted');
check(chassis_keys($pdo, $M['7a1']) === 1, 'their keys stay on them, no key on the reporters');

echo "\nALL OK\n";
