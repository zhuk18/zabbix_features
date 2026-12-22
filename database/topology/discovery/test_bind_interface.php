#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * test_bind_interface.php — task 107, topology-1-model.md 2.91 §9.7 "Bind to interface" and §11: the operations topology.ports.interfaces / bind / unbind through the real controller classes, with
 * their refusals and the guest; the interfaces of a host that the user may not read are not listed and not bound (the lookup is one SQL query, task 111); the ingest rules (a bound port on a host with a PORTS rule takes the row of its index, a host without a PORTS rule
 * leaves the binding alone, deleted items show "interface not found" and Unbind works). The real ingest.php runs as a process.
 *
 * Usage: test_bind_interface.php <PDO DSN> <database user> [password]
 * Expects a THROWAWAY database (tables are dropped and recreated). Never point it at a real Zabbix database.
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
	fwrite(STDERR, "Usage: {$argv[0]} <PDO DSN> <database user> [password]\n");
	exit(1);
}
[$dsn, $user] = $args;
$password = $args[2] ?? '';
if (!preg_match('/dbname=([A-Za-z0-9_]+)/', $dsn, $m)) {
	fail_test('the DSN needs dbname=');
}
$dbname = $m[1];

$pdo = new PDO($dsn, $user, $password, [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
$pdo->exec('SET FOREIGN_KEY_CHECKS = 0');
foreach (['topo_identity_keys', 'topo_observations', 'topo_edges', 'topo_nodes', 'topo_lld_row', 'topology_prototype', 'topo_lld_snapshot', 'host_inventory', 'interface', 'item_tag', 'item_discovery', 'items', 'globalmacro',
		'proxy', 'hosts'] as $table) {
	$pdo->exec("DROP TABLE IF EXISTS {$table}");
}
$pdo->exec('SET FOREIGN_KEY_CHECKS = 1');
$pdo->exec("CREATE TABLE hosts (hostid BIGINT UNSIGNED PRIMARY KEY, host VARCHAR(128) NOT NULL, name VARCHAR(128) NOT NULL DEFAULT '', status INT NOT NULL DEFAULT 0)");
$pdo->exec('CREATE TABLE proxy (proxyid BIGINT UNSIGNED PRIMARY KEY)');
$pdo->exec('CREATE TABLE globalmacro (globalmacroid BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT, macro VARCHAR(255) NOT NULL DEFAULT \'\', value VARCHAR(2048) NOT NULL DEFAULT \'\')');
$pdo->exec('CREATE TABLE items (itemid BIGINT UNSIGNED PRIMARY KEY, hostid BIGINT UNSIGNED NOT NULL, name VARCHAR(255) NOT NULL DEFAULT \'\', status INT NOT NULL DEFAULT 0, topology_type INT NOT NULL DEFAULT 0, type INT NOT NULL DEFAULT 0, key_ VARCHAR(2048) NOT NULL DEFAULT \'\', flags INT NOT NULL DEFAULT 0)');
$pdo->exec('CREATE TABLE item_discovery (itemid BIGINT UNSIGNED PRIMARY KEY, key_ VARCHAR(2048) NOT NULL DEFAULT \'\')');
$pdo->exec('CREATE TABLE item_tag (itemtagid BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT, itemid BIGINT UNSIGNED NOT NULL, tag VARCHAR(255) NOT NULL DEFAULT \'\', value VARCHAR(255) NOT NULL DEFAULT \'\')');
require_once __DIR__.'/standin_rows.inc.php';
standin_create_row_tables($pdo);      // task 214 part 6: topo_lld_row and topology_prototype next to the stand-in tables
$pdo->exec(file_get_contents(__DIR__.'/../mysql_schema.sql'));
$pdo->exec('CREATE TABLE topo_lld_snapshot (itemid BIGINT UNSIGNED PRIMARY KEY, hostid BIGINT UNSIGNED NOT NULL, topology_type INT NOT NULL DEFAULT 0,'.
	' clock INT NOT NULL DEFAULT 0, rows_hash VARCHAR(64) NOT NULL DEFAULT \'\', rows_json LONGTEXT NOT NULL, rows_total INT NOT NULL DEFAULT 0,'.
	' rows_valid INT NOT NULL DEFAULT 0, unit VARCHAR(255) NOT NULL DEFAULT \'\')');
standin_create_row_triggers($pdo);      // the header exists now: the triggers that fill topo_lld_row from rows_json

// ---- the Zabbix PHP layer against the test database ----
$ui = realpath(__DIR__.'/../../../ui');
chdir($ui);
set_include_path($ui);
require_once 'include/classes/core/CAutoloader.php';

/** Stub: the real helper reads the severity names and colours from the Zabbix `config` table, which the test database does not have. */
class CSeverityHelper {
	public static function getName(int $severity): string {
		return 'Severity '.$severity;
	}

	public static function getColor(int $severity): string {
		return 'AA00'.sprintf('%02X', $severity);
	}
}

/** Stub of the API facade: only the visible hosts matter to the topology classes. */
class API {
	public static array $visible = [];
	/** @var int[] hosts that the user may not read */
	public static array $unreadable = [];
	/** @var array[] active triggers: ['priority' => int, 'itemids' => [..]] */
	public static array $triggers = [];
	public static int $trigger_calls = 0;

	public static function Trigger() {
		return new class {
			public function get($options) {
				API::$trigger_calls++;
				$out = [];
				foreach (API::$triggers as $n => $trigger) {
					$hit = array_values(array_intersect($trigger['itemids'], $options['itemids']));
					if ($hit) {
						$out[] = ['triggerid' => (string) ($n + 1), 'priority' => (string) $trigger['priority'],
							'items' => array_map(static fn ($id): array => ['itemid' => (string) $id], $hit)];
					}
				}
				return $out;
			}
		};
	}

	/** Problems of the active triggers above (the severity of a link comes from them, so that the tag-based permissions apply): a trigger
	 * with 'tag_hidden' => true is one the user may not see (a tag filter of the user group). */
	public static function Problem() {
		return new class {
			public function get($options) {
				$out = [];
				foreach (API::$triggers as $n => $trigger) {
					if (in_array((string) ($n + 1), array_map('strval', $options['objectids'] ?? []), true) && empty($trigger['tag_hidden'])) {
						$out[] = ['objectid' => (string) ($n + 1), 'severity' => (string) $trigger['priority']];
					}
				}
				return $out;
			}
		};
	}

	/** @var array[] items: itemid => ['key_', 'lastvalue', 'lastclock'] (the load of a port) */
	public static array $items = [];
	public static int $item_calls = 0;

	public static function Item() {
		return new class {
			public function get($options) {
				API::$item_calls++;
				$out = [];
				foreach ($options['itemids'] as $id) {
					if (isset(API::$items[$id])) {
						$out[] = ['itemid' => (string) $id] + API::$items[$id];
					}
				}
				return $out;
			}
		};
	}

	public static function Host() {
		return new class {
			public function get($options) {
				if (isset($options['hostids'])) {
					// the lookup of the interface items reads the hosts that the user may read (task 111): the ones of API::$unreadable are not among them
					return array_values(array_map(static fn ($id): array => ['hostid' => (string) $id], array_diff(array_map('strval', $options['hostids']), array_map('strval', API::$unreadable))));
				}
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

// ---- helpers ----

function node(PDO $pdo, string $type, array $attrs, ?int $device_id = null): int {
	$pdo->prepare('INSERT INTO topo_nodes (type, device_id, attrs, created_at, updated_at) VALUES (?, ?, ?, 0, 0)')
		->execute([$type, $device_id, json_encode($attrs)]);

	return (int) $pdo->lastInsertId();
}

function device(PDO $pdo, string $name): int {
	return node($pdo, 'device', ['sysname' => $name, 'chassis_id' => $name]);
}

function port(PDO $pdo, int $device_id, int $if_index, string $name): int {
	return node($pdo, 'port', ['if_index' => $if_index, 'name' => $name, 'pseudo' => false, 'oper_status' => 'up'], $device_id);
}

function edge(PDO $pdo, string $type, int $src, int $dst, array $attrs): int {
	$pdo->prepare('INSERT INTO topo_edges (type, src_id, dst_id, attrs, created_at) VALUES (?, ?, ?, ?, 0)')
		->execute([$type, $src, $dst, json_encode($attrs)]);

	return (int) $pdo->lastInsertId();
}

function reset_topology(PDO $pdo): void {
	$pdo->exec('SET FOREIGN_KEY_CHECKS = 0');
	foreach (['topo_decision', 'topo_identity_keys', 'topo_observations', 'topo_edges', 'topo_nodes'] as $table) {
		$pdo->exec("TRUNCATE TABLE {$table}");
	}
	$pdo->exec('SET FOREIGN_KEY_CHECKS = 1');
}

function edge_row(PDO $pdo, int $id): ?array {
	$stmt = $pdo->prepare('SELECT id, type, src_id, dst_id, attrs FROM topo_edges WHERE id = ?');
	$stmt->execute([$id]);
	$row = $stmt->fetch(PDO::FETCH_ASSOC);

	return $row ? ['id' => (int) $row['id'], 'type' => $row['type'], 'src' => (int) $row['src_id'],
		'dst' => (int) $row['dst_id']] + json_decode($row['attrs'], true) : null;
}

function edge_count(PDO $pdo): int {
	return (int) $pdo->query('SELECT COUNT(*) FROM topo_edges')->fetchColumn();
}

function login(bool $guest = false): void {
	require_once __DIR__.'/test_role_seed.php';      // task 164: the role element of the topology page for a test user
	CWebUser::$data = ['userid' => $guest ? '2' : '1', 'username' => $guest ? ZBX_GUEST_USER : 'Admin', 'type' => USER_TYPE_SUPER_ADMIN, 'roleid' => '3'];
}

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

	return json_decode($response->getData()['main_block'], true);
}

function failed(array|string $answer): bool {
	return is_array($answer) && isset($answer['error']);
}

function neighbor(array $neighbors, int $id): ?array {
	foreach ($neighbors as $n) {
		if ((int) $n['id'] === $id) {
			return $n;
		}
	}

	return null;
}


$pdo->exec("CREATE TABLE IF NOT EXISTS interface (interfaceid BIGINT UNSIGNED PRIMARY KEY, hostid BIGINT UNSIGNED NOT NULL, type INT NOT NULL, useip INT NOT NULL DEFAULT 1, ip VARCHAR(64) NOT NULL DEFAULT '', main INT NOT NULL DEFAULT 1, dns VARCHAR(255) NOT NULL DEFAULT '', port VARCHAR(64) NOT NULL DEFAULT '161')");
$pdo->exec('ALTER TABLE hosts ADD COLUMN maintenance_status INT NOT NULL DEFAULT 0');
$pdo->exec("ALTER TABLE proxy ADD COLUMN name VARCHAR(128) NOT NULL DEFAULT ''");
$pdo->exec('CREATE TABLE IF NOT EXISTS proxy_rtdata (proxyid BIGINT UNSIGNED PRIMARY KEY, state INT NOT NULL DEFAULT 0)');
$pdo->exec("CREATE TABLE IF NOT EXISTS host_inventory (hostid BIGINT UNSIGNED PRIMARY KEY, macaddress_a VARCHAR(64) NOT NULL DEFAULT '', macaddress_b VARCHAR(64) NOT NULL DEFAULT '')");

// ---- helpers (the same as the other ingest tests) ----
function scalar(PDO $pdo, string $sql, array $params = []) {
	$stmt = $pdo->prepare($sql);
	$stmt->execute($params);
	return $stmt->fetchColumn();
}

function add_host(PDO $pdo, int $hostid, string $host, string $name, ?string $ip): void {
	$pdo->prepare('INSERT INTO hosts (hostid, host, name) VALUES (?, ?, ?)')->execute([$hostid, $host, $name]);
	if ($ip !== null) {
		$pdo->prepare('INSERT INTO interface (interfaceid, hostid, type, useip, ip, main) VALUES (?, ?, 2, 1, ?, 1)')->execute([$hostid, $hostid, $ip]);
	}
	API::$visible[] = $hostid;
}

function snapshot(PDO $pdo, int $itemid, int $hostid, int $topology_type, int $clock, array $rows): void {
	$pdo->prepare('REPLACE INTO items (itemid, hostid, status, topology_type) VALUES (?, ?, 0, ?)')->execute([$itemid, $hostid, $topology_type]);
	$json = json_encode($rows, JSON_THROW_ON_ERROR);
	$pdo->prepare('REPLACE INTO topo_lld_snapshot (itemid, hostid, topology_type, clock, rows_hash, rows_json, rows_total, rows_valid) VALUES (?, ?, ?, ?, ?, ?, ?, ?)')
		->execute([$itemid, $hostid, $topology_type, $clock, hash('sha256', $json), $json, count($rows), count($rows)]);
}

function run_ingest(string $dsn, string $user, string $password): array {
	$cmd = [PHP_BINARY, __DIR__.'/ingest.php', '--pdo-dsn', $dsn, '--pdo-user', $user, '--pdo-password', $password];
	$tmp = sys_get_temp_dir().'/topology-bind-interface-test';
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

function reset_all(PDO $pdo): void {
	$pdo->exec('SET FOREIGN_KEY_CHECKS = 0');
	foreach (['topo_decision', 'topo_identity_keys', 'topo_observations', 'topo_edges', 'topo_nodes', 'topo_lld_snapshot', 'host_inventory', 'interface', 'items', 'hosts', 'globalmacro'] as $t) {
		$pdo->exec("DELETE FROM {$t}");
	}
	$pdo->exec('SET FOREIGN_KEY_CHECKS = 1');
	API::$visible = [];
}

function attrs_of(PDO $pdo, int $id): array {
	return json_decode((string) scalar($pdo, 'SELECT attrs FROM topo_nodes WHERE id = ?', [$id]), true) ?: [];
}

/** a PORTS rule and a NEIGHBORS rule of a reporter: ports [[if_index, name]], neighbor rows */
function reporter(PDO $pdo, int $hostid, string $chassis, array $ports, array $neighbors): void {
	$rows = array_map(static fn (array $p): array => ['if_index' => $p[0], 'name' => $p[1], 'loc_chassis' => $chassis, 'itemids' => [$hostid * 1000 + $p[0]]], $ports);
	snapshot($pdo, $hostid * 10 + 1, $hostid, 1, time(), $rows);
	snapshot($pdo, $hostid * 10 + 2, $hostid, 2, time(), array_map(static fn (array $r): array => $r + ['loc_chassis' => $chassis, 'source' => 'lldp'], $neighbors));
}

function sees(int $if, string $chassis, string $port, array $more = []): array {
	return ['if_index' => $if, 'rem_chassis' => $chassis, 'rem_chassis_type' => 'macAddress', 'rem_port' => $port, 'rem_port_type' => 'interfaceName'] + $more;
}

function devices_count(PDO $pdo): int {
	return (int) scalar($pdo, "SELECT COUNT(*) FROM topo_nodes WHERE type = 'device'");
}

function ports_of(PDO $pdo, int $device_id): array {
	$out = [];
	foreach ($pdo->query("SELECT id, attrs FROM topo_nodes WHERE type = 'port' AND device_id = {$device_id} ORDER BY id")->fetchAll(PDO::FETCH_ASSOC) as $row) {
		$a = json_decode($row['attrs'], true);
		$out[(string) $a['name']] = (int) $row['id'];
	}
	return $out;
}

function key_rows(PDO $pdo, int $device_id): array {
	return $pdo->query("SELECT `key` FROM topo_identity_keys WHERE device_id = {$device_id} ORDER BY `key`")->fetchAll(PDO::FETCH_COLUMN);
}

$USER_ID = '1';
login();
$M1 = 'a0:00:00:00:00:77';
/** The items of one interface of a host: the four keys of §4.8 with their prototypes and the tag `interface`, written where the lookup reads them (task 111: ONE SQL query over items, item_discovery and item_tag). */
function add_interface(PDO $pdo, int $hostid, int $index, string $name): array {
	$ids = [];
	foreach (['net.if.in' => 'ifHCInOctets', 'net.if.out' => 'ifHCOutOctets', 'net.if.speed' => 'ifHighSpeed', 'net.if.status' => 'ifOperStatus'] as $key => $oid) {
		$id = $hostid * 1000 + $index * 10 + count($ids);
		API::$items[$id] = ['hostid' => $hostid, 'key_' => "{$key}[{$oid}.{$index}]", 'value_type' => '3', 'type' => '20', 'delay' => '1m', 'master_itemid' => '0'];
		$pdo->prepare('REPLACE INTO items (itemid, hostid, status, topology_type, key_, flags) VALUES (?, ?, 0, 0, ?, 4)')->execute([$id, $hostid, "{$key}[{$oid}.{$index}]"]);
		$pdo->prepare('REPLACE INTO item_discovery (itemid, key_) VALUES (?, ?)')->execute([$id, "{$key}[{$oid}.{{$GLOBALS['MACRO']}}]"]);
		$pdo->prepare('DELETE FROM item_tag WHERE itemid = ?')->execute([$id]);
		foreach ([['interface', $name], ['component', 'network']] as [$tag, $value]) {
			$pdo->prepare('INSERT INTO item_tag (itemid, tag, value) VALUES (?, ?, ?)')->execute([$id, $tag, $value]);
		}
		$ids[] = $id;
	}
	// an item of another kind (errors) is not part of the interface
	$id = $hostid * 1000 + $index * 10 + 9;
	$pdo->prepare('REPLACE INTO items (itemid, hostid, status, topology_type, key_, flags) VALUES (?, ?, 0, 0, ?, 4)')->execute([$id, $hostid, "net.if.in.errors[ifInErrors.{$index}]"]);
	$pdo->prepare('REPLACE INTO item_discovery (itemid, key_) VALUES (?, ?)')->execute([$id, "net.if.in.errors[ifInErrors.{{$GLOBALS['MACRO']}}]"]);

	return $ids;
}
$MACRO = '#SNMPINDEX';
CTopologyLoad::$history_period = 86400;      // the setting HISTORY_PERIOD (the test database has no config table)
$pdo->exec('DROP TABLE IF EXISTS history');
$pdo->exec('DROP TABLE IF EXISTS history_uint');
$pdo->exec('CREATE TABLE history (itemid BIGINT UNSIGNED NOT NULL, clock INT NOT NULL DEFAULT 0, value DOUBLE NOT NULL DEFAULT 0, ns INT NOT NULL DEFAULT 0, PRIMARY KEY (itemid, clock, ns))');
$pdo->exec('CREATE TABLE history_uint (itemid BIGINT UNSIGNED NOT NULL, clock INT NOT NULL DEFAULT 0, value BIGINT UNSIGNED NOT NULL DEFAULT 0, ns INT NOT NULL DEFAULT 0, PRIMARY KEY (itemid, clock, ns))');

function drop_items(PDO $pdo, array $ids): void {
	foreach ($ids as $id) {
		unset(API::$items[$id]);
		$pdo->prepare('DELETE FROM items WHERE itemid = ?')->execute([$id]);
	}
}

function binding_of(int $port_id, int $device_id): ?array {
	foreach (CTopologyPrototype::getPorts((string) $device_id) as $group) {
		foreach ($group as $row) {
			if ((int) $row['id'] === $port_id) {
				return ['binding' => $row['binding'] ?? null, 'port' => $row['port']];
			}
		}
	}

	return null;
}

echo "\n=== 1. the interfaces of the host of a Device (§9.7, §11) ===\n";
reset_all($pdo);
API::$items = [];
$BD = (int) call(CControllerTopologyDevicesCreate::class, ['name' => 'BIND-TEST', 'device_class' => 'switch', 'ports' => [['name' => 'p1'], ['name' => 'p2'], ['name' => 'p3']]])['id'];
$bp = ports_of($pdo, $BD);
$r = call(CControllerTopologyPortsInterfaces::class, ['id' => (string) $bp['p1']]);
check(failed($r), 'a Device without an association has no interfaces: refused', $r);
$r = call(CControllerTopologyPortsBind::class, ['id' => (string) $bp['p1'], 'if_index' => 1]);
check(failed($r), 'a Device without an association: Bind is refused', $r);
add_host($pdo, 201, 'SW201', 'Switch 201', '10.0.0.201');
$i1 = add_interface($pdo, 201, 1, 'Gi0/1');
$i2 = add_interface($pdo, 201, 2, 'Gi0/2');
$i7 = add_interface($pdo, 201, 7, 'Te1/0/1');
add_interface($pdo, 202, 1, 'OtherHost');      // an interface of another host is not listed
CTopologyPrototype::promote((string) $BD, 'host', '201');
$r = call(CControllerTopologyPortsInterfaces::class, ['id' => (string) $bp['p1']]);
$names = array_map(static fn (array $i): string => $i['if_index'].':'.$i['name'], $r['interfaces'] ?? []);
check(!failed($r) && $names === ['1:Gi0/1', '2:Gi0/2', '7:Te1/0/1'], 'the interfaces of the host: index and name (the tag), sorted by index; another host is not listed', [$names, $r]);
check(($r['interfaces'][0]['itemids'] ?? null) === $i1 && ($r['interfaces'][2]['itemids'] ?? null) === $i7 && $r['interfaces'][0]['port'] === null, 'the items of an interface: in, out, speed, status (not the errors item); no Port has it yet', $r['interfaces'][0] ?? null);

// a host that the user may not read: its items are not found (item.get gave the items of readable hosts only; the SQL lookup asks host.get for the hosts of a user who is not a super admin)
API::$unreadable = [201];
CWebUser::$data['type'] = USER_TYPE_ZABBIX_USER;
$r = call(CControllerTopologyPortsInterfaces::class, ['id' => (string) $bp['p1']]);
$rb = call(CControllerTopologyPortsBind::class, ['id' => (string) $bp['p1'], 'if_index' => 2]);
check((failed($r) || ($r['interfaces'] ?? []) === []) && failed($rb) && !array_key_exists('if_index', attrs_of($pdo, $bp['p1'])), 'a host that the user may not read: no interfaces listed, Bind refused', [$r, $rb]);
API::$unreadable = [];
login();

echo "\n=== 2. Bind ===\n";
$r = call(CControllerTopologyPortsBind::class, ['id' => (string) $bp['p1'], 'if_index' => 2]);
$at = attrs_of($pdo, $bp['p1']);
check(!failed($r) && ($at['if_index'] ?? null) === 2 && !array_key_exists('zabbix_itemids', $at) && $at['name'] === 'p1' && $at['source'] === 'manual' && $at['interface_name'] === 'Gi0/2', 'Bind p1 to the interface 2: if_index and interface_name, no stored items; name and source stay', [$r, $at]);
$dev = attrs_of($pdo, $BD);
check(($dev['updated_by'] ?? null) === '1' && isset($dev['updated_at']), 'updated_by and updated_at of the Device are recorded', $dev);
$r = call(CControllerTopologyPortsInterfaces::class, ['id' => (string) $bp['p2']]);
check(($r['interfaces'][1]['port']['name'] ?? null) === 'p1' && $r['interfaces'][0]['port'] === null, 'the list shows the Port that has the index', $r['interfaces'][1] ?? null);
$r = call(CControllerTopologyPortsBind::class, ['id' => (string) $bp['p2'], 'if_index' => 2]);
check(failed($r) && str_contains(implode(' ', $r['error']['messages']), 'p1 already has') && !array_key_exists('if_index', attrs_of($pdo, $bp['p2'])), 'Bind p2 to the same interface: refused ("p1 already has this interface")', $r);
check(!failed(call(CControllerTopologyPortsBind::class, ['id' => (string) $bp['p1'], 'if_index' => 2])), 'Bind p1 to the interface it already has: no refusal');
foreach ([[99, 'an index that the host has no interface for'], [1000000, 'a very large index']] as [$index, $text]) {
	$r = call(CControllerTopologyPortsBind::class, ['id' => (string) $bp['p2'], 'if_index' => $index]);
	check(failed($r) && !array_key_exists('if_index', attrs_of($pdo, $bp['p2'])), 'Bind refused: '.$text, $r);
}
$r = call(CControllerTopologyPortsBind::class, ['id' => (string) $bp['p1'], 'if_index' => 7]);
check(!failed($r) && attrs_of($pdo, $bp['p1'])['if_index'] === 7 && attrs_of($pdo, $bp['p1'])['interface_name'] === 'Te1/0/1', 'Bind p1 again, to another interface: it moves');
// a port with a link can be bound: the manual link stays
$other = device($pdo, 'Other');
$op = port($pdo, $other, 1, 'o1');
$LK = (int) call(CControllerTopologyPortsLink::class, ['id' => (string) $bp['p3'], 'dst_id' => (string) $op])['edge_id'];
$r = call(CControllerTopologyPortsBind::class, ['id' => (string) $bp['p3'], 'if_index' => 1]);
check(!failed($r) && edge_row($pdo, $LK) !== null && edge_row($pdo, $LK)['discovered_via'] === 'manual' && attrs_of($pdo, $bp['p3'])['if_index'] === 1, 'a port with a manual link can be bound; the link stays', $r);
$r = call(CControllerTopologyPortsBind::class, ['id' => (string) $op, 'if_index' => 1]);
check(failed($r), 'a port of a discovered Device is refused', $r);
$r = call(CControllerTopologyPortsInterfaces::class, ['id' => (string) $op]);
check(failed($r), 'the list for a port of a discovered Device is refused', $r);

echo "\n=== 3. the port data, Unbind ===\n";
$b = binding_of($bp['p3'], $BD);
check(($b['binding']['if_index'] ?? null) === 1 && $b['binding']['name'] === 'Gi0/1' && $b['binding']['missing'] === false, 'ports.get: the binding (index, interface name, not missing)', $b);
$b = binding_of($bp['p2'], $BD);
check($b !== null && $b['binding'] === null, 'a port that is not bound has no binding', $b);
drop_items($pdo, $i1);
$b = binding_of($bp['p3'], $BD);
check(($b['binding']['missing'] ?? null) === true, 'the items of the interface are deleted: the binding shows "interface not found" (missing)', $b);
$r = call(CControllerTopologyPortsUnbind::class, ['id' => (string) $bp['p3']]);
$at = attrs_of($pdo, $bp['p3']);
check(!failed($r) && !array_key_exists('if_index', $at) && !array_key_exists('zabbix_itemids', $at) && !array_key_exists('interface_name', $at) && $at['name'] === 'p3' && $at['source'] === 'manual' && edge_row($pdo, $LK) !== null, 'Unbind works on a stale binding: if_index and interface_name cleared, the port and its link stay', $at);
check(binding_of($bp['p3'], $BD)['binding'] === null, 'after Unbind the binding is gone from ports.get');
check(!failed(call(CControllerTopologyPortsUnbind::class, ['id' => (string) $bp['p3']])), 'Unbind of a port that is not bound: no refusal');
$r = call(CControllerTopologyPortsUnbind::class, ['id' => (string) $op]);
check(failed($r), 'Unbind of a port of a discovered Device is refused', $r);

echo "\n=== 4. the guest and the run lock ===\n";
login(true);
foreach ([[CControllerTopologyPortsInterfaces::class, ['id' => (string) $bp['p1']]], [CControllerTopologyPortsBind::class, ['id' => (string) $bp['p1'], 'if_index' => 2]], [CControllerTopologyPortsUnbind::class, ['id' => (string) $bp['p1']]]] as [$class, $input]) {
	check(call($class, $input) === 'denied', 'the guest is denied: '.$class);
}
login();
CTopologyRunRow::lock();
DBexecute('UPDATE topo_run SET owner='.zbx_dbstr('run:other:1').', heartbeat='.time().' WHERE id=1');
CTopologyRunRow::release();
$before = attrs_of($pdo, $bp['p2']);
foreach ([[CControllerTopologyPortsBind::class, ['id' => (string) $bp['p2'], 'if_index' => 2]], [CControllerTopologyPortsUnbind::class, ['id' => (string) $bp['p1']]]] as [$class, $input]) {
	check(failed(call($class, $input)), 'refused while a run holds the lock: '.$class);
}
check(attrs_of($pdo, $bp['p2']) === $before && isset(attrs_of($pdo, $bp['p1'])['if_index']), 'nothing changed while the lock was held');
DBexecute('UPDATE topo_run SET owner='.zbx_dbstr('').' WHERE id=1');

echo "\n=== 5. ingest: a bound port on a host with a PORTS rule takes the row of its index ===\n";
reset_all($pdo);
API::$items = [];
$M2 = 'a0:00:00:00:05:05';
$ND = (int) call(CControllerTopologyDevicesCreate::class, ['name' => 'Sw-bind', 'device_class' => 'switch', 'chassis_id' => $M2, 'ports' => [['name' => 'lan0'], ['name' => 'lan1']]])['id'];
$np = ports_of($pdo, $ND);
add_host($pdo, 301, 'SW301', 'Switch 301', '10.0.0.30');
add_interface($pdo, 301, 1, 'Gi0/1');
$j2 = add_interface($pdo, 301, 2, 'Gi0/2');
CTopologyPrototype::promote((string) $ND, 'host', '301');
check(!failed(call(CControllerTopologyPortsBind::class, ['id' => (string) $np['lan0'], 'if_index' => 2])), 'lan0 is bound to the interface 2');
$far = device($pdo, 'Far');
$farp = port($pdo, $far, 1, 'f1');
$ML = (int) call(CControllerTopologyPortsLink::class, ['id' => (string) $np['lan0'], 'dst_id' => (string) $farp])['edge_id'];
$rows = [['if_index' => 1, 'name' => 'Gi0/1', 'loc_chassis' => $M2, 'itemids' => [301010, 301011]], ['if_index' => 2, 'name' => 'Gi0/2', 'loc_chassis' => $M2, 'itemids' => $j2]];
snapshot($pdo, 3011, 301, 1, time(), $rows);
$r = run_ingest($dsn, $user, $password);
check($r['code'] === 0, 'the run finishes', $r['err']);
$with_index_2 = $pdo->query("SELECT id FROM topo_nodes WHERE type = 'port' AND device_id = {$ND} AND JSON_EXTRACT(attrs, '\$.if_index') = 2")->fetchAll(PDO::FETCH_COLUMN);
$at = attrs_of($pdo, $np['lan0']);
check(array_map('intval', $with_index_2) === [$np['lan0']], 'the row with the bound index takes the bound Port: no second Port with the index 2', $with_index_2);
check(($at['name'] ?? null) === 'Gi0/2' && !array_key_exists('zabbix_itemids', $at), 'the name of the row replaces the manual name', $at);
// task 108 (§9.7 2.92): the Port that the row took is a reported port: source reported, no interface name, no binding in ports.get, no Rename / Bind / Unbind (the port data says it is not manual)
check(($at['source'] ?? null) === 'reported' && !array_key_exists('interface_name', $at) && ($at['if_index'] ?? null) === 2, 'the Port that the row took: source reported, no interface_name, index and name of the row', $at);
$taken_row = binding_of($np['lan0'], $ND);
$taken_port = null;
foreach (CTopologyPrototype::getPorts((string) $ND) as $group) {
	foreach ($group as $row) {
		if ((int) $row['id'] === $np['lan0']) {
			$taken_port = $row;
		}
	}
}
check($taken_row !== null && $taken_row['binding'] === null && $taken_port !== null && $taken_port['manual'] === false, 'ports.get: no binding, not manual (so no Rename, Delete, Bind or Unbind in the panel)', $taken_port);
$r = call(CControllerTopologyPortsUnbind::class, ['id' => (string) $np['lan0']]);
check(failed($r), 'Unbind of the reported Port is refused', $r);
$r = call(CControllerTopologyPortsBind::class, ['id' => (string) $np['lan0'], 'if_index' => 1]);
check(failed($r), 'Bind of the reported Port is refused', $r);
check((attrs_of($pdo, $np['lan1'])['source'] ?? null) === 'manual' && !array_key_exists('if_index', attrs_of($pdo, $np['lan1'])), 'a manual port that was not bound stays manual, without an index');
check(edge_row($pdo, $ML) !== null && edge_row($pdo, $ML)['discovered_via'] === 'manual' && (int) scalar($pdo, "SELECT src_id FROM topo_edges WHERE id = ?", [$ML]) + (int) scalar($pdo, "SELECT dst_id FROM topo_edges WHERE id = ?", [$ML]) === $np['lan0'] + $farp, 'the manual link stays on that Port', edge_row($pdo, $ML));
$names = array_keys(ports_of($pdo, $ND));
sort($names);
check($names === ['Gi0/1', 'Gi0/2', 'lan1'], 'the Ports of the Device: the reported ones and the manual port that was not bound', $names);

echo "\n=== 6. ingest: a host without a PORTS rule leaves the binding alone ===\n";
reset_all($pdo);
API::$items = [];
$M3 = 'a0:00:00:00:06:06';
$SD = (int) call(CControllerTopologyDevicesCreate::class, ['name' => 'Sw-nolld', 'device_class' => 'switch', 'chassis_id' => $M3, 'ports' => [['name' => 'e0'], ['name' => 'e1']]])['id'];
$sp = ports_of($pdo, $SD);
add_host($pdo, 302, 'SW302', 'Switch 302', '10.0.0.32');
$k3 = add_interface($pdo, 302, 3, 'ge-0/0/3');
CTopologyPrototype::promote((string) $SD, 'host', '302');
call(CControllerTopologyPortsBind::class, ['id' => (string) $sp['e0'], 'if_index' => 3]);
$snap = fn () => [attrs_of($pdo, $sp['e0']), attrs_of($pdo, $sp['e1']), ports_of($pdo, $SD), attrs_of($pdo, $SD)];
$s0 = $snap();
add_host($pdo, 303, 'SW303', 'Switch 303', '10.0.0.33');
for ($i = 0; $i < 2; $i++) {
	reporter($pdo, 303, 'a0:00:00:00:07:07', [[1, 'Gi0/1']], []);      // another reporter runs; the host 302 has no PORTS rule and no snapshot
	$r = run_ingest($dsn, $user, $password);
	check($r['code'] === 0 && $snap() === $s0, 'run '.($i + 1).': the bound port, the other port and the Device of a host without a PORTS rule are unchanged', $r['err']);
}

echo "\n=== 7. the items of the bound interface deleted: \"interface not found\", Unbind works ===\n";
drop_items($pdo, $k3);
$b = binding_of($sp['e0'], $SD);
check(($b['binding']['missing'] ?? null) === true && $b['binding']['if_index'] === 3 && $b['binding']['name'] === 'ge-0/0/3', 'the port data says the interface is not found (the binding stays, with its name)', $b);
$r = run_ingest($dsn, $user, $password);
check($r['code'] === 0 && attrs_of($pdo, $sp['e0'])['if_index'] === 3, 'a run does not follow the change: the binding is stale, not cleared');
check(!failed(call(CControllerTopologyPortsUnbind::class, ['id' => (string) $sp['e0']])) && binding_of($sp['e0'], $SD)['binding'] === null, 'Unbind works');
$k3b = add_interface($pdo, 302, 3, 'ge-0/0/3');
check(!failed(call(CControllerTopologyPortsBind::class, ['id' => (string) $sp['e0'], 'if_index' => 3])) && binding_of($sp['e0'], $SD)['binding']['missing'] === false, 'Bind again to the interface that is back: the binding is not missing');

echo "\n=== 8. the items of a port are found when the graph is read (task 110, model §3.2) ===\n";
reset_all($pdo);
API::$items = [];
/** the interface of a host by name (a Zabbix agent template: net.if.in["eth0"]); the tag `interface` and the key carry the name */
$add_named = static function (PDO $pdo, int $hostid, string $name, string $tag = null) : array {
	$ids = [];
	foreach (['net.if.in' => 'in', 'net.if.out' => 'out'] as $key => $unused) {
		$id = $hostid * 1000 + 500 + count(API::$items) % 400;
		while (isset(API::$items[$id])) {
			$id++;
		}
		API::$items[$id] = ['hostid' => $hostid, 'key_' => $key.'["'.$name.'"]', 'value_type' => '3', 'type' => '0', 'delay' => '1m', 'master_itemid' => '0'];
		$pdo->prepare('REPLACE INTO items (itemid, hostid, status, topology_type, key_, flags) VALUES (?, ?, 0, 0, ?, 4)')->execute([$id, $hostid, $key.'["'.$name.'"]']);
		$pdo->prepare('REPLACE INTO item_discovery (itemid, key_) VALUES (?, ?)')->execute([$id, $key.'["{#IFNAME}"]']);
		$pdo->prepare('DELETE FROM item_tag WHERE itemid = ?')->execute([$id]);
		$pdo->prepare('INSERT INTO item_tag (itemid, tag, value) VALUES (?, ?, ?)')->execute([$id, 'interface', $tag ?? $name]);
		$ids[] = $id;
	}
	return $ids;
};
$items_of = static function (array $port_ids) : array {
	$method = new ReflectionMethod(CTopologyPrototype::class, 'portItems');
	$method->setAccessible(true);
	return $method->invoke(null, $port_ids);
};
$ids_of = static fn (array $entry): array => array_map('intval', $entry['itemids']);

// R: a reporter (host 401): the interfaces 1 and 2 have items; the port Gi0/3 has no interface; the port Gi0/9 (index 9, no interface of that index) has the name of the interface 5
add_host($pdo, 401, 'R401', 'R 401', '10.0.4.1');
$r1 = add_interface($pdo, 401, 1, 'Gi0/1');
$r2 = add_interface($pdo, 401, 2, 'Gi0/2');
$r5 = add_interface($pdo, 401, 5, 'Gi0/5');
// E: a host with the same interface name twice (two LLD values with the tag Gi0/1), and N: a reporter whose host has no interface items
add_host($pdo, 402, 'E402', 'E 402', '10.0.4.2');
$e1 = add_interface($pdo, 402, 1, 'Gi0/1');
$e2 = add_interface($pdo, 402, 2, 'Gi0/1');
add_host($pdo, 403, 'N403', 'N 403', '10.0.4.3');
reporter($pdo, 401, 'a0:00:00:00:04:01', [[1, 'Gi0/1'], [2, 'Gi0/2'], [3, 'Gi0/3'], [9, 'Gi0/5']], []);
reporter($pdo, 402, 'a0:00:00:00:04:02', [[11, 'Gi0/1'], [12, 'Gi0/7']], []);
reporter($pdo, 403, 'a0:00:00:00:04:03', [[1, 'Gi0/1']], []);
$r = run_ingest($dsn, $user, $password);
check($r['code'] === 0, 'the run finishes', $r['err']);
$dev = static fn (string $chassis): int => (int) scalar($pdo, "SELECT id FROM topo_nodes WHERE type = 'device' AND JSON_UNQUOTE(JSON_EXTRACT(attrs, '\$.chassis_id')) = ?", [$chassis]);
$R = ports_of($pdo, $dev('a0:00:00:00:04:01'));
$E = ports_of($pdo, $dev('a0:00:00:00:04:02'));
$N = ports_of($pdo, $dev('a0:00:00:00:04:03'));
// task 111 (model 2.94 section 18): the lookup is SQL, not item.get: one query for the ports with their hosts and ONE for the interface items of all the hosts (the names are read only when a name is needed: one more)
global $DB;
API::$item_calls = 0;
$before = $DB['SELECT_COUNT'];
$got = $items_of([$R['Gi0/1'], $R['Gi0/2'], $N['Gi0/1']]);
check($DB['SELECT_COUNT'] - $before === 2 && API::$item_calls === 0, 'the ports that have the index of an interface: 2 SQL queries (the ports, the interface items of two hosts), no item.get, no tags read', [$DB['SELECT_COUNT'] - $before, API::$item_calls]);
$before = $DB['SELECT_COUNT'];
$got = $items_of(array_merge(array_values($R), array_values($E), array_values($N)));
check($DB['SELECT_COUNT'] - $before === 2 && API::$item_calls === 0, 'ports of hosts with numeric interfaces only: no names are read, still 2 SQL queries for the three hosts', [$DB['SELECT_COUNT'] - $before, API::$item_calls]);
check($ids_of($got[(string) $R['Gi0/1']]) === $r1 && $ids_of($got[(string) $R['Gi0/2']]) === $r2, 'a port is found by its if_index: the items of that interface', $got);
check($got[(string) $R['Gi0/5']] === ['itemids' => [], 'reason' => 'no_match'], 'no interface with the index 9: not found by the name either (the interface Gi0/5 has a numeric LLD value: it is the interface of its index)', $got[(string) $R['Gi0/5']]);
check($got[(string) $R['Gi0/3']] === ['itemids' => [], 'reason' => 'no_match'], 'no interface of the index and none of the name: no items, reason no_match', $got[(string) $R['Gi0/3']]);
check($got[(string) $E['Gi0/1']]['itemids'] === [] && $got[(string) $E['Gi0/1']]['reason'] === 'no_match', 'no interface of the index, and the name is not found for a numeric LLD value: no items', $got[(string) $E['Gi0/1']]);
check($got[(string) $N['Gi0/1']] === ['itemids' => [], 'reason' => 'no_items'], 'a reporter whose host has no interface items: reason no_items (the page names the missing template)', $got[(string) $N['Gi0/1']]);
// the index wins over the name: the ports exchange their indexes, the items follow the index (the known limit of §18)
$pdo->prepare("UPDATE topo_nodes SET attrs = JSON_SET(attrs, '\$.if_index', 2) WHERE id = ?")->execute([$R['Gi0/1']]);
$pdo->prepare("UPDATE topo_nodes SET attrs = JSON_SET(attrs, '\$.if_index', 1) WHERE id = ?")->execute([$R['Gi0/2']]);
$got = $items_of([$R['Gi0/1'], $R['Gi0/2']]);
check($ids_of($got[(string) $R['Gi0/1']]) === $r2 && $ids_of($got[(string) $R['Gi0/2']]) === $r1, 'ports that exchanged their indexes show the items of the other port (by the index, not by the name)', $got);
// a Device that no host reports, a pseudo port, a manual port
$far = device($pdo, 'Far');
$farp = port($pdo, $far, 1, 'f1');
$pseudo = $pdo->prepare("INSERT INTO topo_nodes (type, device_id, attrs, created_at, updated_at) VALUES ('port', ?, ?, 0, 0)");
$pseudo->execute([$dev('a0:00:00:00:04:01'), json_encode(['if_index' => 1, 'name' => 'Gi0/1', 'pseudo' => true])]);
$pseudo_id = (int) $pdo->lastInsertId();
$got = $items_of([$farp, $pseudo_id]);
check($got[(string) $farp] === ['itemids' => [], 'reason' => 'not_monitored'], 'a port of a Device without a host: no items, reason not_monitored', $got[(string) $farp]);
check($got[(string) $pseudo_id] === ['itemids' => [], 'reason' => 'not_reported'], 'a pseudo port: no items, reason not_reported', $got[(string) $pseudo_id]);
// a Zabbix agent host (the interface name in the key, no ifIndex): a port named eth0 with an index that no interface has
add_host($pdo, 404, 'A404', 'A 404', '10.0.4.4');
$a_eth0 = $add_named($pdo, 404, 'eth0');
$a_eth1 = $add_named($pdo, 404, 'eth1');
reporter($pdo, 404, 'a0:00:00:00:04:04', [[2, 'eth0'], [3, 'eth1'], [4, 'eth2']], []);
run_ingest($dsn, $user, $password);
$A = ports_of($pdo, $dev('a0:00:00:00:04:04'));
$before = $DB['SELECT_COUNT'];
$got = $items_of(array_values($A));
check($DB['SELECT_COUNT'] - $before === 3 && API::$item_calls === 0, 'a host whose interfaces have the name for LLD value: the ports, the interface items and ONE query for their names (tags), for all its ports', [$DB['SELECT_COUNT'] - $before, API::$item_calls]);
check($ids_of($got[(string) $A['eth0']]) === $a_eth0 && $ids_of($got[(string) $A['eth1']]) === $a_eth1 && $got[(string) $A['eth2']]['reason'] === 'no_match',
	'a host of the agent template (the name in the key and the tag): found by the name; a name with no interface: no items', $got);
// a manual Device associated with a host: an unbound port has no items, a bound port has the items of its interface (by the index, else by its interface name)
$MD = (int) call(CControllerTopologyDevicesCreate::class, ['name' => 'MAN', 'device_class' => 'switch', 'ports' => [['name' => 'p1'], ['name' => 'p2']]])['id'];
$MP = ports_of($pdo, $MD);
add_host($pdo, 405, 'M405', 'M 405', '10.0.4.5');
$m5 = add_interface($pdo, 405, 5, 'Gi0/5');
CTopologyPrototype::promote((string) $MD, 'host', '405');
call(CControllerTopologyPortsBind::class, ['id' => (string) $MP['p1'], 'if_index' => 5]);
$got = $items_of(array_values($MP));
check($got[(string) $MP['p2']] === ['itemids' => [], 'reason' => 'no_binding'], 'a manual port that is not bound: no items, reason no_binding', $got[(string) $MP['p2']]);
check($ids_of($got[(string) $MP['p1']]) === $m5, 'a bound manual port: the items of its interface', $got[(string) $MP['p1']]);
$pdo->prepare("UPDATE topo_nodes SET attrs = JSON_SET(attrs, '\$.if_index', 77) WHERE id = ?")->execute([$MP['p1']]);
$got = $items_of([$MP['p1']]);
check($got[(string) $MP['p1']] === ['itemids' => [], 'reason' => 'no_match'], 'the bound index is gone: the name of the interface does not find an interface with a numeric LLD value (the binding is stale, "interface not found")', $got);
drop_items($pdo, $m5);
check($items_of([$MP['p1']])[(string) $MP['p1']]['itemids'] === [] && binding_of($MP['p1'], $MD)['binding']['missing'] === true, 'the items are deleted: no items, binding missing');
// the stored attrs never have the items (2.93)
check(!str_contains((string) scalar($pdo, "SELECT GROUP_CONCAT(attrs) FROM topo_nodes WHERE type = 'port'"), 'zabbix_itemids'), 'no Port has zabbix_itemids in its attrs');

echo "\n=== 9. interfaces by name (task 118, model 2.99): the list ===\n";
reset_all($pdo);
API::$items = [];
$ND = (int) call(CControllerTopologyDevicesCreate::class, ['name' => 'AGENT-PC', 'device_class' => 'station', 'ports' => [['name' => 'p1'], ['name' => 'p2'], ['name' => 'p3']]])['id'];
$np = ports_of($pdo, $ND);
add_host($pdo, 501, 'LX501', 'Linux 501', '10.0.5.1');
$x_eth0 = $add_named($pdo, 501, 'eth0');
$x_eth1 = $add_named($pdo, 501, 'eth1');
$x_g3 = add_interface($pdo, 501, 3, 'Gi0/3');
add_interface($pdo, 502, 1, 'OtherHost');
CTopologyPrototype::promote((string) $ND, 'host', '501');
$r = call(CControllerTopologyPortsInterfaces::class, ['id' => (string) $np['p1']]);
$names = array_map(static fn (array $i): string => ($i['if_index'] ?? '-').':'.$i['name'], $r['interfaces'] ?? []);
check(!failed($r) && $names === ['3:Gi0/3', '-:eth0', '-:eth1'], 'the list has the interfaces whose LLD value is a name: no index, the name; those with an index first (by index), then by name; another host is not listed', [$names, $r]);
check(($r['interfaces'][1]['itemids'] ?? null) === $x_eth0 && ($r['interfaces'][2]['itemids'] ?? null) === $x_eth1 && array_key_exists('if_index', $r['interfaces'][1] ?? []) && $r['interfaces'][1]['if_index'] === null
	&& ($r['interfaces'][0]['itemids'] ?? null) === $x_g3 && $r['interfaces'][1]['port'] === null, 'the items of a name interface: in and out; the index is null; no Port has it', $r['interfaces'][1] ?? null);
$before_items = $items_of(array_values($np));
check(array_unique(array_column($before_items, 'reason')) === ['no_binding'], 'the graph reading is not changed: the ports of a manual Device that are not bound have no items', $before_items);

echo "\n=== 10. Bind by name, the refusals, missing, Unbind (task 118, model 2.99) ===\n";
$r = call(CControllerTopologyPortsBind::class, ['id' => (string) $np['p1'], 'name' => 'eth0']);
$at = attrs_of($pdo, $np['p1']);
check(!failed($r) && ($at['interface_name'] ?? null) === 'eth0' && !array_key_exists('if_index', $at) && $at['name'] === 'p1' && $at['source'] === 'manual' && !array_key_exists('zabbix_itemids', $at),
	'Bind by name: interface_name only, no if_index; the port keeps its name and stays manual', $at);
$dev = attrs_of($pdo, $ND);
check(($dev['updated_by'] ?? null) === '1' && isset($dev['updated_at']), 'updated_by and updated_at of the Device are recorded', $dev);
$r = call(CControllerTopologyPortsInterfaces::class, ['id' => (string) $np['p1']]);
$holder = null;
foreach ($r['interfaces'] ?? [] as $interface) {
	if ($interface['name'] === 'eth0') {
		$holder = $interface['port'];
	}
}
check(($holder['name'] ?? null) === 'p1' && $r['interfaces'][2]['port'] === null, 'the list shows the Port that has the interface by name; the other name interface has none', $r['interfaces'] ?? null);
$r = call(CControllerTopologyPortsBind::class, ['id' => (string) $np['p2'], 'name' => 'eth0']);
check(failed($r) && str_contains(implode(' ', $r['error']['messages']), 'p1 already has') && !array_key_exists('interface_name', attrs_of($pdo, $np['p2'])), 'an interface by name that another Port has: refused, "p1 already has this interface"', $r);
check(!failed(call(CControllerTopologyPortsBind::class, ['id' => (string) $np['p1'], 'name' => 'eth0'])), 'Bind p1 to the interface it already has: no refusal');
$r = call(CControllerTopologyPortsBind::class, ['id' => (string) $np['p2'], 'name' => 'nosuch']);
check(failed($r) && str_contains(implode(' ', $r['error']['messages']), 'no interface with the name nosuch'), 'a name that the host has no readable interface for: refused with a message', $r);
$r = call(CControllerTopologyPortsBind::class, ['id' => (string) $np['p2'], 'name' => '3']);
check(failed($r), 'a name that only an interface with an index has (a number LLD value) is not an interface by name: refused', $r);
$r = call(CControllerTopologyPortsBind::class, ['id' => (string) $np['p2']]);
check(failed($r), 'neither the index nor the name: refused', $r);
// two interfaces of one host with the same name (the key of the second carries another LLD value, its tag the same name): none is found by the name (§3.2 item 3)
add_host($pdo, 503, 'LX503', 'Linux 503', '10.0.5.3');
$add_named($pdo, 503, 'eth0');
$add_named($pdo, 503, 'ens3', 'eth0');
$AD = (int) call(CControllerTopologyDevicesCreate::class, ['name' => 'AGENT-2', 'device_class' => 'station', 'ports' => [['name' => 'q1']]])['id'];
$aq = ports_of($pdo, $AD);
CTopologyPrototype::promote((string) $AD, 'host', '503');
$r = call(CControllerTopologyPortsBind::class, ['id' => (string) $aq['q1'], 'name' => 'eth0']);
check(failed($r) && str_contains(implode(' ', $r['error']['messages']), 'More than one interface') && !array_key_exists('interface_name', attrs_of($pdo, $aq['q1'])), 'a name that more than one interface of the host has: refused, nothing is stored', $r);
// ports.get, the items, missing
$b = binding_of($np['p1'], $ND);
check(array_key_exists('if_index', $b['binding'] ?? []) && $b['binding']['if_index'] === null && $b['binding']['name'] === 'eth0' && $b['binding']['missing'] === false, 'ports.get: binding {if_index: null, name, missing: false}', $b);
check($ids_of($items_of([$np['p1']])[(string) $np['p1']]) === $x_eth0, 'the graph reading finds the items of the interface by the name (not by an index)', $items_of([$np['p1']]));
drop_items($pdo, $x_eth0);
$b = binding_of($np['p1'], $ND);
check(($b['binding']['missing'] ?? null) === true && $b['binding']['name'] === 'eth0' && $items_of([$np['p1']])[(string) $np['p1']]['itemids'] === [], 'no interface of the host has the name any more: missing (the binding is stale)', $b);
// from a name to an index and back
check(!failed(call(CControllerTopologyPortsBind::class, ['id' => (string) $np['p1'], 'if_index' => 3])) && attrs_of($pdo, $np['p1'])['if_index'] === 3, 'Bind by index after a binding by name: the index is stored');
$r = call(CControllerTopologyPortsBind::class, ['id' => (string) $np['p1'], 'name' => 'eth1']);
$at = attrs_of($pdo, $np['p1']);
check(!failed($r) && !array_key_exists('if_index', $at) && $at['interface_name'] === 'eth1', 'Bind by name after an index: the index is removed', $at);
$r = call(CControllerTopologyPortsUnbind::class, ['id' => (string) $np['p1']]);
$at = attrs_of($pdo, $np['p1']);
check(!failed($r) && !array_key_exists('interface_name', $at) && !array_key_exists('if_index', $at) && binding_of($np['p1'], $ND)['binding'] === null, 'Unbind clears interface_name', $at);

echo "\n=== 11. ingest: a PORTS row with the name of a port that is bound by name takes the port ===\n";
reset_all($pdo);
API::$items = [];
$M3 = 'a0:00:00:00:06:06';
$LD = (int) call(CControllerTopologyDevicesCreate::class, ['name' => 'Lin-bind', 'device_class' => 'station', 'chassis_id' => $M3, 'ports' => [['name' => 'eth0'], ['name' => 'p9']]])['id'];
$lp = ports_of($pdo, $LD);
add_host($pdo, 601, 'LX601', 'Linux 601', '10.0.6.1');
$l_eth0 = $add_named($pdo, 601, 'eth0');
CTopologyPrototype::promote((string) $LD, 'host', '601');
check(!failed(call(CControllerTopologyPortsBind::class, ['id' => (string) $lp['eth0'], 'name' => 'eth0'])), 'eth0 is bound to the interface eth0 by name');
snapshot($pdo, 6011, 601, 1, time(), [['if_index' => 2, 'name' => 'eth0', 'loc_chassis' => $M3, 'itemids' => $l_eth0]]);
$r = run_ingest($dsn, $user, $password);
$at = attrs_of($pdo, $lp['eth0']);
$same_name = $pdo->query("SELECT COUNT(*) FROM topo_nodes WHERE type = 'port' AND device_id = {$LD} AND JSON_UNQUOTE(JSON_EXTRACT(attrs, '\$.name')) = 'eth0'")->fetchColumn();
check($r['code'] === 0 && (int) $same_name === 1 && ($at['source'] ?? null) === 'reported' && !array_key_exists('interface_name', $at) && ($at['if_index'] ?? null) === 2 && binding_of($lp['eth0'], $LD)['binding'] === null,
	'a PORTS row with the name takes the Port bound by name, as any manual Port ("A port follows its name"): one Port, reported, no binding', [$r['code'], $same_name, $at]);

echo "\n=== 12. the load of a Zabbix agent interface counts bytes only (task 118) ===\n";
$bytes_key = static function (string $key): bool {
	$method = new ReflectionMethod(CTopologyPrototype::class, 'isBytesKey');
	$method->setAccessible(true);
	return $method->invoke(null, $key);
};
check($bytes_key('net.if.in["eth0"]') && $bytes_key('net.if.out["eth0", bytes]') && $bytes_key('net.if.in["eth0","bytes"]') && $bytes_key('net.if.in[ifHCInOctets.17]') && $bytes_key('net.if.speed[ifSpeed.2]'),
	'an agent key without a mode, with the mode bytes, and an SNMP key are the load');
check(!$bytes_key('net.if.in["eth0",errors]') && !$bytes_key('net.if.out["eth0",dropped]') && !$bytes_key('net.if.in["eth0", overruns]'), 'a key with another mode (errors, dropped) is not the load: its counter would replace the bytes');

echo "\n=== 13. the speed of a Zabbix agent interface: vfs.file.contents[\"/sys/class/net/<name>/speed\"] (task 118) ===\n";
$kind_of = static function (string $key): ?string {
	$method = new ReflectionMethod(CTopologyPrototype::class, 'loadKind');
	$method->setAccessible(true);
	return $method->invoke(null, $key);
};
check($kind_of('net.if.in["eth0"]') === 'in' && $kind_of('net.if.out["eth0"]') === 'out' && $kind_of('net.if.speed[ifSpeed.2]') === 'speed'
	&& $kind_of('vfs.file.contents["/sys/class/net/eth0/speed"]') === 'speed', 'the load kinds: in, out and speed of the SNMP template, the speed of the agent template');
check($kind_of('vfs.file.contents["/sys/class/net/eth0/operstate"]') === null && $kind_of('vfs.file.contents["/sys/class/net/eth0/type"]') === null && $kind_of('net.if.in["eth0",errors]') === null
	&& $kind_of('vfs.file.contents["/etc/hostname"]') === null, 'the operstate and the type files, a counter of errors and other files are not load items');
// the interface of a host of the agent template: its items include the speed and the status files (the prototypes carry the name); they belong to the interface of that name
reset_all($pdo);
API::$items = [];
add_host($pdo, 701, 'LX701', 'Linux 701', '10.0.7.1');
$y_eth0 = $add_named($pdo, 701, 'eth0');
foreach (['speed', 'operstate'] as $file) {
	$id = 701900 + count(API::$items);
	$key = 'vfs.file.contents["/sys/class/net/eth0/'.$file.'"]';
	API::$items[$id] = ['hostid' => 701, 'key_' => $key, 'value_type' => '3', 'type' => '0', 'delay' => '1m', 'master_itemid' => '0'];
	$pdo->prepare('REPLACE INTO items (itemid, hostid, status, topology_type, key_, flags) VALUES (?, ?, 0, 0, ?, 4)')->execute([$id, 701, $key]);
	$pdo->prepare('REPLACE INTO item_discovery (itemid, key_) VALUES (?, ?)')->execute([$id, 'vfs.file.contents["/sys/class/net/{#IFNAME}/'.$file.'"]']);
	$pdo->prepare('INSERT INTO item_tag (itemid, tag, value) VALUES (?, ?, ?)')->execute([$id, 'interface', 'eth0']);
	$y_eth0[] = $id;
}
$YD = (int) call(CControllerTopologyDevicesCreate::class, ['name' => 'AGENT-3', 'device_class' => 'station', 'ports' => [['name' => 'y1']]])['id'];
$yp = ports_of($pdo, $YD);
CTopologyPrototype::promote((string) $YD, 'host', '701');
$r = call(CControllerTopologyPortsInterfaces::class, ['id' => (string) $yp['y1']]);
$e0 = array_values(array_filter($r['interfaces'] ?? [], static fn (array $i): bool => $i['name'] === 'eth0'))[0] ?? null;
sort($y_eth0);
check(count($r['interfaces'] ?? []) === 1 && $e0 !== null && $e0['if_index'] === null && $e0['itemids'] === $y_eth0, 'the speed and the operstate files are items of the interface eth0 (one interface, no other)', $r['interfaces'] ?? null);
check(!failed(call(CControllerTopologyPortsBind::class, ['id' => (string) $yp['y1'], 'name' => 'eth0'])) && $ids_of($items_of([$yp['y1']])[(string) $yp['y1']]) === $y_eth0, 'Bind by name: the items of the port include the speed item', $items_of([$yp['y1']]));

echo "\n=== 14. missing: the items of the bound interface are deleted (task 119 section 5; 118 section 4) ===\n";
reset_all($pdo);
API::$items = [];
add_host($pdo, 801, 'MS801', 'Missing 801', '10.0.8.1');
add_host($pdo, 802, 'LX802', 'Missing 802', '10.0.8.2');
$m_idx = add_interface($pdo, 801, 5, 'Gi0/5');
$m_name = $add_named($pdo, 802, 'eth0');
$MD1 = (int) call(CControllerTopologyDevicesCreate::class, ['name' => 'MISS-1', 'device_class' => 'switch', 'ports' => [['name' => 'm1']]])['id'];
$MD2 = (int) call(CControllerTopologyDevicesCreate::class, ['name' => 'MISS-2', 'device_class' => 'station', 'ports' => [['name' => 'm2']]])['id'];
$mp1 = ports_of($pdo, $MD1);
$mp2 = ports_of($pdo, $MD2);
CTopologyPrototype::promote((string) $MD1, 'host', '801');
CTopologyPrototype::promote((string) $MD2, 'host', '802');
check(!failed(call(CControllerTopologyPortsBind::class, ['id' => (string) $mp1['m1'], 'if_index' => 5])) && !failed(call(CControllerTopologyPortsBind::class, ['id' => (string) $mp2['m2'], 'name' => 'eth0'])), 'a port is bound by index and another by name');
check(binding_of($mp1['m1'], $MD1)['binding']['missing'] === false && binding_of($mp2['m2'], $MD2)['binding']['missing'] === false, 'both bindings are found: missing is false');
drop_items($pdo, $m_idx);
drop_items($pdo, $m_name);
$b1 = binding_of($mp1['m1'], $MD1)['binding'];
$b2 = binding_of($mp2['m2'], $MD2)['binding'];
check($b1['missing'] === true && $b1['if_index'] === 5 && $b1['name'] === 'Gi0/5', 'bound by index, the items are deleted: missing is true, the index and the name stay (the page shows "m1 (interface not found)")', $b1);
check($b2['missing'] === true && $b2['if_index'] === null && $b2['name'] === 'eth0', 'bound by name, the items are deleted: missing is true, the name stays, no index', $b2);
check(attrs_of($pdo, $mp1['m1'])['if_index'] === 5 && attrs_of($pdo, $mp2['m2'])['interface_name'] === 'eth0', 'the stored binding is not changed by a read');
check(call(CControllerTopologyPortsInterfaces::class, ['id' => (string) $mp1['m1']])['interfaces'] === [], 'the list of the interfaces of the host is empty');
$m_idx = add_interface($pdo, 801, 5, 'Gi0/5');
check(binding_of($mp1['m1'], $MD1)['binding']['missing'] === false, 'the items are back: the binding is found again (nothing was lost)');
check(!failed(call(CControllerTopologyPortsUnbind::class, ['id' => (string) $mp2['m2']])) && binding_of($mp2['m2'], $MD2)['binding'] === null, 'a stale binding is removed by Unbind');

echo "\nAll Bind to interface checks passed.\n";

function reporter_host(PDO $pdo, int $hostid, string $chassis): array {
	add_host($pdo, $hostid, 'SW'.$hostid, 'Switch '.$hostid, '10.0.0.'.($hostid % 250));
	return ['gi4' => 0];
}
