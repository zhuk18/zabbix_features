#!/usr/bin/env php
<?php
declare(strict_types=1);

/**
 * test_decision_key_rule.php — task 169 part 3 (D53 item 1; model §6.7.8 "Effect in each run"): the rule that finds the Devices of the key of a decision record exists twice: in the run
 * (`IngestDecisions::devicesOf`, on the connection of the run) and in the frontend (`CTopologyGets::devicesOfKeys`, for `topologydecision.get`, on the database layer of the frontend). Both are run here on the
 * same fixtures in one throwaway database and the Devices that each key finds are compared. Keys: chassis keys, a merge class of three, `port:` keys that find one Device, none and two, a `manual:` key,
 * a replaced key. A third place that resolves keys: none known (the page's `CTopologyPrototype` finds a Device by its id; `normalization_upgrade.php` and `decisions_upgrade.php` convert keys, they do not
 * resolve them to Devices).
 *
 * Usage: test_decision_key_rule.php <PDO DSN> <database user> [password]
 * Expects a THROWAWAY database. Never point it at a real Zabbix database.
 */

$args = array_slice($argv, 1);
if (count($args) < 2 || count($args) > 3) {
	fwrite(STDERR, "Usage: {$argv[0]} <PDO DSN> <database user> [password]\n");
	exit(1);
}
$pdo = new PDO($args[0], $args[1], $args[2] ?? '', [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
$pdo->exec('SET FOREIGN_KEY_CHECKS = 0');
foreach (['topo_decision', 'topo_identity_keys', 'topo_observations', 'topo_edges', 'topo_nodes', 'topo_lld_row', 'topology_prototype', 'topo_lld_snapshot', 'items', 'proxy', 'hosts'] as $table) {
	$pdo->exec("DROP TABLE IF EXISTS {$table}");
}
$pdo->exec('SET FOREIGN_KEY_CHECKS = 1');
$pdo->exec('CREATE TABLE hosts (hostid BIGINT UNSIGNED PRIMARY KEY, host VARCHAR(128) NOT NULL DEFAULT \'\')');
$pdo->exec('CREATE TABLE proxy (proxyid BIGINT UNSIGNED PRIMARY KEY)');
$pdo->exec('CREATE TABLE items (itemid BIGINT UNSIGNED PRIMARY KEY)');
require_once __DIR__.'/standin_rows.inc.php';
standin_create_row_tables($pdo);      // task 214 part 6: topo_lld_row next to the stand-in tables (topo_observations refers to it)
$pdo->exec(file_get_contents(__DIR__.'/../mysql_schema.sql'));

// the frontend side: its database layer, connected to the same throwaway database
$ui = realpath(__DIR__.'/../../../ui');
chdir($ui);
set_include_path($ui);
require_once 'include/defines.inc.php';
$_SERVER['REMOTE_ADDR'] = '127.0.0.1';
require_once 'include/classes/core/CAutoloader.php';
foreach (['debug', 'gettextwrapper', 'defines', 'func', 'html', 'perm', 'users', 'validate', 'locales', 'db'] as $file) {
	require_once "include/{$file}.inc.php";
}
$loader = new CAutoloader();
$loader->addNamespace('', array_map(static fn (string $path): string => "{$ui}/include/classes/{$path}", [
	'api', 'api/services', 'api/helpers', 'api/item_types', 'api/managers', 'api/clients', 'api/wrappers', 'core', 'data', 'mvc', 'db', 'debug', 'validators', 'validators/schema', 'validators/string',
	'helpers', 'json', 'routing', 'controllers', 'user', 'topology', 'parsers', 'parsers/results', 'regexp', 'macros', 'items', 'triggers'
]));
$loader->register();
preg_match('/dbname=([^;]+)/', $args[0], $m);
preg_match('/host=([^;]+)/', $args[0], $h);
global $DB;
$DB['DB'] = null;
$backend = new MysqlDbBackend();
$DB['TRANSACTIONS'] = 0; $DB['TRANSACTION_NO_FAILED_SQLS'] = true; $DB['SELECT_COUNT'] = 0; $DB['EXECUTE_COUNT'] = 0;
$DB['TYPE'] = ZBX_DB_MYSQL;
$DB['DB'] = $backend->connect($h[1] ?? 'localhost', 0, $args[1], $args[2] ?? '', $m[1], null);
$backend->init();

// the run's side
require_once __DIR__.'/../topology_contradiction.inc.php';
require_once __DIR__.'/../topology_json.inc.php';
require_once __DIR__.'/ingest/TopologyNormalize.php';
require_once __DIR__.'/ingest/IngestRun.php';
require_once __DIR__.'/ingest/IngestData.php';
require_once __DIR__.'/ingest/IngestKeys.php';
require_once __DIR__.'/ingest/IngestStore.php';
require_once __DIR__.'/ingest/IngestDecisions.php';
require_once __DIR__.'/ingest/IngestIdentify.php';
require_once __DIR__.'/ingest/IngestFarPort.php';
require_once __DIR__.'/ingest/IngestLinks.php';

$checks = 0;
$failures = 0;
function check(bool $ok, string $what, $detail = null): void {
	global $checks, $failures;
	$checks++;
	$failures += $ok ? 0 : 1;
	echo ($ok ? '  ok: ' : '  FAIL: ').$what.(!$ok && $detail !== null ? "\n        ".json_encode($detail) : '')."\n";
}

const NOW = 1_800_000_000;
function device(PDO $pdo, array $attrs, array $keys = [], ?int $represented_by = null): int {
	$pdo->prepare("INSERT INTO topo_nodes (type, attrs, represented_by_node_id, created_at, updated_at) VALUES ('device', ?, ?, ?, ?)")->execute([json_encode($attrs), $represented_by, NOW, NOW]);
	$id = (int) $pdo->lastInsertId();
	foreach ($keys as [$key, $kind, $replaced]) {
		$pdo->prepare('INSERT INTO topo_identity_keys (device_id, `key`, kind, first_seen, replaced) VALUES (?, ?, ?, ?, ?)')->execute([$id, $key, $kind, NOW, $replaced]);
	}

	return $id;
}

// --- the fixtures ---
$k = ['a' => 'chassis:mac:aa:bb:cc:00:00:01', 'b' => 'chassis:mac:aa:bb:cc:00:00:02', 'c' => 'chassis:mac:aa:bb:cc:00:00:03', 'old' => 'chassis:mac:aa:bb:cc:00:00:04', 'single' => 'chassis:mac:aa:bb:cc:00:00:05',
	'manual' => 'manual:fixture-0000-4000-8000-000000000001'];
$d = [];
$d['a'] = device($pdo, ['sysname' => 'da'], [[$k['a'], 'chassis', 0]]);
$d['b'] = device($pdo, ['sysname' => 'db'], [[$k['b'], 'chassis', 0]]);
$d['c'] = device($pdo, ['sysname' => 'dc'], [[$k['c'], 'chassis', 0]]);
$d['old'] = device($pdo, ['sysname' => 'dold'], [[$k['old'], 'chassis', 1], ['chassis:mac:aa:bb:cc:00:00:44', 'chassis', 0]]);      // the key k['old'] is a replaced chassis
$d['single'] = device($pdo, ['sysname' => 'dsingle'], [[$k['single'], 'chassis', 0]]);
$d['manual'] = device($pdo, ['sysname' => 'dmanual', 'source' => 'manual'], [[$k['manual'], 'manual', 0]]);
// a reporter: the host, its host node, its Device (with a key), its Port
$pdo->exec("INSERT INTO hosts (hostid, host) VALUES (101, 'reporter')");
$pdo->exec("INSERT INTO topo_nodes (type, host_ref, attrs, created_at, updated_at) VALUES ('host', 101, '{}', ".NOW.', '.NOW.')');
$host_node = (int) $pdo->lastInsertId();
$reporter = device($pdo, ['sysname' => 'reporter'], [['chassis:mac:aa:bb:cc:00:00:99', 'chassis', 0]], $host_node);
$pdo->prepare("INSERT INTO topo_nodes (type, device_id, attrs, created_at, updated_at) VALUES ('port', ?, ?, ?, ?)")->execute([$reporter, json_encode(['name' => 'Gi0/1', 'if_index' => 1]), NOW, NOW]);
$port1 = (int) $pdo->lastInsertId();
// keyless Devices made at the reporter Port: one with the name `x1`, two with the name `x2`
$d['x1'] = device($pdo, ['sysname' => 'x1', 'scope_ports' => [$port1]]);
$d['x2a'] = device($pdo, ['sysname' => 'x2', 'scope_ports' => [$port1]]);
$d['x2b'] = device($pdo, ['sysname' => 'x2', 'scope_ports' => [$port1]]);
$port_key = fn (string $name): string => 'port:101:'.CTopologyAddress::nameKey('Gi0/1').':'.CTopologyAddress::nameKey($name);
$keys = ['chassis one' => $k['single'], 'class a' => $k['a'], 'class b' => $k['b'], 'class c' => $k['c'], 'replaced' => $k['old'], 'manual' => $k['manual'],
	'port one' => $port_key('x1'), 'port two' => $port_key('x2'), 'port none' => $port_key('nobody'), 'chassis none' => 'chassis:mac:aa:bb:cc:00:00:77'];
// the records: a merge class of three (a = b, b = c), one record for each other key
$records = [['merge', $k['a'], $k['b']], ['merge', $k['b'], $k['c']]];
foreach (['chassis one', 'replaced', 'manual', 'port one', 'port two', 'port none', 'chassis none'] as $name) {
	$records[] = ['merge', $keys[$name], $keys[$name]];
}
foreach ($records as [$kind, $key_a, $key_b]) {
	$pdo->prepare('INSERT INTO topo_decision (kind, key_a, key_b, created_at) VALUES (?, ?, ?, ?)')->execute([$kind, $key_a, $key_b, NOW]);
}

// --- the run's rule ---
$run = new IngestRun($pdo, NOW, '`key`');
$run->insert_node = $pdo->prepare('INSERT INTO topo_nodes (type, attrs, created_at, updated_at) VALUES (?, ?, ?, ?)');
$run->data = new IngestData($run);
$run->keys = new IngestKeys($run);
$run->store = new IngestStore($run);
$run->identify = new IngestIdentify($run);
$run->farport = new IngestFarPort($run);
$run->links = new IngestLinks($run);
$run->decisions = new IngestDecisions($run);
$run->summary = ['devices_created' => 0, 'devices_updated' => 0, 'ports_created' => 0, 'links_created' => 0, 'identity_keys_shared' => ['count' => 0, 'list' => []]];
$GLOBALS['current_run'] = $run;
$run->decisions->load();
$of_run = [];
foreach ($keys as $name => $key) {
	$of_run[$name] = array_map('intval', $run->decisions->devicesOf($key));
	sort($of_run[$name]);
}

// --- the frontend's rule ---
$rows = [];
$result = DBselect('SELECT decisionid,kind,key_a,key_b,hostid,proxyid,keys_b,created_at,created_by FROM topo_decision ORDER BY decisionid');
while ($row = DBfetch($result, false)) {
	$rows[(string) $row['decisionid']] = $row;
}
$found = CTopologyGets::devicesOfKeys($rows);
$of_frontend = [];
foreach ($keys as $name => $key) {
	$of_frontend[$name] = array_map('intval', array_keys($found[$key] ?? []));
	sort($of_frontend[$name]);
}

echo "=== the Devices that each key finds: the run and the frontend ===\n";
foreach ($keys as $name => $key) {
	check($of_run[$name] === $of_frontend[$name], "{$name}: the run finds [".implode(',', $of_run[$name])."], the frontend finds [".implode(',', $of_frontend[$name])."]", [$of_run[$name], $of_frontend[$name]]);
}
echo "\n=== the fixtures say what each rule must find (so that the comparison is not two empty answers) ===\n";
$expected = ['chassis one' => [$d['single']], 'class a' => [$d['a'], $d['b'], $d['c']], 'class b' => [$d['a'], $d['b'], $d['c']], 'class c' => [$d['a'], $d['b'], $d['c']], 'replaced' => [],
	'manual' => [$d['manual']], 'port one' => [$d['x1']], 'port two' => [$d['x2a'], $d['x2b']], 'port none' => [], 'chassis none' => []];
foreach ($expected as $name => $ids) {
	sort($ids);
	check($of_run[$name] === $ids, "{$name}: the run finds what the model says [".implode(',', $ids).']', $of_run[$name]);
}

echo "\n{$checks} checks, {$failures} failures\n";
exit($failures ? 1 : 0);
