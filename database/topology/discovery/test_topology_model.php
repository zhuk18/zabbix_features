#!/usr/bin/env php
<?php

declare(strict_types=1);

require_once __DIR__.'/json_compare.inc.php';      // task 182: JSON from a column is compared without the order of its keys (MySQL 8.4 returns its own order)

/**
 * test_topology_model.php — tests of the PHP side of topology-1-model.md (device-level links): neighbor expansion
 * (CTopologyPrototype::getNeighbors / getLinkedDeviceName) and the three endpoints that create, remove and convert a
 * link by hand (topology.devicelink.create, topology.link.remove, topology.link.convert), run through the real
 * controller classes.
 *
 * The Zabbix PHP layer is loaded against the test database with a stub for the API (the visible hosts) and a
 * controllable web user. The controllers' only permission rule is "not the guest user", like the other topology
 * endpoints; that is what the "without permission" cases check.
 *
 * Usage: test_topology_model.php <PDO DSN> <database user> [password]
 * Expects a THROWAWAY database (tables are dropped and recreated). Never point it at a real Zabbix database.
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
// the audit record of the API's writes (CAudit reads the setting auditlog_enabled)
$pdo->exec("CREATE TABLE settings (name VARCHAR(255) PRIMARY KEY, value_str TEXT, value_int INT NOT NULL DEFAULT 0, value_usrgrpid BIGINT UNSIGNED NULL, value_hostgroupid BIGINT UNSIGNED NULL, value_userdirectoryid BIGINT UNSIGNED NULL, value_mfaid BIGINT UNSIGNED NULL)");
$pdo->exec("INSERT INTO settings (name, value_int) VALUES ('auditlog_enabled', 1)");
$pdo->exec("CREATE TABLE auditlog (auditid VARCHAR(25) PRIMARY KEY, userid BIGINT UNSIGNED NULL, username VARCHAR(100) NOT NULL DEFAULT '', clock INT NOT NULL DEFAULT 0, action INT NOT NULL DEFAULT 0, ip VARCHAR(39) NOT NULL DEFAULT '', resourceid BIGINT UNSIGNED NULL, resourcename VARCHAR(255) NOT NULL DEFAULT '', resourcetype INT NOT NULL DEFAULT 0, recordsetid VARCHAR(25) NOT NULL DEFAULT '', details TEXT)");
$pdo->exec('CREATE TABLE globalmacro (globalmacroid BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT, macro VARCHAR(255) NOT NULL DEFAULT \'\', value VARCHAR(2048) NOT NULL DEFAULT \'\')');
$pdo->exec('CREATE TABLE items (itemid BIGINT UNSIGNED PRIMARY KEY, hostid BIGINT UNSIGNED NOT NULL, name VARCHAR(255) NOT NULL DEFAULT \'\', status INT NOT NULL DEFAULT 0, topology_type INT NOT NULL DEFAULT 0, type INT NOT NULL DEFAULT 0, key_ VARCHAR(2048) NOT NULL DEFAULT \'\', flags INT NOT NULL DEFAULT 0)');
$pdo->exec('CREATE TABLE item_discovery (itemid BIGINT UNSIGNED PRIMARY KEY, key_ VARCHAR(2048) NOT NULL DEFAULT \'\')');
$pdo->exec('CREATE TABLE item_tag (itemtagid BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT, itemid BIGINT UNSIGNED NOT NULL, tag VARCHAR(255) NOT NULL DEFAULT \'\', value VARCHAR(255) NOT NULL DEFAULT \'\')');
require_once __DIR__.'/standin_rows.inc.php';
standin_create_row_tables($pdo);      // task 214 part 6: topo_lld_row and topology_prototype next to the stand-in tables
require_once __DIR__.'/topology_tables.inc.php';
topology_tables_apply($pdo);
$pdo->exec('CREATE TABLE topo_lld_snapshot (itemid BIGINT UNSIGNED PRIMARY KEY, hostid BIGINT UNSIGNED NOT NULL, topology_type INT NOT NULL DEFAULT 0,'.
	' clock INT NOT NULL DEFAULT 0, rows_hash VARCHAR(64) NOT NULL DEFAULT \'\', rows_json LONGTEXT NOT NULL, rows_total INT NOT NULL DEFAULT 0,'.
	' rows_valid INT NOT NULL DEFAULT 0, unit VARCHAR(255) NOT NULL DEFAULT \'\')');
standin_create_row_triggers($pdo);      // the header exists now: the triggers that fill topo_lld_row from rows_json

// task 103 (model §4.8, 2.88): the load is read from the history tables in one query for all the items
$pdo->exec('DROP TABLE IF EXISTS history');
$pdo->exec('DROP TABLE IF EXISTS history_uint');
$pdo->exec('CREATE TABLE history (itemid BIGINT UNSIGNED NOT NULL, clock INT NOT NULL DEFAULT 0, value DOUBLE NOT NULL DEFAULT 0, ns INT NOT NULL DEFAULT 0, PRIMARY KEY (itemid, clock, ns))');
$pdo->exec('CREATE TABLE history_uint (itemid BIGINT UNSIGNED NOT NULL, clock INT NOT NULL DEFAULT 0, value BIGINT UNSIGNED NOT NULL DEFAULT 0, ns INT NOT NULL DEFAULT 0, PRIMARY KEY (itemid, clock, ns))');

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
	/** @var array[] active triggers: ['priority' => int, 'itemids' => [..]] */
	public static array $triggers = [];
	public static int $trigger_calls = 0;

	/** The services of the page's writes, without the run lock and the session (the user is CWebUser::$data). */
	public static function TopologyLink() {
		return self::writes(CTopologyLinkWrites::class);
	}

	public static function TopologyPort() {
		return self::writes(CTopologyPortWrites::class);
	}

	private static function writes(string $class) {
		return new class($class) {
			public function __construct(private string $class) {
			}

			public function __call($method, $args) {
				if ($method === 'get') {
					return CTopologyGets::links(CWebUser::$data, $args[0]);
				}

				return ($this->class)::$method($args[0], CWebUser::$data);
			}
		};
	}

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

	/** @var string[][] the item ids of each call of item.get (task 102: the load is read only for the ports of links) */
	public static array $item_ids_asked = [];

	public static function Item() {
		return new class {
			public function get($options) {
				API::$item_calls++;
				global $pdo;
				API::$item_ids_asked[] = array_map('strval', $options['itemids']);
				$out = [];
				foreach ($options['itemids'] as $id) {
					if (isset(API::$items[$id])) {
						$item = API::$items[$id];
						// task 103: the last value of an item is read from the history tables (one query for all the items), so the stub writes the value that a test gives into them (the items of a test are of the
						// type unsigned integer, polled every minute, unless the test says another)
						if (isset($item['lastvalue']) && $pdo !== null) {
							$pdo->prepare('REPLACE INTO history_uint (itemid, clock, ns, value) VALUES (?, ?, 0, ?)')->execute([$id, (int) ($item['lastclock'] ?? time()), (int) $item['lastvalue']]);
						}
						$out[] = ['itemid' => (string) $id] + $item + ['hostid' => '1', 'value_type' => '3', 'type' => '0', 'delay' => '1m', 'master_itemid' => '0'];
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
CTopologyLoad::$history_period = 86400;      // the setting HISTORY_PERIOD (the test database has no config table)

// ---- helpers ----

function node(PDO $pdo, string $type, array $attrs, ?int $device_id = null): int {
	// task 241: the id from the allocator the frontend uses, so that the rows made here and by the code under test do not collide
	$id = (int) DB::reserveIds('topo_nodes', 1);
	$pdo->prepare('INSERT INTO topo_nodes (id, type, device_id, attrs, created_at, updated_at) VALUES (?, ?, ?, ?, 0, 0)')
		->execute([$id, $type, $device_id, json_encode($attrs)]);

	return $id;
}

function device(PDO $pdo, string $name): int {
	return node($pdo, 'device', ['sysname' => $name, 'chassis_id' => $name]);
}

function port(PDO $pdo, int $device_id, int $if_index, string $name): int {
	return node($pdo, 'port', ['if_index' => $if_index, 'name' => $name, 'pseudo' => false, 'oper_status' => 'up'], $device_id);
}

function edge(PDO $pdo, string $type, int $src, int $dst, array $attrs): int {
	$id = (int) DB::reserveIds('topo_edges', 1);
	$pdo->prepare('INSERT INTO topo_edges (id, type, src_id, dst_id, attrs, created_at) VALUES (?, ?, ?, ?, ?, 0)')
		->execute([$id, $type, $src, $dst, json_encode($attrs)]);

	return $id;
}

/** task 110 (§3.2): the interface items of a port are found when the graph is read: the Device of the port gets a host, and the stub of item.get gives these items as the discovered interface of the port's index */
function give_items(PDO $pdo, int $port_id, array $itemids): void {
	$device = (int) $pdo->query('SELECT device_id FROM topo_nodes WHERE id = '.(int) $port_id)->fetchColumn();
	if ($pdo->query('SELECT represented_by_node_id FROM topo_nodes WHERE id = '.$device)->fetchColumn() === null) {
		$pdo->prepare('REPLACE INTO hosts (hostid, host, name, status) VALUES (?, ?, ?, 0)')->execute([5000 + $device, 'H'.$device, 'H'.$device]);
		$host = node($pdo, 'host', []);
		$pdo->exec('UPDATE topo_nodes SET host_ref = '.(5000 + $device).' WHERE id = '.$host);
		$pdo->exec('UPDATE topo_nodes SET represented_by_node_id = '.$host.' WHERE id = '.$device);
	}
	// task 111 (model 2.94 section 18): the interface items of a host are read by ONE SQL query over items, item_discovery and item_tag, so the test writes the items of its ports there: discovered items
	// (flags 4) of a prototype with {#SNMPINDEX}, the index of the port, the tag `interface` = the name of the port
	$row = $pdo->query('SELECT p.attrs, h.host_ref FROM topo_nodes p JOIN topo_nodes d ON d.id = p.device_id JOIN topo_nodes h ON h.id = d.represented_by_node_id WHERE p.id = '.(int) $port_id)->fetch(PDO::FETCH_ASSOC);
	$attrs = json_decode($row['attrs'], true);
	$index = (int) $attrs['if_index'];
	foreach ($itemids as $id) {
		$key = API::$items[$id]['key_'] ?? '';
		if (!preg_match('/^(net\.if\.(?:in|out|speed|status)\[.*\.)'.$index.'\]$/', $key, $match)) {
			$key = 'net.if.in[synth'.$id.'.'.$index.']';
			$match = [1 => 'net.if.in[synth'.$id.'.'];
		}
		$pdo->prepare('REPLACE INTO items (itemid, hostid, key_, flags) VALUES (?, ?, ?, 4)')->execute([$id, $row['host_ref'], $key]);
		$pdo->prepare('REPLACE INTO item_discovery (itemid, key_) VALUES (?, ?)')->execute([$id, $match[1].'{#SNMPINDEX}]']);
		$pdo->prepare('DELETE FROM item_tag WHERE itemid = ?')->execute([$id]);
		$pdo->prepare('INSERT INTO item_tag (itemid, tag, value) VALUES (?, ?, ?)')->execute([$id, 'interface', (string) ($attrs['name'] ?? '')]);
	}
}

function reset_topology(PDO $pdo): void {
	$pdo->exec('DELETE FROM item_tag');
	$pdo->exec('DELETE FROM item_discovery');
	$pdo->exec('DELETE FROM items WHERE flags = 4');
	$pdo->exec('SET FOREIGN_KEY_CHECKS = 0');
	foreach (['topo_identity_keys', 'topo_observations', 'topo_edges', 'topo_nodes'] as $table) {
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

login();

// ============================================================================================================
echo "\n=== step 3: neighbor expansion includes device_link ===\n";
reset_topology($pdo);
$A = device($pdo, 'Switch A');
$B = device($pdo, 'Switch B');
$C = device($pdo, 'Switch C');
$Ap = port($pdo, $A, 1, 'Gi0/1');
$Bp = port($pdo, $B, 1, 'Gi0/1');
$Cp = port($pdo, $C, 1, 'Gi0/1');
$link = edge($pdo, 'device_link', $Ap, $B, ['discovered_via' => 'lldp', 'far_port_reason' => 'port_unmatched',
	'last_seen' => time(), 'last_seen_src' => time()]);

$from_a = CTopologyPrototype::getNeighbors((string) $A);
$b = neighbor($from_a, $B);
check(count($from_a) === 1 && $b !== null, 'A has only a device_link to B: expanding A shows B');
check($b['link_type'] === 'device_link' && $b['name'] === 'Switch B', 'B is marked as reached by a device-level link');
check($b['local_port'] === 'Gi0/1' && (int) $b['local_port_id'] === $Ap && $b['remote_port'] === null && $b['remote_port_id'] === null,
	'the local port is known, the remote port is not');
check($b['discovered_via'] === 'lldp' && $b['stale'] === false, 'provenance and staleness come from the link');
$from_b = CTopologyPrototype::getNeighbors((string) $B);
$a = neighbor($from_b, $A);
check(count($from_b) === 1 && $a !== null && $a['link_type'] === 'device_link', 'expanding B (the far end) shows A');
check($a['local_port'] === null && (int) $a['remote_port_id'] === $Ap, 'seen from B, A\'s port is the remote one');
check(CTopologyPrototype::getNeighbors((string) $C) === [], 'a device with no link has no neighbors');

// a physical_link to the same neighbor keeps port-level precision
$link_b = edge($pdo, 'physical_link', min($Ap, $Bp), max($Ap, $Bp), ['discovered_via' => 'lldp', 'last_seen' => time()]);
$from_a = CTopologyPrototype::getNeighbors((string) $A);
check(count($from_a) === 1 && $from_a[0]['link_type'] === 'physical_link' && (int) $from_a[0]['remote_port_id'] === $Bp,
	'a neighbor reached both ways is reported once, at port level');

// a superseded device_link is stale and gives way to nothing active
$pdo->exec('DELETE FROM topo_edges WHERE id = '.$link_b);
$pdo->prepare('UPDATE topo_edges SET attrs = ? WHERE id = ?')->execute([json_encode(['discovered_via' => 'lldp',
	'far_port_reason' => 'port_unmatched', 'last_seen' => time(), 'superseded_at' => time() - 5]), $link]);
$from_a = CTopologyPrototype::getNeighbors((string) $A);
check(count($from_a) === 1 && $from_a[0]['stale'] === true && $from_a[0]['superseded_at'] !== null, 'a superseded device_link is shown as stale');

$method = new ReflectionMethod(CTopologyPrototype::class, 'getLinkedDeviceName');
$method->setAccessible(true);
$pdo->prepare('UPDATE topo_edges SET attrs = ? WHERE id = ?')->execute([json_encode(['discovered_via' => 'lldp',
	'far_port_reason' => 'port_unmatched', 'last_seen' => time()]), $link]);
check($method->invoke(null, (string) $Ap) === 'Switch B', 'getLinkedDeviceName: a port with a device_link names the far Device');
check($method->invoke(null, (string) $Cp) === null, 'getLinkedDeviceName: a port with no link has none');
edge($pdo, 'physical_link', min($Bp, $Cp), max($Bp, $Cp), ['discovered_via' => 'lldp', 'last_seen' => time()]);
check($method->invoke(null, (string) $Cp) === 'Switch B', 'getLinkedDeviceName: a physical_link still works');

// ============================================================================================================
echo "\n=== step 5: topology.devicelink.create ===\n";
reset_topology($pdo);
$A = device($pdo, 'Switch A');
$B = device($pdo, 'Switch B');
$Ap1 = port($pdo, $A, 1, 'Gi0/1');
$Ap2 = port($pdo, $A, 2, 'Gi0/2');
$Ap3 = port($pdo, $A, 3, 'Gi0/3');
$Bp1 = port($pdo, $B, 1, 'Gi0/1');
$C = device($pdo, 'Switch C');
$Cp1 = port($pdo, $C, 1, 'Gi0/1');
$Cp2 = port($pdo, $C, 2, 'Gi0/2');
$class = CControllerTopologyDeviceLinkCreate::class;

$r = call($class, ['port_id' => (string) $Ap1, 'device_id' => (string) $B]);
check(!failed($r) && ($r['success'] ?? false) === true && isset($r['edge_id']), 'success: the link is created');
$e = edge_row($pdo, (int) $r['edge_id']);
check($e['type'] === 'device_link' && $e['src'] === $Ap1 && $e['dst'] === $B && $e['discovered_via'] === 'manual'
	&& $e['far_port_reason'] === 'manual' && $e['created_by'] === '1' && !isset($e['far_port_hint']),
	'a manual device_link from the port to the device, reason manual, created by the user (the Zabbix user id), no hint');
$again = call($class, ['port_id' => (string) $Ap1, 'device_id' => (string) $B]);
check(failed($again), 'the same port again: it already has a link');
check(edge_count($pdo) === 1, 'nothing was added');

check(failed(call($class, ['port_id' => (string) $B, 'device_id' => (string) $B])), 'wrong node type: a device as the port');
check(failed(call($class, ['port_id' => (string) $Ap2, 'device_id' => (string) $Bp1])), 'wrong node type: a port as the device');
check(failed(call($class, ['port_id' => (string) $Ap2, 'device_id' => '999999'])), 'a device that does not exist');
check(failed(call($class, ['port_id' => '999999', 'device_id' => (string) $B])), 'a port that does not exist');
check(failed(call($class, ['port_id' => (string) $Ap2, 'device_id' => (string) $A])), 'a port cannot be linked to its own device');

// topology-1-model.md "Manual links": a port with an active DISCOVERED link takes the manual link and the discovered
// one is superseded at once; only an active MANUAL link rejects (test_manual_link_busy_port.php covers this in depth,
// including a discovered link to the same Device, which the call leaves alone).
$disc = edge($pdo, 'physical_link', min($Ap2, $Cp1), max($Ap2, $Cp1), ['discovered_via' => 'lldp', 'last_seen' => time()]);
$r = call($class, ['port_id' => (string) $Ap2, 'device_id' => (string) $B]);
check(!failed($r) && isset($r['edge_id']), 'the port has an active discovered physical_link: the call succeeds');
check(isset(edge_row($pdo, $disc)['superseded_at']), 'and the discovered link is superseded');
check(failed(call($class, ['port_id' => (string) $Ap2, 'device_id' => (string) $B])), 'the port now has an active manual link: rejected');
$pdo->prepare('DELETE FROM topo_edges WHERE id = ?')->execute([(int) $r['edge_id']]);
check(!failed(call($class, ['port_id' => (string) $Ap2, 'device_id' => (string) $B])), 'a superseded link does not occupy the port');
$disc3 = edge($pdo, 'physical_link', min($Cp2, $Bp1), max($Cp2, $Bp1), ['discovered_via' => 'lldp', 'last_seen' => time()]);
$r = call($class, ['port_id' => (string) $Bp1, 'device_id' => (string) $A]);
check(!failed($r) && isset(edge_row($pdo, $disc3)['superseded_at']), 'the far end of an active discovered physical_link counts too: superseded');

login(true);
$before = edge_count($pdo);
check(call($class, ['port_id' => (string) $Ap3, 'device_id' => (string) $B]) === 'denied', 'the guest user is denied');
check(edge_count($pdo) === $before, 'and nothing was written');
login();

// ============================================================================================================
echo "\n=== step 5: topology.ports.link returns the edge id (topology-1-model.md \"Manual links\": creation) ===\n";
reset_topology($pdo);
$A = device($pdo, 'Switch A');
$B = device($pdo, 'Switch B');
$Ap1 = port($pdo, $A, 1, 'Gi0/1');
$Ap2 = port($pdo, $A, 2, 'Gi0/2');
$Bp1 = port($pdo, $B, 1, 'Gi0/1');
$Bp2 = port($pdo, $B, 2, 'Gi0/2');
$class = CControllerTopologyPortsLink::class;

$r = call($class, ['id' => (string) $Ap1, 'dst_id' => (string) $Bp1]);
$new = $pdo->query("SELECT id FROM topo_edges WHERE type='physical_link' AND src_id=".min($Ap1, $Bp1).' AND dst_id='.max($Ap1, $Bp1))->fetchColumn();
check(!failed($r) && ($r['success'] ?? false) === true && isset($r['edge_id']) && (int) $r['edge_id'] === (int) $new,
	'a new link: success and the id of the created link');
check(edge_row($pdo, (int) $r['edge_id'])['discovered_via'] === 'manual', 'it is the manual link');

$disc = edge($pdo, 'physical_link', min($Ap2, $Bp2), max($Ap2, $Bp2), ['discovered_via' => 'lldp', 'last_seen' => time()]);
$edges = edge_count($pdo);
$r = call($class, ['id' => (string) $Ap2, 'dst_id' => (string) $Bp2]);
check(!failed($r) && (int) ($r['edge_id'] ?? 0) === $disc, 'same ends as a discovered link: its id comes back');
check(edge_count($pdo) === $edges && !isset(edge_row($pdo, $disc)['superseded_at']) && edge_row($pdo, $disc)['discovered_via'] === 'lldp',
	'and nothing changed');
$r = call(CControllerTopologyDeviceLinkCreate::class, ['port_id' => (string) $Ap2, 'device_id' => (string) $B]);
check(!failed($r) && (int) ($r['edge_id'] ?? 0) === $disc, 'the device-link endpoint returns the discovered physical_link to that Device too');
check(failed(call($class, ['id' => (string) $Ap1, 'dst_id' => (string) $Bp2])), 'a busy port still fails, with no edge_id');

// ============================================================================================================
echo "\n=== step 5: topology.link.remove ===\n";
reset_topology($pdo);
$A = device($pdo, 'Switch A');
$B = device($pdo, 'Switch B');
$Ap1 = port($pdo, $A, 1, 'Gi0/1');
$Ap2 = port($pdo, $A, 2, 'Gi0/2');
$Bp1 = port($pdo, $B, 1, 'Gi0/1');
$Bp2 = port($pdo, $B, 2, 'Gi0/2');
$class = CControllerTopologyLinkRemove::class;

$manual = edge($pdo, 'device_link', $Ap1, $B, ['discovered_via' => 'manual', 'far_port_reason' => 'manual']);
$discovered = edge($pdo, 'device_link', $Ap2, $B, ['discovered_via' => 'lldp', 'far_port_reason' => 'port_unmatched']);
$physical = edge($pdo, 'physical_link', min($Bp1, $Bp2), max($Bp1, $Bp2), ['discovered_via' => 'lldp']);
$r = call($class, ['id' => (string) $manual]);
check(!failed($r) && edge_row($pdo, $manual) === null, 'success: a manual device_link is removed');
$r = call($class, ['id' => (string) $discovered]);
check(!failed($r) && edge_row($pdo, $discovered) === null, 'success: a discovered device_link is removed too');
check(!failed(call($class, ['id' => (string) $physical])) && edge_row($pdo, $physical) === null, 'success: a physical_link is removed');
check(failed(call($class, ['id' => (string) $manual])), 'removing it again: no such link');
check(failed(call($class, ['id' => (string) $A])), 'wrong node type: a device id is not a link');
check(failed(call($class, ['id' => (string) $Ap1])), 'wrong node type: a port id is not a link');
check((int) $pdo->query('SELECT COUNT(*) FROM topo_nodes')->fetchColumn() === 6, 'no node was removed by any of it');
$kept = edge($pdo, 'device_link', $Ap1, $B, ['discovered_via' => 'manual', 'far_port_reason' => 'manual']);
login(true);
check(call($class, ['id' => (string) $kept]) === 'denied' && edge_row($pdo, $kept) !== null, 'the guest user is denied and the link stays');
login();
echo "  note: \"the port already has an active link\" does not apply to removing a link\n";

// ============================================================================================================
echo "\n=== step 5: topology.link.convert ===\n";
reset_topology($pdo);
$A = device($pdo, 'Switch A');
$B = device($pdo, 'Switch B');
$E = device($pdo, 'Switch E');
$Ap1 = port($pdo, $A, 1, 'Gi0/1');
$Ap2 = port($pdo, $A, 2, 'Gi0/2');
$Bp1 = port($pdo, $B, 1, 'Gi0/1');
$Bp2 = port($pdo, $B, 2, 'Gi0/2');
$Ep1 = port($pdo, $E, 1, 'Gi0/9');
$class = CControllerTopologyLinkConvert::class;

// device_link -> physical_link
$dl = edge($pdo, 'device_link', $Ap1, $B, ['discovered_via' => 'manual', 'far_port_reason' => 'manual', 'created_by' => 'Admin']);
$r = call($class, ['id' => (string) $dl, 'far_port_id' => (string) $Bp1]);
$e = edge_row($pdo, $dl);
check(!failed($r) && $e['type'] === 'physical_link' && [$e['src'], $e['dst']] === [min($Ap1, $Bp1), max($Ap1, $Bp1)]
	&& $e['discovered_via'] === 'manual' && !isset($e['far_port_reason']), 'success: a manual device_link becomes a manual physical_link, same id');
// physical_link -> device_link, keeping one of its ports
$r = call($class, ['id' => (string) $dl, 'keep_port_id' => (string) $Bp1]);
$e = edge_row($pdo, $dl);
check(!failed($r) && $e['type'] === 'device_link' && $e['src'] === $Bp1 && $e['dst'] === $A && $e['far_port_reason'] === 'manual',
	'success: and back, keeping the chosen port, same id');

// wrong node types
$dl2 = edge($pdo, 'device_link', $Ap2, $B, ['discovered_via' => 'manual', 'far_port_reason' => 'manual']);
check(failed(call($class, ['id' => (string) $dl2, 'far_port_id' => (string) $A])), 'wrong node type: a device as the far port');
check(failed(call($class, ['id' => (string) $dl2, 'far_port_id' => (string) $Ep1])), 'wrong node type: a port of another device');
check(failed(call($class, ['id' => (string) $dl2, 'far_port_id' => (string) $Ap1])), 'wrong node type: a port of the local device');
check(failed(call($class, ['id' => (string) $dl2])), 'a device_link needs a far port');
check(failed(call($class, ['id' => (string) $A, 'far_port_id' => (string) $Bp2])), 'wrong node type: a device id is not a link');
$pl = edge($pdo, 'physical_link', min($Ap1, $Ep1), max($Ap1, $Ep1), ['discovered_via' => 'manual']);
check(failed(call($class, ['id' => (string) $pl, 'keep_port_id' => (string) $Bp2])), 'a port that is not an end of the link cannot stay');
check(failed(call($class, ['id' => (string) $pl])), 'a physical_link needs the port to keep');
check(edge_row($pdo, $dl2)['type'] === 'device_link' && edge_row($pdo, $pl)['type'] === 'physical_link', 'nothing changed');

// the far port already has an active link
$busy = edge($pdo, 'physical_link', min($Bp2, $Ep1), max($Bp2, $Ep1), ['discovered_via' => 'lldp', 'last_seen' => time()]);
check(failed(call($class, ['id' => (string) $dl2, 'far_port_id' => (string) $Bp2])), 'the far port has an active physical_link: rejected');
check(edge_row($pdo, $dl2)['type'] === 'device_link', 'and the link stays a device_link');
$pdo->prepare('UPDATE topo_edges SET attrs = ? WHERE id = ?')->execute([json_encode(['discovered_via' => 'lldp', 'superseded_at' => time()]), $busy]);
check(!failed(call($class, ['id' => (string) $dl2, 'far_port_id' => (string) $Bp2])), 'a superseded link does not occupy it');
$dl3 = edge($pdo, 'device_link', $Ap1, $B, ['discovered_via' => 'manual', 'far_port_reason' => 'manual']);

// a discovered link is never converted by hand
$disc = edge($pdo, 'device_link', $Bp1, $E, ['discovered_via' => 'lldp', 'far_port_reason' => 'port_unmatched']);
check(failed(call($class, ['id' => (string) $disc, 'far_port_id' => (string) $Ep1])), 'a discovered link is not converted by hand');

login(true);
$snapshot = $pdo->query('SELECT id, type, src_id, dst_id, attrs FROM topo_edges ORDER BY id')->fetchAll(PDO::FETCH_ASSOC);
check(call($class, ['id' => (string) $dl3, 'far_port_id' => (string) $Bp1]) === 'denied', 'the guest user is denied');
check($pdo->query('SELECT id, type, src_id, dst_id, attrs FROM topo_edges ORDER BY id')->fetchAll(PDO::FETCH_ASSOC) === $snapshot, 'and nothing changed');
login();

// ============================================================================================================
echo "\n=== step 6: third-party shadowing (topology-1-model.md \"Contradiction\") ===\n";
reset_topology($pdo);
$pdo->exec('DELETE FROM items');
$pdo->exec('DELETE FROM hosts');
$Rd = device($pdo, 'Router1');
$Sd = device($pdo, 'Switch2');
$Ud = device($pdo, 'UPS1');
$Pd = device($pdo, 'Printer1');
$Rp = port($pdo, $Rd, 1, 'Gi0/1');
$Sp = port($pdo, $Sd, 1, 'Gi0/1');
$Up = port($pdo, $Ud, 1, 'eth0');
$Pp = port($pdo, $Pd, 1, 'Gi0/1');
foreach ([[101, 'Router1', 1002], [103, 'Switch2', 3002]] as [$hostid, $hostname, $itemid]) {
	$pdo->prepare('INSERT INTO hosts (hostid, host, name, status) VALUES (?, ?, ?, 0)')->execute([$hostid, $hostname, $hostname]);
	$pdo->prepare('INSERT INTO items (itemid, hostid, status, topology_type, type) VALUES (?, ?, 0, 2, 0)')->execute([$itemid, $hostid]);
	$pdo->prepare("INSERT INTO topo_lld_snapshot (itemid, hostid, topology_type, clock, rows_hash, rows_json) VALUES (?, ?, 2, 1, 'h', '[]')")
		->execute([$itemid, $hostid]);
}
API::$visible = [101, 103];
// M = Router1:Gi0/1 <-> UPS1:eth0 (manual). Router1 sees the printer on Gi0/1; Switch2 (not an end of M) sees UPS1:eth0 on
// its own Gi0/1. Both discovered links are superseded by M; UPS1 does not report (no LLDP).
$M = edge($pdo, 'physical_link', min($Rp, $Up), max($Rp, $Up), ['discovered_via' => 'manual', 'last_seen' => time()]);
$e_rp = edge($pdo, 'physical_link', min($Rp, $Pp), max($Rp, $Pp), ['discovered_via' => 'lldp', 'last_seen' => time() - 100, 'superseded_at' => time() - 50]);
$e_su = edge($pdo, 'physical_link', min($Sp, $Up), max($Sp, $Up), ['discovered_via' => 'lldp', 'last_seen' => time() - 100, 'superseded_at' => time() - 50]);
$observe = $pdo->prepare("INSERT INTO topo_observations (row_id, itemid, local_port_ref, local_port_id, remote_key, remote_attrs, outcome, edge_id, device_id, first_seen, last_seen)".
	" VALUES (?, ?, 'ifindex:1', ?, ?, ?, 'shadowed', ?, ?, 1, 1)");
$observe->execute([standin_row_id($pdo, 1002, 'p1'), 1002, $Rp, 'chassis:-:Printer1', '{"rem_port":"Gi0/1"}', $M, $Pd]);
$observe->execute([standin_row_id($pdo, 3002, 'u1'), 3002, $Sp, 'chassis:-:UPS1', '{"rem_port":"eth0"}', $M, $Ud]);

$c = CTopologyPrototype::getContradictions();
check(count($c) === 1 && $c[0]['contradicted'], 'M is contradicted');
$by_reporter = [];
foreach ($c[0]['shadows'] as $shadow) {
	$by_reporter[$shadow['reporter']['name']] = $shadow;
}
$third = $by_reporter['Switch2'];
check($third['third_party'] === true && (int) $third['hidden_device_id'] === $Sd, 'Switch2\'s shadow is third party; the hidden neighbor is Switch2');
check((int) $third['remote_device_id'] === $Ud && $third['remote_name'] === 'UPS1', 'it saw UPS1, an end of M');
check((int) $third['local_device_id'] === $Sd, 'and it comes from Switch2\'s own port (the ghost starts there)');
check($third['remote_key'] === 'port:chassis:-:Switch2:1', 'its acknowledgment key is the natural key of the reporter\'s local port');
$near = $by_reporter['Router1'];
check($near['third_party'] === false && (int) $near['hidden_device_id'] === $Pd && $near['remote_key'] === 'chassis:-:Printer1',
	'Router1\'s shadow is the near end: the hidden neighbor is Printer1, remote_key as received');
check(!in_array((string) $Ud, array_map(static fn (array $x): string => (string) $x['hidden_device_id'], $c[0]['shadows']), true),
	'UPS1 is not a hidden neighbor');

echo "\n  -- the superseded edges under the ghost lines are not drawn\n";
// 2.138: the graph data has no superseded link at all; `$context` reads them as the context of a selected node does (the ghost rule below still hides the ones under an unacknowledged ghost line)
$drawn = static function (bool $context = false) use ($e_rp, $e_su): array {
	$ids = [];
	foreach (CTopologyPrototype::getRelations(null, $context) as $relation) {
		if (($relation['type'] ?? '') === 'physical_link') {
			$ids[(int) $relation['edge_id']] = true;
		}
	}
	return $ids;
};
$ids = $drawn();
check(isset($ids[$M]) && !isset($ids[$e_rp]) && !isset($ids[$e_su]), 'M is drawn; neither superseded edge is');
$ids = $drawn(true);
check(isset($ids[$M]) && !isset($ids[$e_rp]) && !isset($ids[$e_su]), 'in the context of a selected node neither superseded edge is read either while the ghost line is unacknowledged (the ghost rule does not change)');
$neighbors = CTopologyPrototype::getNeighbors((string) $Ud);
check(neighbor($neighbors, $Sd) === null, 'the neighbor expansion of UPS1 does not list Switch2 through the hidden superseded edge');

echo "\n  -- keep manual for Switch2 only\n";
CTopologyPrototype::keepManual((string) $M, (string) $Sd, 'Admin');
$ack = json_decode((string) $pdo->query("SELECT attrs FROM topo_edges WHERE id={$M}")->fetchColumn(), true)['shadow_ack'];
check(count($ack) === 1 && (int) $ack[0]['device_id'] === $Sd && $ack[0]['remote_key'] === 'port:chassis:-:Switch2:1',
	'one acknowledgment, keyed by the reporter Device, remote_key = the reporter\'s port');
$c = CTopologyPrototype::getContradictions();
check($c[0]['contradicted'] === true, 'M is still contradicted (Printer1 is not acknowledged)');
$ids = $drawn();
check(!isset($ids[$e_su]) && !isset($ids[$e_rp]), '2.138: neither superseded edge is in the graph data, acknowledged or not');
$ids = $drawn(true);
check(isset($ids[$e_su]) && !isset($ids[$e_rp]), 'in the context of a selected node the Switch2 - UPS1 edge is read again; the Router1 - Printer1 one stays hidden');
check(neighbor(CTopologyPrototype::getNeighbors((string) $Ud), $Sd) !== null, 'and UPS1\'s neighbor expansion lists Switch2 again');
$rows = CTopologyPrototype::getObservations(['shadowed']);
$ack_by_reporter = [];
foreach ($rows as $row) {
	$ack_by_reporter[$row['reporter']['name']] = $row['acknowledged'];
}
ksort($ack_by_reporter);
check($ack_by_reporter === ['Router1' => false, 'Switch2' => true], '/topo/observations: acknowledged is decided by the hidden neighbor');
$contradicted_rows = CTopologyPrototype::getObservations(null, null, 500, true);
check(count($contradicted_rows) === 1 && $contradicted_rows[0]['reporter']['name'] === 'Router1', 'contradicted=1 lists only Router1\'s row');

echo "\n  -- keep manual for Printer1 too\n";
CTopologyPrototype::keepManual((string) $M, (string) $Pd, 'Admin');
check(CTopologyPrototype::getContradictions()[0]['contradicted'] === false, 'no longer contradicted');
$ids = $drawn();
check(!isset($ids[$e_su]) && !isset($ids[$e_rp]), '2.138: the graph data has neither superseded edge');
$ids = $drawn(true);
check(isset($ids[$e_su]) && isset($ids[$e_rp]), 'both superseded edges are read in the context of a selected node (no ghost line hides them any more)');

echo "\n  -- a far end of M seen at another precision is not a hidden neighbor\n";
$pdo->exec('DELETE FROM topo_observations');
$observe->execute([standin_row_id($pdo, 1002, 'p1'), 1002, $Rp, 'chassis:-:UPS1', '{"rem_port":"eth0"}', $M, $Ud]);       // Router1 sees UPS1 on Gi0/1: M's own far end
$shadows = CTopologyPrototype::getContradictions()[0]['shadows'] ?? [];
check($shadows === [], 'no shadow for it');

// ============================================================================================================
echo "\n=== step 7: /neighbors carries the per-link fields (topology-1-model.md \"API\") ===\n";
reset_topology($pdo);
$pdo->exec('DELETE FROM topo_lld_snapshot');
$pdo->exec('DELETE FROM items');
$pdo->exec('DELETE FROM hosts');
$Rd = device($pdo, 'Router1');
$Ud = device($pdo, 'UPS1');
$Pd = device($pdo, 'Printer1');
$Ad = device($pdo, 'AP1');
$Rp1 = port($pdo, $Rd, 1, 'Gi0/1');
$Rp2 = port($pdo, $Rd, 2, 'Gi0/2');
$Rp3 = port($pdo, $Rd, 3, 'Gi0/3');
$Up = port($pdo, $Ud, 1, 'eth0');
$Pp = port($pdo, $Pd, 1, 'Gi0/1');
$Ap = port($pdo, $Ad, 1, 'eth0');
$pdo->prepare('INSERT INTO hosts (hostid, host, name, status) VALUES (101, ?, ?, 0)')->execute(['Router1', 'Router1']);
$pdo->prepare('INSERT INTO items (itemid, hostid, status, topology_type, type) VALUES (1002, 101, 0, 2, 0)')->execute();
$pdo->prepare("INSERT INTO topo_lld_snapshot (itemid, hostid, topology_type, clock, rows_hash, rows_json) VALUES (1002, 101, 2, 1, 'h', '[]')")->execute();
API::$visible = [101];
$now = time();
// M: manual Gi0/1 <-> UPS1:eth0, shadowed by Printer1; Gi0/2 <-> Printer1 discovered, seen at device level only by one
// observation; Gi0/3 -> AP1 a device_link with a reason and a hint.
$M = edge($pdo, 'physical_link', min($Rp1, $Up), max($Rp1, $Up), ['discovered_via' => 'manual', 'last_seen' => $now]);
$L = edge($pdo, 'physical_link', min($Rp2, $Pp), max($Rp2, $Pp), ['discovered_via' => 'lldp', 'last_seen' => $now - 10,
	'last_seen_port' => $now - 500]);
$D = edge($pdo, 'device_link', $Rp3, $Ad, ['discovered_via' => 'lldp', 'far_port_reason' => 'port_unmatched',
	'far_port_hint' => ['kind' => 'port_id', 'value' => 'eth0'], 'last_seen' => $now - 20]);
$observe = $pdo->prepare("INSERT INTO topo_observations (row_id, itemid, local_port_ref, local_port_id, remote_key, remote_attrs, outcome, edge_id, device_id, first_seen, last_seen, precision_lower)".
	" VALUES (?, 1002, 'ifindex:1', ?, ?, '{}', ?, ?, ?, 1, 1, ?)");
$observe->execute([standin_row_id($pdo, 1002, 'q1'), $Rp1, 'chassis:-:Printer1', 'shadowed', $M, $Pd, 0]);
$observe->execute([standin_row_id($pdo, 1002, 'q2'), $Rp2, 'chassis:-:Printer1b', 'applied', $L, $Pd, 1]);

$n = CTopologyPrototype::getNeighbors((string) $Rd);
$u = neighbor($n, $Ud);
$p = neighbor($n, $Pd);
$a = neighbor($n, $Ad);
check(count($n) === 3 && $u !== null && $p !== null && $a !== null, 'Router1 has three neighbors');
check((int) $u['edge_id'] === $M && $u['contradiction'] === 'contradicted', 'the manual link to UPS1 is contradicted');
check($p['contradiction'] === null && $a['contradiction'] === null, 'a discovered link has no contradiction state');
check($u['precision_lower'] === false && $p['precision_lower'] === true, 'precision_lower comes from the observations of the shown link');
check($p['last_seen'] === $now - 10 && $p['last_seen_port'] === $now - 500, 'last_seen and last_seen_port are the link\'s own');
check($u['last_seen_port'] === $now && $u['far_port_reason'] === null && $u['far_port_hint'] === null,
	'last_seen_port falls back to last_seen; a physical_link has no far_port_reason or hint');
check($a['link_type'] === 'device_link' && $a['far_port_reason'] === 'port_unmatched' && json_same($a['far_port_hint'], ['kind' => 'port_id', 'value' => 'eth0']),
	'a device_link neighbor carries far_port_reason and the hint');
check(array_key_exists('superseded_at', $u) && $u['superseded_at'] === null, 'superseded_at is present (null while active)');
CTopologyPrototype::keepManual((string) $M, (string) $Pd, 'Admin');
$u = neighbor(CTopologyPrototype::getNeighbors((string) $Rd), $Ud);
check($u['contradiction'] === 'acknowledged', 'after Keep manual the state is acknowledged');
CTopologyPrototype::revokeAcknowledgment((string) $M, (string) $Pd);
$u = neighbor(CTopologyPrototype::getNeighbors((string) $Rd), $Ud);
check($u['contradiction'] === 'contradicted', 'after Revoke it is contradicted again');

// ============================================================================================================
echo "\n=== step 8: the freshness threshold is the global macro (topology-1-model.md \"Freshness threshold\") ===\n";
reset_topology($pdo);
$A = device($pdo, 'Switch A');
$B = device($pdo, 'Switch B');
$Ap = port($pdo, $A, 1, 'Gi0/1');
$Bp = port($pdo, $B, 1, 'Gi0/1');
edge($pdo, 'physical_link', min($Ap, $Bp), max($Ap, $Bp), ['discovered_via' => 'lldp', 'last_seen' => time() - 100]);
$stale = static function () use ($A, $B): bool {
	CTopologyPrototype::reloadFreshness();
	return neighbor(CTopologyPrototype::getNeighbors((string) $A), $B)['stale'];
};
$set_macro = static function (?string $value) use ($pdo): void {
	$pdo->exec('DELETE FROM globalmacro');
	if ($value !== null) {
		$pdo->prepare('INSERT INTO globalmacro (macro, value) VALUES (?, ?)')->execute(['{$TOPOLOGY.LINK.FRESH.SECONDS}', $value]);
	}
};
$warnings = static fn (): int => count(array_filter(CMessageHelper::getMessages(), static fn (array $m): bool => $m['type'] === 'warning'));
$last_warning = static function (): string {
	$all = array_values(array_filter(CMessageHelper::getMessages(), static fn (array $m): bool => $m['type'] === 'warning'));
	return $all[count($all) - 1]['message'];
};
$set_macro(null);
check($stale() === false && $warnings() === 0, 'no macro: the default (7 days), no warning; a link seen 100 s ago is fresh');
$set_macro('60');
check($stale() === true, 'macro 60: the same link is stale');
$set_macro('3600');
check($stale() === false, 'macro 3600: fresh again');
$set_macro('59');
check($stale() === false && $warnings() === 1, 'macro 59 (below the minimum): the default, one warning');
$set_macro('1h');
check($stale() === false && $warnings() === 2, 'macro "1h" (not digits): the default, one more warning');
$message = $last_warning();
check(str_contains($message, '{$TOPOLOGY.LINK.FRESH.SECONDS}') && str_contains($message, '"1h"'), 'the warning names the macro and the rejected text');
$set_macro('<b>x</b>');
$stale();
$message = $last_warning();
check(!str_contains($message, '<b>') && str_contains($message, '&lt;b&gt;'), 'the rejected text is escaped');
$set_macro('60');
$stale();
check($warnings() === 3, 'a valid value adds no warning');
$set_macro(null);
CTopologyPrototype::reloadFreshness();

// ============================================================================================================
echo "\n=== step 9: /neighbors carries the link severity (topology-1-model.md \"Link severity (derived)\"), batched ===\n";
reset_topology($pdo);
$R = device($pdo, 'Router1');
$names = ['Switch A', 'Switch B', 'Switch C', 'Switch D'];
$far = [];
$near_ports = [];
foreach ($names as $k => $name) {
	$far[$name] = device($pdo, $name);
	$near_ports[$name] = node($pdo, 'port', ['if_index' => 10 + $k, 'name' => 'Gi0/'.(10 + $k), 'pseudo' => false, 'oper_status' => 'up'], $R);
	give_items($pdo, $near_ports[$name], [1000 + $k]);
	$far_port = node($pdo, 'port', ['if_index' => 1, 'name' => 'Gi0/1', 'pseudo' => false, 'oper_status' => 'up'], $far[$name]);
	give_items($pdo, $far_port, [2000 + $k]);
	edge($pdo, 'physical_link', min($near_ports[$name], $far_port), max($near_ports[$name], $far_port),
		['discovered_via' => 'lldp', 'last_seen' => time()]);
}
// Switch A: a warning (2) on the near port's item; Switch B: a high (4) on the far port's item and an average (3) on the near one;
// Switch C: a trigger that is not active is not in the stub; Switch D: no items with triggers.
API::$triggers = [['priority' => 2, 'itemids' => [1000]], ['priority' => 4, 'itemids' => [2001]], ['priority' => 3, 'itemids' => [1001]]];
API::$trigger_calls = 0;
$n = CTopologyPrototype::getNeighbors((string) $R);
check(API::$trigger_calls === 1, 'four neighbors, ONE trigger lookup (no query per neighbor)');
check(neighbor($n, $far['Switch A'])['severity'] === 2, 'near-port trigger: severity 2');
check(neighbor($n, $far['Switch B'])['severity'] === 4, 'the highest of both end ports: severity 4');
check(neighbor($n, $far['Switch C'])['severity'] === null && neighbor($n, $far['Switch D'])['severity'] === null, 'no active trigger: severity null');
check(neighbor($n, $far['Switch C'])['link_type'] === 'physical_link', 'oper_status is untouched by it (a separate signal): the link is still reported as up');
check(neighbor($n, $far['Switch A'])['local_status'] === 'up', 'local_status stays the port status, not the severity');
API::$triggers = [];
check(neighbor(CTopologyPrototype::getNeighbors((string) $R), $far['Switch A'])['severity'] === null, 'a resolved trigger: severity null again');
// the severity is the severity of the user's PROBLEMS (access spec section 3.5): a problem that a tag filter hides gives no severity
API::$triggers = [['priority' => 4, 'itemids' => [1000], 'tag_hidden' => true], ['priority' => 3, 'itemids' => [1001]]];
$n = CTopologyPrototype::getNeighbors((string) $R);
check(neighbor($n, $far['Switch A'])['severity'] === null && neighbor($n, $far['Switch B'])['severity'] === 3, 'a trigger whose problem the user may not see gives no severity; another one still does');
API::$triggers = [];

// load of each side (model section 4.8): bits in, bits out, speed, percent, from net.if.in[...], net.if.out[...], net.if.speed[...]; one item lookup
$now = time();
API::$items = [
	1000 => ['key_' => 'net.if.in[ifInOctets.10]', 'lastvalue' => '300000000', 'lastclock' => (string) $now],
	1100 => ['key_' => 'net.if.out[ifOutOctets.10]', 'lastvalue' => '100000000', 'lastclock' => (string) $now],
	3000 => ['key_' => 'net.if.in[ifInOctets.1]', 'lastvalue' => '5', 'lastclock' => (string) ($now - 5000)],      // an old value: no load
	3001 => ['key_' => 'net.if.speed[ifSpeed.1]', 'lastvalue' => '1000000000', 'lastclock' => (string) $now],
];
give_items($pdo, $near_ports['Switch A'], [1000, 1100, 1102]);
give_items($pdo, (int) $pdo->query("SELECT id FROM topo_nodes WHERE device_id = ".(int) $far['Switch A']." AND type = 'port'")->fetchColumn(), [3000, 3001]);
API::$items[1102] = ['key_' => 'net.if.speed[ifSpeed.10]', 'lastvalue' => '1000000000', 'lastclock' => (string) $now];
API::$item_calls = 0;
API::$item_ids_asked = [];
$n = CTopologyPrototype::getNeighbors((string) $R);
$load = neighbor($n, $far['Switch A'])['load'];
check(API::$item_calls === 1, 'four neighbors: ONE read of the load items for the whole response (the interface items are read by one SQL query, task 111)');
// task 103 (§4.8, 2.88): neighbors.get reads the far side only; the near side is in ports.get
$asked = array_merge(...API::$item_ids_asked);
check(!array_key_exists('local', $load) && !array_intersect(['1000', '1100', '1102'], $asked), 'neighbors.get reads the far side only: no near side in the load, the items of the near port are not read', [$load, $asked]);
check($load['remote']['in'] === null && $load['remote']['speed'] === 1000000000.0 && $load['remote']['percent'] === null, 'a value older than 15 minutes is no load; no in/out, no percent: '.json_encode($load['remote']));
check(neighbor($n, $far['Switch B'])['load'] === ['remote' => null], 'a port without items has no load: '.json_encode(neighbor($n, $far['Switch B'])['load']));
$near = null;
foreach (CTopologyPrototype::getPorts((string) $R) as $ports) {
	foreach ($ports as $port) {
		if ((string) $port['id'] === (string) $near_ports['Switch A']) {
			$near = $port['load'] ?? null;
		}
	}
}
check($near !== null && $near['in'] === 300000000.0 && $near['out'] === 100000000.0 && $near['speed'] === 1000000000.0 && $near['percent'] === 30.0,
	'the near side is in ports.get: in, out, speed and max(in, out) / speed in percent: '.json_encode($near));
check($near['items']['in'] === '1000' && $near['items']['out'] === '1100', 'the item ids of in and out ride along (the links to the graphs)');
// task 105 (§4.8 "Speed unit", 2.89): the speed row of a port is in bit/s, like the load line. The port attribute is ifHighSpeed in Mbit/s ("1000" is 1 Gbit/s, not 1 Kbps);
// the load speed comes from the item with its units: ifHighSpeed item (template multiplier, bit/s) and ifSpeed item (bit/s) both give 1000000000 and the same value
$pdo->exec("UPDATE topo_nodes SET attrs = JSON_SET(attrs, '$.speed', '1000') WHERE id = ".(int) $near_ports['Switch A']);
$speed_row = null;
foreach (CTopologyPrototype::getPorts((string) $R) as $ports) {
	foreach ($ports as $port) {
		if ((string) $port['id'] === (string) $near_ports['Switch A']) {
			$speed_row = $port;
		}
	}
}
check($speed_row !== null && $speed_row['speed'] === 1000000000 && $speed_row['load']['speed'] === 1000000000.0, 'ports.get: the speed row (ifHighSpeed 1000 Mbit/s) and the load speed are both 1000000000 bit/s: '.json_encode([$speed_row['speed'] ?? null, $speed_row['load']['speed'] ?? null]));
check(CTopologyPrototype::speedBps('100') === 100000000 && CTopologyPrototype::speedBps(null) === null && CTopologyPrototype::speedBps('n/a') === 'n/a', 'speedBps: 100 Mbit/s, no value, a text that is not a number');
API::$items = [];

// ============================================================================================================
echo "\n=== step 11: /topo/devices carries the duplicate candidates and the dismissed pairs (topology-1-model.md §6.7.5, §12.2) ===\n";
// getDevices() joins two more Zabbix tables the other steps do not need: stand-ins for them
foreach (['ALTER TABLE hosts ADD COLUMN maintenance_status INT NOT NULL DEFAULT 0', 'ALTER TABLE proxy ADD COLUMN name VARCHAR(128) NOT NULL DEFAULT \'\''] as $ddl) {
	try {
		$pdo->exec($ddl);
	}
	catch (PDOException) {
	}
}
$pdo->exec('CREATE TABLE IF NOT EXISTS proxy_rtdata (proxyid BIGINT UNSIGNED PRIMARY KEY, state INT NOT NULL DEFAULT 0)');
reset_topology($pdo);
$Da = node($pdo, 'device', ['sysname' => 'Dev <A>', 'chassis_id' => 'aa', 'duplicate_candidates' => [
	['device_id' => 0, 'reason' => 'split_identity', 'key' => 'mgmt_ip', 'value' => '<b>1</b>'], ['device_id' => null, 'reason' => 'reporter_chassis_change', 'key' => 'chassis_id', 'value' => 'bb']]]);
$Db = node($pdo, 'device', ['sysname' => 'Dev B', 'chassis_id' => null, 'duplicate_dismissed' => [['device_id' => $Da, 'at' => 5, 'by' => 'Admin']]]);
$pdo->prepare('UPDATE topo_nodes SET attrs = ? WHERE id = ?')->execute([json_encode(['sysname' => 'Dev <A>', 'chassis_id' => 'aa', 'duplicate_candidates' => [
	['device_id' => $Db, 'reason' => 'split_identity', 'key' => 'mgmt_ip', 'value' => '<b>1</b>'], ['device_id' => null, 'reason' => 'reporter_chassis_change', 'key' => 'chassis_id', 'value' => 'bb']]]), $Da]);
$devices = array_column(CTopologyPrototype::getDevices([$Da, $Db]), null, 'id');
check(count($devices[$Da]['duplicates']) === 2 && $devices[$Da]['duplicates'][0]['name'] === 'Dev B' && $devices[$Da]['duplicates'][0]['value'] === '<b>1</b>'
	&& $devices[$Da]['duplicates'][1]['device_id'] === null, 'duplicates: reason, key, value as stored (the UI escapes), the other Device\'s name, null for "no Device C"');
check($devices[$Db]['dismissed'][0]['name'] === 'Dev <A>' && $devices[$Db]['dismissed'][0]['by'] === 'Admin' && isset($devices[$Da]['created_at']), 'dismissed pairs with the other name, and created_at (for the proposed K)');

// ============================================================================================================
echo "\n=== task 102 (model §11, 2.87): topology.ports.get reads the load only for the ports of the Links section ===\n";
reset_topology($pdo);
$Dl = device($pdo, 'Dev L');
$Dm = device($pdo, 'Dev M');
$mk = static function (PDO $pdo, int $device, int $if, string $name, array $itemids): int {
	$id = node($pdo, 'port', ['if_index' => $if, 'name' => $name, 'pseudo' => false, 'oper_status' => 'up'], $device);
	if ($itemids) {
		give_items($pdo, $id, $itemids);
	}
	return $id;
};
$pa = $mk($pdo, $Dl, 1, 'Gi0/1', [1001, 1002, 1003]);      // a link
$pb = $mk($pdo, $Dl, 2, 'Gi0/2', [2001, 2002, 2003]);      // no link
$pc = $mk($pdo, $Dl, 3, 'Gi0/3', [3001, 3002, 3003]);      // a superseded link only
$pd = $mk($pdo, $Dl, 4, 'Gi0/4', [4001, 4002, 4003]);      // a device-level link
$pm1 = $mk($pdo, $Dm, 1, 'Gi0/1', []);
$pm3 = $mk($pdo, $Dm, 3, 'Gi0/3', []);
edge($pdo, 'physical_link', $pa, $pm1, ['discovered_via' => 'lldp', 'last_seen' => time()]);
edge($pdo, 'physical_link', $pc, $pm3, ['discovered_via' => 'lldp', 'last_seen' => time(), 'superseded_at' => time() - 10]);
edge($pdo, 'device_link', $pd, $Dm, ['discovered_via' => 'lldp', 'last_seen' => time(), 'far_port_reason' => 'port_unmatched']);
API::$items = [];
foreach ([1001 => ['net.if.in[ifHCInOctets.1]', 1000], 1002 => ['net.if.out[ifHCOutOctets.1]', 2000], 1003 => ['net.if.speed[ifHighSpeed.1]', 10000],
		2001 => ['net.if.in[ifHCInOctets.2]', 5], 2002 => ['net.if.out[ifHCOutOctets.2]', 6], 2003 => ['net.if.speed[ifHighSpeed.2]', 10000],
		3001 => ['net.if.in[ifHCInOctets.3]', 5], 3002 => ['net.if.out[ifHCOutOctets.3]', 6], 3003 => ['net.if.speed[ifHighSpeed.3]', 10000],
		4001 => ['net.if.in[ifHCInOctets.4]', 7], 4002 => ['net.if.out[ifHCOutOctets.4]', 8], 4003 => ['net.if.speed[ifHighSpeed.4]', 10000]] as $itemid => [$key, $value]) {
	API::$items[$itemid] = ['key_' => $key, 'lastvalue' => (string) $value, 'lastclock' => (string) time()];
}
API::$item_ids_asked = [];
$by_name = [];
foreach (CTopologyPrototype::getPorts((string) $Dl) as $ports) {
	foreach ($ports as $port) {
		$by_name[$port['port']] = $port;
	}
}
check(isset($by_name['Gi0/1']['load']) && $by_name['Gi0/1']['load']['in'] === 1000.0 && $by_name['Gi0/1']['load']['out'] === 2000.0 && $by_name['Gi0/1']['load']['speed'] === 10000.0,
	'a port of a link has its load fields', $by_name['Gi0/1']['load'] ?? null);
check(isset($by_name['Gi0/4']['load']) && $by_name['Gi0/4']['load']['in'] === 7.0, 'a port of a device-level link has its load fields');
check(!array_key_exists('load', $by_name['Gi0/2']), 'a port without a link has no load field');
check(!array_key_exists('load', $by_name['Gi0/3']), 'a port that has only a superseded link has no load field');
$asked = array_merge(...API::$item_ids_asked);
sort($asked);
check($asked === ['1001', '1002', '1003', '4001', '4002', '4003'], 'the items of the ports of links are the only ones that are read (item.get is not asked for the other ports)', $asked);

// ============================================================================================================
echo "\n=== task 103 (model §4.8, 2.88): the last values of the load in one query per history table ===\n";
$now = time();
$pdo->exec('DELETE FROM history');
$pdo->exec('DELETE FROM history_uint');
$ins = static function (PDO $pdo, string $table, int $itemid, int $clock, $value, int $ns = 0): void {
	$pdo->prepare("INSERT INTO {$table} (itemid, clock, ns, value) VALUES (?, ?, ?, ?)")->execute([$itemid, $clock, $ns, $value]);
};
// item 7001: float, two values in the window (the last one counts); 7002: unsigned, one value; 7003: unsigned, its only value is older than the window (3 x 1m); 7004: unsigned, two values of one second (ns decides)
$ins($pdo, 'history', 7001, $now - 100, 1.5);
$ins($pdo, 'history', 7001, $now - 20, 2.5);
$ins($pdo, 'history_uint', 7002, $now - 30, 42);
$ins($pdo, 'history_uint', 7003, $now - 600, 99);
$ins($pdo, 'history_uint', 7004, $now - 10, 5, 100);
$ins($pdo, 'history_uint', 7004, $now - 10, 6, 900);
$item = static fn (int $id, int $type, array $extra = []): array => $extra + ['itemid' => (string) $id, 'hostid' => '1', 'value_type' => (string) $type, 'type' => '0', 'delay' => '1m', 'master_itemid' => '0'];
$before = (int) ($DB['SELECT_COUNT'] ?? 0);
$last = CTopologyLoad::lastValues([$item(7001, ITEM_VALUE_TYPE_FLOAT), $item(7002, ITEM_VALUE_TYPE_UINT64), $item(7003, ITEM_VALUE_TYPE_UINT64), $item(7004, ITEM_VALUE_TYPE_UINT64), $item(7005, ITEM_VALUE_TYPE_UINT64)], $now);
$queries = (int) ($DB['SELECT_COUNT'] ?? 0) - $before;
check(isset($last['7001']) && $last['7001']['value'] === '2.5' && $last['7001']['clock'] === $now - 20, 'a float item: the last value of its two (history)', $last['7001'] ?? null);
check(isset($last['7002']) && $last['7002']['value'] === '42', 'an unsigned item: its value (history_uint)');
check(!isset($last['7003']), 'an item whose only value is older than the window (three times its 1m interval) has no entry');
check(isset($last['7004']) && $last['7004']['value'] === '6', 'two values of one second: the one with the larger ns');
check(!isset($last['7005']), 'an item with no value at all has no entry');
check($queries === 2, 'one query per history table for all the items: 2 queries for 5 items in two tables', $queries);
check(CTopologyLoad::lastValues([]) === [], 'no item: no query, no value');
// the window: three times the longest interval, at most HISTORY_PERIOD; a flexible interval counts; an interval that can not be known takes the whole period
check(CTopologyLoad::window([$item(1, ITEM_VALUE_TYPE_UINT64, ['delay' => '1m']), $item(2, ITEM_VALUE_TYPE_UINT64, ['delay' => '5m'])]) === 900, 'the window: three times the longest interval (5m: 900 s)');
check(CTopologyLoad::window([$item(1, ITEM_VALUE_TYPE_UINT64, ['delay' => '1m;10m/1-7,00:00-24:00'])]) === 1800, 'a flexible interval counts (10m: 1800 s)');
check(CTopologyLoad::window([$item(1, ITEM_VALUE_TYPE_UINT64, ['delay' => '1d'])]) === 86400, 'the window is at most HISTORY_PERIOD (24h)');
check(CTopologyLoad::window([$item(1, ITEM_VALUE_TYPE_UINT64, ['type' => (string) ITEM_TYPE_TRAPPER, 'delay' => '0'])]) === 86400, 'an item with no known interval (a trapper) takes the whole HISTORY_PERIOD');
// through the port table: an item that the user may not read (item.get does not give it) and an item with no value in the window give no load
reset_topology($pdo);
$Dr = device($pdo, 'Dev R');
$Ds = device($pdo, 'Dev S');
$p1 = node($pdo, 'port', ['if_index' => 1, 'name' => 'Gi0/1', 'pseudo' => false, 'oper_status' => 'up'], $Dr);
give_items($pdo, $p1, [7101, 7102, 7103]);
$p2 = node($pdo, 'port', ['if_index' => 2, 'name' => 'Gi0/2', 'pseudo' => false, 'oper_status' => 'up'], $Dr);
give_items($pdo, $p2, [7201, 7202]);
$p3 = node($pdo, 'port', ['if_index' => 3, 'name' => 'Gi0/3', 'pseudo' => false, 'oper_status' => 'up'], $Dr);
give_items($pdo, $p3, [7301, 7302, 7303]);
$q1 = node($pdo, 'port', ['if_index' => 1, 'name' => 'Gi0/1', 'pseudo' => false, 'oper_status' => 'up'], $Ds);
$q2 = node($pdo, 'port', ['if_index' => 2, 'name' => 'Gi0/2', 'pseudo' => false, 'oper_status' => 'up'], $Ds);
$q3 = node($pdo, 'port', ['if_index' => 3, 'name' => 'Gi0/3', 'pseudo' => false, 'oper_status' => 'up'], $Ds);
foreach ([[$p1, $q1], [$p2, $q2], [$p3, $q3]] as [$x, $y]) {
	edge($pdo, 'physical_link', $x, $y, ['discovered_via' => 'lldp', 'last_seen' => time()]);
}
API::$items = [];
// Gi0/1: three items in two tables with a value; Gi0/2: the items are not readable by the user (item.get does not give them); Gi0/3: items with no value in the window
foreach ([7101 => ['net.if.in[ifHCInOctets.1]', 1000], 7102 => ['net.if.out[ifHCOutOctets.1]', 2000], 7103 => ['net.if.speed[ifHighSpeed.1]', 10000]] as $itemid => [$key, $value]) {
	API::$items[$itemid] = ['key_' => $key, 'lastvalue' => (string) $value, 'lastclock' => (string) $now];
}
foreach ([7301 => 'net.if.in[ifHCInOctets.3]', 7302 => 'net.if.out[ifHCOutOctets.3]', 7303 => 'net.if.speed[ifHighSpeed.3]'] as $itemid => $key) {
	API::$items[$itemid] = ['key_' => $key];      // no last value: no row in the history tables
}
$pdo->exec('DELETE FROM history_uint WHERE itemid > 7100');
$by_name = [];
foreach (CTopologyPrototype::getPorts((string) $Dr) as $ports) {
	foreach ($ports as $port) {
		$by_name[$port['port']] = $port;
	}
}
check($by_name['Gi0/1']['load'] !== null && $by_name['Gi0/1']['load']['in'] === 1000.0 && $by_name['Gi0/1']['load']['out'] === 2000.0 && $by_name['Gi0/1']['load']['speed'] === 10000.0,
	'items with values: the load of the port', $by_name['Gi0/1']['load'] ?? null);
check($by_name['Gi0/2']['load'] === null, 'items that the user may not read: no load');
check($by_name['Gi0/3']['load'] !== null && $by_name['Gi0/3']['load']['in'] === null && $by_name['Gi0/3']['load']['out'] === null && $by_name['Gi0/3']['load']['percent'] === null,
	'items with no value in the window: the items are known, no values, no percent', $by_name['Gi0/3']['load'] ?? null);

// ============================================================================================================
echo "\n=== step 12: the port table groups virtual ports apart (topology-1-model.md §6.6, §11) ===\n";
reset_topology($pdo);
$Dv = device($pdo, 'Dev V');
foreach ([[1, 'Gi0/1', 'physical'], [2, 'Loopback0', 'virtual'], [3, 'mgmt0', 'mgmt'], [4, 'Po1', 'lag']] as [$if, $name, $class]) {
	node($pdo, 'port', ['if_index' => $if, 'name' => $name, 'pseudo' => false, 'oper_status' => 'down', 'if_type' => $class], $Dv);
}
$groups = CTopologyPrototype::getPorts((string) $Dv);
check(array_column($groups['virtual'], 'port') === ['Loopback0'], 'the virtual port is in the Virtual group');
check(array_column($groups['no_neighbor'], 'port') === ['Gi0/1'] && array_column($groups['mgmt'], 'port') === ['mgmt0'] && array_column($groups['lag'], 'port') === ['Po1'],
	'and not under No neighbor, even though it is down; the other groups are as before');

// ============================================================================================================
echo "\n=== step 13: port table groups by the rules of topology-1-model.md §12.5, through /ports (topology.ports.get) ===\n";
reset_topology($pdo);
login();
$D = device($pdo, 'Dev P');
$F = device($pdo, 'Far');
$far1 = port($pdo, $F, 1, 'f1');
$far2 = port($pdo, $F, 2, 'f2');
$far3 = port($pdo, $F, 3, 'f3');
$far4 = port($pdo, $F, 4, 'f4');
$p = static function (int $if, string $name, string $type, array $extra = []) use ($pdo, $D): int {
	return node($pdo, 'port', array_merge(['if_index' => $if, 'name' => $name, 'pseudo' => false, 'oper_status' => 'up', 'admin_status' => 'up', 'if_type' => $type], $extra), $D);
};
$connected = $p(1, 'Gi0/1', 'physical');
edge($pdo, 'physical_link', min($connected, $far1), max($connected, $far1), ['discovered_via' => 'lldp', 'last_seen' => 1]);       // stale (old last_seen): still Connected
$mgmt_linked = $p(2, 'mgmt0', 'mgmt');
edge($pdo, 'physical_link', min($mgmt_linked, $far2), max($mgmt_linked, $far2), ['discovered_via' => 'lldp', 'last_seen' => time()]);
$virtual_linked = $p(3, 'Vlan10', 'virtual');
edge($pdo, 'device_link', $virtual_linked, $F, ['discovered_via' => 'lldp', 'far_port_reason' => 'port_unmatched', 'last_seen' => time()]);
$superseded = $p(4, 'Gi0/4', 'physical');
edge($pdo, 'physical_link', min($superseded, $far3), max($superseded, $far3), ['discovered_via' => 'lldp', 'last_seen' => time(), 'superseded_at' => time()]);
$lag = $p(5, 'Po1', 'lag');
$member = $p(6, 'Gi0/6', 'physical');
$pdo->prepare('UPDATE topo_nodes SET lag_id = ? WHERE id = ?')->execute([$lag, $member]);
$mgmt = $p(7, 'mgmt1', 'mgmt', ['oper_status' => 'down']);
$virtual = $p(8, 'Loopback0', 'virtual');
$macs = $p(9, 'Gi0/9', 'physical', ['learned_macs' => ['00:11:22:33:44:55', '00:11:22:33:44:66']]);
$many = $p(10, 'Gi0/10', 'physical', ['learned_macs' => [], 'learned_mac_count' => 312]);
$up_alone = $p(11, 'Gi0/11', 'physical');
$admin_down = $p(12, 'Gi0/12', 'physical', ['oper_status' => 'down', 'admin_status' => 'down']);

$answer = call(CControllerTopologyPortsGet::class, ['id' => (string) $D]);
$groups = $answer['groups'];
$where = [];
foreach ($groups as $group => $ports) {
	foreach ($ports as $port) {
		$where[$port['port']] = $group;
		check($port['group'] === $group, "{$port['port']}: the port carries its group id ({$group})");
	}
}
echo '  groups: '.json_encode(array_map(static fn (array $ports): array => array_column($ports, 'port'), $groups))."\n";
check(array_keys($groups) === ['connected', 'lag', 'mgmt', 'virtual', 'mac_only', 'no_neighbor'], 'the groups in the order of the rules');
check($where['Gi0/1'] === 'connected', 'rule 1: a port with a link that is not superseded (a stale one counts) is Connected');
check($where['mgmt0'] === 'connected' && $where['Vlan10'] === 'connected', 'a management port with a link and a virtual port with a device-level link are Connected');
check($where['Gi0/4'] === 'no_neighbor', 'a port with a superseded link only is not Connected (No neighbor)');
check($where['Po1'] === 'lag', 'rule 2: Port-channel');
check($where['mgmt1'] === 'mgmt', 'rule 3: Management (down, still Management: the status is a column)');
check($where['Loopback0'] === 'virtual', 'rule 4: Virtual');
check($where['Gi0/9'] === 'mac_only' && $where['Gi0/10'] === 'mac_only', 'rule 5: learned MACs, or learned_mac_count, give MAC addresses only');
check($where['Gi0/11'] === 'no_neighbor' && $where['Gi0/12'] === 'no_neighbor' && $where['Gi0/6'] === 'no_neighbor', 'rule 6: up or down, no neighbor and no MAC: No neighbor (a LAG member by the same rules)');
$by_name = [];
foreach ($groups as $ports) {
	foreach ($ports as $port) {
		$by_name[$port['port']] = $port;
	}
}
check($by_name['Gi0/10']['learned_mac_count'] === 312 && $by_name['Gi0/10']['learned_macs'] === [] && $by_name['Gi0/9']['learned_macs'] === ['00:11:22:33:44:55', '00:11:22:33:44:66'],
	'a port above the MAC limit gives its count (the page shows "<N> MAC addresses"), the other its MACs');
check($by_name['Gi0/6']['lag'] === 'Po1' && $by_name['Gi0/1']['lag'] === null, 'a LAG member shows the name of its LAG');
check($by_name['Gi0/12']['status'] === 'down' && $by_name['Gi0/12']['admin_status'] === 'down' && $by_name['Gi0/11']['status'] === 'up', 'oper_status and admin_status are columns');
check($by_name['Gi0/9']['source'] === 'FDB' && $by_name['Gi0/1']['source'] === 'LLDP', 'source: FDB for MAC addresses only, LLDP for a discovered link');
// task 094 (§12.5 "Links"): the fields of the Links section
check($by_name['Gi0/1']['remote_port'] === 'f1' && $by_name['Gi0/1']['remote_device_id'] === (string) $F && $by_name['Gi0/1']['edge_id'] !== null,
	'a connected port gives its link id, the far port name and the far Device: '.json_encode([$by_name['Gi0/1']['remote_port'], $by_name['Gi0/1']['remote_device_id']]));
check($by_name['Gi0/1']['stale'] === true && $by_name['mgmt0']['stale'] === false && $by_name['Gi0/1']['last_seen'] === 1, 'stale and the time of the last confirmation: the old last_seen is stale, the new one is not');
check($by_name['Vlan10']['remote_port'] === null && $by_name['Vlan10']['remote_device_id'] === (string) $F && $by_name['Vlan10']['edge_id'] !== null, 'a device-level link: no far port, the far Device and the link id: '.json_encode([$by_name['Vlan10']['remote_port'], $by_name['Vlan10']['remote_device_id'], $by_name['Vlan10']['edge_id'], (string) $F]));
check($by_name['Gi0/11']['edge_id'] === null && $by_name['Gi0/11']['remote_port'] === null && !array_key_exists('load', $by_name['Gi0/11']), 'a port without a link has no link fields and no load field');
check($by_name['Gi0/6']['lag_id'] === (string) $lag && $by_name['Gi0/1']['lag_id'] === null, 'the LAG id of a member port');

// no group without ports
reset_topology($pdo);
$D2 = device($pdo, 'Dev Q');
port($pdo, $D2, 1, 'Gi0/1');
$answer = call(CControllerTopologyPortsGet::class, ['id' => (string) $D2]);
check(array_keys($answer['groups']) === ['no_neighbor'], 'an empty group is not given: only No neighbor here');

// ============================================================================================================
echo "\n=== step 14: order in a group (topology-1-model.md §12.5): up first, then the others; natural order of the name ===\n";
reset_topology($pdo);
login();
$D3 = device($pdo, 'Dev O');
foreach ([[1, '1/1/10', 'down'], [2, '1/2/1', 'up'], [3, '1/1/2', 'down'], [4, '1/1/10', 'up'], [5, '10', 'down'], [6, '2', 'down'], [7, '1/1/2', 'up'], [8, 'lag16', 'down'], [9, 'lag7', 'down'], [10, '1/1/3', 'lowerLayerDown']] as [$if, $name, $status]) {
	node($pdo, 'port', ['if_index' => $if, 'name' => $name, 'pseudo' => false, 'oper_status' => $status, 'if_type' => 'physical'], $D3);
}
$order = array_map(static fn (array $port): string => $port['port'].'/'.$port['status'], call(CControllerTopologyPortsGet::class, ['id' => (string) $D3])['groups']['no_neighbor']);
echo '  order: '.implode(', ', $order)."\n";
check(array_slice($order, 0, 3) === ['1/1/2/up', '1/1/10/up', '1/2/1/up'], 'up ports first, in natural order (1/1/2, 1/1/10, 1/2/1)');
check(array_slice($order, 3) === ['1/1/2/down', '1/1/3/lowerLayerDown', '1/1/10/down', '2/down', '10/down', 'lag7/down', 'lag16/down'],
	'then the others (down or any other status), in natural order: 1/1/2 before 1/1/10, 2 before 10, lag7 before lag16');

echo "\nAll topology model tests passed.\n";
