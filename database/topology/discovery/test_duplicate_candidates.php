#!/usr/bin/env php
<?php

declare(strict_types=1);

require_once __DIR__.'/json_compare.inc.php';      // task 182: JSON from a column is compared without the order of its keys (MySQL 8.4 returns its own order)

/**
 * test_duplicate_candidates.php — topology-1-model.md §6.7.5 "Duplicate candidates and operator merge" and §6.4 step 1 (chassis change, RMA):
 * ingest lists possible duplicates in attrs.duplicate_candidates (same_address, same_name, reporter_key_shared, reporters_share_key, reporter_chassis_change)
 * and never merges (2.47: the automatic join is removed); the operator merges (CTopologyPrototype::mergeDevices), accepts a new chassis or dismisses.
 *
 * Same method as test_snapshot_ingest.php. Writes rows straight into topo_lld_snapshot (what the server's LLD worker would store) and runs the REAL
 * ingest.php as a subprocess after every change, so the actual CLI path is exercised end to end — no test-only
 * hook, no reimplementation of the algorithm here.
 *
 * Usage: test_duplicate_candidates.php <PDO DSN> <database user> [password]
 * Expects a THROWAWAY database: it drops and recreates the topology tables and minimal stand-ins for the Zabbix
 * tables they reference (hosts, proxy, items, interface, host_inventory, topo_lld_snapshot). Never point it at a
 * real Zabbix database.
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

require_once __DIR__.'/../topology_json.inc.php';

$args = array_slice($argv, 1);
$first_pass_only = in_array('--first-pass', $args, true);
$args = array_values(array_filter($args, static fn (string $a): bool => $a !== '--first-pass'));
if (count($args) < 2 || count($args) > 3) {
	fwrite(STDERR, "Usage: {$argv[0]} [--first-pass] <PDO DSN> <database user> [password]\n");
	exit(1);
}
[$dsn, $user] = $args;
$password = $args[2] ?? '';
if (!preg_match('/dbname=([A-Za-z0-9_]+)/', $dsn, $dbm)) {
	fail_test('the DSN needs dbname=');
}
$dbname = $dbm[1];

$pdo = new PDO($dsn, $user, $password, [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
$pdo->exec('SET FOREIGN_KEY_CHECKS = 0');
foreach (['topo_identity_keys', 'topo_observations', 'topo_edges', 'topo_nodes', 'topo_lld_row', 'topology_prototype', 'topo_lld_snapshot', 'host_inventory', 'interface',
		'items', 'globalmacro', 'proxy', 'hosts'] as $table) {
	$pdo->exec("DROP TABLE IF EXISTS {$table}");
}
$pdo->exec('SET FOREIGN_KEY_CHECKS = 1');
$pdo->exec("CREATE TABLE hosts (hostid BIGINT UNSIGNED PRIMARY KEY, host VARCHAR(128) NOT NULL, name VARCHAR(128) NOT NULL DEFAULT '', status INT NOT NULL DEFAULT 0)");
$pdo->exec('CREATE TABLE proxy (proxyid BIGINT UNSIGNED PRIMARY KEY)');
$pdo->exec('CREATE TABLE globalmacro (globalmacroid BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT, macro VARCHAR(255) NOT NULL DEFAULT \'\', value VARCHAR(2048) NOT NULL DEFAULT \'\')');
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
	$id = scalar($pdo, "SELECT id FROM topo_nodes WHERE type='device' AND ".TopologyJson::text('attrs', '$.chassis_id')." = ?", [$chassis]);
	return $id === false ? null : (int) $id;
}

function port_id(PDO $pdo, int $device_id, int $if_index): ?int {
	$id = scalar($pdo, "SELECT id FROM topo_nodes WHERE device_id=? AND type='port' AND ".TopologyJson::number('attrs', '$.if_index')." = ?", [$device_id, $if_index]);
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


// ---- the Zabbix PHP layer against the test database ----
$ui = realpath(__DIR__.'/../../../ui');
chdir($ui);
set_include_path($ui);
require_once 'include/classes/core/CAutoloader.php';

/** Stub of the API facade: only the visible hosts matter to the topology classes. */
class API {
	public static array $visible = [];
	/** @var array[] active triggers: ['priority' => int, 'itemids' => [..]] */
	public static array $triggers = [];
	public static int $trigger_calls = 0;

	public static function Trigger() {
		return new class {
			public function get($options) {
				API::$trigger_calls++;
				$out = [];
				foreach (API::$triggers as $trigger) {
					$hit = array_values(array_intersect($trigger['itemids'], $options['itemids']));
					if ($hit) {
						$out[] = ['priority' => (string) $trigger['priority'],
							'items' => array_map(static fn ($id): array => ['itemid' => (string) $id], $hit)];
					}
				}
				return $out;
			}
		};
	}

	public static function Host() {
		return new class {
			public function get($options) {
				return array_map(static fn ($id): array => ['hostid' => (string) $id], API::$visible);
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
$DB = ['TYPE' => ZBX_DB_MYSQL, 'SERVER' => 'localhost', 'PORT' => '0', 'DATABASE' => $dbname, 'USER' => $user,
	'PASSWORD' => $password, 'SCHEMA' => '', 'ENCRYPTION' => false, 'TRANSACTIONS' => 0,
	'TRANSACTION_NO_FAILED_SQLS' => true, 'SELECT_COUNT' => 0, 'EXECUTE_COUNT' => 0];
$backend = new MysqlDbBackend();
$DB['DB'] = $backend->connect($DB['SERVER'], $DB['PORT'], $DB['USER'], $DB['PASSWORD'], $DB['DATABASE'], $DB['SCHEMA']);
if ($backend->getError()) {
	fail_test('cannot connect: '.$backend->getError());
}
$backend->init();


require_once __DIR__.'/test_role_seed.php';      // task 164: the role element of the topology page for a test user
CWebUser::$data = ['userid' => '1', 'username' => 'Admin', 'type' => USER_TYPE_SUPER_ADMIN, 'roleid' => '3'];


/** Runs a controller class with $input as its JSON body; returns the decoded JSON answer, or 'denied'. */
function call(string $class, array $input) {
	$controller = new $class();
	$set = static function (string $property, $value) use ($controller): void {
		$reflection = new ReflectionProperty(CController::class, $property);
		$reflection->setAccessible(true);
		$reflection->setValue($controller, $value);
	};
	$set('raw_input', $input);
	$set('validate_csrf_token', false);
	try {
		$response = $controller->run();
	}
	catch (CAccessDeniedException) {
		return 'denied';
	}
	return $response === null ? null : json_decode($response->getData()['main_block'], true);
}

function login(bool $guest = false): void {
	CWebUser::$data = ['userid' => $guest ? '2' : '1', 'username' => $guest ? ZBX_GUEST_USER : 'Admin', 'type' => USER_TYPE_SUPER_ADMIN, 'roleid' => '3'];
}

const CLOCK = 1_800_000_000;
$R = 'a0:00:00:00:00:01';
$X = 'b0:00:00:00:00:0a';
$Y = 'b0:00:00:00:00:0b';
$LY = 'chassis-y';       // Devices with a chassis that is not a MAC: same_address needs one of the two without a MAC chassis (2.48)
$LZ = 'chassis-z';
$IP = '10.5.5.5';

function reset_all(PDO $pdo): void {
	$pdo->exec('SET FOREIGN_KEY_CHECKS = 0');
	foreach (['topo_decision', 'topo_identity_keys', 'topo_observations', 'topo_edges', 'topo_nodes', 'topo_lld_snapshot', 'host_inventory', 'interface', 'items', 'hosts'] as $t) {
		$pdo->exec("DELETE FROM {$t}");
	}
	$pdo->exec('SET FOREIGN_KEY_CHECKS = 1');
	API::$visible = [];
}

function device(PDO $pdo, ?string $chassis, ?string $ip, string $sysname = ''): int {
	$pdo->prepare("INSERT INTO topo_nodes (type, attrs, created_at, updated_at) VALUES ('device', ?, 1, 1)")
		->execute([json_encode(['mac' => null, 'chassis_id' => $chassis, 'mgmt_ip' => $ip, 'sysname' => $sysname, 'vendor' => 'unknown', 'last_seen' => 1])]);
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

/** The identity keys of a Device: key => replaced (0/1). */
function keys_of(PDO $pdo, int $id): array {
	$stmt = $pdo->prepare('SELECT `key`, replaced FROM topo_identity_keys WHERE device_id = ? ORDER BY `key`');
	$stmt->execute([$id]);
	return array_map('intval', $stmt->fetchAll(PDO::FETCH_KEY_PAIR));
}

function dev_attrs(PDO $pdo, int $id): ?array {
	$raw = scalar($pdo, 'SELECT attrs FROM topo_nodes WHERE id=?', [$id]);
	return $raw === false ? null : json_decode((string) $raw, true);
}

function candidates(PDO $pdo, int $id): array {
	return dev_attrs($pdo, $id)['duplicate_candidates'] ?? [];
}

function dev_count(PDO $pdo): int {
	return (int) scalar($pdo, "SELECT COUNT(*) FROM topo_nodes WHERE type='device'");
}

function exists(PDO $pdo, int $id): bool {
	return (int) scalar($pdo, "SELECT COUNT(*) FROM topo_nodes WHERE id=? AND type='device'", [$id]) === 1;
}

function nbr_row(string $R, string $sysname, ?string $chassis, ?string $ip, string $port = 'Gi0/1', string $source = 'lldp'): array {
	$row = ['if_index' => 1, 'rem_sysname' => $sysname, 'rem_port' => $port, 'rem_port_type' => 'interfaceName', 'source' => $source, 'loc_chassis' => $R];
	if ($chassis !== null) {
		$row += ['rem_chassis' => $chassis, 'rem_chassis_type' => preg_match('/^([0-9a-f]{2}:){5}[0-9a-f]{2}$/i', $chassis) ? 'macAddress' : 'local'];
	}
	if ($ip !== null) {
		$row['rem_mgmt_ip'] = $ip;
	}
	return $row;
}

function setup_r(PDO $pdo, string $R): void {
	add_host($pdo, 101, 'SwR', 'Switch R', '10.0.0.1');
	API::$visible[] = 101;
	snapshot($pdo, 1001, 101, 1, CLOCK, [['if_index' => 1, 'name' => 'Gi0/1', 'loc_chassis' => $R]]);
}

// ============================================================================================================
echo "\n=== 1: same_address — two Devices advertise one address; the candidate on both Devices, nothing merged ===\n";
reset_all($pdo);
setup_r($pdo, $R);
run_ingest($dsn, $user, $password);
$A = device($pdo, $X, null, 'N');
$B = device($pdo, $LY, null, 'N2');
$rows_ab = [nbr_row($R, 'N', $X, $IP), nbr_row($R, 'N2', $LY, $IP)];
snapshot($pdo, 1002, 101, 2, CLOCK + 50, $rows_ab);
$r = run_ingest($dsn, $user, $password);
$want_a = [['device_id' => $B, 'reason' => 'same_address', 'key' => 'address', 'value' => $IP]];
$want_b = [['device_id' => $A, 'reason' => 'same_address', 'key' => 'address', 'value' => $IP]];
check(exists($pdo, $A) && exists($pdo, $B), 'both Devices stay (a neighbor row never merges)');
check(json_same(candidates($pdo, $A), $want_a) && json_same(candidates($pdo, $B), $want_b), 'the candidate same_address is on A (naming B) and on B (naming A), key address');
$fp = fingerprint($pdo);
for ($i = 0; $i < 5; $i++) {
	run_ingest($dsn, $user, $password);
}
check(fingerprint($pdo) === $fp, '5 more runs keep the same candidates (nothing changes)');
snapshot($pdo, 1002, 101, 2, CLOCK + 60, []);
run_ingest($dsn, $user, $password, ['SwR']);
check(json_same(candidates($pdo, $A), $want_a), 'a partial run does not touch the list');
run_ingest($dsn, $user, $password);
check(candidates($pdo, $A) === [] && candidates($pdo, $B) === [], 'a full run without the evidence removes the entry');

echo "\n=== 2: 'Not the same device' and its revocation ===\n";
snapshot($pdo, 1002, 101, 2, CLOCK + 70, $rows_ab);
run_ingest($dsn, $user, $password);
check(json_same(candidates($pdo, $A), $want_a), 'the candidate is back');
CTopologyPrototype::dismissDuplicate((string) $A, (string) $B, 'Admin');
$dismissed_a = dev_attrs($pdo, $A)['duplicate_dismissed'] ?? [];
check(count($dismissed_a) === 1 && $dismissed_a[0]['device_id'] === $B && $dismissed_a[0]['by'] === 'Admin' && isset($dismissed_a[0]['at'])
	&& (dev_attrs($pdo, $B)['duplicate_dismissed'][0]['device_id'] ?? null) === $A, 'the other id is appended to duplicate_dismissed of both, with at and by');
$before = [json_encode(dev_attrs($pdo, $A)['duplicate_dismissed']), json_encode(dev_attrs($pdo, $B)['duplicate_dismissed'])];
for ($i = 0; $i < 3; $i++) {
	run_ingest($dsn, $user, $password);
}
check(candidates($pdo, $A) === [] && candidates($pdo, $B) === [], 'no candidate on later runs');
check($before === [json_encode(dev_attrs($pdo, $A)['duplicate_dismissed']), json_encode(dev_attrs($pdo, $B)['duplicate_dismissed'])], 'ingest keeps duplicate_dismissed byte-identical');
CTopologyPrototype::revokeDismissal((string) $A, (string) $B);
run_ingest($dsn, $user, $password);
check(json_same(candidates($pdo, $A), $want_a) && !isset(dev_attrs($pdo, $A)['duplicate_dismissed']), 'revoke: the candidate is listed again');

// ============================================================================================================
echo "\n=== 3: operator merge (keep A, remove B): ports, links, observations and shadow_ack move ===\n";
function add_port(PDO $pdo, int $device, int $if, string $name, bool $pseudo): int {
	$pdo->prepare("INSERT INTO topo_nodes (type, device_id, attrs, created_at, updated_at) VALUES ('port', ?, ?, 1, 1)")
		->execute([$device, json_encode(['if_index' => $if, 'name' => $name, 'pseudo' => $pseudo, 'learned_macs' => []])]);
	return (int) $pdo->lastInsertId();
}

reset_all($pdo);
setup_r($pdo, $R);
run_ingest($dsn, $user, $password);
$rp = (int) scalar($pdo, "SELECT id FROM topo_nodes WHERE type='port' AND ".TopologyJson::text('attrs', '$.name')."='Gi0/1'");
$A = device($pdo, $X, null, 'N');
$B = device($pdo, null, $IP, 'N');
$Z = device($pdo, 'c0:00:00:00:00:0c', null, 'Z');
$a_q1 = add_port($pdo, $A, -5, 'q1', true);          // the allocated index of A's pseudo port equals B's, with another name
$b_p1 = add_port($pdo, $B, -5, 'p1', true);
$a_same = add_port($pdo, $A, -9, 'Uplink-1', true);   // the same normalized name on both: one port after the merge
$b_same = add_port($pdo, $B, -11, 'UPLINK-1', true);
$z_p = add_port($pdo, $Z, 1, 'eth0', false);
$r_p2 = add_port($pdo, (int) scalar($pdo, 'SELECT device_id FROM topo_nodes WHERE id=?', [$rp]), 2, 'Gi0/2', false);
$pdo->prepare("INSERT INTO topo_edges (type, src_id, dst_id, attrs, created_at) VALUES ('physical_link', ?, ?, ?, 1)")
	->execute([min($rp, $b_p1), max($rp, $b_p1), json_encode(['discovered_via' => 'lldp', 'last_seen' => CLOCK, 'last_seen_src' => CLOCK])]);
$link = (int) $pdo->lastInsertId();
$ack = [['device_id' => $B, 'remote_key' => 'ip:'.$IP, 'at' => CLOCK, 'by' => 'Admin'], ['device_id' => 999, 'remote_key' => 'other', 'at' => 5, 'by' => 'Someone']];
$pdo->prepare("INSERT INTO topo_edges (type, src_id, dst_id, attrs, created_at) VALUES ('physical_link', ?, ?, ?, 1)")
	->execute([min($r_p2, $z_p), max($r_p2, $z_p), json_encode(['discovered_via' => 'manual', 'last_seen' => 1, 'shadow_ack' => $ack])]);
$manual = (int) $pdo->lastInsertId();
snapshot($pdo, 1002, 101, 2, CLOCK + 5, []);
$pdo->prepare("INSERT INTO topo_observations (row_id, itemid, local_port_ref, local_port_id, remote_key, remote_attrs, outcome, device_id, first_seen, last_seen) VALUES (?, 1002, 'ifindex:1', ?, 'ip:10.5.5.5', '{}', 'applied', ?, 1, 1)")
	->execute([standin_row_id($pdo, 1002, 'obs'), $rp, $B]);
$pdo->prepare('UPDATE topo_nodes SET attrs = ? WHERE id = ?')->execute([json_encode(['sysname' => 'N', 'chassis_id' => $X, 'mgmt_ip' => null, 'mac' => null, 'vendor' => 'unknown', 'last_seen' => 1,
	'duplicate_candidates' => [['device_id' => $B, 'reason' => 'split_identity', 'key' => 'mgmt_ip', 'value' => $IP]]]), $A]);

$result = CTopologyPrototype::mergeDevices((string) $A, (string) $B, 'Admin');
check($result === ['kept' => $A, 'removed' => $B] && exists($pdo, $A) && !exists($pdo, $B), 'B is merged into A: B deleted, A kept');
check((int) scalar($pdo, 'SELECT device_id FROM topo_nodes WHERE id=?', [$b_p1]) === $A || scalar($pdo, 'SELECT COUNT(*) FROM topo_nodes WHERE id=?', [$b_p1]) == 1,
	'the pseudo port p1 (another name) moved to A');
$a_ports = array_map(static fn ($p) => $p['attrs'], $pdo->query("SELECT attrs FROM topo_nodes WHERE type='port' AND device_id={$A} ORDER BY id")->fetchAll(PDO::FETCH_ASSOC));
$names = array_map(static fn ($a) => json_decode($a, true)['name'].'/'.json_decode($a, true)['if_index'], $a_ports);
check(count($a_ports) === 3, 'ports: q1 and p1 stay two ports (the allocated if_index was the same, the names differ), Uplink-1 and UPLINK-1 are one: '.implode(', ', $names));
$indexes = array_map(static fn ($a) => json_decode($a, true)['if_index'], $a_ports);
check(count(array_unique($indexes)) === 3, 'no two ports of A share an if_index');
check((int) scalar($pdo, "SELECT COUNT(*) FROM topo_edges WHERE id=? AND type='physical_link'", [$link]) === 1
	&& in_array((int) scalar($pdo, 'SELECT src_id FROM topo_edges WHERE id=?', [$link]), [$b_p1], true) | in_array((int) scalar($pdo, 'SELECT dst_id FROM topo_edges WHERE id=?', [$link]), [$b_p1], true),
	'the link of B is the same edge, on the moved port');
check((int) scalar($pdo, 'SELECT device_id FROM topo_observations WHERE itemid=1002') === $A, 'the observation that named B names A');
$attrs = json_decode((string) scalar($pdo, 'SELECT attrs FROM topo_edges WHERE id=?', [$manual]), true);
check($attrs['shadow_ack'][0]['device_id'] === $A && $attrs['shadow_ack'][0]['remote_key'] === 'ip:'.$IP && $attrs['shadow_ack'][0]['by'] === 'Admin'
	&& json_same($attrs['shadow_ack'][1], $ack[1]), 'the shadow_ack that named B names A; every other byte is the same');
$k = dev_attrs($pdo, $A);
check($k['chassis_id'] === $X && $k['mgmt_ip'] === $IP && !isset($k['duplicate_candidates']) && !isset($k['replaced_chassis']), 'A keeps its chassis, B\'s IP fills A\'s empty mgmt_ip, no stale candidate, no replaced chassis');
check(keys_of($pdo, $A) === ['chassis:mac:'.$X => 0, 'ip:server:'.$IP => 0], 'keys: B\'s keys moved to A (the chassis of A and the address of B)');
$fp = fingerprint($pdo);
run_ingest($dsn, $user, $password);
check(!exists($pdo, $B) && candidates($pdo, $A) === [], 'the next ingest finds no candidate and does not bring B back');

echo "  -- refused when both have a represented_by\n";
reset_all($pdo);
add_host($pdo, 111, 'HostA', 'Host A', null);
add_host($pdo, 112, 'HostB', 'Host B', null);
$A = device($pdo, $X, null, 'A');
$B = device($pdo, null, $IP, 'B');
foreach ([[$A, 111], [$B, 112]] as [$dev, $hostid]) {
	$pdo->prepare("INSERT INTO topo_nodes (type, host_ref, attrs, created_at, updated_at) VALUES ('host', ?, '{}', 1, 1)")->execute([$hostid]);
	$pdo->prepare("UPDATE topo_nodes SET represented_by_node_id = ?, represented_by_matched_by = 'manual', represented_by_at = 1 WHERE id = ?")->execute([(int) $pdo->lastInsertId(), $dev]);
}
try {
	CTopologyPrototype::mergeDevices((string) $A, (string) $B, 'Admin');
	check(false, 'merge of two Devices that both have a represented_by is refused');
}
catch (Exception $e) {
	check(exists($pdo, $A) && exists($pdo, $B), 'merge of two Devices that both have a represented_by is refused ('.$e->getMessage().')');
}

// ============================================================================================================
echo "\n=== 4: reporter chassis change (RMA): S keeps X, candidates on S and C; both orders agree ===\n";
function rma_setup(PDO $pdo, string $R, string $X, string $Y): void {
	reset_all($pdo);
	setup_r($pdo, $R);
	add_host($pdo, 102, 'SwS', 'Switch S', '10.0.0.30');
	API::$visible[] = 102;
	snapshot($pdo, 2001, 102, 1, CLOCK, [['if_index' => 1, 'name' => 'Gi0/1', 'loc_chassis' => $X]]);
	snapshot($pdo, 1002, 101, 2, CLOCK + 10, [nbr_row($R, 'S', $X, null)]);
}
$states = [];
foreach (['101,102' => 'R first', '102,101' => 'S first'] as $order => $label) {
	rma_setup($pdo, $R, $X, $Y);
	run_ingest($dsn, $user, $password, [], $order);
	$S = (int) device_id($pdo, $X);
	check($S > 0 && dev_count($pdo) === 2, "{$label}: baseline, S has chassis X");
	// the host now reports chassis Y, and the neighbors advertise Y
	snapshot($pdo, 2001, 102, 1, CLOCK + 100, [['if_index' => 1, 'name' => 'Gi0/1', 'loc_chassis' => $Y]]);
	snapshot($pdo, 1002, 101, 2, CLOCK + 110, [nbr_row($R, 'S', $Y, null)]);
	$r = run_ingest($dsn, $user, $password, [], $order);
	$C = (int) device_id($pdo, $Y);
	check(dev_attrs($pdo, $S)['chassis_id'] === $X && $C > 0 && $C !== $S, "{$label}: S is unchanged (chassis X), the neighbors made Device C for Y");
	$on_s = candidates($pdo, $S);
	$on_c = candidates($pdo, $C);
	check(json_same($on_s, [['device_id' => $C, 'reason' => 'reporter_chassis_change', 'key' => 'chassis_id', 'value' => $Y]])
		&& json_same($on_c, [['device_id' => $S, 'reason' => 'reporter_chassis_change', 'key' => 'chassis_id', 'value' => $Y]]), "{$label}: reporter_chassis_change on S and on C");
	$states[$label] = [dev_count($pdo), array_map(static fn ($c) => $c['reason'], $on_s), array_map(static fn ($c) => $c['reason'], $on_c)];
}
check($states['R first'] === $states['S first'], 'both reporter orders give the same state');

echo "  -- operator merge (keep S, remove C)\n";
$fp_before = null;
$result = CTopologyPrototype::mergeDevices((string) $S, (string) $C, 'Admin');
$k = dev_attrs($pdo, $S);
check($k['chassis_id'] === $Y && ($k['replaced_chassis'] ?? null) === [$X] && !exists($pdo, $C), 'S has chassis Y, replaced_chassis [X], C is deleted (K\'s own reporter reports Y)');
check(keys_of($pdo, $S)['chassis:mac:'.$X] === 1 && keys_of($pdo, $S)['chassis:mac:'.$Y] === 0,
	'keys: the chassis key of X is replaced, the one of Y is not');
run_ingest($dsn, $user, $password);
check(dev_count($pdo) === 2 && count(array_filter(candidates($pdo, $S))) === 0, 'after the next ingest: C\'s link is on S, no candidate');
$s_link = (int) scalar($pdo, "SELECT COUNT(*) FROM topo_edges WHERE type='physical_link' AND ".TopologyJson::missing('attrs', '$.superseded_at')."");
check($s_link === 1, 'one active link between R and S');
snapshot($pdo, 1002, 101, 2, CLOCK + 200, [nbr_row($R, 'S', $X, null)]);               // a stale neighbor row with the old chassis
run_ingest($dsn, $user, $password);
check(dev_count($pdo) === 2 && (int) scalar($pdo, "SELECT COUNT(*) FROM topo_edges WHERE type='physical_link' AND ".TopologyJson::missing('attrs', '$.superseded_at')."") === 1,
	'a stale row with chassis X finds S (replaced_chassis): no new Device');
$fp = fingerprint($pdo);
for ($i = 0; $i < 5; $i++) {
	run_ingest($dsn, $user, $password);
}
check(fingerprint($pdo) === $fp, '5 more runs change nothing');

echo "  -- accept new chassis (no Device C)\n";
rma_setup($pdo, $R, $X, $Y);
run_ingest($dsn, $user, $password);
snapshot($pdo, 2001, 102, 1, CLOCK + 100, [['if_index' => 1, 'name' => 'Gi0/1', 'loc_chassis' => $Y]]);
run_ingest($dsn, $user, $password);
$S = (int) device_id($pdo, $X);
check(json_same(candidates($pdo, $S), [['device_id' => null, 'reason' => 'reporter_chassis_change', 'key' => 'chassis_id', 'value' => $Y]]), 'the candidate on S has no Device C');
// task 194 (D103 item 10): an action of several statements under guard() is one transaction. The failure is made in the database: a trigger raises an error on the second statement
// (the update of topo_identity_keys, after the update of the Device's attrs); nothing of the action stays.
$before = [json_encode(dev_attrs($pdo, $S)), json_encode(keys_of($pdo, $S))];
$pdo->exec("CREATE TRIGGER topo_t_fail_keys BEFORE UPDATE ON topo_identity_keys FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'test: the second statement fails'");
$failed = false;
try {
	CTopologyRunRow::guard(fn () => CTopologyPrototype::acceptChassis((string) $S, 'Admin'));
}
catch (Throwable $e) {
	$failed = true;
}
$pdo->exec('DROP TRIGGER topo_t_fail_keys');
check($failed && [json_encode(dev_attrs($pdo, $S)), json_encode(keys_of($pdo, $S))] === $before, 'accept-chassis that fails on its second statement writes nothing: the attrs of the Device and the keys are as before');
check(CTopologyRunRow::owner() === null && scalar($pdo, 'SELECT owner FROM topo_run WHERE id = 1') === '', 'and the run lock is free after the failed action');
// task 194 part 2 (D103 item 8): guard() does not run an action inside an open transaction (it can not be fenced)
$ran = false;
DBstart();
$refused = false;
try {
	CTopologyRunRow::guard(function () use (&$ran) {
		$ran = true;
	});
}
catch (Throwable $e) {
	$refused = str_contains($e->getMessage(), 'open database transaction');
}
DBend(false);
check($refused && !$ran, 'guard() in an open transaction: the action does not run, the call fails with the reason');
CTopologyRunRow::guard(fn () => CTopologyPrototype::acceptChassis((string) $S, 'Admin'));
$k = dev_attrs($pdo, $S);
check($k['chassis_id'] === $Y && $k['replaced_chassis'] === [$X], 'S has chassis Y, replaced_chassis [X]');
check(keys_of($pdo, $S)['chassis:mac:'.$X] === 1 && keys_of($pdo, $S)['chassis:mac:'.$Y] === 0, 'keys: accept new chassis marks the old chassis key replaced and adds the new one');
run_ingest($dsn, $user, $password);
check(candidates($pdo, $S) === [] && dev_count($pdo) === 2, 'no candidate after the next ingest, no new Device');


// ============================================================================================================
echo "\n=== 5: the three endpoints (same permission as manual link editing) ===\n";
reset_all($pdo);
$A = device($pdo, $X, null, 'A');
$B = device($pdo, null, $IP, 'B');
$C = device($pdo, $Y, null, 'C');
login(true);
check(call(CControllerTopologyDevicesMerge::class, ['keep_id' => (string) $A, 'remove_id' => (string) $B]) === 'denied', 'the guest user is denied: merge');
check(call(CControllerTopologyDevicesAcceptChassis::class, ['id' => (string) $A]) === 'denied', 'the guest user is denied: accept-chassis');
check(call(CControllerTopologyDevicesDismissDuplicate::class, ['a' => (string) $A, 'b' => (string) $B]) === 'denied', 'the guest user is denied: dismiss-duplicate');
check(call(CControllerTopologyDevicesDelete::class, ['id' => (string) $C]) === 'denied', 'the guest user is denied: delete (Delete Device)');
check(exists($pdo, $B) && exists($pdo, $C), 'and nothing was written');
login();
$r = call(CControllerTopologyDevicesDismissDuplicate::class, ['a' => (string) $A, 'b' => (string) $C]);
check(($r['success'] ?? false) === true && isset(dev_attrs($pdo, $A)['duplicate_dismissed']), 'dismiss-duplicate: success, written on both');
$r = call(CControllerTopologyDevicesDismissDuplicate::class, ['a' => (string) $A, 'b' => (string) $C, 'revoke' => 1]);
check(($r['success'] ?? false) === true && !isset(dev_attrs($pdo, $A)['duplicate_dismissed']), 'dismiss-duplicate with revoke: removed');
$r = call(CControllerTopologyDevicesAcceptChassis::class, ['id' => (string) $A]);
check(isset($r['error']), 'accept-chassis without a chassis change: an error message, nothing changes');
$r = call(CControllerTopologyDevicesMerge::class, ['keep_id' => (string) $A, 'remove_id' => (string) $A]);
check(isset($r['error']), 'merge of a Device into itself: an error message');
$r = call(CControllerTopologyDevicesMerge::class, ['keep_id' => (string) $A, 'remove_id' => (string) $B]);
check(($r['success'] ?? false) === true && $r['kept'] === $A && $r['removed'] === $B && !exists($pdo, $B), 'merge: success, answers kept and removed');
$r = call(CControllerTopologyDevicesMerge::class, ['keep_id' => 'x', 'remove_id' => '1']);
check(is_array($r) && isset($r['error']['messages']), 'a malformed id is refused with an answer in JSON (the input validation)');
$r = call(CControllerTopologyDevicesDelete::class, ['id' => 'x']);
check(is_array($r) && isset($r['error']['messages']), 'delete: a malformed id is refused with an answer in JSON');
$r = call(CControllerTopologyDevicesDelete::class, ['id' => '999999']);
check(isset($r['error']['messages']), 'delete: an unknown Device: an error message');
$r = call(CControllerTopologyDevicesDelete::class, ['id' => (string) $C]);
check(($r['success'] ?? false) === true && $r['deleted'] === $C && !exists($pdo, $C), 'delete: success, answers deleted, the Device is gone');

// ============================================================================================================
echo "\n=== 6: merge a group (keep K, remove R1..Rn): any order inside gives the same result ===\n";
$nodes = [['id' => '1', 'duplicates' => [['device_id' => 2]]], ['id' => '2', 'duplicates' => [['device_id' => 1], ['device_id' => 3]]],
	['id' => '3', 'duplicates' => [['device_id' => 2]]], ['id' => '9', 'duplicates' => []], ['id' => '10', 'duplicates' => [['device_id' => 11]]], ['id' => '11', 'duplicates' => []]];
$g = CTopologyPrototype::duplicateGroups($nodes);
check($g[1] === [1, 2, 3] && $g[2] === [1, 2, 3] && $g[3] === [1, 2, 3] && $g[10] === [10, 11] && $g[11] === [10, 11] && !isset($g[9]),
	'the group listing: A-B and B-C are one group of three, a pair is a group of two, a Device without a candidate is in none');

function group_setup(PDO $pdo, string $X, string $IP): array {
	reset_all($pdo);
	$A = device($pdo, $X, null, 'A');
	$B = device($pdo, null, $IP, 'B');
	$C = device($pdo, null, '10.9.9.9', 'C');
	foreach ([[$B, 'lb', 'p1', 1], [$C, 'lc', 'p2', 2]] as [$dev, $location, $port, $if_index]) {
		$attrs = dev_attrs($pdo, $dev);
		$attrs['location'] = $location;
		$pdo->prepare('UPDATE topo_nodes SET attrs = ? WHERE id = ?')->execute([json_encode($attrs), $dev]);
		$pdo->prepare("INSERT INTO topo_nodes (type, device_id, attrs, created_at, updated_at) VALUES ('port', ?, ?, 1, 1)")
			->execute([$dev, json_encode(['if_index' => $if_index, 'pseudo' => false, 'name' => $port, 'if_type' => 'physical'])]);
	}
	return [$A, $B, $C];
}
function group_state(PDO $pdo, int $kept): array {
	$names = $pdo->query("SELECT ".TopologyJson::text('attrs', '$.name')." FROM topo_nodes WHERE type = 'port' ORDER BY 1")->fetchAll(PDO::FETCH_COLUMN);
	$attrs = dev_attrs($pdo, $kept);
	unset($attrs['last_seen']);
	return ['devices' => dev_count($pdo), 'attrs' => $attrs, 'keys' => keys_of($pdo, $kept), 'ports' => $names];
}
$states = [];
foreach (['B,C', 'C,B'] as $order) {
	[$A, $B, $C] = group_setup($pdo, $X, $IP);
	$ids = $order === 'B,C' ? [(string) $B, (string) $C] : [(string) $C, (string) $B];
	$result = CTopologyPrototype::mergeGroup((string) $A, $ids, 'Admin');
	check($result['kept'] === $A && !exists($pdo, $B) && !exists($pdo, $C), "order {$order}: both Devices are merged into A");
	$states[$order] = group_state($pdo, $A);
}
check($states['B,C'] === $states['C,B'], 'the two orders give the same state: '.json_encode($states['B,C']));
$want_keys = ['chassis:mac:'.$X => 0, 'ip:server:10.9.9.9' => 0, 'ip:server:'.$IP => 0];
ksort($want_keys);
check($states['B,C']['keys'] === $want_keys && $states['B,C']['ports'] === ['p1', 'p2']
	&& ($states['B,C']['attrs']['location'] ?? null) === 'lb', 'A holds the keys and the ports of all three; the empty attribute is filled from the lowest id (B)');

[$A, $B, $C] = group_setup($pdo, $X, $IP);
foreach ([[$B, 111], [$C, 112]] as [$dev, $hostid]) {
	add_host($pdo, $hostid, 'H'.$hostid, 'H'.$hostid, null);
	$pdo->prepare("INSERT INTO topo_nodes (type, host_ref, attrs, created_at, updated_at) VALUES ('host', ?, '{}', 1, 1)")->execute([$hostid]);
	$pdo->prepare("UPDATE topo_nodes SET represented_by_node_id = ?, represented_by_matched_by = 'manual', represented_by_at = 1 WHERE id = ?")->execute([(int) $pdo->lastInsertId(), $dev]);
}
try {
	CTopologyPrototype::mergeGroup((string) $A, [(string) $B, (string) $C], 'Admin');
	check(false, 'a group with two represented Devices is refused');
}
catch (Exception $e) {
	check(exists($pdo, $A) && exists($pdo, $B) && exists($pdo, $C), 'a group with two represented Devices is refused before anything is written ('.$e->getMessage().')');
}
login();
$r = call(CControllerTopologyDevicesMergeGroup::class, ['keep_id' => (string) $A, 'remove_ids' => []]);
check(is_array($r) && isset($r['error']) || $r === null, 'the endpoint answers an empty list with an error');

// ============================================================================================================
echo "\n=== 7: the second run over the same snapshots gives the same list and the same keys as the first (model §6.10, P1, P2; 2.47) ===\n";
// 2.47: the key table holds chassis keys only, so it converges in the first run by construction; the marks are computed from the current evidence every run.
function list_of(PDO $pdo, array $ids): array {
	$all = [];
	foreach ($ids as $name => $id) {
		$all[$name] = array_map(static fn (array $c): array => [$c['reason'], $c['key'], $c['value'], array_search($c['device_id'], $ids, true)], candidates($pdo, $id));
	}
	return $all;
}
/** Every row of topo_identity_keys, for "the key rows are the same" comparisons. */
function all_keys(PDO $pdo): array {
	return $pdo->query('SELECT device_id, `key`, kind, first_seen, replaced FROM topo_identity_keys ORDER BY device_id, `key`')->fetchAll(PDO::FETCH_ASSOC);
}
reset_all($pdo);
setup_r($pdo, $R);
run_ingest($dsn, $user, $password);
$A = device($pdo, $X, null, 'N');
$B = device($pdo, $LY, null, 'N2');
snapshot($pdo, 1002, 101, 2, CLOCK + 50, [nbr_row($R, 'N', $X, $IP), nbr_row($R, 'N2', $LY, $IP)]);
$lists = [];
$prints = [];
$key_rows = [];
for ($i = 1; $i <= 5; $i++) {
	run_ingest($dsn, $user, $password);
	$lists[$i] = list_of($pdo, ['A' => $A, 'B' => $B]);
	$prints[$i] = md5(json_encode($pdo->query('SELECT id, attrs FROM topo_nodes ORDER BY id')->fetchAll(PDO::FETCH_ASSOC)));
	$key_rows[$i] = all_keys($pdo);
}
check(count(array_unique(array_map('json_encode', $lists))) === 1 && $lists[1] === ['A' => [['same_address', 'address', $IP, 'B']], 'B' => [['same_address', 'address', $IP, 'A']]],
	'the list of every Device is the same after each of 5 runs, from the first: '.json_encode($lists[1]));
check(count(array_unique($prints)) === 1, 'all attrs of every node are the same after each run');
check(count(array_unique(array_map('json_encode', $key_rows))) === 1 && !array_filter($key_rows[1], static fn (array $k): bool => $k['kind'] !== 'chassis'),
	'all topo_identity_keys rows (ids, keys, first_seen) are the same after each of 5 runs, chassis keys only');

echo "  -- two reporters see Devices that share an address: the same result in both reporter orders --\n";
$orders = [];
foreach (['hostid order' => null, 'reporters 102, 101' => '102,101'] as $label => $order) {
	reset_all($pdo);
	setup_r($pdo, $R);
	add_host($pdo, 102, 'SwS', 'SwS', '10.0.0.2');
	API::$visible[] = 102;
	snapshot($pdo, 2001, 102, 1, CLOCK, [['if_index' => 1, 'name' => 'Gi0/1', 'loc_chassis' => 'a0:00:00:00:00:02']]);
	snapshot($pdo, 1002, 101, 2, CLOCK + 50, [nbr_row($R, 'N', $X, $IP)]);
	snapshot($pdo, 2002, 102, 2, CLOCK + 50, [nbr_row('a0:00:00:00:00:02', 'N2', $LY, $IP)]);
	$states = [];
	for ($i = 1; $i <= 3; $i++) {
		run_ingest($dsn, $user, $password, [], $order);
		$names = [];
		foreach ($pdo->query("SELECT id, attrs FROM topo_nodes WHERE type = 'device'")->fetchAll(PDO::FETCH_ASSOC) as $d) {
			$a = json_decode($d['attrs'], true);
			$names[(int) $d['id']] = ($a['sysname'] ?? '').'/'.($a['chassis_id'] ?? '-');
		}
		$named = static fn ($id): string => $names[(int) $id] ?? 'id'.$id;
		$key_list = array_map(static fn (array $k): array => [$named($k['device_id']), $k['key'], $k['kind'], $k['first_seen'], $k['replaced']], all_keys($pdo));
		$device_list = array_map(static function (array $d) use ($named): array {
			$a = json_decode($d['attrs'], true);
			foreach ($a['duplicate_candidates'] ?? [] as $n => $c) {
				$a['duplicate_candidates'][$n]['device_id'] = $named($c['device_id']);
			}
			return [$named($d['id']), $a];
		}, $pdo->query("SELECT id, attrs FROM topo_nodes WHERE type = 'device' ORDER BY id")->fetchAll(PDO::FETCH_ASSOC));
		sort($key_list);
		sort($device_list);
		$states[$i] = [$key_list, $device_list];
	}
	check(count(array_unique(array_map('json_encode', $states))) === 1, "{$label}: the key rows and the Devices are the same after each of 3 runs");
	$orders[$label] = json_encode($states[1]);
}
check($orders['hostid order'] === $orders['reporters 102, 101'], 'the two reporter orders give the same key rows and the same Devices (compared by name)');
check(str_contains($orders['hostid order'], 'same_address'), 'and the marks are there: same_address on the two Devices that advertise '.$IP);

echo "\n=== 8: merge and scope_ports (model §6.7.5 merge steps, 2.52): K gets the union of the sets, a Device with a chassis has none ===\n";
$with_scope = static function (?string $chassis, string $name, ?int $scope) use ($pdo): int {
	$id = device($pdo, $chassis, null, $name);
	$a = dev_attrs($pdo, $id);
	if ($scope !== null) {
		$a['scope_ports'] = [$scope];
	}
	$pdo->prepare('UPDATE topo_nodes SET attrs = ? WHERE id = ?')->execute([json_encode($a), $id]);
	return $id;
};
reset_all($pdo);
$k = $with_scope(null, 'K', 5);
$rm = $with_scope(null, 'R', 6);
CTopologyPrototype::mergeDevices((string) $k, (string) $rm, 'Admin');
check((dev_attrs($pdo, $k)['scope_ports'] ?? null) === [5, 6] && !isset(dev_attrs($pdo, $k)['scope_port']) && !exists($pdo, $rm), 'two Devices without a chassis: K gets the union of the sets, [5, 6]');
$k = $with_scope(null, 'K2', null);
$rm = $with_scope(null, 'R2', 6);
CTopologyPrototype::mergeDevices((string) $k, (string) $rm, 'Admin');
check((dev_attrs($pdo, $k)['scope_ports'] ?? null) === [6], 'K had no scope_ports: it gets the ones of R, [6]');
$k = $with_scope($X, 'K3', 5);
$rm = $with_scope(null, 'R3', 6);
CTopologyPrototype::mergeDevices((string) $k, (string) $rm, 'Admin');
check(!isset(dev_attrs($pdo, $k)['scope_ports']) && !isset(dev_attrs($pdo, $k)['scope_port']), 'K has a chassis: it has no scope_ports');

echo "\n=== 9: Not the same device is per pair: the other candidates of the same Devices stay (model §6.7.5, 2.47, task 057) ===\n";
reset_all($pdo);
setup_r($pdo, $R);
run_ingest($dsn, $user, $password);
$Z = 'b0:00:00:00:00:0d';
$A = device($pdo, $X, null, 'N');
$B = device($pdo, $LY, null, 'N2');
$C = device($pdo, $LZ, null, 'N3');
// A and B advertise 10.5.5.5, B and C advertise 10.5.5.6: B has two candidates, with A and with C
snapshot($pdo, 1002, 101, 2, CLOCK + 50, [nbr_row($R, 'N', $X, $IP), nbr_row($R, 'N2', $LY, $IP)]);
snapshot($pdo, 1003, 101, 2, CLOCK + 50, [nbr_row($R, 'N2', $LY, '10.5.5.6', 'Gi0/1', 'cdp'), nbr_row($R, 'N3', $LZ, '10.5.5.6', 'Gi0/1', 'cdp')]);
run_ingest($dsn, $user, $password);
$pairs = static fn (int $id): array => array_values(array_unique(array_map(static fn (array $c): string => $c['reason'].'->'.$c['device_id'], candidates($pdo, $id))));
check($pairs($A) === ['same_address->'.$B] && $pairs($B) === ['same_address->'.$A, 'same_address->'.$C] && $pairs($C) === ['same_address->'.$B], 'setup: A-B (10.5.5.5) and B-C (10.5.5.6) are candidates');
CTopologyPrototype::dismissDuplicate((string) $A, (string) $B, 'Admin');
for ($i = 0; $i < 3; $i++) {
	run_ingest($dsn, $user, $password);
}
check($pairs($A) === [] && $pairs($B) === ['same_address->'.$C] && $pairs($C) === ['same_address->'.$B], 'dismissed A-B: no candidate for that pair on the later runs; the candidate B-C stays on both');
check(array_column(dev_attrs($pdo, $B)['duplicate_dismissed'], 'device_id') === [$A] && !isset(dev_attrs($pdo, $C)['duplicate_dismissed']), 'duplicate_dismissed names only the pair');
CTopologyPrototype::revokeDismissal((string) $A, (string) $B);
run_ingest($dsn, $user, $password);
check($pairs($A) === ['same_address->'.$B] && $pairs($B) === ['same_address->'.$A, 'same_address->'.$C], 'revoked: the pair is back, the other candidate is unchanged');

echo "\n=== 10: Delete Device (model §6.7.5, 2.47, FR-C O-13, task 057) ===\n";
$refused = static function (callable $fn): ?string {
	try {
		$fn();
	}
	catch (Exception $e) {
		return $e->getMessage();
	}
	return null;
};
// a Device with an association is refused
add_host($pdo, 150, 'H150', 'H150', null);
$pdo->prepare("INSERT INTO topo_nodes (type, host_ref, attrs, created_at, updated_at) VALUES ('host', 150, '{}', 1, 1)")->execute();
$host_node = (int) $pdo->lastInsertId();
$assoc = device($pdo, 'b0:00:00:00:00:21', null, 'assoc');
$pdo->prepare("UPDATE topo_nodes SET represented_by_node_id = ?, represented_by_matched_by = 'manual', represented_by_at = 1 WHERE id = ?")->execute([$host_node, $assoc]);
$message = $refused(static fn () => CTopologyPrototype::deleteDevice((string) $assoc, 'Admin'));
check($message !== null && str_contains($message, 'association') && exists($pdo, $assoc), 'a Device with represented_by is refused (remove the association first) and stays');
// a Device with a manual link is refused
$mdev = device($pdo, 'b0:00:00:00:00:22', null, 'manual-peer');
$mport = add_port($pdo, $mdev, 1, 'eth0', false);
$rport = add_port($pdo, $assoc, 1, 'Gi0/9', false);
$pdo->prepare("INSERT INTO topo_edges (type, src_id, dst_id, attrs, created_at) VALUES ('physical_link', ?, ?, ?, 1)")->execute([$mport, $rport, json_encode(['discovered_via' => 'manual'])]);
$message = $refused(static fn () => CTopologyPrototype::deleteDevice((string) $mdev, 'Admin'));
check($message !== null && str_contains($message, 'manual link') && exists($pdo, $mdev), 'a Device with a manual link is refused (delete the link first) and stays');
check($refused(static fn () => CTopologyPrototype::deleteDevice('999999', 'Admin')) !== null, 'an unknown Device is refused');
$edges_before = (int) scalar($pdo, 'SELECT COUNT(*) FROM topo_edges');

// the cascade: the Device, its Ports and its discovered links go; observations keep their claim with device_id and edge_id NULL; the entries that name it go
reset_all($pdo);
setup_r($pdo, $R);
snapshot($pdo, 1002, 101, 2, CLOCK + 50, [nbr_row($R, 'N', $X, $IP), array_replace(nbr_row($R, 'N2', $LY, $IP), ['if_index' => 2])]);
snapshot($pdo, 1003, 101, 2, CLOCK + 50, []);
run_ingest($dsn, $user, $password);
$dx = device_id($pdo, $X);
$dy = device_id($pdo, $LY);
check($dx !== null && $dy !== null && !empty(candidates($pdo, $dy)), 'setup: two neighbor Devices that advertise one address');
CTopologyPrototype::dismissDuplicate((string) $dx, (string) $dy, 'Admin');          // an entry in duplicate_dismissed of the other Device
$ports_of_dx = (int) scalar($pdo, "SELECT COUNT(*) FROM topo_nodes WHERE type = 'port' AND device_id = ?", [$dx]);
$mlink_port = add_port($pdo, $dy, 7, 'eth7', false);
$rport7 = add_port($pdo, (int) scalar($pdo, "SELECT id FROM topo_nodes WHERE type='device' AND ".TopologyJson::text('attrs', '$.chassis_id')." = ?", [$R]), 9, 'Gi0/9', false);
$pdo->prepare("INSERT INTO topo_edges (type, src_id, dst_id, attrs, created_at) VALUES ('physical_link', ?, ?, ?, 1)")->execute([$mlink_port, $rport7,
	json_encode(['discovered_via' => 'manual', 'shadow_ack' => [['device_id' => $dx, 'remote_key' => 'k', 'at' => 1, 'by' => 'Admin'], ['device_id' => 999, 'remote_key' => 'k2', 'at' => 1, 'by' => 'Admin']]])]);
$manual_edge = (int) $pdo->lastInsertId();
$links_dx = (int) scalar($pdo, 'SELECT COUNT(*) FROM topo_edges e JOIN topo_nodes p ON p.id IN (e.src_id, e.dst_id) WHERE p.device_id = ? OR p.id = ?', [$dx, $dx]);
$obs_dx = (int) scalar($pdo, 'SELECT id FROM topo_observations WHERE device_id = ?', [$dx]);
$result = CTopologyPrototype::deleteDevice((string) $dx, 'Admin');
check($result['deleted'] === $dx && !exists($pdo, $dx), 'the Device is deleted');
check((int) scalar($pdo, "SELECT COUNT(*) FROM topo_nodes WHERE type = 'port' AND device_id = ?", [$dx]) === 0 && $result['ports'] === $ports_of_dx, 'its Ports are deleted');
check($result['links'] >= 1 && (int) scalar($pdo, 'SELECT COUNT(*) FROM topo_edges e WHERE e.src_id = ? OR e.dst_id = ?', [$dx, $dx]) === 0, 'its discovered links are deleted ('.$result['links'].')');
$observation = $pdo->query('SELECT id, remote_key, device_id, edge_id, outcome FROM topo_observations WHERE id = '.$obs_dx)->fetch(PDO::FETCH_ASSOC);
check($observation !== false && $observation['device_id'] === null && $observation['edge_id'] === null && $observation['remote_key'] !== '', 'the observation keeps its claim; device_id and edge_id are NULL');
check(!isset(dev_attrs($pdo, $dy)['duplicate_dismissed']) && !isset(dev_attrs($pdo, $dy)['duplicate_candidates']), 'the entries that name the Device in duplicate_dismissed and duplicate_candidates of the other Device are gone');
$ack = json_decode((string) scalar($pdo, 'SELECT attrs FROM topo_edges WHERE id = ?', [$manual_edge]), true)['shadow_ack'] ?? [];
check(count($ack) === 1 && (int) $ack[0]['device_id'] === 999, 'the shadow_ack entry that names the Device is removed, the other stays');
check(exists($pdo, $dy), 'the other Device is untouched');
// the next full run gives the observation a verdict; a current row recreates the Device, with a new id
run_ingest($dsn, $user, $password);
$new_dx = device_id($pdo, $X);
check($new_dx !== null && $new_dx !== $dx && $new_dx > $dx, 'the next full run creates the Device again with a new id ('.$dx.' -> '.$new_dx.')');
$observation = $pdo->query('SELECT device_id, outcome FROM topo_observations WHERE id = '.$obs_dx)->fetch(PDO::FETCH_ASSOC);
check($observation !== false && (int) $observation['device_id'] === $new_dx, 'and the observation has its verdict again: it points at the new Device');
check(!empty(candidates($pdo, $new_dx)), 'the candidate is derived again from the current evidence');

echo "\n=== 11: MikroTik on one port (model 2.48, §15): two Devices, one same_address pair; merge -> one Device and one link on the next run ===\n";
$MK = 'b0:00:00:00:00:44';
$mk = static fn (string $kind, array $extra): array => ['if_index' => 1, 'rem_sysname' => 'MikroTik', 'rem_port' => 'bridge/ether1', 'rem_port_type' => 'interfaceName', 'loc_chassis' => $R] + $extra + ['source' => $kind];
reset_all($pdo);
setup_r($pdo, $R);
snapshot($pdo, 1002, 101, 2, CLOCK + 50, [
	$mk('lldp', ['rem_chassis' => 'MikroTik', 'rem_chassis_type' => 'local', 'rem_man_addrs' => 'lldp:1.4.192.168.88.1']),
	$mk('lldp', ['rem_chassis' => $MK, 'rem_chassis_type' => 'macAddress', 'rem_man_addrs' => 'lldp:1.4.192.168.88.1'])]);
snapshot($pdo, 1003, 101, 2, CLOCK + 50, [['if_index' => 1, 'rem_sysname' => $MK, 'rem_man_addrs' => 'cdp:1:c0:a8:58:01', 'rem_port' => 'bridge/ether1', 'rem_port_type' => 'interfaceName', 'loc_chassis' => $R, 'source' => 'cdp']]);
run_ingest($dsn, $user, $password);
$dm = device_id($pdo, $MK);
$dl = device_id($pdo, 'MikroTik');
check($dm !== null && $dl !== null && $dm !== $dl && dev_count($pdo) === 3, 'LLDP chassis local MikroTik, LLDP chassis MAC M, CDP device id M with 192.168.88.1 -> two Devices (the local one and M) and the reporter');
check((int) scalar($pdo, 'SELECT COUNT(DISTINCT device_id) FROM topo_observations WHERE itemid = 1003') === 1 && (int) scalar($pdo, 'SELECT device_id FROM topo_observations WHERE itemid = 1003') === $dm, 'the CDP claim is the Device of M (its device id is a MAC form: a hardware ID)');
$pairs = static fn (int $id): array => array_values(array_map(static fn (array $c): string => $c['reason'].'->'.$c['device_id'], candidates($pdo, $id)));
check($pairs($dm) === ['same_address->'.$dl] && $pairs($dl) === ['same_address->'.$dm], 'same_address on the pair (the local chassis is not a MAC), nothing else');
run_ingest($dsn, $user, $password);
CTopologyPrototype::mergeDevices((string) $dm, (string) $dl, 'Admin');          // keep M
check(!exists($pdo, $dl) && in_array('MikroTik', dev_attrs($pdo, $dm)['replaced_chassis'] ?? [], true), 'operator merge (keep M): the local chassis is a replaced key of the kept Device');
run_ingest($dsn, $user, $password);
run_ingest($dsn, $user, $password);
check(dev_count($pdo) === 2 && (int) scalar($pdo, 'SELECT COUNT(DISTINCT device_id) FROM topo_observations') === 1 && (int) scalar($pdo, "SELECT COUNT(*) FROM topo_edges WHERE type = 'physical_link'") === 1
	&& !array_diff(array_unique($pdo->query('SELECT outcome FROM topo_observations')->fetchAll(PDO::FETCH_COLUMN)), ['applied']),
	'the next runs: both LLDP claims are one Device, one link, every claim applied (§8.5)');

echo "\n=== 12: Not the same device for a whole group in one action (model §6.7.5, 2.48, FR-C O-12, task 059) ===\n";
reset_all($pdo);
setup_r($pdo, $R);
run_ingest($dsn, $user, $password);
$A = device($pdo, $X, null, 'N');
$B = device($pdo, $LY, null, 'N2');
$C = device($pdo, $LZ, null, 'N3');
snapshot($pdo, 1002, 101, 2, CLOCK + 50, [nbr_row($R, 'N', $X, $IP), array_replace(nbr_row($R, 'N2', $LY, $IP), ['if_index' => 2]), array_replace(nbr_row($R, 'N3', $LZ, $IP), ['if_index' => 3])]);
run_ingest($dsn, $user, $password);
$n_pairs = static fn (int $id): int => count(array_filter(candidates($pdo, $id), static fn (array $c): bool => $c['reason'] === 'same_address'));
check($n_pairs($A) === 2 && $n_pairs($B) === 2 && $n_pairs($C) === 2, 'setup: a group of three Devices, every pair is a candidate');
login(true);
check(call(CControllerTopologyDevicesDismissGroup::class, ['ids' => [(string) $A, (string) $B, (string) $C]]) === 'denied', 'the guest user is denied');
login();
check(isset(call(CControllerTopologyDevicesDismissGroup::class, ['ids' => [(string) $A]])['error']), 'a group of one Device: an error message');
check(isset(call(CControllerTopologyDevicesDismissGroup::class, ['ids' => [(string) $A, '999999']])['error']), 'an unknown Device in the group: an error message, nothing written');
check(!isset(dev_attrs($pdo, $A)['duplicate_dismissed']), 'nothing was written by the refused calls');
$r = call(CControllerTopologyDevicesDismissGroup::class, ['ids' => [(string) $C, (string) $A, (string) $B]]);
check(($r['success'] ?? false) === true && $r['pairs'] === 3, 'the group of three: three pairs dismissed in one action');
check(count(dev_attrs($pdo, $A)['duplicate_dismissed']) === 2 && count(dev_attrs($pdo, $B)['duplicate_dismissed']) === 2 && count(dev_attrs($pdo, $C)['duplicate_dismissed']) === 2, 'every Device lists the other two with at and by');
$before = [json_encode(dev_attrs($pdo, $A)['duplicate_dismissed']), json_encode(dev_attrs($pdo, $B)['duplicate_dismissed'])];
for ($i = 0; $i < 3; $i++) {
	run_ingest($dsn, $user, $password);
}
check($n_pairs($A) === 0 && $n_pairs($B) === 0 && $n_pairs($C) === 0, 'no candidate on the later runs');
check($before === [json_encode(dev_attrs($pdo, $A)['duplicate_dismissed']), json_encode(dev_attrs($pdo, $B)['duplicate_dismissed'])], 'ingest keeps duplicate_dismissed byte-identical');
CTopologyPrototype::revokeDismissal((string) $A, (string) $B);
run_ingest($dsn, $user, $password);
check($n_pairs($A) === 1 && $n_pairs($B) === 1 && $n_pairs($C) === 0, 'the revocation stays per pair: only A-B is a candidate again');

echo "\n=== 13: the scope of the filter \"Possible duplicates only\" (model 2.49 section 12.1, FR-C V-17, task 059) ===\n";
$dr = device_id($pdo, $R);
// the Host node of the reporter is in the scope too: a represented Device and its Host are one place (no hop between them)
$scope = array_map('intval', CTopologyPrototype::duplicatesScope(null));
check(in_array($A, $scope, true) && in_array($B, $scope, true) && in_array($dr, $scope, true) && !in_array($C, $scope, true),
	'A and B (a pair), and their link partner R as context (one hop); C (dismissed pair, no candidate) is not in it');
check(CTopologyPrototype::duplicatesScope([(string) $C]) === [], 'a view scope that holds no Device with a candidate: nothing');
$scope = array_map('intval', CTopologyPrototype::duplicatesScope([(string) $A]));
check(in_array($A, $scope, true) && in_array($dr, $scope, true) && !in_array($B, $scope, true), 'a view scope with A only: A and its context; the partner B is outside the view scope');
CTopologyPrototype::dismissDuplicate((string) $A, (string) $B, 'Admin');
check(CTopologyPrototype::duplicatesScope(null) === [], 'a dismissed pair is not drawn: no candidate, empty scope');

echo "\n=== 14: the same-port row (model 2.50 section 6.7.1, section 15 MikroTik; task 063) ===\n";
$MK = 'b0:00:00:00:00:44';
$mk = static fn (string $kind, array $extra): array => ['if_index' => 1, 'rem_sysname' => 'MikroTik', 'rem_port' => 'bridge/ether1', 'rem_port_type' => 'interfaceName', 'loc_chassis' => $R] + $extra + ['source' => $kind];
reset_all($pdo);
setup_r($pdo, $R);
$cdp_text = ['if_index' => 1, 'rem_sysname' => 'MikroTik', 'rem_man_addrs' => 'cdp:1:c0:a8:58:01', 'rem_port' => 'bridge/ether1', 'rem_port_type' => 'interfaceName', 'loc_chassis' => $R, 'source' => 'cdp'];
snapshot($pdo, 1002, 101, 2, CLOCK + 50, [
	$mk('lldp', ['rem_chassis' => 'MikroTik', 'rem_chassis_type' => 'local', 'rem_man_addrs' => 'lldp:1.4.192.168.88.1']),
	$mk('lldp', ['rem_chassis' => $MK, 'rem_chassis_type' => 'macAddress', 'rem_man_addrs' => 'lldp:1.4.192.168.88.1'])]);
snapshot($pdo, 1003, 101, 2, CLOCK + 50, [['if_index' => 1, 'rem_sysname' => $MK, 'rem_man_addrs' => 'cdp:1:c0:a8:58:01', 'rem_port' => 'bridge/ether1', 'rem_port_type' => 'interfaceName', 'loc_chassis' => $R, 'source' => 'cdp'], $cdp_text]);
run_ingest($dsn, $user, $password);
$dm = device_id($pdo, $MK);
$dl = device_id($pdo, 'MikroTik');
$dt = (int) scalar($pdo, "SELECT id FROM topo_nodes WHERE type='device' AND id NOT IN (".(int) $dm.','.(int) $dl.") AND ".TopologyJson::text('attrs', '$.sysname')." = 'MikroTik'");
check($dm !== null && $dl !== null && $dt > 0 && dev_count($pdo) === 4, 'LLDP local, LLDP MAC M, CDP id M, CDP text id MikroTik -> three Devices (the local one, M, and the Device of the text claim) and the reporter');
check(dev_attrs($pdo, $dt)['chassis_id'] === null && isset(dev_attrs($pdo, $dt)['scope_ports']), 'the text CDP claim (MikroTik is a default name, 0.16: no key) matches two LLDP claims that are two Devices: no guess, a Device of the port');
$group = static fn (int $id): array => array_values(array_map(static fn (array $c): int => (int) $c['device_id'], array_filter(candidates($pdo, $id), static fn (array $c): bool => $c['reason'] === 'same_address')));
$members = [$dm, $dl, $dt];
sort($members);
$got = array_merge([$dt], $group($dt));
sort($got);
check($got === $members, 'same_address on the group: the Device of the text claim is a candidate with both others');
run_ingest($dsn, $user, $password);
check(dev_count($pdo) === 4, 'the next run makes no fourth Device (the text claim finds its Device of the port)');
$r = CTopologyPrototype::mergeGroup((string) $dm, [(string) $dl, (string) $dt], 'Admin');            // keep M
check(!exists($pdo, $dl) && !exists($pdo, $dt), 'Merge a group (keep M): the others are gone');
run_ingest($dsn, $user, $password);
run_ingest($dsn, $user, $password);
check(dev_count($pdo) === 2 && (int) scalar($pdo, "SELECT COUNT(*) FROM topo_edges WHERE type = 'physical_link'") === 1 && (int) scalar($pdo, 'SELECT COUNT(DISTINCT device_id) FROM topo_observations') === 1
	&& !array_diff(array_unique($pdo->query('SELECT outcome FROM topo_observations')->fetchAll(PDO::FETCH_COLUMN)), ['applied']),
	'the next runs: both LLDP claims and both CDP claims are M, one Device, one link, every claim applied');
$before = fingerprint($pdo);
for ($i = 0; $i < 3; $i++) {
	run_ingest($dsn, $user, $password);
}
check($before === fingerprint($pdo) && dev_count($pdo) === 2, 'five runs in all: nothing changes after the merge');

// a port with two chassis claims of two different Devices and a CDP claim without a chassis
reset_all($pdo);
setup_r($pdo, $R);
$P1 = 'b0:00:00:00:00:51';
$P2 = 'b0:00:00:00:00:52';
$row = static fn (string $name, string $chassis, string $ip): array => ['if_index' => 1, 'rem_sysname' => $name, 'rem_port' => 'Gi0/1', 'rem_port_type' => 'interfaceName', 'loc_chassis' => $R,
	'rem_chassis' => $chassis, 'rem_chassis_type' => 'macAddress', 'rem_mgmt_ip' => $ip, 'source' => 'lldp'];
$cdp = static fn (?string $name, string $ip): array => ['if_index' => 1, 'rem_port' => 'Gi0/1', 'rem_port_type' => 'interfaceName', 'loc_chassis' => $R, 'rem_mgmt_ip' => $ip, 'source' => 'cdp'] + ($name !== null ? ['rem_sysname' => $name] : []);
snapshot($pdo, 1002, 101, 2, CLOCK + 50, [$row('AA', $P1, '10.9.0.1'), $row('BB', $P2, '10.9.0.2')]);
snapshot($pdo, 1003, 101, 2, CLOCK + 50, [$cdp('AA', '10.9.0.1')]);
run_ingest($dsn, $user, $password);
$d1 = device_id($pdo, $P1);
$d2 = device_id($pdo, $P2);
check($d1 !== null && $d2 !== null && dev_count($pdo) === 3 && (int) scalar($pdo, 'SELECT device_id FROM topo_observations WHERE itemid = 1003') === $d1,
	'two LLDP claims of two Devices and a CDP claim that matches only one of them (address and name) -> that Device, no new Device');
reset_all($pdo);
setup_r($pdo, $R);
snapshot($pdo, 1002, 101, 2, CLOCK + 50, [$row('AA', $P1, '10.9.0.9'), $row('BB', $P2, '10.9.0.9')]);
snapshot($pdo, 1003, 101, 2, CLOCK + 50, [$cdp(null, '10.9.0.9')]);
run_ingest($dsn, $user, $password);
$d1 = device_id($pdo, $P1);
$d2 = device_id($pdo, $P2);
$on = (int) scalar($pdo, 'SELECT device_id FROM topo_observations WHERE itemid = 1003');
check($d1 !== null && $d2 !== null && dev_count($pdo) === 4 && $on > 0 && !in_array($on, [$d1, $d2], true),
	'the CDP claim (address only) matches both LLDP claims, which are two Devices -> its own Device of the port');

echo "\n=== 15: scope_ports (model 2.52, section 3.2, 6.7.1, 6.7.5; task 067): a neighbor without a chassis on two reporter ports; the name is a default name (2.55: another name is a key and one Device) ===\n";
reset_all($pdo);
add_host($pdo, 101, 'SwR', 'Switch R', '10.0.0.1');
API::$visible[] = 101;
snapshot($pdo, 1001, 101, 1, CLOCK, [['if_index' => 1, 'name' => 'Gi0/1', 'loc_chassis' => $R], ['if_index' => 2, 'name' => 'Gi0/2', 'loc_chassis' => $R]]);
$ap = static fn (int $if): array => ['if_index' => $if, 'rem_sysname' => 'Switch', 'rem_mgmt_ip' => '10.0.0.20', 'rem_port' => 'eth'.($if - 1), 'rem_port_type' => 'interfaceName', 'loc_chassis' => $R, 'source' => 'cdp'];
snapshot($pdo, 1003, 101, 2, CLOCK + 50, [$ap(1), $ap(2)]);
run_ingest($dsn, $user, $password);
$aps = array_map('intval', $pdo->query("SELECT id FROM topo_nodes WHERE type='device' AND ".TopologyJson::text('attrs', '$.sysname')." = 'Switch' ORDER BY id")->fetchAll(PDO::FETCH_COLUMN));
check(count($aps) === 2 && dev_count($pdo) === 3, 'a neighbor without a chassis on two reporter ports: two Devices (a Device is searched only on the port of its claim)');
$ports_of = static function (int $id) use ($pdo): array {
	$a = dev_attrs($pdo, $id);
	return array_map('intval', $a['scope_ports'] ?? (isset($a['scope_port']) ? [$a['scope_port']] : []));
};
check(count($ports_of($aps[0])) === 1 && count($ports_of($aps[1])) === 1 && $ports_of($aps[0]) !== $ports_of($aps[1]) && isset(dev_attrs($pdo, $aps[0])['scope_ports']) && !isset(dev_attrs($pdo, $aps[0])['scope_port']),
	'each Device has scope_ports = [its port]');
$reasons = array_map(static fn (array $c): string => $c['reason'], candidates($pdo, $aps[0]));
sort($reasons);
check($reasons === ['same_address', 'same_name'], 'the pair is a candidate (same_address and same_name)', $reasons);
CTopologyPrototype::mergeDevices((string) $aps[0], (string) $aps[1], 'Admin');
check(!exists($pdo, $aps[1]) && count($ports_of($aps[0])) === 2, 'merge: the kept Device has the union of the two sets (§6.7.5)', $ports_of($aps[0]));
$state = '';
for ($i = 0; $i < 5; $i++) {
	run_ingest($dsn, $user, $password);
	if ($i >= 1) {
		$state = $state === '' ? fingerprint($pdo) : ($state === fingerprint($pdo) ? $state : 'changed');
	}
}
check(dev_count($pdo) === 2 && (int) scalar($pdo, "SELECT COUNT(*) FROM topo_edges WHERE type IN ('physical_link', 'device_link')") === 2 && $state !== 'changed',
	'the next five runs: one Device Switch, two links, no new Device, the runs 2-5 change nothing (P1)', [dev_count($pdo), $state === 'changed']);
// the upgrade: scope_port P -> scope_ports [P], idempotent
$pdo->exec("UPDATE topo_nodes SET attrs = JSON_REMOVE(JSON_SET(attrs, '\$.scope_port', 7), '\$.scope_ports') WHERE id = ".(int) $aps[0]);
run_ingest($dsn, $user, $password);
$a = dev_attrs($pdo, $aps[0]);
check(isset($a['scope_ports']) && !isset($a['scope_port']) && in_array(7, $a['scope_ports'], true), 'upgrade: scope_port 7 becomes scope_ports [7]', $a);
$f = fingerprint($pdo);
run_ingest($dsn, $user, $password);
check(fingerprint($pdo) === $f, 'the upgrade is idempotent');

echo "\n=== 16: a merge moves the device id keys (model 2.55 section 6.7.0; task 074) ===\n";
reset_all($pdo);
$k1 = device($pdo, null, null, 'Core-A');
$k2 = device($pdo, null, null, 'Core-B');
foreach ([[$k1, 'cdp:server:core-a'], [$k2, 'cdp:server:core-b']] as [$id, $key]) {
	$pdo->prepare("INSERT INTO topo_identity_keys (device_id, `key`, kind, first_seen, replaced) VALUES (?, ?, 'cdp', 1, 0)")->execute([$id, $key]);
}
CTopologyPrototype::mergeDevices((string) $k1, (string) $k2, 'Admin');
check(!exists($pdo, $k2) && $pdo->query('SELECT `key` FROM topo_identity_keys WHERE device_id = '.(int) $k1." AND kind = 'cdp' ORDER BY `key`")->fetchAll(PDO::FETCH_COLUMN) === ['cdp:server:core-a', 'cdp:server:core-b'],
	'the kept Device has both device id keys');

echo "\n=== 17: key_shared — a neighbor's chassis key or cdp key on several Devices (model 2.58 section 6.7.5; task 077) ===\n";
$key_shared = static function (int $id): array {
	global $pdo;
	return array_values(array_filter(candidates($pdo, $id), static fn (array $c): bool => $c['reason'] === 'key_shared'));
};
$chassis_key = 'chassis:mac:'.$X;
reset_all($pdo);
setup_r($pdo, $R);
run_ingest($dsn, $user, $password);
$A = device($pdo, $X, null, 'N');          // old data: the chassis X on two Devices
$B = device($pdo, $X, null, 'N-old');
snapshot($pdo, 1002, 101, 2, CLOCK + 50, [nbr_row($R, 'N', $X, null)]);
run_ingest($dsn, $user, $password);
check(scalar($pdo, 'SELECT outcome FROM topo_observations WHERE itemid = 1002') === 'ambiguous', 'the claim of the shared chassis key stays ambiguous (as before)');
check(json_same($key_shared($A), [['device_id' => $B, 'reason' => 'key_shared', 'key' => $chassis_key, 'value' => $X]])
	&& json_same($key_shared($B), [['device_id' => $A, 'reason' => 'key_shared', 'key' => $chassis_key, 'value' => $X]]), 'both Devices have the candidate key_shared, key = the chassis key, value = the chassis as sent');
$fp = fingerprint($pdo);
for ($i = 0; $i < 3; $i++) {
	run_ingest($dsn, $user, $password);
}
check(fingerprint($pdo) === $fp, 'the next runs keep the candidates (nothing changes)');
$scope = array_map('intval', CTopologyPrototype::duplicatesScope(null));
check(in_array($A, $scope, true) && in_array($B, $scope, true), 'the filter "Possible duplicates only" has both Devices');
CTopologyPrototype::mergeDevices((string) $A, (string) $B, 'Admin');
run_ingest($dsn, $user, $password);
check(!exists($pdo, $B) && $key_shared($A) === [] && scalar($pdo, 'SELECT outcome FROM topo_observations WHERE itemid = 1002') !== 'ambiguous', 'after a merge: one Device, no candidate, the claim is resolved');
// "Not the same device"
reset_all($pdo);
setup_r($pdo, $R);
run_ingest($dsn, $user, $password);
$A = device($pdo, $X, null, 'N');
$B = device($pdo, $X, null, 'N-old');
snapshot($pdo, 1002, 101, 2, CLOCK + 50, [nbr_row($R, 'N', $X, null)]);
run_ingest($dsn, $user, $password);
CTopologyPrototype::dismissDuplicate((string) $A, (string) $B, 'Admin');
run_ingest($dsn, $user, $password);
check($key_shared($A) === [] && $key_shared($B) === [] && CTopologyPrototype::duplicatesScope(null) === [], 'after "Not the same device": no candidate, the pair is not drawn');
CTopologyPrototype::revokeDismissal((string) $A, (string) $B);
run_ingest($dsn, $user, $password);
check(count($key_shared($A)) === 1 && count($key_shared($B)) === 1, 'the revocation brings the candidate back');
// a shared cdp key
reset_all($pdo);
setup_r($pdo, $R);
run_ingest($dsn, $user, $password);
$A = device($pdo, null, null, 'Core');
$B = device($pdo, null, null, 'Core');
foreach ([$A, $B] as $id) {
	$pdo->prepare("INSERT INTO topo_identity_keys (device_id, `key`, kind, first_seen, replaced) VALUES (?, 'cdp:server:core', 'cdp', 1, 0)")->execute([$id]);
}
snapshot($pdo, 1002, 101, 2, CLOCK + 50, [nbr_row($R, 'Core', null, null, 'Gi0/1', 'cdp')]);
run_ingest($dsn, $user, $password);
check(json_same($key_shared($A), [['device_id' => $B, 'reason' => 'key_shared', 'key' => 'cdp:server:core', 'value' => 'Core']])
	&& json_same($key_shared($B), [['device_id' => $A, 'reason' => 'key_shared', 'key' => 'cdp:server:core', 'value' => 'Core']]), 'a shared cdp key: the candidate on both Devices, key = the cdp key, value = the device id');
CTopologyPrototype::mergeDevices((string) $A, (string) $B, 'Admin');
run_ingest($dsn, $user, $password);
check($key_shared($A) === [], 'after a merge the candidate is gone');

// 2.114 (task 136): the lists are written in batches of 500 Devices (one UPDATE for each batch): 1200 Devices (600 pairs of one name, no chassis) cross two batch edges
echo "\n=== batches: 1200 Devices with a candidate, the lists are what the evidence says ===\n";
reset_all($pdo);
setup_r($pdo, $R);
$pairs = [];
for ($i = 1; $i <= 600; $i++) {
	$pairs[$i] = [device($pdo, null, null, 'twin-'.$i), device($pdo, null, null, 'twin-'.$i)];
}
run_ingest($dsn, $user, $password);
$bad = 0;
foreach ($pairs as $i => [$one, $other]) {
	foreach ([[$one, $other], [$other, $one]] as [$x, $y]) {
		$c = candidates($pdo, $x);
		if (count($c) !== 1 || ($c[0]['reason'] ?? '') !== 'same_name' || ($c[0]['device_id'] ?? 0) !== $y || ($c[0]['value'] ?? '') !== 'twin-'.$i) {
			$bad++;
		}
	}
}
check($bad === 0, 'every one of the 1200 Devices lists its twin with reason same_name and the name key (batches of 500)');
$fp = fingerprint($pdo);
$r = run_ingest($dsn, $user, $password);
check(fingerprint($pdo) === $fp && ($r['summary']['duplicate_candidates']['new'] ?? -1) === 0 && ($r['summary']['duplicate_candidates']['pairs'] ?? -1) === 600, 'a second run: nothing written, no new pair, 600 pairs');

/** New rows and clock for a rule that has a snapshot; the observations stay (REPLACE INTO items of snapshot() would delete them by the foreign key). */
function resnap(PDO $pdo, int $itemid, int $clock, array $rows): void {
	$json = json_encode($rows, JSON_THROW_ON_ERROR);
	$pdo->prepare('UPDATE topo_lld_snapshot SET clock = ?, rows_hash = ?, rows_json = ?, rows_total = ?, rows_valid = ? WHERE itemid = ?')
		->execute([$clock, hash('sha256', $json), $json, count($rows), count($rows), $itemid]);
}

echo "\n=== old snapshot (2.128): an observation of an old snapshot keeps its Device and decides nothing: no same_address candidate ===\n";
reset_all($pdo);
setup_r($pdo, $R);
run_ingest($dsn, $user, $password);
$A = device($pdo, $X, null, 'N');
$B = device($pdo, $LY, null, 'N2');
snapshot($pdo, 1002, 101, 2, CLOCK + 50, [nbr_row($R, 'N', $X, '10.5.5.1'), nbr_row($R, 'N2', $LY, '10.5.5.2')]);
run_ingest($dsn, $user, $password);
check(candidates($pdo, $A) === [] && candidates($pdo, $B) === [] && (int) scalar($pdo, "SELECT COUNT(*) FROM topo_observations WHERE device_id IN (?, ?) AND outcome <> 'old_snapshot'", [$A, $B]) === 2,
	'two Devices, two addresses: no candidate; both observations name their Device');
// the rule stops answering: its snapshot is old, and its rows (now with one address) keep the two Devices
resnap($pdo, 1002, time() - 3 * 604800, [nbr_row($R, 'N', $X, $IP), nbr_row($R, 'N2', $LY, $IP)]);
run_ingest($dsn, $user, $password);
check((int) scalar($pdo, "SELECT COUNT(*) FROM topo_observations WHERE outcome = 'old_snapshot' AND device_id IN (?, ?)", [$A, $B]) === 2, 'the rule is old: its two observations are old_snapshot and keep their Devices');
check(candidates($pdo, $A) === [] && candidates($pdo, $B) === [] && exists($pdo, $A) && exists($pdo, $B), 'two old observations with the same address give no same_address candidate and no merge');
$fp = fingerprint($pdo);
run_ingest($dsn, $user, $password);
check(fingerprint($pdo) === $fp, 'a second run changes nothing');
// the reporter answers again with the same address: now the candidate is made (the control: the rows count when they are current)
resnap($pdo, 1002, CLOCK + 60, [nbr_row($R, 'N', $X, $IP), nbr_row($R, 'N2', $LY, $IP)]);
run_ingest($dsn, $user, $password);
check(json_same(candidates($pdo, $A), [['device_id' => $B, 'reason' => 'same_address', 'key' => 'address', 'value' => $IP]]), 'control: the same rows of a current snapshot make the candidate');

echo "\n=== old snapshot (2.128): an old observation is no input of the match of a keyless claim (§6.7.1) ===\n";
$run_case = static function (bool $old) use ($pdo, $dsn, $user, $password, $R): array {
	reset_all($pdo);
	setup_r($pdo, $R);
	snapshot($pdo, 1002, 101, 2, CLOCK + 50, [nbr_row($R, 'KeylessOne', null, '10.7.7.1')]);
	run_ingest($dsn, $user, $password);
	$k = (int) scalar($pdo, "SELECT id FROM topo_nodes WHERE type = 'device' AND ".TopologyJson::text('attrs', '$.sysname')." = 'KeylessOne'");
	// the rule 1002 now says the same Device has the address 10.7.7.9 (old or current), and a second rule claims 10.7.7.9 under another name on the same port
	resnap($pdo, 1002, $old ? time() - 3 * 604800 : CLOCK + 60, [nbr_row($R, 'KeylessOne', null, '10.7.7.1') + ['rem_man_addrs' => 'lldp:1.4.10.7.7.9']]);
	run_ingest($dsn, $user, $password);      // the rule 1002 is old now, and the observation of the run before is replaced by its old_snapshot row
	snapshot($pdo, 1003, 101, 2, CLOCK + 60, [nbr_row($R, '', null, '10.7.7.9', 'Gi0/1', 'cdp')]);
	run_ingest($dsn, $user, $password);
	return [$k, (int) scalar($pdo, "SELECT COUNT(*) FROM topo_nodes WHERE type = 'device' AND ".TopologyJson::text('attrs', '$.sysname')." IN ('KeylessOne', '')"),
		(int) scalar($pdo, "SELECT COUNT(*) FROM topo_observations WHERE itemid = 1002 AND outcome = 'old_snapshot' AND device_id = ?", [$k])];
};
[$k_old, $devices_old, $kept_old] = $run_case(true);
check($kept_old === 1, 'the old observation keeps its keyless Device', [$k_old, $kept_old]);
check($devices_old === 2, 'the address of an old observation does not match a new claim of another name on the port: two Devices', $devices_old);
[, $devices_current] = $run_case(false);
check($devices_current === 1, 'control: the same address in a current observation does match: one Device', $devices_current);

echo "\n=== old snapshot (2.128): a merge moves the Device of an old observation to the kept Device ===\n";
reset_all($pdo);
setup_r($pdo, $R);
run_ingest($dsn, $user, $password);
$A = device($pdo, $X, null, 'N');
$B = device($pdo, $LY, null, 'N2');
snapshot($pdo, 1002, 101, 2, CLOCK + 50, [nbr_row($R, 'N', $X, '10.5.5.1'), nbr_row($R, 'N2', $LY, '10.5.5.2')]);
run_ingest($dsn, $user, $password);
resnap($pdo, 1002, time() - 3 * 604800, [nbr_row($R, 'N', $X, '10.5.5.1'), nbr_row($R, 'N2', $LY, '10.5.5.2')]);
run_ingest($dsn, $user, $password);
check((int) scalar($pdo, "SELECT COUNT(*) FROM topo_observations WHERE outcome = 'old_snapshot' AND device_id IN (?, ?)", [$A, $B]) === 2, 'two old observations, one for each Device');
login();
CTopologyPrototype::mergeDevices((string) $A, (string) $B, 'Admin');
check((int) scalar($pdo, "SELECT COUNT(*) FROM topo_observations WHERE outcome = 'old_snapshot' AND device_id = ?", [$A]) === 2 && !exists($pdo, $B), 'after the merge both old observations name the kept Device');
$fp = fingerprint($pdo);
run_ingest($dsn, $user, $password);
check(fingerprint($pdo) === $fp && (int) scalar($pdo, "SELECT COUNT(*) FROM topo_observations WHERE outcome = 'old_snapshot' AND device_id = ?", [$A]) === 2, 'a run after the merge changes nothing: they still name the kept Device');

echo "\nAll duplicate candidate checks passed.\n";
