#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * test_decisions.php — the operator's decisions as records (topology-1-model.md §6.7.8, 2.106; task 129): the actions write records, a run applies them, the topology can be built again from the
 * snapshots and the records (the rebuild property), a merge record that is deleted separates the Devices, merges chain and a `not_same` wins, the upgrade of data made the old way writes the records.
 *
 * Same method as test_duplicate_candidates.php: rows straight into topo_lld_snapshot, the REAL ingest.php as a subprocess, the operator actions of CTopologyPrototype on the same tables.
 * **It reads the database directly** (the state compared by the rebuild check is in the tables: this checks storage).
 *
 * Usage: test_decisions.php <PDO DSN> <database user> [password]
 * Expects a THROWAWAY database (see test_duplicate_candidates.php).
 */

function fail_test(string $message): void {
	fwrite(STDERR, "FAIL: {$message}\n");
	exit(1);
}

$checks = 0;
function check(bool $condition, string $description, $detail = null): void {
	global $checks;
	$checks++;
	if (!$condition) {
		fail_test($description.($detail !== null ? ' '.json_encode($detail, JSON_UNESCAPED_SLASHES) : ''));
	}
	echo "  ok: {$description}\n";
}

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
		'items', 'globalmacro', 'proxy', 'hosts', 'topo_decision'] as $table) {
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


// ---- the Zabbix PHP layer against the test database ----
$ui = realpath(__DIR__.'/../../../ui');
chdir($ui);
set_include_path($ui);
require_once 'include/classes/core/CAutoloader.php';

/** Stub of the API facade: only the visible hosts matter to the topology classes. */
class API {
	public static array $visible = [];
	public static array $visible_proxies = [];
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

	public static function Proxy() {
		return new class {
			public function get($options) {
				return array_map(static fn ($id): array => ['proxyid' => (string) $id], array_values(array_intersect(API::$visible_proxies, array_map('intval', $options['proxyids'] ?? API::$visible_proxies))));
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
	API::$visible_proxies = [];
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
// helpers of this test
// ============================================================================================================
require_once __DIR__.'/../topology_json.inc.php';
require_once __DIR__.'/decision_state.php';
$TOOL = __DIR__.'/decision_tool.php';
$MAC = static fn (string $c): string => 'c0:00:00:00:00:'.$c;      // the MAC of a neighbor
$tool = static function (string ...$arguments) use ($dsn, $user, $password, $TOOL): array {
	$cmd = array_merge([PHP_BINARY, $TOOL, '--pdo-dsn', $dsn, '--pdo-user', $user, '--pdo-password='.$password], $arguments);
	$process = proc_open($cmd, [1 => ['pipe', 'w'], 2 => ['pipe', 'w']], $pipes);
	$out = stream_get_contents($pipes[1]);
	stream_get_contents($pipes[2]);
	proc_close($process);
	return array_values(array_filter(explode("\n", trim($out))));
};
function records(PDO $pdo, ?string $kind = null): array {
	$rows = $pdo->query('SELECT decisionid, kind, key_a, key_b, hostid, proxyid, keys_b FROM topo_decision ORDER BY decisionid')->fetchAll(PDO::FETCH_ASSOC);
	return array_values(array_filter($rows, static fn (array $r): bool => $kind === null || $r['kind'] === $kind));
}

/** The reporter R (host 101) with four ports and the neighbors $nbr = [if_index => [mac, sysname]] on them (one LLDP row each). */
function network(PDO $pdo, string $R, array $nbr, int $clock = CLOCK): void {
	add_host($pdo, 101, 'SwR', 'Switch R', '10.0.0.1');
	API::$visible[] = 101;
	snapshot($pdo, 1001, 101, 1, $clock, array_map(static fn (int $i): array => ['if_index' => $i, 'name' => 'Gi0/'.$i, 'if_type' => '6', 'admin_status' => '1', 'oper_status' => '1', 'loc_chassis' => $R], [1, 2, 3, 4]));
	$rows = [];
	foreach ($nbr as $if_index => [$mac, $name]) {
		$rows[] = ['if_index' => $if_index, 'rem_chassis' => $mac, 'rem_chassis_type' => 'macAddress', 'rem_sysname' => $name, 'rem_port' => 'Eth'.$if_index, 'rem_port_type' => 'interfaceName', 'source' => 'lldp', 'loc_chassis' => $R];
	}
	snapshot($pdo, 1002, 101, 2, $clock + 10, $rows);
}

/** Delete the topology tables except topo_decision (manual links and acknowledgments: none in these tests) and run once. */
function rebuild(PDO $pdo, string $dsn, string $user, string $password): array {
	$pdo->exec('SET FOREIGN_KEY_CHECKS = 0');
	foreach (['topo_identity_keys', 'topo_observations', 'topo_edges', 'topo_nodes'] as $t) {
		$pdo->exec("DELETE FROM {$t}");
	}
	$pdo->exec('SET FOREIGN_KEY_CHECKS = 1');
	return run_ingest($dsn, $user, $password);
}

$AM = $MAC('0a'); $BM = $MAC('0b'); $CM = $MAC('0c'); $DM = $MAC('0d');
$KEY = static fn (string $mac): string => 'chassis:mac:'.$mac;

// ============================================================================================================
echo "\n=== 1: the actions write records; the topology is built again from the snapshots and the records ===\n";
reset_all($pdo);
network($pdo, $R, [1 => [$AM, 'a'], 2 => [$BM, 'b'], 3 => [$CM, 'c'], 4 => [$DM, 'd']]);
add_host($pdo, 201, 'HostD', 'Host of D', null);
API::$visible[] = 201;
run_ingest($dsn, $user, $password);
$a = device_id($pdo, $AM); $b = device_id($pdo, $BM); $c = device_id($pdo, $CM); $d = device_id($pdo, $DM);
check($a !== null && $b !== null && $c !== null && $d !== null && records($pdo) === [], 'four neighbor Devices, no record yet');
CTopologyPrototype::mergeDevices((string) $a, (string) $b, 'Admin');
$merge = records($pdo, 'merge');
check(count($merge) === 1 && $merge[0]['key_a'] === $KEY($AM) && $merge[0]['key_b'] === $KEY($BM) && json_decode($merge[0]['keys_b'], true) === [$KEY($BM)], 'Merge writes a merge record: key_a the kept Device, key_b the removed one, keys_b all its keys', $merge);
CTopologyPrototype::dismissDuplicate((string) $a, (string) $c, 'Admin');
$ns = records($pdo, 'not_same');
check(count($ns) === 1 && [$ns[0]['key_a'], $ns[0]['key_b']] === [$KEY($AM), $KEY($CM)], 'Not the same device writes a not_same record by the natural keys (sorted)', $ns);
CTopologyPrototype::promote((string) $d, 'host', '201');
$as = records($pdo, 'associate');
check(count($as) === 1 && $as[0]['key_a'] === $KEY($DM) && (string) $as[0]['hostid'] === '201' && $as[0]['proxyid'] === null, 'a manual association writes an associate record', $as);
$r = run_ingest($dsn, $user, $password);
check(($r['summary']['decisions']['merge'] ?? -1) === 1 && ($r['summary']['decisions_ambiguous'] ?? [1]) === [] && ($r['summary']['decisions_conflict'] ?? [1]) === [], 'a run reads the records and lists nothing');
check(device_id($pdo, $BM) === null && dev_attrs($pdo, $a)['replaced_chassis'] === [$BM], 'the removed Device is gone; its chassis is a replaced chassis of the kept one (the visible result of the merge is as before)');
check(array_column(dev_attrs($pdo, $a)['duplicate_dismissed'] ?? [], 'device_id') === [$c], 'attrs.duplicate_dismissed is computed from the records and lists the pair');
$view1 = state_view($pdo);
$stable = static fn (PDO $pdo): string => md5(json_encode([
	$pdo->query('SELECT id, type, device_id, attrs FROM topo_nodes ORDER BY id')->fetchAll(PDO::FETCH_ASSOC),
	$pdo->query('SELECT id, src_id, dst_id, attrs FROM topo_edges ORDER BY id')->fetchAll(PDO::FETCH_ASSOC),
	$pdo->query('SELECT device_id, `key`, replaced FROM topo_identity_keys ORDER BY device_id, `key`')->fetchAll(PDO::FETCH_ASSOC)]));
$fp = $stable($pdo);
$r = run_ingest($dsn, $user, $password);
check($stable($pdo) === $fp, 'a second run changes nothing (ids and values; the time of the last write is not a value: two claims of one merged Device each refresh its display attributes)');
$r = rebuild($pdo, $dsn, $user, $password);
$view2 = state_view($pdo);
check(diff_views($view1, $view2) === [], 'the rebuild: the Devices, their keys, replaced chassis, representation, candidates, dismissed pairs and the active links are equal to those before', diff_views($view1, $view2));
check(($r['summary']['decisions_ambiguous'] ?? [1]) === [] && records($pdo) !== [], 'the rebuild lists nothing and the records stay');
check(count($view2['devices']) === 4 && array_key_exists($KEY($AM), $view2['devices']) && !array_key_exists($KEY($BM), $view2['devices']), 'one Device for A and B after the rebuild (4 Devices with the reporter)', array_keys($view2['devices']));
$d2 = device_id($pdo, $DM);
check($d2 !== null && scalar($pdo, 'SELECT represented_by_matched_by FROM topo_nodes WHERE id=?', [$d2]) === 'manual', 'the association is applied again (matched_by manual)');

// ============================================================================================================
echo "\n=== 2: separation: the merge record is deleted, the next run finds two Devices ===\n";
$out = $tool('delete-merge', $KEY($BM));
check(count($out) === 1 && records($pdo, 'merge') === [], 'the tool deletes the merge record', $out);
$r = run_ingest($dsn, $user, $password);
$a = device_id($pdo, $AM); $b = device_id($pdo, $BM);
$keys_a = array_keys($pdo->query('SELECT `key` AS k, 1 FROM topo_identity_keys WHERE device_id='.(int) $a)->fetchAll(PDO::FETCH_KEY_PAIR));
$keys_b = array_keys($pdo->query('SELECT `key` AS k, 1 FROM topo_identity_keys WHERE device_id='.(int) $b)->fetchAll(PDO::FETCH_KEY_PAIR));
check($a !== null && $b !== null && $a !== $b, 'two Devices again', [$a, $b]);
check($keys_a === [$KEY($AM)] && $keys_b === [$KEY($BM)], 'each Device has its own key', [$keys_a, $keys_b]);
$links = state_view($pdo)['links'];
check(count(array_filter($links, static fn (string $l): bool => str_contains($l, $KEY($AM)))) === 1 && count(array_filter($links, static fn (string $l): bool => str_contains($l, $KEY($BM)))) === 1, 'each Device has its own link, from the snapshots', $links);
check(!isset(dev_attrs($pdo, $a)['replaced_chassis']) && !isset(dev_attrs($pdo, $a)['merged_keys']), 'the kept Device has no replaced chassis and no merged keys of the removed one any more', dev_attrs($pdo, $a));
check(($r['summary']['decisions_ambiguous'] ?? [1]) === [], 'nothing is listed');

// ============================================================================================================
echo "\n=== 3: chain and conflict ===\n";
reset_all($pdo);
network($pdo, $R, [1 => [$AM, 'a'], 2 => [$BM, 'b'], 3 => [$CM, 'c']]);
run_ingest($dsn, $user, $password);
$ins = $pdo->prepare('INSERT INTO topo_decision (kind, key_a, key_b, keys_b, created_at) VALUES (?, ?, ?, ?, ?)');
$ins->execute(['merge', $KEY($AM), $KEY($BM), json_encode([$KEY($BM)]), time()]);
$ins->execute(['merge', $KEY($BM), $KEY($CM), json_encode([$KEY($CM)]), time()]);
$r = rebuild($pdo, $dsn, $user, $password);
$view = state_view($pdo);
$not_reporter = static fn (array $v): array => array_values(array_filter(array_keys($v['devices']), static fn (string $k): bool => $k !== 'chassis:mac:'.$R));
check(count($not_reporter($view)) === 1, 'A = B and B = C: one Device for the three (and the reporter)', array_keys($view['devices']));
check(count($view['devices'][$not_reporter($view)[0] ?? '']['keys'] ?? []) === 3, 'it holds the three keys', $view['devices'][$not_reporter($view)[0] ?? ''] ?? null);
$ins->execute(['not_same', $KEY($AM), $KEY($CM), null, time()]);
$r = rebuild($pdo, $dsn, $user, $password);
$view = state_view($pdo);
check(count($not_reporter($view)) === 2, 'with a not_same of A and C the three are two Devices: A and C are not joined', $not_reporter($view));
check(count($r['summary']['decisions_conflict'] ?? []) === 1, 'the conflict is listed in the run summary', $r['summary']['decisions_conflict'] ?? null);
check(count(array_filter($r['summary']['attention'] ?? [], static fn (array $l): bool => $l['kind'] === 'decision_conflict')) === 1, 'and in "Needs attention"', array_column($r['summary']['attention'] ?? [], 'kind'));
$sizes = array_map(static fn (string $k): int => count($view['devices'][$k]['keys']), $not_reporter($view));
sort($sizes);
check($sizes === [1, 2], 'A and B are one Device (the merge before the conflict holds), C is the other one', $sizes);

// ============================================================================================================
echo "\n=== 4: a key that finds several Devices: the record does nothing and is listed ===\n";
reset_all($pdo);
network($pdo, $R, [1 => [$AM, 'a'], 2 => [$BM, 'b']]);
run_ingest($dsn, $user, $password);
$pdo->prepare('INSERT INTO topo_decision (kind, key_a, key_b, keys_b, created_at) VALUES (?, ?, ?, ?, ?)')->execute(['merge', $KEY($AM), $KEY($BM), json_encode([$KEY($BM)]), time()]);
$r = run_ingest($dsn, $user, $password);
check(device_id($pdo, $AM) !== null && device_id($pdo, $BM) !== null && device_id($pdo, $AM) !== device_id($pdo, $BM), 'the two Devices exist as two (no guess)');
check(count($r['summary']['decisions_ambiguous'] ?? []) >= 1 && count(array_filter($r['summary']['attention'] ?? [], static fn (array $l): bool => $l['kind'] === 'decision_ambiguous')) >= 1, 'the record is listed in "Needs attention"', $r['summary']['decisions_ambiguous'] ?? null);
$pdo->exec('DELETE FROM topo_decision');
$pdo->prepare('INSERT INTO topo_decision (kind, key_a, key_b, created_at) VALUES (?, ?, ?, ?)')->execute(['merge', 'chassis:mac:ff:ff:ff:00:00:99', 'chassis:mac:ff:ff:ff:00:00:98', time()]);
$r = run_ingest($dsn, $user, $password);
check(($r['summary']['decisions_ambiguous'] ?? [1]) === [] && records($pdo) !== [], 'a record whose keys find no Device does nothing and stays');

// ============================================================================================================
echo "\n=== 5: accept new chassis ===\n";
reset_all($pdo);
$M1 = 'd0:00:00:00:00:01'; $M2 = 'd0:00:00:00:00:02';
add_host($pdo, 101, 'SwR', 'Switch R', '10.0.0.1');
API::$visible[] = 101;
add_host($pdo, 102, 'SwS', 'Switch S', '10.0.0.2');
API::$visible[] = 102;
snapshot($pdo, 1001, 101, 1, CLOCK, [['if_index' => 1, 'name' => 'Gi0/1', 'loc_chassis' => $R]]);
snapshot($pdo, 1011, 102, 1, CLOCK, [['if_index' => 1, 'name' => 'Gi0/1', 'loc_chassis' => $M1]]);
run_ingest($dsn, $user, $password);
snapshot($pdo, 1011, 102, 1, CLOCK + 100, [['if_index' => 1, 'name' => 'Gi0/1', 'loc_chassis' => $M2]]);
run_ingest($dsn, $user, $password);
$s = device_id($pdo, $M1);
check($s !== null && array_column(candidates($pdo, $s), 'reason') === ['reporter_chassis_change'], 'the reporter reports a new chassis: a candidate reporter_chassis_change');
CTopologyPrototype::acceptChassis((string) $s, 'Admin');
$ac = records($pdo, 'accept_chassis');
check(count($ac) === 1 && $ac[0]['key_a'] === $KEY($M1) && $ac[0]['key_b'] === $KEY($M2), 'Accept new chassis writes an accept_chassis record: key_a the Device before, key_b the new chassis key', $ac);
run_ingest($dsn, $user, $password);
$view1 = state_view($pdo);
$r = rebuild($pdo, $dsn, $user, $password);
$view2 = state_view($pdo);
check(diff_views($view1, $view2) === [], 'the rebuild gives the same Device: the new chassis is its key, the old one a replaced chassis', diff_views($view1, $view2));
check(($view2['devices'][$KEY($M2)]['replaced_chassis'] ?? null) === [$M1] && in_array($KEY($M1).':1', $view2['devices'][$KEY($M2)]['keys'] ?? [], true), 'the old chassis is replaced on the Device', $view2['devices'][$KEY($M2)] ?? null);

// ============================================================================================================
echo "\n=== 6: the upgrade of data made the old way ===\n";
reset_all($pdo);
network($pdo, $R, [1 => [$AM, 'a'], 2 => [$BM, 'b'], 3 => [$CM, 'c'], 4 => [$DM, 'd']]);
add_host($pdo, 201, 'HostD', 'Host of D', null);
API::$visible[] = 201;
run_ingest($dsn, $user, $password);
$a = device_id($pdo, $AM); $b = device_id($pdo, $BM); $c = device_id($pdo, $CM); $d = device_id($pdo, $DM);
CTopologyPrototype::mergeDevices((string) $a, (string) $b, 'Admin');
CTopologyPrototype::dismissDuplicate((string) $a, (string) $c, 'Admin');
CTopologyPrototype::promote((string) $d, 'host', '201');
run_ingest($dsn, $user, $password);
$view1 = state_view($pdo);
$pdo->exec('DELETE FROM topo_decision');      // the data as an earlier build left it: the Devices, their keys and attrs, no record
require_once __DIR__.'/decisions_upgrade.php';
$up = decisions_upgrade($pdo);
check($up['written'] === ['not_same' => 1, 'associate' => 1, 'merge' => 1], 'the upgrade writes a record for the merge, the dismissed pair and the association', $up);
check($up['cannot_separate'] === [] && $up['skipped_no_natural_key'] === [], 'nothing is listed as not separable');
$again = decisions_upgrade($pdo);
check($again['written'] === ['not_same' => 0, 'associate' => 0, 'merge' => 0], 'the upgrade can run again: nothing is written twice');
$r = rebuild($pdo, $dsn, $user, $password);
$view2 = state_view($pdo);
check(diff_views($view1, $view2) === [], 'a rebuild from the upgraded records gives the same state', diff_views($view1, $view2));
// the keys that moved are marked, so that the upgraded merge can be separated: delete its record, the next run finds two Devices
$out = $tool('delete-merge', $KEY($BM));
run_ingest($dsn, $user, $password);
check(count($out) === 1 && device_id($pdo, $AM) !== null && device_id($pdo, $BM) !== null && device_id($pdo, $AM) !== device_id($pdo, $BM), 'the merge made the old way and upgraded is separated when its record is deleted');
// a merge from before task 056: the replaced chassis is in the attrs, there is no key row
$a2 = device_id($pdo, $AM);
$attrs = dev_attrs($pdo, $a2);
$attrs['replaced_chassis'] = array_merge($attrs['replaced_chassis'] ?? [], ['e0:00:00:00:00:77']);
$pdo->prepare('UPDATE topo_nodes SET attrs=? WHERE id=?')->execute([json_encode($attrs), $a2]);
$up = decisions_upgrade($pdo);
check(count($up['cannot_separate']) === 1 && $up['cannot_separate'][0]['replaced_chassis'] === ['e0:00:00:00:00:77'], 'a replaced chassis that no key row names is listed: that merge cannot be separated', $up['cannot_separate']);

// ============================================================================================================
echo "\n=== 7: the Device of a merge keeps the chassis of the kept side, whichever claim comes first ===\n";
foreach ([['kept mac, removed local', true], ['kept local, removed mac', false]] as [$label, $keep_mac]) {
	reset_all($pdo);
	network($pdo, $R, [1 => [$AM, 'p']]);
	$rows = json_decode((string) scalar($pdo, 'SELECT rows_json FROM topo_lld_snapshot WHERE itemid = 1002'), true);
	$rows[] = ['if_index' => 2, 'rem_chassis' => 'q-chassis', 'rem_chassis_type' => 'local', 'rem_sysname' => 'q', 'rem_port' => 'Eth2', 'rem_port_type' => 'interfaceName', 'source' => 'lldp', 'loc_chassis' => $R];
	snapshot($pdo, 1002, 101, 2, CLOCK + 10, $rows);
	run_ingest($dsn, $user, $password);
	$p = device_id($pdo, $AM); $q = device_id($pdo, 'q-chassis');
	[$keep, $remove] = $keep_mac ? [$p, $q] : [$q, $p];
	CTopologyPrototype::mergeDevices((string) $keep, (string) $remove, 'Admin');
	run_ingest($dsn, $user, $password);
	$view1 = state_view($pdo);
	$r = rebuild($pdo, $dsn, $user, $password);
	$view2 = state_view($pdo);
	check(diff_views($view1, $view2) === [], "{$label}: the rebuild gives the same Device (the chassis of the kept side is its chassis)", diff_views($view1, $view2));
	// Separation after the rebuild (task 139): whichever claim made the Device first, deleting the record gives two Devices again, each with its own key and its own chassis
	$pdo->exec('DELETE FROM topo_decision');
	run_ingest($dsn, $user, $password);
	$dp = device_id($pdo, $AM); $dq = device_id($pdo, 'q-chassis');
	$rows = $pdo->query("SELECT device_id, `key`, replaced FROM topo_identity_keys WHERE `key` IN ('".$KEY($AM)."', 'chassis:local:server:q-chassis')")->fetchAll(PDO::FETCH_ASSOC);
	check($dp !== null && $dq !== null && $dp !== $dq && count($rows) === 2 && !array_filter($rows, static fn (array $r): bool => (int) $r['replaced'] !== 0), "{$label}: Separation after the rebuild: two Devices again, each holds its own key as its chassis (no replaced key left)", $rows);
	check((dev_attrs($pdo, $dp)['chassis_id'] ?? null) === $AM && (dev_attrs($pdo, $dq)['chassis_id'] ?? null) === 'q-chassis' && !isset(dev_attrs($pdo, $dp)['replaced_chassis']) && !isset(dev_attrs($pdo, $dq)['replaced_chassis']), "{$label}: and the chassis of each Device is its own", [dev_attrs($pdo, $dp), dev_attrs($pdo, $dq)]);
}

// ============================================================================================================
echo "\n=== 8: delete a merged Device to fix a wrong merge (FR-C O-13, model 2.122) ===\n";
reset_all($pdo);
network($pdo, $R, [1 => [$AM, 'a'], 2 => [$BM, 'b'], 3 => [$CM, 'c']]);
run_ingest($dsn, $user, $password);
$a = device_id($pdo, $AM); $b = device_id($pdo, $BM); $c = device_id($pdo, $CM);
CTopologyPrototype::mergeDevices((string) $a, (string) $b, 'Admin');
CTopologyPrototype::dismissDuplicate((string) $a, (string) $c, 'Admin');
check(count(records($pdo, 'merge')) === 1 && count(records($pdo, 'not_same')) === 1, 'a merge record and a not_same record name the merged Device');
$result = CTopologyPrototype::deleteDevice((string) $a, 'Admin');
check(records($pdo) === [], 'Delete Device removes the merge and the not_same record that name it', records($pdo));
run_ingest($dsn, $user, $password);
$view = state_view($pdo);
$new_a = device_id($pdo, $AM); $new_b = device_id($pdo, $BM);
check($new_a !== null && $new_b !== null && $new_a !== $new_b && $new_a > $a, 'the run makes one new Device for each device that the data reports (a new id for A, B apart)', [$new_a, $new_b]);
check(count(array_filter($view['links'], static fn (string $l): bool => str_contains($l, $KEY($AM)))) === 1 && count(array_filter($view['links'], static fn (string $l): bool => str_contains($l, $KEY($BM)))) === 1, 'each has its own key and its own link', $view['links']);
$fp = $stable($pdo);
run_ingest($dsn, $user, $password);
check($stable($pdo) === $fp && device_id($pdo, $AM) === $new_a && device_id($pdo, $BM) === $new_b, 'the second run changes nothing; the Devices are not joined again');

// ============================================================================================================
echo "\n=== 9: remove the association: the record goes ===\n";
reset_all($pdo);
network($pdo, $R, [1 => [$AM, 'a']]);
add_host($pdo, 201, 'HostA', 'Host of A', null);
API::$visible[] = 201;
run_ingest($dsn, $user, $password);
$a = device_id($pdo, $AM);
CTopologyPrototype::promote((string) $a, 'host', '201');
check(count(records($pdo, 'associate')) === 1, 'the association is a record');
CTopologyPrototype::depromote((string) $a);
check(records($pdo, 'associate') === [], 'removing the association removes the record (the Device stays)');
run_ingest($dsn, $user, $password);
check(scalar($pdo, 'SELECT represented_by_node_id FROM topo_nodes WHERE id=?', [$a]) === null, 'a run does not associate it again');

// ============================================================================================================
echo "\n=== 10: a merge of Devices that have only port: keys is applied (model 2.126; task 139) ===\n";
// two neighbors without a chassis and without an address, k1 on Gi0/1 and k2 on Gi0/2: two Devices by name and port; the operator merges them; a rebuild from the snapshots gives one Device
$keyless = static function (PDO $pdo, string $R, array $names): void {
	network($pdo, $R, []);
	$rows = [];
	foreach ($names as $if_index => $name) {
		$rows[] = ['if_index' => $if_index, 'rem_sysname' => $name, 'rem_port' => 'Eth'.$if_index, 'rem_port_type' => 'interfaceName', 'source' => 'lldp', 'loc_chassis' => $GLOBALS['R']];
	}
	snapshot($pdo, 1002, 101, 2, CLOCK + 10, $rows);
};
foreach ([[[1 => 'k1', 2 => 'k2'], 'k1 then k2'], [[2 => 'k2', 1 => 'k1'], 'k2 then k1 (rows in the other order)']] as [$names, $label]) {
	reset_all($pdo);
	$keyless($pdo, $R, $names);
	run_ingest($dsn, $user, $password);
	$k1 = (int) scalar($pdo, "SELECT id FROM topo_nodes WHERE type='device' AND " . TopologyJson::text('attrs', '$.sysname') . " = 'k1'");
	$k2 = (int) scalar($pdo, "SELECT id FROM topo_nodes WHERE type='device' AND " . TopologyJson::text('attrs', '$.sysname') . " = 'k2'");
	check($k1 > 0 && $k2 > 0 && $k1 !== $k2 && keys_of($pdo, $k1) === [] && keys_of($pdo, $k2) === [], "{$label}: two Devices without a key", [$k1, $k2]);
	CTopologyPrototype::mergeDevices((string) $k1, (string) $k2, 'Admin');
	$merge = records($pdo, 'merge');
	check(count($merge) === 1 && str_starts_with($merge[0]['key_a'], 'port:101:') && str_starts_with((string) $merge[0]['key_b'], 'port:101:') && $merge[0]['key_a'] !== $merge[0]['key_b'],
		"{$label}: the merge of the two writes a record with their port keys", $merge);
	$devices_after_merge = dev_count($pdo);
	$r = run_ingest($dsn, $user, $password);
	check(dev_count($pdo) === $devices_after_merge && ($r['summary']['decisions_not_applied'] ?? []) === [] && ($r['summary']['decisions_ambiguous'] ?? []) === [], "{$label}: a run changes nothing; nothing is listed as not applied", $r['summary']['decisions_not_applied'] ?? null);
	$view1 = state_view($pdo);
	$count_before = dev_count($pdo);
	$r = rebuild($pdo, $dsn, $user, $password);
	$view2 = state_view($pdo);
	check(dev_count($pdo) === $count_before, "{$label}: the rebuild makes as many Devices as before: the two claims find one Device through the record", [dev_count($pdo), $count_before]);
	check(diff_views($view1, $view2) === [], "{$label}: the rebuild gives the same state (the Devices by natural key, their links)", diff_views($view1, $view2));
	check(($r['summary']['decisions_not_applied'] ?? []) === [] && ($r['summary']['decisions_ambiguous'] ?? []) === [], "{$label}: the rebuild lists nothing", $r['summary']['decisions_not_applied'] ?? null);
	$fp = $stable($pdo);
	run_ingest($dsn, $user, $password);
	check($stable($pdo) === $fp, "{$label}: a second run over the rebuilt state changes nothing (ids and values)");
}
// without the record the rebuild gives two Devices (the control: the record is what joins them)
$pdo->exec('DELETE FROM topo_decision');
rebuild($pdo, $dsn, $user, $password);
check(count(array_filter([scalar($pdo, "SELECT COUNT(*) FROM topo_nodes WHERE type='device' AND " . TopologyJson::text('attrs', '$.sysname') . " = 'k1'"), scalar($pdo, "SELECT COUNT(*) FROM topo_nodes WHERE type='device' AND " . TopologyJson::text('attrs', '$.sysname') . " = 'k2'")], static fn ($n): bool => (int) $n === 1)) === 2
	&& dev_count($pdo) === $count_before + 1, 'without the record the two names are two Devices again (the control)', [dev_count($pdo), $count_before]);

// ============================================================================================================
echo "\n=== 11: the key manual:<uuid> of a manual Device (model 2.126 §9.7; task 139) ===\n";
reset_all($pdo);
login();
network($pdo, $R, [1 => [$AM, 'a']]);
add_host($pdo, 201, 'HostM', 'Host of M', null);
API::$visible[] = 201;
run_ingest($dsn, $user, $password);
$a = device_id($pdo, $AM);
$make = static function (string $name) use ($pdo): int {
	$answer = call(CControllerTopologyDevicesCreate::class, ['name' => $name, 'device_class' => 'router', 'ports' => [['name' => 'wan0']]]);
	check(is_array($answer) && !empty($answer['success']) && isset($answer['id']), "create the manual Device {$name}", $answer);
	return (int) $answer['id'];
};
$m1 = $make('ISP-1'); $m2 = $make('ISP-2'); $m3 = $make('ISP-3');
$manual_key = static fn (int $id): ?string => ($rows = $pdo->query("SELECT `key` FROM topo_identity_keys WHERE device_id = {$id} AND kind = 'manual'")->fetchAll(PDO::FETCH_COLUMN)) && count($rows) === 1 ? $rows[0] : null;
$k1 = $manual_key($m1); $k2 = $manual_key($m2); $k3 = $manual_key($m3);
check($k1 !== null && preg_match('/^manual:[0-9a-f]{32}$/', $k1) === 1 && count(array_unique([$k1, $k2, $k3])) === 3, 'a new manual Device has one key manual:<uuid>, a new one for each Device', [$k1, $k2, $k3]);
check(array_keys(keys_of($pdo, $m1)) === [$k1], 'it has no other key (no hardware ID given)', keys_of($pdo, $m1));
$devices_before = dev_count($pdo);
$r = run_ingest($dsn, $user, $password);
check($manual_key($m1) === $k1 && dev_count($pdo) === $devices_before, 'a run keeps the key and the Device; no claim finds the Device by it (no new Device)', dev_count($pdo));
CTopologyPrototype::mergeDevices((string) $a, (string) $m1, 'Admin');
$merge = records($pdo, 'merge');
check(count($merge) === 1 && $merge[0]['key_a'] === $KEY($AM) && $merge[0]['key_b'] === $k1, 'Merge of a manual Device writes a record: its key is key_b', $merge);
CTopologyPrototype::dismissDuplicate((string) $m2, (string) $a, 'Admin');
$not_same = records($pdo, 'not_same');
check(count($not_same) === 1 && in_array($k2, [$not_same[0]['key_a'], $not_same[0]['key_b']], true), 'Not the same device on a manual Device writes a record with its key', $not_same);
CTopologyPrototype::promote((string) $m3, 'host', '201');
$assoc = records($pdo, 'associate');
check(count($assoc) === 1 && $assoc[0]['key_a'] === $k3 && (string) $assoc[0]['hostid'] === '201', 'the association of a manual Device writes a record with its key', $assoc);
$r = run_ingest($dsn, $user, $password);
check(($r['summary']['decisions_ambiguous'] ?? []) === [] && ($r['summary']['decisions_conflict'] ?? []) === [], 'a run lists nothing');
// the upgrade gives a key to a manual Device that has none; it does not touch a Device that has one
$pdo->exec("DELETE FROM topo_identity_keys WHERE device_id = {$m2} AND kind = 'manual'");
$up = decisions_upgrade($pdo);
check($up['manual_keys_added'] === 1 && $manual_key($m2) !== null && $manual_key($m3) === $k3, 'the upgrade gives the manual Device without a key one, and none to the others', $up);
check(decisions_upgrade($pdo)['manual_keys_added'] === 0, 'the upgrade can run again: nothing is added twice');
check($up['skipped_no_natural_key'] === [], 'no manual Device is listed as one that no key can name', $up['skipped_no_natural_key']);
// a Device made by data with no key and no named reporter port stays in the list: a dismissed pair that names it cannot get a record
$pdo->prepare('INSERT INTO topo_nodes (type, attrs, created_at, updated_at) VALUES (?, ?, 0, 0)')->execute(['device', json_encode(['sysname' => 'nameless-by-data'])]);
$x = (int) $pdo->lastInsertId();
$a_attrs = attrs($pdo, $a);
$a_attrs['duplicate_dismissed'] = [['device_id' => $x, 'at' => 0, 'by' => 'Admin']];
$pdo->prepare('UPDATE topo_nodes SET attrs = ? WHERE id = ?')->execute([json_encode($a_attrs), $a]);
$up = decisions_upgrade($pdo);
check($up['skipped_no_natural_key'] === [$x], 'a Device made by data with no key and no named reporter port stays in the list of Devices that no key can name', $up['skipped_no_natural_key']);

// ============================================================================================================
echo "\n=== 12: one version for the installation: topo_run.norm_version = the constant of the code; a record has no version (model 2.133 §6.7.8; task 145) ===\n";
reset_all($pdo);
network($pdo, $R, [1 => [$AM, 'a'], 2 => [$BM, 'b']]);
run_ingest($dsn, $user, $password);
CTopologyPrototype::mergeDevices((string) device_id($pdo, $AM), (string) device_id($pdo, $BM), 'Admin');
check(count(records($pdo)) === 1, 'a record written by the action');
check(CTopologyDecisionRules::NORM_VERSION === 1 && (int) scalar($pdo, 'SELECT norm_version FROM topo_run WHERE id = 1') === 1, 'the run row has the version of the code (1)');
check((int) scalar($pdo, "SELECT COUNT(*) FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = 'topo_decision' AND column_name = 'norm_version'") === 0, 'topo_decision has no norm_version column (dropped: a version per record says nothing more)');
$migration = file_get_contents(__DIR__.'/../mysql_migrate_norm_version.sql');
check(str_contains($migration, 'ALTER TABLE topo_run ADD COLUMN norm_version') && str_contains($migration, 'ALTER TABLE topo_decision DROP COLUMN norm_version') && str_contains($migration, 'information_schema.columns'), 'the migration adds the value to the run row and drops the column of the records (idempotent)');

// ============================================================================================================
echo "\n=== 13: the association with a Proxy is a record too, and a rebuild applies it (C-012, C-238) ===\n";
reset_all($pdo);
network($pdo, $R, [1 => [$AM, 'a']]);
$pdo->exec('INSERT INTO proxy (proxyid) VALUES (301)');
API::$visible_proxies = [301];
run_ingest($dsn, $user, $password);
$a = device_id($pdo, $AM);
CTopologyPrototype::promote((string) $a, 'proxy', '301');
$assoc = records($pdo, 'associate');
check(count($assoc) === 1 && $assoc[0]['key_a'] === $KEY($AM) && (string) $assoc[0]['proxyid'] === '301' && $assoc[0]['hostid'] === null, 'the association of a Device with a Proxy writes an associate record with proxyid', $assoc);
$view1 = state_view($pdo);
$r = rebuild($pdo, $dsn, $user, $password);
$a2 = device_id($pdo, $AM);
$represented = $pdo->query("SELECT t.type, t.proxy_ref, d.represented_by_matched_by FROM topo_nodes d JOIN topo_nodes t ON t.id = d.represented_by_node_id WHERE d.id = {$a2}")->fetch(PDO::FETCH_ASSOC);
check($represented && $represented['type'] === 'proxy' && (string) $represented['proxy_ref'] === '301' && $represented['represented_by_matched_by'] === 'manual', 'after a rebuild the Device is represented by the Proxy again (matched_by manual)', $represented);
check(diff_views($view1, state_view($pdo)) === [], 'the rebuild gives the same state', diff_views($view1, state_view($pdo)));
CTopologyPrototype::depromote((string) $a2);
check(records($pdo, 'associate') === [], 'removing the association of the Proxy removes the record');

// ============================================================================================================
echo "\n=== 14: Separation of a merge of Devices that have only port: keys gives R's ports back (model 2.133 §6.7.8; task 145) ===\n";
reset_all($pdo);
$keyless($pdo, $R, [1 => 'k1', 2 => 'k2']);
run_ingest($dsn, $user, $password);
$name_id = static fn (string $name): int => (int) scalar($GLOBALS['pdo'], "SELECT id FROM topo_nodes WHERE type='device' AND ".TopologyJson::text('attrs', '$.sysname')." = ?", [$name]);
$k = $name_id('k1');
$rr = $name_id('k2');
$devices_before = dev_count($pdo);
$r_scope = CTopologyAddress::scopePorts(json_decode((string) scalar($pdo, 'SELECT attrs FROM topo_nodes WHERE id = ?', [$rr]), true));
$r_port = $r_scope[0] ?? 0;      // the reporter port where R was seen (its `scope_ports`): a report on it finds R
check($k > 0 && $rr > 0 && $k !== $rr && count($r_scope) === 1 && (int) scalar($pdo, "SELECT COUNT(*) FROM topo_nodes WHERE type = 'port' AND device_id = ?", [$rr]) === 1, 'two keyless Devices K (k1) and R (k2); R was seen at one reporter port and has a port of its own', [$k, $rr, $r_scope]);
CTopologyPrototype::mergeDevices((string) $k, (string) $rr, 'Admin');
run_ingest($dsn, $user, $password);
$k_attrs = json_decode((string) scalar($pdo, 'SELECT attrs FROM topo_nodes WHERE id = ?', [$k]), true);
check(dev_count($pdo) === $devices_before - 1 && in_array($r_port, CTopologyAddress::scopePorts($k_attrs), true), 'merged: one Device; the port of R is in the scope ports of K (a report on it finds K)', [dev_count($pdo), $devices_before, $r_port, CTopologyAddress::scopePorts($k_attrs), $k_attrs]);
// the operator deletes the record (Separation is not an action in release 1: the record goes, the next run separates)
$pdo->exec('DELETE FROM topo_decision');
$r = run_ingest($dsn, $user, $password);
check(in_array($r['code'], [0, 3], true) && dev_count($pdo) === $devices_before, 'after the next run there are two Devices again', [dev_count($pdo), $devices_before, $r['err'], $pdo->query("SELECT id, attrs FROM topo_nodes WHERE type='device' ORDER BY id")->fetchAll(PDO::FETCH_ASSOC)]);
$k_attrs = json_decode((string) scalar($pdo, 'SELECT attrs FROM topo_nodes WHERE id = ?', [$k]), true);
check(!in_array($r_port, CTopologyAddress::scopePorts($k_attrs), true), 'the port of R is not in the scope ports of K any more: a report on it does not find K', CTopologyAddress::scopePorts($k_attrs));
$r2 = $name_id('k2');
check($r2 > 0 && $r2 !== $k && (int) scalar($pdo, "SELECT COUNT(*) FROM topo_nodes WHERE type = 'port' AND device_id = ?", [$r2]) === 1, 'R is its own Device again (a new node id) with its port', [$r2, $k]);
check((int) scalar($pdo, "SELECT COUNT(*) FROM topo_edges e JOIN topo_nodes p ON p.id IN (e.src_id, e.dst_id) WHERE e.type = 'physical_link' AND p.device_id = ? AND ".TopologyJson::missing('e.attrs', '$.superseded_at'), [$r2]) === 1
	&& (string) scalar($pdo, 'SELECT '.TopologyJson::text('attrs', '$.sysname').' FROM topo_nodes WHERE id = ?', [$k]) === 'k1', 'its link comes from the snapshot (one active link at its port), and K has its own name again (k1)', [$r2, $k]);
$fp = $stable($pdo);
run_ingest($dsn, $user, $password);
check($stable($pdo) === $fp, 'a second run changes nothing (ids and values)');

// ============================================================================================================
echo "\n=== 14b: a run that applies a port: merge marks the key that joined the scope in merged_keys, so that a Separation after a rebuild knows it (model 2.135 §6.7.8; task 147 part 1; D26 item 15) ===\n";
foreach ([[[1 => 'k1', 2 => 'k2'], 'k1 then k2'], [[2 => 'k2', 1 => 'k1'], 'k2 then k1 (rows in the other order)']] as [$names, $label]) {
	reset_all($pdo);
	$keyless($pdo, $R, $names);
	run_ingest($dsn, $user, $password);
	$k = $name_id('k1');
	$rr = $name_id('k2');
	CTopologyPrototype::mergeDevices((string) $k, (string) $rr, 'Admin');
	$rec = records($pdo, 'merge');
	check(count($rec) === 1, "{$label}: the merge wrote its record", $rec);
	$devices_merged = dev_count($pdo);
	rebuild($pdo, $dsn, $user, $password);
	$joined = array_values(array_filter($pdo->query("SELECT id, attrs FROM topo_nodes WHERE type = 'device'")->fetchAll(PDO::FETCH_ASSOC), static fn (array $d): bool => count(CTopologyAddress::scopePorts(json_decode($d['attrs'], true) ?: [])) === 2));
	check(dev_count($pdo) === $devices_merged && count($joined) === 1, "{$label}: after the rebuild the record joined the two claims in one Device with two reporter ports", [dev_count($pdo), $devices_merged, count($joined)]);
	$j_attrs = json_decode($joined[0]['attrs'], true);
	$marked = (array) ($j_attrs['merged_keys'] ?? []);
	check(count($marked) === 1 && in_array($marked[0], [$rec[0]['key_a'], $rec[0]['key_b']], true) && ($label !== 'k1 then k2' || $marked[0] === $rec[0]['key_b']),
		"{$label}: the Device has the port: key of the claim that joined in merged_keys (for R's claim: key_b of the record)", [$marked, $rec[0]['key_a'], $rec[0]['key_b']]);
	$fp = $stable($pdo);
	run_ingest($dsn, $user, $password);
	check($stable($pdo) === $fp, "{$label}: a second run changes nothing (no id, no key, no merged_keys)");
	$pdo->exec('DELETE FROM topo_decision');
	run_ingest($dsn, $user, $password);
	$ports = [];
	foreach ($pdo->query("SELECT id, attrs FROM topo_nodes WHERE type = 'device'")->fetchAll(PDO::FETCH_ASSOC) as $d) {
		$scope = CTopologyAddress::scopePorts(json_decode($d['attrs'], true) ?: []);
		if ($scope) {
			$ports[(int) $d['id']] = $scope;
		}
	}
	check(dev_count($pdo) === $devices_merged + 1 && count($ports) === 2 && array_map('count', $ports) === array_fill_keys(array_keys($ports), 1) && count(array_unique(array_merge(...array_values($ports)))) === 2,
		"{$label}: after the record is deleted a run gives two Devices, each with its own reporter port", [dev_count($pdo), $devices_merged, $ports]);
	$fp = $stable($pdo);
	run_ingest($dsn, $user, $password);
	check($stable($pdo) === $fp, "{$label}: the next run changes nothing (a report on a port finds its own Device)");
}

// the same for a merge by chassis keys: the run already marks the key that it gives (IngestDecisions::giveKeys); the test says it (task 147: "check, say which")
reset_all($pdo);
network($pdo, $R, [1 => [$AM, 'a'], 2 => [$BM, 'b']]);
run_ingest($dsn, $user, $password);
CTopologyPrototype::mergeDevices((string) device_id($pdo, $AM), (string) device_id($pdo, $BM), 'Admin');
rebuild($pdo, $dsn, $user, $password);
$merged_after_rebuild = (array) (json_decode((string) scalar($pdo, 'SELECT attrs FROM topo_nodes WHERE id = ?', [device_id($pdo, $AM)]), true)['merged_keys'] ?? []);
check($merged_after_rebuild === [$KEY($BM)], 'chassis merge: after a rebuild the run has marked the chassis key of R in merged_keys (nothing to fix there)', $merged_after_rebuild);

// ============================================================================================================
echo "\n=== 15: the manual:<uuid> record stays when the manual Device gets a hardware ID (model 2.133 §9.7; task 145; D9 item 3) ===\n";
reset_all($pdo);
$m1 = CTopologyPrototype::createDevice(['name' => 'man1', 'device_class' => 'router'], '1');
$m2 = CTopologyPrototype::createDevice(['name' => 'man2', 'device_class' => 'router'], '1');
$id1 = (int) ($m1['id'] ?? $m1['deviceid'] ?? array_values($m1)[0]);
$id2 = (int) ($m2['id'] ?? $m2['deviceid'] ?? array_values($m2)[0]);
CTopologyPrototype::mergeDevices((string) $id1, (string) $id2, 'Admin');
$records_before = records($pdo, 'merge');
check(count($records_before) === 1 && str_starts_with($records_before[0]['key_a'], 'manual:') && str_starts_with((string) $records_before[0]['key_b'], 'manual:'), 'a merge of two manual Devices writes a record that names them by manual:<uuid>', $records_before);
$manual_key = $records_before[0]['key_a'];
CTopologyPrototype::updateDevice((string) $id1, ['name' => 'man1', 'device_class' => 'router', 'chassis_id' => 'ee:00:00:00:00:77'], '1');
$keys = array_keys(keys_of($pdo, $id1));
check(in_array($manual_key, $keys, true) && in_array('chassis:mac:ee:00:00:00:00:77', $keys, true), 'the Device has both keys: manual:<uuid> and the new hardware ID', $keys);
check(records($pdo, 'merge') === $records_before, 'the record is not rewritten (the same keys, the same time)', [records($pdo, 'merge'), $records_before]);
$r = run_ingest($dsn, $user, $password);
check(records($pdo, 'merge') === $records_before && ($r['summary']['decisions_not_applied'] ?? []) === [] && ($r['summary']['decisions_ambiguous'] ?? []) === [], 'a run: the record is as it was and still applies (nothing listed as not applied or ambiguous)', [$r['summary']['decisions_not_applied'] ?? null, $r['summary']['decisions_ambiguous'] ?? null]);
check(in_array($manual_key, array_keys(keys_of($pdo, $id1)), true) && isset(keys_of($pdo, $id1)['chassis:mac:ee:00:00:00:00:77']), 'both keys are still on the Device after the run', keys_of($pdo, $id1));

echo "\nAll decision checks passed ({$checks}).\n";
