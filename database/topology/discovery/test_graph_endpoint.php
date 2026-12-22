#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * test_graph_endpoint.php — the data endpoint of the graph (topology.devices.get, CControllerTopologyDevicesGet) on a throwaway database (task 149; model 2.117 empty start,
 * 2.136 too many nodes, 2.137 why the graph is empty; FR-C V-1). The real controller class, the real CTopologyPrototype, the stub of the API facade (every host in API::$visible is visible).
 *
 * Usage: test_graph_endpoint.php <PDO DSN> <database user> [password]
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
if (count($args) < 2 || count($args) > 3) {
	fwrite(STDERR, "Usage: {$argv[0]} <PDO DSN> <database user> [password]\n");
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

	/** the host groups that exist (id => name) */
	public static array $groups = [5 => 'Group 5'];

	public static function HostGroup() {
		return new class {
			public function get($options) {
				$out = [];
				foreach ($options['groupids'] ?? array_keys(API::$groups) as $id) {
					if (isset(API::$groups[(int) $id])) {
						$out[] = ['groupid' => (string) $id, 'name' => API::$groups[(int) $id]];
					}
				}
				return $out;
			}
		};
	}

	/** topologysnapshot.get: the real rules of the API (CTopologyGets) on the test database; the controller of the popup "Rows" reads through it (task 186) */
	public static function TopologySnapshot() {
		return new class {
			public function get($options) {
				return CTopologyGets::snapshots(CWebUser::$data, $options);
			}
		};
	}

	public static function Settings() {
		return new class {
			public function get($options) {
				return array_fill_keys((array) ($options['output'] ?? []), '50');      // the settings that the pager and the page read: a number for each (the page size 50)
			}
		};
	}

	public static function Problem() {
		return new class {
			public function get($options) {
				return [];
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
				$ids = isset($options['hostids']) ? array_values(array_intersect(API::$visible, array_map('intval', $options['hostids']))) : API::$visible;
				return array_map(static fn ($id): array => ['hostid' => (string) $id, 'name' => 'Host '.$id, 'proxyid' => '0', 'proxy_groupid' => '0', 'assigned_proxyid' => '0', 'monitored_by' => '0'], $ids);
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
	'routing', 'controllers', 'user', 'topology', 'parsers', 'parsers/results', 'regexp', 'macros', 'items', 'triggers', 'html', 'html/interfaces', 'html/widgets', 'html/svg', 'html/pageheader'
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
	CWebUser::$data = ['userid' => $guest ? '2' : '1', 'username' => $guest ? ZBX_GUEST_USER : 'Admin', 'type' => USER_TYPE_SUPER_ADMIN, 'roleid' => '3', 'rows_per_page' => 50];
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



// the columns of the Zabbix tables that the view reads (the throwaway database has the minimal tables of the ingest tests)
$pdo->exec('ALTER TABLE hosts ADD COLUMN maintenance_status INT NOT NULL DEFAULT 0');
$pdo->exec("ALTER TABLE proxy ADD COLUMN name VARCHAR(128) NOT NULL DEFAULT ''");
$pdo->exec('CREATE TABLE IF NOT EXISTS proxy_rtdata (proxyid BIGINT UNSIGNED PRIMARY KEY, state INT NOT NULL DEFAULT 0)');
$pdo->exec("ALTER TABLE items ADD COLUMN name VARCHAR(255) NOT NULL DEFAULT ''");
$pdo->exec("ALTER TABLE items ADD COLUMN key_ VARCHAR(2048) NOT NULL DEFAULT ''");
$pdo->exec('ALTER TABLE items ADD COLUMN flags INT NOT NULL DEFAULT 0');
$pdo->exec('CREATE TABLE IF NOT EXISTS item_rtdata (itemid BIGINT UNSIGNED PRIMARY KEY, lastlogsize BIGINT UNSIGNED NOT NULL DEFAULT 0, state INT NOT NULL DEFAULT 0, mtime INT NOT NULL DEFAULT 0, error VARCHAR(2048) NOT NULL DEFAULT \'\')');      // the state and the error of a rule are here, as in Zabbix (task 151: they are not columns of `items`)
$pdo->exec("ALTER TABLE items ADD COLUMN delay VARCHAR(1024) NOT NULL DEFAULT '1m', ADD COLUMN master_itemid BIGINT UNSIGNED NULL");
$pdo->exec('ALTER TABLE topo_lld_snapshot ADD COLUMN ignored_clock INT NULL, ADD COLUMN ignored_reason VARCHAR(16) NULL');
// model 2.156 §5.4 (D56): the result of the collection
$pdo->exec('ALTER TABLE topo_lld_snapshot ADD COLUMN mib_state INT NOT NULL DEFAULT 0, ADD COLUMN rows_dropped INT NOT NULL DEFAULT 0, ADD COLUMN rows_received INT NOT NULL DEFAULT 0');
$pdo->exec('CREATE TABLE IF NOT EXISTS item_preproc (item_preprocid BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT, itemid BIGINT UNSIGNED NOT NULL, step INT NOT NULL DEFAULT 1, type INT NOT NULL DEFAULT 0, params TEXT NOT NULL)');
$pdo->exec('CREATE TABLE IF NOT EXISTS item_discovery (itemdiscoveryid BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT, itemid BIGINT UNSIGNED NOT NULL, parent_itemid BIGINT UNSIGNED NULL, key_ VARCHAR(2048) NOT NULL DEFAULT \'\')');

// ============================================================================================================
// helpers of this test
// ============================================================================================================
require_once __DIR__.'/../topology_json.inc.php';

/** The reporter R (host 101) with ports 1 to 4 and the neighbors $nbr = [if_index => [mac, sysname]] on them (one LLDP row each); a run makes the Devices and the links. */
function network(PDO $pdo, string $dsn, string $user, string $password, string $R, array $nbr): void {
	add_host($pdo, 101, 'SwR', 'Switch R', '10.0.0.1');
	API::$visible[] = 101;
	snapshot($pdo, 1001, 101, 1, CLOCK, array_map(static fn (int $i): array => ['if_index' => $i, 'name' => 'Gi0/'.$i, 'if_type' => '6', 'admin_status' => '1', 'oper_status' => '1', 'loc_chassis' => $R], [1, 2, 3, 4]));
	$rows = [];
	foreach ($nbr as $if_index => [$mac, $name]) {
		$rows[] = ['if_index' => $if_index, 'rem_chassis' => $mac, 'rem_chassis_type' => 'macAddress', 'rem_sysname' => $name, 'rem_port' => 'Eth'.$if_index, 'rem_port_type' => 'interfaceName', 'source' => 'lldp', 'loc_chassis' => $R];
	}
	snapshot($pdo, 1002, 101, 2, CLOCK + 10, $rows);
	$pdo->exec('UPDATE items SET flags = 1');      // the items are discovery rules (the checks of 2.137 look for them)
	$r = run_ingest($dsn, $user, $password);
	if (!in_array($r['code'], [0, 3], true)) {
		fail_test('the run failed: '.$r['err']);
	}
}

/** The graph endpoint with a filter (the JSON body of the request). */
function graph(array $filter = []): array {
	$answer = call(CControllerTopologyDevicesGet::class, $filter);
	if (!is_array($answer)) {
		fail_test('the endpoint gave no answer: '.json_encode($answer));
	}
	return $answer;
}

$MAC = static fn (string $c): string => 'c0:00:00:00:00:'.$c;

// ============================================================================================================
echo "\n=== 1: the empty start (model 2.117; FR-C V-1): no host group, no focus host, duplicates off: no nodes and the hint ===\n";
reset_all($pdo);
login();
network($pdo, $dsn, $user, $password, $R, [1 => [$MAC('0a'), 'a'], 2 => [$MAC('0b'), 'b']]);
$all_devices = dev_count($pdo);
check($all_devices === 3, 'the fixture: the reporter and two neighbors, three Devices', $all_devices);
$g = graph();
check($g['devices'] === [] && $g['relations'] === [] && $g['leaf_groups'] === [] && $g['junctions'] === [] && $g['contradictions'] === [], 'an empty filter draws no node and no link');
check(($g['view_state']['state'] ?? null) === 'hint', 'the endpoint says "hint" (the page shows "Filter is not set" and "Select a focus host or host groups to draw the topology, or find a device.")', $g['view_state'] ?? null);
$g = graph(['hostid' => '101']);
check(count($g['devices']) > 0 && ($g['view_state']['state'] ?? null) === 'ok', 'a focus host draws its scope (state ok)', array_column($g['devices'], 'id'));
$g = graph(['groupids' => ['5']]);
check(count($g['devices']) > 0 && ($g['view_state']['state'] ?? null) === 'ok', 'a host group draws the scope of its hosts (state ok)');
$g = graph(['duplicates' => 1]);
check(($g['view_state']['state'] ?? null) === 'ok', '"Possible duplicates only" is not the empty start (state ok, its own scope)', $g['view_state'] ?? null);
$a = (int) device_id($pdo, $MAC('0a'));
$g = graph(['include' => [(string) $a]]);
check(array_column($g['devices'], 'id') === [(string) $a] || in_array((string) $a, array_map('strval', array_column($g['devices'], 'id')), true), 'Find a device draws the chosen node in the empty start', array_column($g['devices'], 'id'));
check(count($g['devices']) < $all_devices, 'only the chosen node (and what represents it), not the whole topology', count($g['devices']));
add_host($pdo, 102, 'Lonely', 'Lonely host', '10.0.0.2');
API::$visible[] = 102;
$g = graph(['include_hostids' => ['102']]);
check(count($g['devices']) === 1 && $g['devices'][0]['type'] === 'host', 'Find a device draws a chosen Host without a Host node in the empty start too', array_column($g['devices'], 'type'));

// ============================================================================================================
echo "\n=== 2: the filter is kept in the profile (model 2.118 §12.7; FR-C V-1 decision 7) ===\n";
$pdo->exec('DROP TABLE IF EXISTS profiles');
$pdo->exec('CREATE TABLE profiles (profileid BIGINT UNSIGNED PRIMARY KEY, userid BIGINT UNSIGNED NOT NULL, idx VARCHAR(96) NOT NULL DEFAULT \'\', idx2 BIGINT UNSIGNED NOT NULL DEFAULT 0,'.
	' value_id BIGINT UNSIGNED NOT NULL DEFAULT 0, value_int INT NOT NULL DEFAULT 0, value_str TEXT NOT NULL, source VARCHAR(96) NOT NULL DEFAULT \'\', type INT NOT NULL DEFAULT 0)');
$pdo->exec('CREATE TABLE IF NOT EXISTS users (userid BIGINT UNSIGNED PRIMARY KEY)');
$pdo->exec('REPLACE INTO users (userid) VALUES (1)');
$pdo->exec('CREATE TABLE IF NOT EXISTS ids (table_name VARCHAR(64) NOT NULL, field_name VARCHAR(64) NOT NULL, nextid BIGINT UNSIGNED NOT NULL, PRIMARY KEY (table_name, field_name))');

/** The keys of the filter in the profile (after the profile of the request is written): idx => the value. */
function kept(PDO $pdo): array {
	CProfile::flush();
	$out = [];
	foreach ($pdo->query("SELECT idx, idx2, value_id, value_int, value_str FROM profiles WHERE idx LIKE 'web.topology.filter.%' ORDER BY idx, idx2")->fetchAll(PDO::FETCH_ASSOC) as $row) {
		$value = (string) $row['value_id'] !== '0' ? $row['value_id'] : ((string) $row['value_str'] !== '' ? $row['value_str'] : $row['value_int']);
		$out[$row['idx']][] = (string) $value;
	}
	return $out;
}

/** A request to a controller of the page (the URL input); returns its data array, or the answer of a JSON action. */
function page(string $class, array $input): array {
	CProfile::init();
	$controller = new $class();
	$set = static function (string $property, $value) use ($controller): void {
		$reflection = new ReflectionProperty(CController::class, $property);
		$reflection->setAccessible(true);
		$reflection->setValue($controller, $value);
	};
	$set('raw_input', $input);
	$set('validate_csrf_token', false);
	$response = $controller->run();
	return $response->getData();
}

reset_all($pdo);
login();
API::$visible = [101, 102];
add_host($pdo, 101, 'SwR', 'Switch R', '10.0.0.1');
add_host($pdo, 102, 'Lonely', 'Lonely host', '10.0.0.2');
$pdo->exec("DELETE FROM profiles");
$data = page(CControllerTopologyView::class, []);
check($data['filter_groups'] === [] && $data['filter_host'] === [] && $data['filter_hops'] === '1' && $data['filter_duplicates'] === false && $data['filter_unlinked'] === false, 'the first visit: no filter (the empty start)', $data);
page(CControllerTopologyFilterState::class, ['groupids' => ['5'], 'hostid' => '101', 'hops' => '2', 'duplicates' => 0, 'unlinked' => 1]);
$kept = kept($pdo);
check(($kept['web.topology.filter.groupids'] ?? null) === ['5'] && ($kept['web.topology.filter.hostid'] ?? null) === ['101'] && ($kept['web.topology.filter.hops'] ?? null) === ['2']
	&& ($kept['web.topology.filter.unlinked'] ?? null) === ['1'] && ($kept['web.topology.filter.duplicates'] ?? null) === ['0'], 'Apply keeps the fields of the filter in the profile (web.topology.filter.*)', $kept);
$data = page(CControllerTopologyView::class, []);
check(array_column($data['filter_groups'], 'id') === ['5'] && array_column($data['filter_host'], 'id') === ['101'] && $data['filter_hops'] === '2' && $data['filter_unlinked'] === true && $data['filter_duplicates'] === false,
	'the page opened without a filter in the URL shows the kept filter', [$data['filter_groups'], $data['filter_host'], $data['filter_hops']]);
$data = page(CControllerTopologyView::class, ['hops' => '1']);
check(array_column($data['filter_host'], 'id') === ['101'], '`hops` alone in the URL is no filter (Reset writes it): the kept filter is shown');
$data = page(CControllerTopologyView::class, ['hostid' => '102', 'hops' => '3']);
check(array_column($data['filter_host'], 'id') === ['102'] && $data['filter_groups'] === [] && $data['filter_hops'] === '3', 'a link with a filter shows that filter', [$data['filter_host'], $data['filter_groups']]);
check(kept($pdo) === $kept, 'and does not change the kept one');
API::$visible = [102];
$data = page(CControllerTopologyView::class, []);
check($data['filter_host'] === [] && array_column($data['filter_groups'], 'id') === ['5'], 'a focus host that the user can no longer see is dropped from the filter when the page opens', $data['filter_host']);
check(!isset(kept($pdo)['web.topology.filter.hostid']) && (kept($pdo)['web.topology.filter.groupids'] ?? null) === ['5'], 'and from the kept filter (the group stays)', kept($pdo));
API::$groups = [];
$data = page(CControllerTopologyView::class, []);
check($data['filter_groups'] === [] && !isset(kept($pdo)['web.topology.filter.groupids']), 'a host group that was deleted is dropped the same way', kept($pdo));
API::$groups = [5 => 'Group 5'];
page(CControllerTopologyFilterState::class, ['groupids' => ['5'], 'hops' => '4', 'duplicates' => 1, 'unlinked' => 0]);
check((kept($pdo)['web.topology.filter.duplicates'] ?? null) === ['1'], '"Possible duplicates only" is kept too');
page(CControllerTopologyFilterState::class, ['reset' => 1]);
check(kept($pdo) === [], 'Reset deletes the kept filter', kept($pdo));
$data = page(CControllerTopologyView::class, []);
check($data['filter_groups'] === [] && $data['filter_host'] === [] && $data['filter_duplicates'] === false, 'after Reset the page opens as the first visit: the empty start');

// ============================================================================================================
echo "\n=== 3: too many nodes (model 2.136; FR-C V-1 \"Too many nodes\"): above 300 nodes the endpoint answers with the count and no graph data ===\n";
/** The reporter 101 with ports 1..N and $per[port] neighbors on each (several neighbors on one port: no link, a Junction projection, §12.6; the Devices behind it are not leaves). */
function junction_network(PDO $pdo, string $dsn, string $user, string $password, array $per): void {
	reset_all($pdo);
	login();
	add_host($pdo, 101, 'SwR', 'Switch R', '10.0.0.1');
	API::$visible = [101];
	$R = 'a0:00:00:00:00:01';
	snapshot($pdo, 1001, 101, 1, CLOCK, array_map(static fn (int $i): array => ['if_index' => $i, 'name' => 'Gi0/'.$i, 'if_type' => '6', 'admin_status' => '1', 'oper_status' => '1', 'loc_chassis' => $R], array_keys($per)));
	$rows = [];
	foreach ($per as $port => $n) {
		for ($k = 1; $k <= $n; $k++) {
			$rows[] = ['if_index' => $port, 'rem_chassis' => sprintf('c0:00:%02x:%02x:00:01', $port, $k), 'rem_chassis_type' => 'macAddress', 'rem_sysname' => "n{$port}-{$k}", 'rem_port' => 'Eth1', 'rem_port_type' => 'interfaceName', 'source' => 'lldp', 'loc_chassis' => $R];
		}
	}
	snapshot($pdo, 1002, 101, 2, CLOCK + 10, $rows);
	$r = run_ingest($dsn, $user, $password);
	if (!in_array($r['code'], [0, 3], true)) {
		fail_test('the run failed: '.$r['err']);
	}
}

$LIMIT = CTopologyPrototype::VIEW_NODE_LIMIT;
check($LIMIT === 300, 'the limit is one constant of the code: 300 (CTopologyPrototype::VIEW_NODE_LIMIT)', $LIMIT);
// 10 ports with 29 neighbors each: the Host (its reporter Device is drawn as it), 290 Devices behind the Junctions and 10 Junctions = 301 nodes
junction_network($pdo, $dsn, $user, $password, array_fill(1, 10, 29));
check(dev_count($pdo) === 291, 'the fixture: the reporter and 290 neighbors', dev_count($pdo));
$whole = CTopologyPrototype::getView([], '101', 1);
check(CTopologyPrototype::viewNodeCount($whole) === 301, 'the built view of the focus host has 301 nodes (the Host, 290 Devices, 10 Junctions)', CTopologyPrototype::viewNodeCount($whole));
$early = CTopologyPrototype::getView([], '101', 1, false, [], [], false, true);
check(($early['too_many'] ?? null) === 301 && !isset($early['devices']) && !isset($early['relations']), 'the scope is counted before the graph data is built: the count and no devices or relations', array_keys($early));
$g = graph(['hostid' => '101', 'hops' => 1]);
check(($g['view_state'] ?? null) === ['state' => 'too_many', 'count' => 301, 'limit' => 300], 'the endpoint answers with the count (301) and the limit', $g['view_state'] ?? null);
check($g['devices'] === [] && $g['relations'] === [] && $g['leaf_groups'] === [] && $g['junctions'] === [], 'and with no node, no link and no junction');
$g = graph(['groupids' => ['5']]);
check(($g['view_state']['state'] ?? null) === 'too_many' && ($g['view_state']['count'] ?? null) === 301, 'a host group is counted the same way', $g['view_state'] ?? null);
$b = (int) device_id($pdo, 'c0:00:01:01:00:01');
$g = graph(['hostid' => '101', 'hops' => 1, 'include' => [(string) $b]]);
check(($g['view_state']['state'] ?? null) === 'ok' && in_array((string) $b, array_map('strval', array_column($g['devices'], 'id')), true) && count($g['devices']) < 5,
	'Find a device draws the chosen node in this state (state ok, only the chosen node)', array_column($g['devices'], 'id'));
// one neighbor less: 300 nodes draw
junction_network($pdo, $dsn, $user, $password, [1 => 28] + array_fill(2, 9, 29));
$g = graph(['hostid' => '101', 'hops' => 1]);
check(($g['view_state']['state'] ?? null) === 'ok' && CTopologyPrototype::viewNodeCount($g) === 300 && count($g['devices']) > 0, 'exactly 300 nodes draw', [$g['view_state'] ?? null, CTopologyPrototype::viewNodeCount($g)]);
// the groups of leaves are counted: 500 leaves of one Host are one node
reset_all($pdo);
login();
add_host($pdo, 101, 'SwR', 'Switch R', '10.0.0.1');
API::$visible = [101];
snapshot($pdo, 1001, 101, 1, CLOCK, array_map(static fn (int $i): array => ['if_index' => $i, 'name' => 'Gi0/'.$i, 'if_type' => '6', 'admin_status' => '1', 'oper_status' => '1', 'loc_chassis' => $R], range(1, 320)));
snapshot($pdo, 1002, 101, 2, CLOCK + 10, array_map(static fn (int $i): array => ['if_index' => $i, 'rem_chassis' => sprintf('c0:00:%02x:%02x:00:02', intdiv($i, 256), $i % 256), 'rem_chassis_type' => 'macAddress', 'rem_sysname' => "leaf{$i}", 'rem_port' => 'Eth1', 'rem_port_type' => 'interfaceName', 'source' => 'lldp', 'loc_chassis' => $R], range(1, 320)));
$r = run_ingest($dsn, $user, $password);
check(in_array($r['code'], [0, 3], true) && dev_count($pdo) === 321, 'the fixture: the reporter and 320 neighbors, one link each', dev_count($pdo));
$g = graph(['hostid' => '101', 'hops' => 1]);
check(($g['view_state']['state'] ?? null) === 'ok' && count($g['leaf_groups']) === 1 && CTopologyPrototype::viewNodeCount($g) === 2, '320 leaves of one Host are one group node: 2 nodes (below the limit)', [$g['view_state'] ?? null, count($g['leaf_groups']), CTopologyPrototype::viewNodeCount($g)]);

// ============================================================================================================
echo "\n=== 4: why the graph is empty (model 2.137; FR-C V-1 decision 16): the first failing check, in order ===\n";
function rule(PDO $pdo, int $itemid, int $hostid, int $status = 0, int $state = 0, string $error = ''): void {
	$pdo->prepare('REPLACE INTO items (itemid, hostid, status, topology_type, flags, name) VALUES (?, ?, ?, 2, 1, ?)')->execute([$itemid, $hostid, $status, 'Rule '.$itemid]);
	$pdo->prepare('REPLACE INTO item_rtdata (itemid, state, error) VALUES (?, ?, ?)')->execute([$itemid, $state, $error]);
}
function why(): array {
	return graph()['view_state'];
}
reset_all($pdo);
login();
$pdo->exec('DELETE FROM topo_run');
check(why()['code'] === 'no_rule' && why()['state'] === 'why' && str_contains(why()['url'], 'action=template.list'), '1: no host has a topology rule: no_rule, the link is Templates', why());
add_host($pdo, 101, 'SwR', 'Switch R', '10.0.0.1');
API::$visible = [101];
rule($pdo, 2001, 101, 1);
check(why()['code'] === 'no_rule', '1: a disabled rule does not count', why());
rule($pdo, 2001, 101);
$pdo->exec('UPDATE hosts SET status = 1 WHERE hostid = 101');
check(why()['code'] === 'no_rule', '1: a rule of a disabled host does not count', why());
$pdo->exec('UPDATE hosts SET status = 0 WHERE hostid = 101');
$w = why();
check($w['code'] === 'no_neighbors' && str_contains($w['url'], 'view=snapshots') && !str_contains($w['url'], 'unsupported'), '2: a rule with no snapshot and none unsupported: no_neighbors, the link is the Snapshots view (2.140)', $w);
rule($pdo, 2001, 101, 0, 1, 'Timeout while connecting');
add_host($pdo, 102, 'Sw2', 'Switch 2', '10.0.0.2');
rule($pdo, 2002, 102, 0, 1, 'Cannot connect');
rule($pdo, 2003, 102, 0, 0);
$w = why();
check($w['code'] === 'rules_not_supported' && $w['count'] === 2 && str_contains($w['url'], 'view=snapshots') && str_contains($w['url'], 'filter_state=not_supported') && !str_contains($w['url'], 'filter_snapshot_unsupported'), '2: two of the three rules are not supported: rules_not_supported 2, the link is the Snapshots filtered to "Not supported"', $w);
$list = CTopologyPrototype::getSnapshots();
$by_item = array_column($list['snapshots'], null, 'itemid');
check(count($list['snapshots']) === 3 && $by_item['2001']['not_supported'] === true && $by_item['2001']['error'] === 'Timeout while connecting' && $by_item['2003']['not_supported'] === false && $by_item['2003']['error'] === '',
	'the Snapshots row of a rule that is not supported has the flag and the error of the rule as Zabbix keeps it (none for a supported one)', array_map(static fn (array $r): array => [$r['not_supported'], $r['error']], $by_item));
$only = CTopologyPrototype::getSnapshots(null, null, 1, 50, 'not_supported');
check(array_column($only['snapshots'], 'itemid') === ['2002', '2001'] && $only['total'] === 2, 'the filter "Not supported" lists the two rules that are not supported', array_column($only['snapshots'], 'itemid'));
$pdo->exec("REPLACE INTO topo_lld_snapshot (itemid, hostid, topology_type, clock, rows_hash, rows_json, rows_total, rows_valid) VALUES (2003, 102, 2, 1, 'x', '[]', 0, 0)");
check(why()['code'] === 'rules_not_supported', '2: a snapshot with no valid rows is no snapshot with rows', why());
// 2.156 (FR-C V-1 item 2, FR-B D-58): after the rules that are not supported, the devices whose walk has no MIB of the rule
$pdo->exec('UPDATE topo_lld_snapshot SET mib_state = 2 WHERE itemid = 2003');
check(why()['code'] === 'rules_not_supported', '2: rules that are not supported come first, also when the walk of a device has no MIB', why());
$pdo->exec('UPDATE item_rtdata SET state = 0 WHERE itemid IN (2001, 2002)');
$w = why();
check($w['code'] === 'no_mib' && $w['count'] === 1 && str_contains($w['url'], 'view=snapshots') && !str_contains($w['url'], 'filter_state'),
	'2: no rule is not supported, the Neighbors rule of Sw2 has no MIB in the walk: no_mib 1 (devices give no LLDP or CDP MIB), the link is the Snapshots view', $w);
$pdo->exec("REPLACE INTO topo_lld_snapshot (itemid, hostid, topology_type, clock, rows_hash, rows_json, rows_total, rows_valid, mib_state) VALUES (2001, 101, 2, 1, 'y', '[]', 0, 0, 2)");
check(why()['code'] === 'no_mib' && why()['count'] === 2, '2: a second host whose Neighbors rule has no MIB: no_mib 2 (hosts are counted)', why());
$pdo->exec("REPLACE INTO topo_lld_snapshot (itemid, hostid, topology_type, clock, rows_hash, rows_json, rows_total, rows_valid, mib_state) VALUES (2002, 102, 2, 1, 'z', '[]', 0, 0, 1)");
check(why()['code'] === 'no_mib' && why()['count'] === 1, '2: Sw2 gives the table of its other Neighbors rule (CDP without LLDP): Sw2 is not counted, no_mib 1', why());
$pdo->exec('UPDATE topo_lld_snapshot SET mib_state = 0 WHERE itemid = 2001');
check(why()['code'] === 'no_neighbors', '2: the MIBs are found or not checked (no native step): no_neighbors', why());
$pdo->exec('UPDATE topo_lld_snapshot SET mib_state = 2, rows_dropped = 3, rows_received = 7, rows_total = 5, rows_valid = 4 WHERE itemid = 2003');
$by_item = array_column(CTopologyPrototype::getSnapshots()['snapshots'], null, 'itemid');
check([$by_item['2003']['mib_state'], $by_item['2003']['rows_dropped'], $by_item['2003']['rows_received'], $by_item['2003']['rows_total'], $by_item['2003']['rows_valid']] === [2, 3, 7, 5, 4]
	&& $by_item['2001']['mib_state'] === 0,
	'GET /topo/snapshots: mib_state, rows_dropped, rows_received and rows_total of each snapshot (2.156 §11)', $by_item['2003'] ?? null);
$pdo->exec('DELETE FROM topo_lld_snapshot WHERE itemid IN (2001, 2002)');
$pdo->exec('UPDATE topo_lld_snapshot SET mib_state = 0, rows_dropped = 0, rows_received = 0, rows_total = 0, rows_valid = 0 WHERE itemid = 2003');
$pdo->exec('UPDATE item_rtdata SET state = 1 WHERE itemid IN (2001, 2002)');
check(why()['code'] === 'rules_not_supported', 'the fixture is back: rules_not_supported', why());
$pdo->exec("REPLACE INTO topo_lld_snapshot (itemid, hostid, topology_type, clock, rows_hash, rows_json, rows_total, rows_valid) VALUES (2003, 102, 2, 1, 'x', '[{}]', 1, 1)");
$w = why();
check($w['code'] === 'never_ran' && $w['url'] === '', '3: a snapshot with rows and no run row: never_ran', $w);
$pdo->exec('INSERT INTO topo_run (id, status, finished_at) VALUES (1, \'idle\', 0) ON DUPLICATE KEY UPDATE finished_at = 0');
check(why()['code'] === 'never_ran', '3: a run row with no finished run: never_ran', why());
check(CTopologyRunRow::neverRan() === true, 'V-21: no run has ended and a rule has a snapshot: never_ran (the note of the header)');
$pdo->exec('UPDATE topo_run SET finished_at = 1800000000 WHERE id = 1');
check(CTopologyRunRow::neverRan() === false, 'V-21: a finished run: not never_ran');

$w = why();
check($w['code'] === 'no_links' && str_contains($w['url'], 'view=lastrun'), '4: a finished run and no link: no_links, the link is the last run (Needs attention)', $w);
// a link that is superseded does not count; a link that is not does
$pdo->exec("INSERT INTO topo_nodes (id, type, attrs, created_at, updated_at) VALUES (9001, 'device', '{}', 1, 1), (9002, 'device', '{}', 1, 1), (9003, 'port', '{}', 1, 1), (9004, 'port', '{}', 1, 1)");
$pdo->exec("UPDATE topo_nodes SET device_id = 9001 WHERE id = 9003");
$pdo->exec("UPDATE topo_nodes SET device_id = 9002 WHERE id = 9004");
$pdo->exec("INSERT INTO topo_edges (id, type, src_id, dst_id, attrs) VALUES (9005, 'physical_link', 9003, 9004, '{\"superseded_at\": 5}')");
check(why()['code'] === 'no_links', '4: a superseded link is no link', why());
$pdo->exec("UPDATE topo_edges SET attrs = '{}' WHERE id = 9005");
check(why() === ['state' => 'hint'], 'every check passes: the hint (choose a focus host or a host group)', why());
// the page does not say it when the filter is not empty or Find a device is used
$g = graph(['hostid' => '101']);
check(($g['view_state']['state'] ?? null) === 'ok', 'a filter is no empty start: no line', $g['view_state'] ?? null);

echo "\n--- another user (access spec §3.2, FR-C A-2, A-4) ---\n";
CWebUser::$data = ['userid' => '3', 'username' => 'zadmin', 'type' => USER_TYPE_ZABBIX_ADMIN, 'roleid' => '2'];
API::$visible = [];
$w = why();
check($w === ['state' => 'no_data'], 'a user who reads none of the reporters: "There is no topology data for the hosts you can see." (no_data), no count and no link of the topology', $w);
$pdo->exec("UPDATE topo_nodes SET attrs = '{\"sysname\": \"d\"}' WHERE id = 9001");
$pdo->exec("INSERT INTO topo_nodes (id, type, host_ref, created_at, updated_at, attrs) VALUES (9010, 'host', 101, 1, 1, '{}')");
$pdo->exec('UPDATE topo_nodes SET represented_by_node_id = 9010 WHERE id = 9001');
API::$visible = [101];
$w = why();
check($w === ['state' => 'hint'], 'a user who reads a reporter whose Device exists: the hint', $w);
API::$visible = [102];
check(why() === ['state' => 'no_data'], 'a user who reads only another host: no_data (the checks never count the hosts that the user cannot read)', why());
login();

// ============================================================================================================
echo "\n=== 5: a superseded link is not drawn and makes no node visible (model 2.138 §12.1, §12.3; FR-C V-1, V-5, decision 17) ===\n";
reset_all($pdo);
login();
network($pdo, $dsn, $user, $password, $R, [1 => [$MAC('0a'), 'x-old'], 2 => [$MAC('0b'), 'b']]);
$old = (int) device_id($pdo, $MAC('0a'));
$b = (int) device_id($pdo, $MAC('0b'));
// the neighbor on Gi0/1 is another one now (the cable moved): the link to X is superseded, X stays as a Device
$rows = [['if_index' => 1, 'rem_chassis' => $MAC('0c'), 'rem_chassis_type' => 'macAddress', 'rem_sysname' => 'y-new', 'rem_port' => 'Eth1', 'rem_port_type' => 'interfaceName', 'source' => 'lldp', 'loc_chassis' => $R],
	['if_index' => 2, 'rem_chassis' => $MAC('0b'), 'rem_chassis_type' => 'macAddress', 'rem_sysname' => 'b', 'rem_port' => 'Eth2', 'rem_port_type' => 'interfaceName', 'source' => 'lldp', 'loc_chassis' => $R]];
snapshot($pdo, 1002, 101, 2, CLOCK + 100, $rows);
$r = run_ingest($dsn, $user, $password);
$new = (int) device_id($pdo, $MAC('0c'));
$superseded = (int) scalar($pdo, "SELECT COUNT(*) FROM topo_edges WHERE type = 'physical_link' AND ".TopologyJson::exists('attrs', '$.superseded_at'));
check($old > 0 && $new > 0 && $superseded === 1, 'the fixture: the old neighbor X has a superseded link on Gi0/1, the new neighbor Y the active one', [$old, $new, $superseded]);
$links_of = static fn (array $g): array => array_values(array_filter($g['relations'], static fn (array $x): bool => in_array($x['type'], ['physical_link', 'device_link'], true)));
$g = graph(['hostid' => '101', 'hops' => 2]);
check(count($links_of($g)) === 2 && array_filter($links_of($g), static fn (array $x): bool => $x['superseded_at'] !== null) === [], 'the graph data has the two active links and no superseded one', array_column($links_of($g), 'superseded_at'));
$ids = array_map('strval', array_column($g['devices'], 'id'));
check(!in_array((string) $old, $ids, true) && in_array((string) $new, $ids, true) && in_array((string) $b, $ids, true), 'the old neighbor is not in the view (a node with only a superseded link is not drawn); the new one and B are', $ids);
$whole = CTopologyPrototype::getView([], '', null);
check(array_filter($whole['relations'], static fn (array $x): bool => ($x['superseded_at'] ?? null) !== null) === [], 'no scope (the whole topology): no superseded relation either');
$ctx = CTopologyPrototype::getRelations(null, true);
check(count(array_filter($ctx, static fn (array $x): bool => ($x['superseded_at'] ?? null) !== null)) === 1, 'getRelations() can still read the superseded link (for the context of a selected node)', count($ctx));
$counts = CTopologyPrototype::getAdjacency();
check(!in_array((string) $old, array_map('strval', array_merge(...$counts)), true), 'a superseded link is no hop: the adjacency of the view scope has no old neighbor');

// ============================================================================================================
echo "\n=== 6: the superseded links of a selected node (model 2.138 §12.3 \"Superseded links\"; FR-C V-5 item 2): read with topology.links.superseded ===\n";
$host_node = (int) scalar($pdo, "SELECT id FROM topo_nodes WHERE type = 'host' AND host_ref = 101");
$a = call(CControllerTopologySupersededGet::class, ['id' => (string) $host_node]);
check(is_array($a) && count($a['relations']) >= 1, 'selecting the Host of the reporter reads its superseded link (the node is a Host: the links of its Device)', $a);
$superseded = array_values(array_filter($a['relations'], static fn (array $x): bool => ($x['superseded_at'] ?? null) !== null));
check(count($superseded) === 1 && $superseded[0]['type'] === 'physical_link' && ($superseded[0]['superseded_at'] ?? 0) > 0, 'one superseded physical link, with superseded_at', array_column($superseded, 'type'));
$ids = array_map('strval', array_column($a['devices'], 'id'));
check(in_array((string) $old, $ids, true) && !in_array((string) $b, $ids, true) && !in_array((string) $new, $ids, true), 'and the node at the other end (the old neighbor X), not the nodes that have only active links', $ids);
$s_ids = [(string) ($superseded[0]['source'] ?? ''), (string) ($superseded[0]['target'] ?? '')];
check(in_array((string) $old, $s_ids, true), 'the line joins the old neighbor and the reporter', $s_ids);
$a = call(CControllerTopologySupersededGet::class, ['id' => (string) $old]);
check(is_array($a) && count(array_filter($a['relations'], static fn (array $x): bool => ($x['superseded_at'] ?? null) !== null)) === 1 && in_array((string) $host_node, array_map('strval', array_column($a['devices'], 'id')), true), 'selecting the old neighbor reads the same line and the Host at its other end');
$a = call(CControllerTopologySupersededGet::class, ['id' => (string) $b]);
check($a === ['relations' => [], 'devices' => []] || (is_array($a) && $a['relations'] === [] && $a['devices'] === []), 'a node with no superseded link reads nothing', $a);
$before = $state_rows = (int) scalar($pdo, 'SELECT COUNT(*) FROM topo_edges');
call(CControllerTopologySupersededGet::class, ['id' => (string) $host_node]);
check((int) scalar($pdo, 'SELECT COUNT(*) FROM topo_edges') === $before, 'the read writes nothing');

// ============================================================================================================
echo "\n=== 7: Replaced links in the panel of a node (model 2.138 §12.5; FR-C V-14): read with the ports of the Device ===\n";
$reporter = (int) scalar($pdo, "SELECT id FROM topo_nodes WHERE type = 'device' AND represented_by_node_id = ?", [$host_node]);
$p = call(CControllerTopologyPortsGet::class, ['id' => (string) $reporter]);
check(is_array($p) && isset($p['groups']) && isset($p['replaced']), 'topology.ports.get answers with the groups and the Replaced links', array_keys((array) $p));
check(count($p['replaced']) === 1, 'one row for the one superseded link of the Device', $p['replaced']);
$row = $p['replaced'][0];
check($row['neighbor'] === 'x-old' && $row['port'] === 'Gi0/1' && $row['remote_port'] === 'Eth1' && (int) $row['superseded_at'] > 0 && (string) $row['neighbor_id'] === (string) $old, 'the old neighbor, both ports, replaced at', $row);
check(is_array($row['replaced_by']) && $row['replaced_by']['neighbor'] === 'y-new' && $row['replaced_by']['port'] === 'Eth1' && (string) $row['replaced_by']['neighbor_id'] === (string) $new, 'and the link that replaced it on the port: the new neighbor and its port', $row['replaced_by']);
$connected = $p['groups']['connected'] ?? [];
check(count($connected) === 2 && !in_array((string) $row['edge_id'], array_map('strval', array_column($connected, 'edge_id')), true), 'the Links (connected) have the two active links and no superseded row', array_column($connected, 'edge_id'));
$p2 = call(CControllerTopologyPortsGet::class, ['id' => (string) $b]);
check($p2['replaced'] === [], 'a Device with no superseded link has no Replaced links (not shown when empty)', $p2['replaced']);
$p3 = call(CControllerTopologyPortsGet::class, ['id' => (string) $old]);
check(count($p3['replaced']) === 1 && $p3['replaced'][0]['neighbor'] === 'Switch R' && $p3['replaced'][0]['replaced_by'] === null, 'seen from the old neighbor: the reporter is the old neighbor of the row, and nothing replaced the link on its port', $p3['replaced']);

// ============================================================================================================
echo "\n=== 8: the Snapshots view (model 2.140 §12.7; FR-C 0.69 V-26, A-6; task 153 part 1): the third view of the page, for the Super admin only ===\n";
check(CControllerTopologyView::viewsFor(USER_TYPE_SUPER_ADMIN) === ['graph', 'lastrun', 'snapshots'], 'the switch has three items for the Super admin: Graph, Last run, Snapshots', CControllerTopologyView::viewsFor(USER_TYPE_SUPER_ADMIN));
check(CControllerTopologyView::viewsFor(USER_TYPE_ZABBIX_ADMIN) === ['graph', 'lastrun'] && CControllerTopologyView::viewsFor(USER_TYPE_ZABBIX_USER) === ['graph', 'lastrun'], 'and two for another user: no Snapshots item', CControllerTopologyView::viewsFor(USER_TYPE_ZABBIX_ADMIN));
reset_all($pdo);
login();
$pdo->exec('DELETE FROM profiles');
add_host($pdo, 101, 'SwR', 'Switch R', '10.0.0.1');
add_host($pdo, 102, 'Sw2', 'Switch 2', '10.0.0.2');
API::$visible = [101, 102];
rule($pdo, 3001, 101);
rule($pdo, 3002, 102, 0, 1, 'Timeout while connecting');
$pdo->exec("REPLACE INTO topo_lld_snapshot (itemid, hostid, topology_type, clock, rows_hash, rows_json, rows_total, rows_valid) VALUES (3001, 101, 2, ".time().", 'x', '[{}]', 1, 1)");
$data = page(CControllerTopologyView::class, ['view' => 'snapshots']);
check($data['view'] === 'snapshots' && $data['snapshots']['total'] === 2 && array_column($data['snapshots']['snapshots'], 'itemid') === ['3002', '3001'], 'view=snapshots has the list of the rules (one row for each rule, as the list was in the last run view)', $data['snapshots']['total'] ?? null);
check(!isset($data['rows']) && !isset($data['summary']), 'and nothing of the last run (no observation list, no run summary)', array_keys($data));
$data = page(CControllerTopologyView::class, ['view' => 'lastrun']);
check($data['view'] === 'lastrun' && !isset($data['snapshots']) && isset($data['rows']) && isset($data['summary']) || array_key_exists('summary', $data), 'view=lastrun has the run summary and the observation list and no snapshots any more', array_keys($data));
$data = page(CControllerTopologyView::class, ['view' => 'snapshots', 'filter_state' => 'not_supported']);
check($data['rule_state'] === 'not_supported' && array_column($data['snapshots']['snapshots'], 'itemid') === ['3002'] && $data['snapshots']['snapshots'][0]['error'] === 'Timeout while connecting', 'the State filter "Not supported" lists the rule that is not supported, with its error');
$data = page(CControllerTopologyView::class, ['view' => 'snapshots', 'filter_snapshot_state' => 'none']);
check(array_column($data['snapshots']['snapshots'], 'itemid') === ['3002'], 'the filter of the snapshot state works');

// ============================================================================================================
echo "\n=== 9: the filter row of the Snapshots view (model 2.142 §12.7; FR-C 0.70 V-26; D38; task 155 parts 1 to 3, 6) ===\n";
$pdo->exec('DELETE FROM profiles');
add_host($pdo, 103, 'Sw3', 'Switch 3', '10.0.0.3');
API::$visible = [101, 102, 103];
rule($pdo, 3003, 103);                                      // supported, no snapshot: none, normal
rule($pdo, 3004, 103, 0, 1, 'Cannot connect');              // not supported, no snapshot: none, not supported
$pdo->exec("REPLACE INTO topo_lld_snapshot (itemid, hostid, topology_type, clock, rows_hash, rows_json, rows_total, rows_valid) VALUES (3002, 102, 2, 1, 'x', '[{}]', 1, 1)");      // 3002: old and not supported
$ids = static function (array $data): array {      // sorted: the list is by host name, rule name
	$list = array_column($data['snapshots']['snapshots'], 'itemid');
	sort($list);

	return $list;
};
$show = static fn (array $input): array => page(CControllerTopologyView::class, ['view' => 'snapshots'] + $input);
// the rows: 3001 fresh normal (host 101), 3002 old not supported (102), 3003 none normal (103), 3004 none not supported (103)
check($ids($show([])) === ['3001', '3002', '3003', '3004'], 'no filter: the four rules', $ids($show([])));
check($ids($show(['filter_snapshot_state' => 'any', 'filter_state' => 'any'])) === $ids($show([])), 'Any and Any is no filter (the radios send "any")');
check($ids($show(['filter_snapshot_state' => 'fresh'])) === ['3001'], 'Snapshot Fresh', $ids($show(['filter_snapshot_state' => 'fresh'])));
check($ids($show(['filter_snapshot_state' => 'old'])) === ['3002'], 'Snapshot Old');
check($ids($show(['filter_snapshot_state' => 'none'])) === ['3003', '3004'], 'Snapshot No data (the value is none)');
check($ids($show(['filter_state' => 'normal'])) === ['3001', '3003'], 'State Normal: the rules that are supported', $ids($show(['filter_state' => 'normal'])));
check($ids($show(['filter_state' => 'not_supported'])) === ['3002', '3004'], 'State Not supported', $ids($show(['filter_state' => 'not_supported'])));
check($ids($show(['filter_snapshot_state' => 'old', 'filter_state' => 'not_supported'])) === ['3002'], 'Snapshot Old and State Not supported: only the old rules that are not supported');
check($ids($show(['filter_snapshot_state' => 'old', 'filter_state' => 'normal'])) === [], 'Snapshot Old and State Normal: none (the only old rule is not supported)');
check($ids($show(['filter_snapshot_state' => 'none', 'filter_state' => 'not_supported'])) === ['3004'], 'Snapshot No data and State Not supported');
check($ids($show(['filter_hostids' => ['103']])) === ['3003', '3004'] && $ids($show(['filter_hostids' => ['101', '102']])) === ['3001', '3002'], 'Hosts is a multiselect: one host, or two', $ids($show(['filter_hostids' => ['101', '102']])));
check($ids($show(['filter_hostids' => ['103'], 'filter_snapshot_state' => 'none', 'filter_state' => 'normal'])) === ['3003'], 'the three filters together');
$data = $show(['filter_hostids' => ['101', '102'], 'filter_snapshot_state' => 'old']);
check(array_column($data['filter']['hosts'], 'id') === ['101', '102'] && $data['snapshot_state'] === 'old' && $data['rule_state'] === null, 'the data of the page has the filter as the row shows it (the hosts for the multiselect, the two radios)', [$data['snapshot_state'], $data['rule_state']]);
// the HTML of the row (parts 1, 2, 7): the view file is rendered with the data of the controller (no login needed; the page check does the same in Chrome)
if (!defined('DATE_TIME_FORMAT_SECONDS')) {
	define('DATE_TIME_FORMAT_SECONDS', 'Y-m-d H:i:s');      // the format of the user's language, set by the page at its start
}
if (!function_exists('zbx_add_post_js')) {
	function zbx_add_post_js(string $script): void {      // the multiselect puts its script into the page: no page here
	}
}
$render = static function (array $data): string {
	$html_page = new class {
		public array $items = [];

		public function addItem($item): self {
			$this->items[] = $item;

			return $this;
		}
	};
	include __DIR__.'/../../../ui/app/views/monitoring.topology.snapshots.body.php';

	return implode("\n", array_map(static fn ($item): string => is_object($item) ? $item->toString() : (string) $item, $html_page->items));
};
$html = $render($show(['filter_snapshot_state' => 'old', 'filter_state' => 'not_supported', 'filter_hostids' => ['102']]));
check(substr_count($html, 'topology-snapshots-filter') >= 1 && str_contains($html, 'topology-filter-bar'), 'the row is one form with the class of the graph filter row');
foreach (['Hosts', 'Snapshot', 'State', 'Apply', 'Reset'] as $label) {
	check(str_contains($html, '>'.$label.'<'), "the row has the control {$label}", $label);
}
check(preg_match_all('/<input[^>]+name="filter_snapshot_state"[^>]*>/', $html, $m) === 5 && str_contains(implode('', $m[0]), 'value="any"') && str_contains(implode('', $m[0]), 'value="none"'), 'Snapshot is a radio of five: Any, Fresh, Old, Not used, No data (the value of the last is none)', count($m[0] ?? []));
check(preg_match_all('/<input[^>]+name="filter_state"[^>]*>/', $html, $m) === 3 && str_contains(implode('', $m[0]), 'value="normal"') && str_contains(implode('', $m[0]), 'value="not_supported"'), 'State is a radio of three: Any, Normal, Not supported');
check(preg_match('/<input[^>]+value="old"[^>]*checked|<input[^>]+checked[^>]+value="old"/', $html) === 1 && preg_match('/<input[^>]+value="not_supported"[^>]*checked|<input[^>]+checked[^>]+value="not_supported"/', $html) === 1, 'the radios show the filter that is set (Old, Not supported)');
check(str_contains($html, 'No data') && !preg_match('/>None</', $html), 'the state none is shown as "No data" (no "None")');
check(!preg_match('/<a [^>]*>(All|Fresh|Old|Not used|None|Not supported)<\/a>/', $html), 'and the row of links is gone');
check(str_contains($html, 'name="filter_set"') && str_contains($html, 'filter_rst=1'), 'Apply sends filter_set, Reset goes to filter_rst');
check(str_contains($html, 'filter_hostids[]') || str_contains($html, 'filter_hostids'), 'Hosts is the multiselect of the host filter');
check(str_contains($html, 'id="topology-snapshot-state-old"') && str_contains($html, 'id="topology-rule-state-not_supported"') && str_contains($html, 'id="topology-snapshots-apply"') && str_contains($html, 'id="topology-snapshots-reset"'), 'the ids that the page check clicks are there');
check(str_contains($html, 'topology-filter-wrap'), 'the row may wrap at a narrow page (part 7: no control is cut)');

// the kept filter (part 3; the profile keys web.topology.snapshots.filter.*)
$pdo->exec('DELETE FROM profiles');
$data = $show(['filter_set' => '1', 'filter_hostids' => ['103'], 'filter_snapshot_state' => 'none', 'filter_state' => 'not_supported']);
CProfile::flush();
check($ids($data) === ['3004'], 'Apply shows the filter', $ids($data));
check(scalar($pdo, "SELECT COUNT(*) FROM profiles WHERE idx LIKE 'web.topology.snapshots.filter.%'") >= 3 && scalar($pdo, "SELECT COUNT(*) FROM profiles WHERE idx = 'web.topology.snapshots.hostid'") == 0, 'it is kept in web.topology.snapshots.filter.* (and not in the old key of the host)', scalar($pdo, "SELECT GROUP_CONCAT(idx) FROM profiles WHERE idx LIKE 'web.topology.snapshots%'"));
$data = $show([]);
check($ids($data) === ['3004'] && $data['snapshot_state'] === 'none' && $data['rule_state'] === 'not_supported' && array_column($data['filter']['hosts'], 'id') === ['103'], 'the view opens with the filter of the last Apply (all three fields)', $ids($data));
$data = $show(['filter_snapshot_state' => 'old']);
CProfile::flush();
check($ids($data) === ['3002'] && $data['rule_state'] === null && $data['filter']['hosts'] === [], 'a link with a filter shows that filter alone (the fields it does not name are Any), not the kept one', $ids($data));
$data = $show([]);
check($ids($data) === ['3004'], 'and the link did not change the kept filter');
CProfile::flush();
$data = $show(['filter_rst' => '1']);
CProfile::flush();
check($data['snapshots']['total'] === 4 && scalar($pdo, "SELECT COUNT(*) FROM profiles WHERE idx LIKE 'web.topology.snapshots%'") == 0, 'Reset clears the filter and the profile keys', scalar($pdo, "SELECT COUNT(*) FROM profiles WHERE idx LIKE 'web.topology.snapshots%'"));
check($show([])['snapshots']['total'] === 4, 'the view opens with no filter after Reset');
$pdo->exec("INSERT INTO profiles (profileid, userid, idx, idx2, value_id, value_int, value_str, source, type) VALUES (9001, 1, 'web.topology.snapshots.hostid', 0, 102, 0, '', '', 1)");
$data = $show([]);
CProfile::flush();
check($ids($data) === ['3002'] && scalar($pdo, "SELECT COUNT(*) FROM profiles WHERE idx = 'web.topology.snapshots.hostid'") == 0, 'part 6: the host kept under the old key web.topology.snapshots.hostid is moved to the new keys (used once, the old key is gone)', $ids($data));
$show(['filter_rst' => '1']);
CProfile::flush();
$pdo->exec('DELETE FROM profiles');

// another user: refused, with nothing (A-6: as if the view did not exist); the page of release 1 is for the Super admin
foreach ([USER_TYPE_ZABBIX_ADMIN, USER_TYPE_ZABBIX_USER] as $type) {
	CWebUser::$data = ['userid' => '3', 'username' => 'other', 'type' => $type, 'roleid' => $type == USER_TYPE_SUPER_ADMIN ? '3' : '2', 'rows_per_page' => 50];
	$denied = null;
	try {
		page(CControllerTopologyView::class, ['view' => 'snapshots']);
	}
	catch (CAccessDeniedException $exception) {
		$denied = $exception->getMessage();
	}
	check($denied !== null, 'a user of type '.$type.' asking for view=snapshots is refused (no list, no count, no hint of what is there)', $denied);
}
login();

// ============================================================================================================
echo "\n=== 10: the status endpoint and the header: the reason of a request, started_reason, executor_missing from executor_seen_at (model 2.146 §6.1; FR-C V-21; task 159 part 5) ===\n";
login();
$set_run = static function (array $columns) use ($pdo): void {
	$pdo->exec("UPDATE topo_run SET status = 'done', owner = '', heartbeat = 0, requested_at = 0, requested_by = '', requested_reason = '', started_reason = '', executor_seen_at = 0, finished_at = ".(time() - 600)." WHERE id = 1");
	$sets = [];
	foreach ($columns as $name => $value) {
		$sets[] = $name.' = '.(is_string($value) ? $pdo->quote($value) : (int) $value);
	}
	if ($sets) {
		$pdo->exec('UPDATE topo_run SET '.implode(', ', $sets).' WHERE id = 1');
	}
};
$status = static fn (): array => call(CControllerTopologyIngestStatus::class, []);
$set_run([]);
$st = $status();
check($st['requested'] === false && $st['requested_reason'] === null && $st['executor_missing'] === false, 'no request: no reason, the executor is not missing', $st);
foreach (['user', 'timer', 'data'] as $reason) {
	$set_run(['requested_at' => time() - 100, 'requested_reason' => $reason, 'requested_by' => $reason === 'user' ? 'Admin' : '', 'executor_seen_at' => time() - 2]);
	$st = $status();
	check($st['requested'] === true && $st['requested_reason'] === $reason && $st['executor_missing'] === false, "a {$reason} request, the executor seen 2 s ago: the reason is in the answer, the executor is not missing", $st);
	check(($st['requested_by_user'] ?? null) === ($reason === 'user'), "'Run requested' is for a user request only (requested_by_user is ".($reason === 'user' ? 'true' : 'false').' for '.$reason.')', $st['requested_by_user'] ?? null);
}
$set_run(['requested_at' => time() - 5, 'requested_reason' => 'user', 'executor_seen_at' => time() - 119]);
check($status()['executor_missing'] === false, 'the executor seen 119 s ago (the limit is 2 minutes, longer than the minute of a CLI job): not missing');
$set_run(['requested_at' => time() - 5, 'requested_reason' => 'user', 'executor_seen_at' => time() - 121]);
check($status()['executor_missing'] === true, 'a request waits and the executor was seen 121 s ago: executor_missing, though the request is 5 s old (was: 30 s, shorter than the minute of a CLI job; before 2.146: a request older than 5 minutes)');
$set_run(['requested_at' => time() - 5, 'requested_reason' => 'user', 'executor_seen_at' => time() - 61]);
check($status()['executor_missing'] === false, 'a CLI job each minute (seen 61 s ago, the job runs once a minute): not missing');
$set_run(['requested_at' => time() - 3600, 'requested_reason' => 'data', 'executor_seen_at' => time() - 3]);
check($status()['executor_missing'] === false, 'a `data` request that waits for an hour on purpose (the executor is seen): not missing (was: missing after 5 minutes)');
$set_run(['requested_at' => time() - 20, 'requested_reason' => 'user', 'executor_seen_at' => 0]);
check($status()['executor_missing'] === true, 'a request and an executor that was never seen: missing');
$set_run(['requested_at' => 0, 'executor_seen_at' => time() - 5000]);
check($status()['executor_missing'] === false, 'no request: never missing, however old executor_seen_at is');
$set_run(['started_reason' => 'timer', 'started_by' => 'CLI', 'run_id' => 'abc']);
$st = $status();
check(($st['started_reason'] ?? null) === 'timer', 'the answer has started_reason (the reason of the request that the last run took)', $st['started_reason'] ?? null);
$set_run(['started_reason' => '']);
$st = $status();
check(array_key_exists('started_reason', $st) && $st['started_reason'] === null, 'a run that took no request: started_reason is null');
$page = page(CControllerTopologyView::class, ['view' => 'graph']);
$set_run(['requested_at' => time() - 100, 'requested_reason' => 'data', 'executor_seen_at' => time() - 2]);
$page = page(CControllerTopologyView::class, ['view' => 'lastrun']);
check($page['requested'] === true && $page['requested_by_user'] === false && $page['executor_missing'] === false, 'the page header data: a `data` request is a request but not a "Run requested" (requested_by_user false)', [$page['requested'], $page['requested_by_user'] ?? null]);
$set_run(['requested_at' => time() - 200, 'requested_reason' => 'user', 'executor_seen_at' => time() - 130]);
$page = page(CControllerTopologyView::class, ['view' => 'lastrun']);
check($page['requested_by_user'] === true && $page['executor_missing'] === true, 'a user request and an executor away: "Run requested" and the warning');
$set_run([]);

// ============================================================================================================
echo "\n=== 5: the rows of a snapshot (topology.snapshots.rows; UI spec 0.5 §11; FR-C V-26; task 186) ===\n";
reset_all($pdo);
login();
add_host($pdo, 101, 'SwR', 'Switch R', '10.0.0.1');
API::$visible = [101];
rule($pdo, 3001, 101);                                  // a rule with 3 rows, one value with <b>
$three = [['{#IFNAME}' => 'Gi0/1', '{#LOC_CHASSIS}' => 'aa:bb:cc:00:00:01', '{#REM_SYSNAME}' => 'x<b>y</b>'], ['{#IFNAME}' => 'Gi0/2'], ['{#IFNAME}' => 'Gi0/3']];
$pdo->prepare('REPLACE INTO topo_lld_snapshot (itemid, hostid, topology_type, clock, rows_hash, rows_json, rows_total, rows_valid, rows_received) VALUES (3001, 101, 2, ?, ?, ?, 3, 3, 3)')
	->execute([time(), 'h3', json_encode($three)]);
rule($pdo, 3002, 101);                                  // a rule with no snapshot
rule($pdo, 3003, 101);                                  // a rule with 1 001 rows
$many = array_map(static fn (int $n): array => ['{#IFNAME}' => 'p'.$n], range(1, 1001));
$pdo->prepare('REPLACE INTO topo_lld_snapshot (itemid, hostid, topology_type, clock, rows_hash, rows_json, rows_total, rows_valid, rows_received) VALUES (3003, 101, 2, ?, ?, ?, 1001, 1001, 1001)')
	->execute([time(), 'h1001', json_encode($many)]);
$pdo->exec("REPLACE INTO items (itemid, hostid, status, topology_type, flags, name) VALUES (3004, 101, 0, 0, 1, 'Not a topology rule')");

$answer = call(CControllerTopologySnapshotsRows::class, ['itemid' => '3001']);
check(isset($answer['snapshot'], $answer['rows']) && $answer['snapshot']['itemid'] === '3001' && $answer['snapshot']['host'] === 'Switch R' && $answer['snapshot']['rule'] === 'Rule 3001'
	&& $answer['snapshot']['state'] === 'fresh' && $answer['snapshot']['rows_total'] === 3, '1: a rule with a snapshot: the fields of its row of the list (host, rule, state, rows_total)', $answer['snapshot'] ?? $answer);
check($answer['rows'] === $three && $answer['rows_count'] === 3 && $answer['rows_limit'] === 1000, '1: its rows as stored (the stored order of the keys) and the count of all rows', $answer['rows'] ?? null);
check($answer['snapshot'] === array_column(CTopologyPrototype::getSnapshots()['snapshots'], null, 'itemid')['3001'], '1: the fields are those of the row of GET /topo/snapshots');

$raw = (function (): string {
	$controller = new CControllerTopologySnapshotsRows();
	foreach (['raw_input' => ['itemid' => '3001'], 'validate_csrf_token' => false] as $property => $value) {
		$reflection = new ReflectionProperty(CController::class, $property);
		$reflection->setAccessible(true);
		$reflection->setValue($controller, $value);
	}
	return $controller->run()->getData()['main_block'];
})();
check(!str_contains($raw, '<b>') && str_contains($raw, '\\u003Cb\\u003E'), '1: the text <b> of a value is not markup in the answer (the JSON hex flags)', substr($raw, (int) strpos($raw, 'REM_SYSNAME') - 5, 120));

foreach (['3002' => 'a rule with no snapshot', '3004' => 'an item that is not a topology rule', '999999' => 'an item that does not exist'] as $itemid => $what) {
	$answer = call(CControllerTopologySnapshotsRows::class, ['itemid' => (string) $itemid]);
	check(isset($answer['error']) && $answer['error']['title'] === 'Not found' && !isset($answer['rows']), '2: '.$what.': not found', $answer);
}

$answer = call(CControllerTopologySnapshotsRows::class, ['itemid' => '3003']);
check($answer['reasons'] === [] && is_string($answer['topology_type_label']) && $answer['topology_type_label'] !== '' && preg_match('/^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$/', $answer['clock_text']),
	'3: the header data: the label of the topology type, the time of the snapshot as the page prints it, no reason line for a complete snapshot', [$answer['topology_type_label'], $answer['clock_text'], $answer['reasons']]);
$pdo->exec('UPDATE topo_lld_snapshot SET rows_received = 1005, rows_total = 1001, rows_valid = 1000 WHERE itemid = 3003');
$answer = call(CControllerTopologySnapshotsRows::class, ['itemid' => '3003']);
check(count($answer['reasons']) === 2 && str_contains($answer['reasons'][0], '4 rows removed by the LLD filter') && str_contains($answer['reasons'][1], '1 row refused by the row contract'),
	'3: the reason lines of the list are in the answer (4 rows removed by the filter, 1 refused by the contract)', $answer['reasons']);
$pdo->exec('UPDATE topo_lld_snapshot SET rows_received = 1001, rows_total = 1001, rows_valid = 1001 WHERE itemid = 3003');
$answer = call(CControllerTopologySnapshotsRows::class, ['itemid' => '3003']);
check(count($answer['rows']) === 1000 && $answer['rows_count'] === 1001 && $answer['rows'][0] === ['{#IFNAME}' => 'p1'] && $answer['rows'][999] === ['{#IFNAME}' => 'p1000'],
	'3: a snapshot of 1 001 rows gives 1 000 rows (the first ones) and the count 1 001', [count($answer['rows']), $answer['rows_count']]);

check(call(CControllerTopologySnapshotsRows::class, []) !== null && isset(call(CControllerTopologySnapshotsRows::class, [])['error']), '4: no itemid: the JSON error of an invalid request');
CWebUser::$data = ['userid' => '5', 'username' => 'plain', 'type' => USER_TYPE_ZABBIX_ADMIN, 'roleid' => '2', 'rows_per_page' => 50];
check(call(CControllerTopologySnapshotsRows::class, ['itemid' => '3001']) === 'denied', '4: not Super admin: refused, as the list is');
check(call(CControllerTopologySnapshotsGet::class, []) === 'denied', '4: the list is refused for the same user (the control)');
login();


echo "\nAll graph endpoint checks passed ({$checks}).\n";
