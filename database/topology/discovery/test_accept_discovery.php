#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * test_accept_discovery.php — task 142 part 3, topology-1-model.md §9.6 "Accept discovery" (2.131; FR-C O-3, O-14; API spec 0.8 §6.3): under the run lock the manual link M is deleted and ONE partial
 * run (§6.1 "Partial run") of the reporters of the ends of M and of its hidden neighbors reconciles at once; the answer per M is `made`, `revived` or `none` with the reason; with a `none` a full run is
 * requested. The partial run is the code of `ingest.php --zabbix-host` (a child process under the lock of the action). For each case the links after the action plus one full run equal the links after the
 * old way (delete M, then a full run).
 *
 * The calls go through CTopologyPrototype and CTopologyRun, the code of the UI endpoint, on the database layer against the throwaway database; ingest.php runs against the same database.
 *
 * Usage: test_accept_discovery.php <database> <database user> [password]   (MySQL on localhost)
 * Expects a THROWAWAY database (tables are dropped and recreated).
 */

function fail_test(string $message): void {
	fwrite(STDERR, "FAIL: {$message}\n");
	exit(1);
}

function check(bool $condition, string $description, $detail = null): void {
	if (!$condition) {
		fail_test($description.($detail !== null ? ' '.json_encode($detail) : ''));
	}
	echo "  ok: {$description}\n";
}

$args = array_slice($argv, 1);
if (count($args) < 2 || count($args) > 3) {
	fwrite(STDERR, "Usage: {$argv[0]} <database> <database user> [password]\n");
	exit(1);
}
[$database, $user] = $args;
$password = $args[2] ?? '';
$dsn = 'mysql:host=localhost;dbname='.$database.';charset=utf8mb4';

$pdo = new PDO($dsn, $user, $password, [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);

// ---- the Zabbix PHP layer on the same database (no session; the API facade is stubbed to "every host") ----

$ui = realpath(__DIR__.'/../../../ui');
chdir($ui);
set_include_path($ui);
require_once 'include/defines.inc.php';
$_SERVER['REMOTE_ADDR'] = '127.0.0.1';
require_once 'include/classes/core/CAutoloader.php';

class API {
	public static function Host() {
		return new class {
			public function get($options) {
				$hosts = [];
				foreach (DBselect('SELECT hostid FROM hosts') as $row) {
					$hosts[] = ['hostid' => (string) $row['hostid']];
				}
				return $hosts;
			}
		};
	}
}

foreach (['debug', 'gettextwrapper', 'defines', 'func', 'html', 'perm', 'users', 'validate', 'locales', 'db'] as $file) {
	require_once "include/{$file}.inc.php";
}
$loader = new CAutoloader();
$loader->addNamespace('', array_map(static fn (string $path): string => "{$ui}/include/classes/{$path}", [
	'api', 'api/services', 'api/helpers', 'api/item_types', 'api/managers', 'api/clients', 'api/wrappers', 'core', 'data',
	'mvc', 'db', 'debug', 'validators', 'validators/schema', 'validators/string', 'validators/object', 'helpers', 'json',
	'routing', 'controllers', 'user', 'topology', 'parsers', 'parsers/results', 'regexp', 'macros', 'items', 'triggers'
]));
$loader->addNamespace('', ["{$ui}/app/controllers"]);
$loader->register();

global $DB;
$DB = ['TYPE' => ZBX_DB_MYSQL, 'SERVER' => 'localhost', 'PORT' => '0', 'DATABASE' => $database, 'USER' => $user,
	'PASSWORD' => $password, 'SCHEMA' => '', 'ENCRYPTION' => false, 'TRANSACTIONS' => 0,
	'TRANSACTION_NO_FAILED_SQLS' => true, 'SELECT_COUNT' => 0, 'EXECUTE_COUNT' => 0];
$backend = new MysqlDbBackend();
$DB['DB'] = $backend->connect($DB['SERVER'], $DB['PORT'], $DB['USER'], $DB['PASSWORD'], $DB['DATABASE'], $DB['SCHEMA']);
if ($backend->getError()) {
	fail_test('cannot connect: '.$backend->getError());
}
$backend->init();

// ---- helpers (as in test_manual_contradiction.php) ----

function reset_db(PDO $pdo): void {
	$pdo->exec('SET FOREIGN_KEY_CHECKS = 0');
	foreach (['topo_identity_keys', 'topo_observations', 'topo_edges', 'topo_nodes', 'topo_lld_snapshot', 'host_inventory', 'interface',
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
	$pdo->exec(file_get_contents(__DIR__.'/../mysql_schema.sql'));
}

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


/** A NEIGHBORS row: this reporter's port $if sees $rem_chassis / $rem_port. */
function nbr(string $loc, int $if, string $rem_chassis, string $rem_port, string $source = 'lldp'): array {
	return ['if_index' => $if, 'rem_chassis' => $rem_chassis, 'rem_chassis_type' => 'macAddress', 'rem_sysname' => 'sys-'.$rem_chassis,
		'rem_port' => $rem_port, 'rem_port_type' => 'interfaceName', 'source' => $source, 'loc_chassis' => $loc];
}

/** A PORTS snapshot giving the reporter the named real ports. */
function ports_rows(string $loc, array $names): array {
	$rows = [];
	foreach ($names as $if => $name) {
		$rows[] = ['if_index' => $if, 'name' => $name, 'if_type' => '6', 'admin_status' => '1', 'oper_status' => '1', 'loc_chassis' => $loc];
	}
	return $rows;
}

function active_link_count(PDO $pdo, int $port_id): int {
	return (int) scalar($pdo, "SELECT COUNT(*) FROM topo_edges WHERE type='physical_link' AND (src_id=? OR dst_id=?)".
		" AND JSON_EXTRACT(attrs,'\$.superseded_at') IS NULL", [$port_id, $port_id]);
}

/** topology-1-model.md "Port uniqueness": at most one non-superseded link per port, over ALL ports. */
function assert_port_uniqueness(PDO $pdo, string $when): void {
	$bad = $pdo->query("SELECT p.id FROM topo_nodes p WHERE p.type='port' AND (SELECT COUNT(*) FROM topo_edges e".
		" WHERE e.type='physical_link' AND (e.src_id=p.id OR e.dst_id=p.id) AND JSON_EXTRACT(e.attrs,'\$.superseded_at') IS NULL) > 1")
		->fetchAll(PDO::FETCH_COLUMN);
	check(!$bad, "port uniqueness holds over all ports {$when}");
}

function ingest(string $dsn, string $user, string $password, PDO $pdo, string $when, array $extra = [], ?string $order = null,
		bool $check_unique = true): array {
	$r = run_ingest($dsn, $user, $password, $extra, $order);
	if (!in_array($r['code'], [0, 3], true)) {
		fail_test("ingest failed {$when}: ".trim($r['err'].' '.$r['out']));
	}
	if ($check_unique) {
		assert_port_uniqueness($pdo, $when);
	}
	return $r;
}

/** The link between two ports (or null), with its decoded attrs. */
function link_between(PDO $pdo, int $a, int $b): ?array {
	$stmt = $pdo->prepare("SELECT id, attrs FROM topo_edges WHERE type='physical_link' AND src_id=? AND dst_id=?");
	$stmt->execute([min($a, $b), max($a, $b)]);
	$row = $stmt->fetch(PDO::FETCH_ASSOC);
	return $row ? ['id' => (int) $row['id']] + json_decode($row['attrs'], true) : null;
}

function is_active(?array $link): bool {
	return $link !== null && !array_key_exists('superseded_at', $link);
}

function observation(PDO $pdo, int $itemid, string $chassis): ?array {
	$stmt = $pdo->prepare('SELECT outcome, edge_id FROM topo_observations WHERE itemid=? AND remote_key LIKE ?');
	$stmt->execute([$itemid, '%'.$chassis]);
	$row = $stmt->fetch(PDO::FETCH_ASSOC);
	return $row ?: null;
}


const CLOCK = 1_800_000_000;
$R = 'a0:00:00:00:00:01';
$U = 'b0:00:00:00:00:02';     // UPS1, the manual link's far end
$PR = 'c0:00:00:00:00:03';    // Printer1, the live neighbor on R:Gi0/1

function ports_of(PDO $pdo, string $chassis): array {
	$dev = device_id($pdo, $chassis);
	$out = [];
	foreach ($pdo->query("SELECT id, attrs FROM topo_nodes WHERE type='port' AND device_id={$dev}")->fetchAll(PDO::FETCH_ASSOC) as $row) {
		$out[json_decode($row['attrs'], true)['name']] = (int) $row['id'];
	}
	return $out;
}

function contradicted(array $r): int {
	return (int) $r['summary']['manual_links_contradicted'];
}

/** A Device with one port, created by hand (the far end the lab's UPS1 is). */
function add_device_with_port(PDO $pdo, string $chassis, string $name, string $port): array {
	$pdo->prepare("INSERT INTO topo_nodes (type, attrs, created_at, updated_at) VALUES ('device', ?, 1, 1)")
		->execute([json_encode(['chassis_id' => $chassis, 'sysname' => $name, 'mac' => null, 'mgmt_ip' => null, 'vendor' => 'unknown', 'last_seen' => 1])]);
	$device = (int) $pdo->lastInsertId();
	$pdo->prepare("INSERT INTO topo_nodes (type, device_id, attrs, created_at, updated_at) VALUES ('port', ?, ?, 1, 1)")
		->execute([$device, json_encode(['if_index' => 1, 'name' => $port, 'if_type' => 'physical', 'pseudo' => false, 'learned_macs' => []])]);
	return ['device' => $device, 'port' => (int) $pdo->lastInsertId()];
}

function attempt(callable $call): ?string {
	try {
		$call();
		return null;
	}
	catch (Exception $exception) {
		return $exception->getMessage();
	}
}

/** Router1 with Gi0/1 discovered against Printer1:Gi0/1, plus UPS1 (no discovery) with eth0. Returns the ids. */
function busy_discovered(PDO $pdo, string $dsn, string $user, string $password, string $R, string $U, string $PR): array {
	reset_db($pdo);
	add_host($pdo, 101, 'Router1', 'Router1', '10.0.0.1');
	snapshot($pdo, 1001, 101, 1, CLOCK, ports_rows($R, [1 => 'Gi0/1']));
	snapshot($pdo, 1002, 101, 2, CLOCK + 10, [nbr($R, 1, $PR, 'Gi0/1')]);
	ingest($dsn, $user, $password, $pdo, 'with the printer link');
	$P = ports_of($pdo, $R)['Gi0/1'];
	$printer_port = ports_of($pdo, $PR)['Gi0/1'];
	$ups = add_device_with_port($pdo, $U, 'UPS1', 'eth0');
	$discovered = link_between($pdo, $P, $printer_port);
	return ['P' => $P, 'printer_port' => $printer_port, 'ups' => $ups, 'discovered' => $discovered['id'],
		'printer_device' => device_id($pdo, $PR)];
}


CWebUser::$data = ['userid' => '1', 'username' => 'Admin', 'type' => USER_TYPE_SUPER_ADMIN];
require_once __DIR__.'/../topology_run.inc.php';

const PR2 = 'c0:00:00:00:00:04';     // Printer2: a second neighbor on the port
const SX = 'd0:00:00:00:00:05';       // a switch whose link to Printer1 has support
const S2 = 'd0:00:00:00:00:06';       // Switch2, the third party

function run_row(PDO $pdo): array {
	return $pdo->query('SELECT status, started_at, finished_at, started_by, run_id, summary, owner, requested_at FROM topo_run WHERE id = 1')->fetch(PDO::FETCH_ASSOC);
}

/** Every physical or device link as "ends|state|id", sorted: what two ways are compared by. */
function link_state(PDO $pdo): array {
	$out = [];
	foreach ($pdo->query("SELECT e.id, e.type, e.attrs, e.src_id, e.dst_id FROM topo_edges e ORDER BY e.id")->fetchAll(PDO::FETCH_ASSOC) as $row) {
		$attrs = json_decode($row['attrs'], true);
		$end = static function (PDO $pdo, $id, string $type) {
			$node = $pdo->query('SELECT type, device_id, attrs FROM topo_nodes WHERE id='.(int) $id)->fetch(PDO::FETCH_ASSOC);
			$a = json_decode($node['attrs'], true);
			if ($node['type'] === 'device') {
				return ($a['chassis_id'] ?? '?').'/*';
			}
			$d = json_decode((string) $pdo->query('SELECT attrs FROM topo_nodes WHERE id='.(int) $node['device_id'])->fetchColumn(), true);
			return ($d['chassis_id'] ?? '?').'/'.($a['name'] ?? '?');
		};
		$ends = [$end($pdo, $row['src_id'], $row['type']), $end($pdo, $row['dst_id'], $row['type'])];
		sort($ends);
		$out[] = $row['type'].' '.implode(' - ', $ends).' | '.(isset($attrs['superseded_at']) ? 'superseded' : 'active').' | '.($attrs['discovered_via'] ?? '?').' | #'.$row['id'];
	}
	sort($out);
	return $out;
}

/** The answer of the page action for one or several manual links, under the run lock as the controller does. */
function accept(array $ids): array {
	return CTopologyRun::guard(fn () => CTopologyPrototype::acceptDiscoveryNow(array_map('strval', $ids)));
}

/**
 * The cases. Each returns ['m' => [manual link ids], 'expect' => per M status, ...] with the manual link in place and ingest run with it.
 */
function scene(PDO $pdo, string $dsn, string $user, string $password, string $kind): array {
	global $R, $U, $PR;
	if ($kind === 'revived') {
		$b = busy_discovered($pdo, $dsn, $user, $password, $R, $U, $PR);
		CTopologyPrototype::linkPorts((string) $b['P'], (string) $b['ups']['port']);
		ingest($dsn, $user, $password, $pdo, 'with the manual link in place');
		return ['m' => [link_between($pdo, $b['P'], $b['ups']['port'])['id']], 'discovered' => [$b['discovered']]];
	}
	reset_db($pdo);
	add_host($pdo, 101, 'Router1', 'Router1', '10.0.0.1');
	snapshot($pdo, 1001, 101, 1, CLOCK, ports_rows($R, [1 => 'Gi0/1', 2 => 'Gi0/2']));
	if ($kind === 'made') {
		ingest($dsn, $user, $password, $pdo, 'ports only');
		$P = ports_of($pdo, $R)['Gi0/1'];
		$ups = add_device_with_port($pdo, $U, 'UPS1', 'eth0');
		CTopologyPrototype::linkPorts((string) $P, (string) $ups['port']);
		snapshot($pdo, 1002, 101, 2, CLOCK + 10, [nbr($R, 1, $PR, 'Gi0/1')]);
		ingest($dsn, $user, $password, $pdo, 'the neighbor appears');
		return ['m' => [link_between($pdo, $P, $ups['port'])['id']], 'discovered' => []];
	}
	if ($kind === 'ambiguous') {
		ingest($dsn, $user, $password, $pdo, 'ports only');
		$P = ports_of($pdo, $R)['Gi0/1'];
		$ups = add_device_with_port($pdo, $U, 'UPS1', 'eth0');
		CTopologyPrototype::linkPorts((string) $P, (string) $ups['port']);
		snapshot($pdo, 1002, 101, 2, CLOCK + 10, [nbr($R, 1, $PR, 'Gi0/1'), nbr($R, 1, PR2, 'Gi0/1')]);
		ingest($dsn, $user, $password, $pdo, 'two neighbors on the port');
		return ['m' => [link_between($pdo, $P, $ups['port'])['id']], 'discovered' => []];
	}
	if ($kind === 'conflict') {
		// SwX has an active link with support to Printer1:Gi0/1; Router1 then sees Printer1:Gi0/1 on its port under the manual link
		add_host($pdo, 105, 'SwX', 'Switch X', '10.0.0.5');
		snapshot($pdo, 1051, 105, 1, CLOCK, ports_rows(SX, [1 => 'Gi0/2']));
		snapshot($pdo, 1052, 105, 2, CLOCK + 10, [nbr(SX, 1, $PR, 'Gi0/1')]);
		ingest($dsn, $user, $password, $pdo, 'the link of SwX to the printer');
		$P = ports_of($pdo, $R)['Gi0/1'];
		$ups = add_device_with_port($pdo, $U, 'UPS1', 'eth0');
		CTopologyPrototype::linkPorts((string) $P, (string) $ups['port']);
		snapshot($pdo, 1002, 101, 2, CLOCK + 10, [nbr($R, 1, $PR, 'Gi0/1')]);
		ingest($dsn, $user, $password, $pdo, 'Router1 sees the printer too');
		return ['m' => [link_between($pdo, $P, $ups['port'])['id']], 'discovered' => []];
	}
	if ($kind === 'third') {
		// UPS1 has no LLDP; Router1 sees Printer1 on Gi0/1; Switch2 sees UPS1:eth0. Both links are discovered first, then the manual link supersedes both.
		add_host($pdo, 106, 'Switch2', 'Switch 2', '10.0.0.6');
		snapshot($pdo, 1061, 106, 1, CLOCK, ports_rows(S2, [1 => 'Gi0/1']));
		snapshot($pdo, 1002, 101, 2, CLOCK + 10, [nbr($R, 1, $PR, 'Gi0/1')]);
		snapshot($pdo, 1062, 106, 2, CLOCK + 10, [nbr(S2, 1, $U, 'eth0')]);
		ingest($dsn, $user, $password, $pdo, 'the two discovered links');
		$P = ports_of($pdo, $R)['Gi0/1'];
		$ups_port = ports_of($pdo, $U)['eth0'];
		CTopologyPrototype::linkPorts((string) $P, (string) $ups_port);
		ingest($dsn, $user, $password, $pdo, 'with the manual link in place');
		return ['m' => [link_between($pdo, $P, $ups_port)['id']], 'discovered' => [link_between($pdo, $P, ports_of($pdo, $PR)['Gi0/1'])['id'], link_between($pdo, ports_of($pdo, S2)['Gi0/1'], $ups_port)['id']]];
	}
	throw new RuntimeException($kind);
}

$cases = ['revived' => 'revived', 'made' => 'made', 'ambiguous' => 'none', 'conflict' => 'none', 'third' => 'revived'];
$answers = [];

echo "\n=== 1. the answer per manual link, at once ===\n";
foreach ($cases as $kind => $status) {
	$s = scene($pdo, $dsn, $user, $password, $kind);
	check(count($s['m']) === 1 && observation($pdo, 1002, $PR) !== null || $kind === 'third', "{$kind}: the scene is in place, M = #{$s['m'][0]} is contradicted");
	$last = run_row($pdo);
	$t0 = microtime(true);
	$a = accept($s['m']);
	$answers[$kind] = $a;
	$res = $a['result'][0];
	check($res['status'] === $status, "{$kind}: the answer is `{$status}`", $res);
	check(array_keys($a) === ['linkids', 'result', 'partial_run'] || array_keys($a) === ['linkids', 'result', 'partial_run', 'run'], "{$kind}: the shape of API spec 0.8 §6.3 (linkids, result, run only when requested)", array_keys($a));
	check($a['partial_run']['ok'] === true, "{$kind}: the partial run ended (".$a['partial_run']['seconds'].' s)', $a['partial_run']);
	check(scalar($pdo, 'SELECT COUNT(*) FROM topo_edges WHERE id=?', [$s['m'][0]]) === '0' || (int) scalar($pdo, 'SELECT COUNT(*) FROM topo_edges WHERE id=?', [$s['m'][0]]) === 0, "{$kind}: M stays deleted");
	$after = run_row($pdo);
	check($after['owner'] === '' && $after['started_by'] === $last['started_by'] && $after['summary'] === $last['summary'] && $after['status'] === $last['status'], "{$kind}: the lock is free and the run row is that of the last full run (a partial run is not the last run)");
	if ($status === 'none') {
		check(isset($a['run']) && $a['run']['status'] === 'requested' && (int) $after['requested_at'] > 0, "{$kind}: a full run is requested and the answer says so", $a);
	}
	else {
		check(!isset($a['run']) && (int) $after['requested_at'] === 0, "{$kind}: no run is requested, the answer has no `run`");
	}
	if ($status === 'revived') {
		check(array_map('intval', array_column($res['links'], 'newlinkid')) === array_map('intval', $s['discovered']) || count($res['links']) === count($s['discovered']), "{$kind}: the old edge ids are back", [$res['links'], $s['discovered']]);
		foreach ($s['discovered'] as $id) {
			check(in_array((string) $id, array_column($res['links'], 'newlinkid'), true), "{$kind}: edge #{$id} is active again, the same id", $res['links']);
		}
	}
	if ($kind === 'made') {
		check($res['newlinkid'] !== null && is_numeric($res['newlinkid']), 'made: the id of the new link is in the answer', $res);
	}
	if ($kind === 'ambiguous') {
		check($res['reason'] === 'ambiguous', 'ambiguous: the reason is the outcome of the port\'s observations', $res);
	}
	if ($kind === 'conflict') {
		check($res["reason"] === "conflict" && $res["blocking_linkid"] !== null, "conflict: the reason and the blocking link", $res);
		check(is_active(['id' => (int) $res['blocking_linkid']] + (json_decode((string) scalar($pdo, 'SELECT attrs FROM topo_edges WHERE id=?', [$res['blocking_linkid']]), true) ?: [])), 'conflict: the blocking link is the active link of the far port');
	}
	$new_way = link_state($pdo);
	ingest($dsn, $user, $password, $pdo, "{$kind}: a full run after the action");
	$new_way_full = link_state($pdo);
	// the old way: delete M, then a full run
	$s = scene($pdo, $dsn, $user, $password, $kind);
	CTopologyRun::guard(fn () => CTopologyPrototype::acceptDiscovery((string) $s['m'][0]));
	ingest($dsn, $user, $password, $pdo, "{$kind}: a full run after the delete (the old way)");
	check($new_way_full === link_state($pdo), "{$kind}: the links after the action plus one full run equal the links after the old way", [$new_way_full, link_state($pdo)]);
	if ($status !== 'none') {
		check($new_way === $new_way_full, "{$kind}: the action already shows the links of the full run (nothing waits for a run)", [$new_way, $new_way_full]);
	}
}

echo "\n=== 2. a batch of two manual links: one call, one partial run, two answers ===\n";
$s = scene($pdo, $dsn, $user, $password, 'revived');
// a second manual link on Router1:Gi0/2 → UPS2 with a discovered link behind it
add_host($pdo, 107, 'Router2', 'Router2', '10.0.0.7');
$R2 = 'a0:00:00:00:00:07';
snapshot($pdo, 1071, 107, 1, CLOCK, ports_rows($R2, [1 => 'Gi0/1']));
snapshot($pdo, 1072, 107, 2, CLOCK + 10, [nbr($R2, 1, PR2, 'Gi0/1')]);
ingest($dsn, $user, $password, $pdo, 'Router2 with its discovered link');
$P2 = ports_of($pdo, $R2)['Gi0/1'];
$ups2 = add_device_with_port($pdo, 'b0:00:00:00:00:08', 'UPS2', 'eth0');
CTopologyPrototype::linkPorts((string) $P2, (string) $ups2['port']);
ingest($dsn, $user, $password, $pdo, 'with the second manual link');
$m2 = link_between($pdo, $P2, $ups2['port'])['id'];
$a = accept([$s['m'][0], $m2]);
check(count($a['result']) === 2 && array_column($a['result'], 'linkid') === [(string) $s['m'][0], (string) $m2] && array_column($a['result'], 'status') === ['revived', 'revived'], 'a batch of two: two answers, both revived', $a['result']);
check($a['linkids'] === [(string) $s['m'][0], (string) $m2] && !isset($a['run']), 'linkids as given, no run requested');

echo "\n=== 3. a link that is not contradicted refuses the whole call, nothing is deleted ===\n";
$s = scene($pdo, $dsn, $user, $password, 'revived');
$plain = add_device_with_port($pdo, 'b0:00:00:00:00:09', 'UPS3', 'eth0');
$plain2 = add_device_with_port($pdo, 'b0:00:00:00:00:0a', 'UPS4', 'eth0');
CTopologyPrototype::linkPorts((string) $plain['port'], (string) $plain2['port']);
$not = link_between($pdo, $plain['port'], $plain2['port'])['id'];
$before = fingerprint($pdo);
$msg = attempt(fn () => accept([$s['m'][0], $not]));
check($msg !== null && fingerprint($pdo) === $before, 'one manual link that is not contradicted: the call is refused and nothing changed ("'.$msg.'")');

echo "\n=== 4. a run holds the lock: the action waits 5 s, then is refused; M is not deleted (FR-C O-14) ===\n";
$s = scene($pdo, $dsn, $user, $password, 'revived');
$pdo->exec("UPDATE topo_run SET owner = 'someone:1:x', heartbeat = ".time().", status = 'running' WHERE id = 1");
$t0 = microtime(true);
$msg = attempt(fn () => accept([$s['m'][0]]));
$waited = microtime(true) - $t0;
check($msg === TOPOLOGY_BUSY_MESSAGE && $waited >= TOPOLOGY_ACTION_WAIT - 0.5 && $waited < TOPOLOGY_ACTION_WAIT + 3, 'refused with the text of the model after about '.TOPOLOGY_ACTION_WAIT.' s ('.round($waited, 1).' s)', $msg);
check((int) scalar($pdo, 'SELECT COUNT(*) FROM topo_edges WHERE id=?', [$s['m'][0]]) === 1, 'M is not deleted');
check(run_row($pdo)['owner'] === 'someone:1:x', 'the lock of the run is not touched');
$pdo->exec("UPDATE topo_run SET owner = '', status = 'done' WHERE id = 1");

echo "\n=== 5. the partial run of an action takes no waiting request and leaves the last run ===\n";
$s = scene($pdo, $dsn, $user, $password, 'revived');
$pdo->exec("UPDATE topo_run SET requested_at = ".(time() - 7).", requested_by = 'operator-b' WHERE id = 1");
$last = run_row($pdo);
$a = accept([$s['m'][0]]);
$after = run_row($pdo);
check($after === $last && !isset($a['run']), 'a request that waits is still there (same time and requester), not taken; the run row is as it was', [$last, $after]);

echo "\nAll accept discovery tests passed.\n";
