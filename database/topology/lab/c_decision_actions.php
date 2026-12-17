#!/usr/bin/env php
<?php
declare(strict_types=1);
/**
 * server/011 part 4 (operator decisions): apply operator actions to the topology of the zabbix database through CTopologyPrototype, as the topology page does.
 * Usage: php c_decision_actions.php <PDO DSN> <db user> <actions.json>
 * actions.json: a list of {"op": "merge", "keep": id, "remove": id} | {"op": "dismiss", "a": id, "b": id} | {"op": "promote", "device": id, "type": "host", "target": hostid}
 *   | {"op": "acceptchassis", "device": id} | {"op": "linkports", "src": portid, "dst": portid} | {"op": "linkporttodevice", "port": id, "device": id}
 *   | {"op": "keepmanual", "edge": id, "device": id} | {"op": "acceptdiscovery", "edges": [ids]} | {"op": "removelink", "edge": id} | {"op": "revokedismissal", "a": id, "b": id}
 * Prints one JSON line per action with the result.
 */
$args = array_slice($argv, 1);
if (count($args) < 3) {
	fwrite(STDERR, "Usage: {$argv[0]} <PDO DSN> <db user> <actions.json>\n");
	exit(2);
}
[$dsn, $user, $file] = $args;
if (!preg_match('/dbname=([A-Za-z0-9_]+)/', $dsn, $m) || $m[1] !== 'zabbix') {
	fwrite(STDERR, "only the zabbix database\n");
	exit(2);
}
$ui = realpath(__DIR__.'/../../../ui');
chdir($ui);
set_include_path($ui);
require_once 'include/classes/core/CAutoloader.php';

class API {
	public static array $visible = [];
	public static array $visible_proxies = [];
	public static function Trigger() {
		return new class { public function get($options) { return []; } };
	}
	public static function Proxy() {
		return new class { public function get($options) { return array_map(static fn ($id): array => ['proxyid' => (string) $id], API::$visible_proxies); } };
	}
	public static function Host() {
		return new class { public function get($options) { return array_map(static fn ($id): array => ['hostid' => (string) $id], API::$visible); } };
	}
}
foreach (['debug', 'gettextwrapper', 'defines', 'func', 'html', 'perm', 'users', 'validate', 'locales', 'db'] as $f) {
	require_once "include/{$f}.inc.php";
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
$password = getenv('ZBX_DB_PASSWORD') ?: '';
$DB = ['TYPE' => ZBX_DB_MYSQL, 'SERVER' => 'localhost', 'PORT' => '0', 'DATABASE' => 'zabbix', 'USER' => $user,
	'PASSWORD' => $password, 'SCHEMA' => '', 'ENCRYPTION' => false, 'TRANSACTIONS' => 0,
	'TRANSACTION_NO_FAILED_SQLS' => true, 'SELECT_COUNT' => 0, 'EXECUTE_COUNT' => 0];
$backend = new MysqlDbBackend();
$DB['DB'] = $backend->connect($DB['SERVER'], $DB['PORT'], $DB['USER'], $DB['PASSWORD'], $DB['DATABASE'], $DB['SCHEMA']);
if ($backend->getError()) {
	fwrite(STDERR, 'cannot connect: '.$backend->getError()."\n");
	exit(2);
}
$backend->init();
// task 217 (test_d111.py): the user type of the caller can be given, and the request of acceptDiscovery can be left as it is written
CWebUser::$data = ['userid' => '1', 'username' => 'Admin', 'type' => (int) (getenv('TOPOLOGY_ACTIONS_USER_TYPE') ?: USER_TYPE_SUPER_ADMIN), 'roleid' => '3'];
$pdo = new PDO($dsn, $user, $password, [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
API::$visible = array_map('intval', $pdo->query('SELECT hostid FROM hosts')->fetchAll(PDO::FETCH_COLUMN));
API::$visible_proxies = array_map('intval', $pdo->query('SELECT proxyid FROM proxy')->fetchAll(PDO::FETCH_COLUMN));

foreach (json_decode((string) file_get_contents($file), true, 512, JSON_THROW_ON_ERROR) as $a) {
	try {
		CTopologyRunRow::guard(static function () use ($a, $pdo, &$r): void {
		switch ($a['op']) {
			case 'merge': $r = CTopologyPrototype::mergeDevices((string) $a['keep'], (string) $a['remove'], 'Admin'); break;
			case 'dismiss': $r = CTopologyPrototype::dismissDuplicate((string) $a['a'], (string) $a['b'], 'Admin'); break;
			case 'promote': $r = CTopologyPrototype::promote((string) $a['device'], (string) $a['type'], (string) $a['target']); break;
			case 'acceptchassis': $r = CTopologyPrototype::acceptChassis((string) $a['device'], 'Admin'); break;
			case 'linkports': $r = CTopologyPrototype::linkPorts((string) $a['src'], (string) $a['dst'], '1'); break;
			case 'linkporttodevice': $r = CTopologyPrototype::linkPortToDevice((string) $a['port'], (string) $a['device'], '1'); break;
			case 'keepmanual': $r = CTopologyPrototype::keepManual((string) $a['edge'], (string) $a['device'], 'Admin'); break;
			case 'acceptdiscovery': $r = CTopologyPrototype::acceptDiscovery(array_map('strval', $a['edges'])); break;
			case 'removelink': $r = CTopologyPrototype::removeLink((string) $a['edge']); break;
			case 'revokedismissal': $r = CTopologyPrototype::revokeDismissal((string) $a['a'], (string) $a['b']); break;
			default: throw new RuntimeException('unknown op '.$a['op']);
		}
		});
		if ($a['op'] === 'acceptdiscovery' && !getenv('TOPOLOGY_ACTIONS_KEEP_REQUEST')) {
			// the request for a run that the action makes is not wanted here: both runs are made by the comparison
			// (after the guard: it holds the run row, and this is another connection)
			$pdo->exec("UPDATE topo_run SET status = 'done', requested_at = 0 WHERE id = 1");
		}
		echo json_encode(['op' => $a['op'], 'ok' => true, 'result' => $r ?? null], JSON_UNESCAPED_SLASHES), "\n";
	}
	catch (Throwable $e) {
		echo json_encode(['op' => $a['op'], 'ok' => false, 'error' => $e->getMessage()], JSON_UNESCAPED_SLASHES), "\n";
	}
}
