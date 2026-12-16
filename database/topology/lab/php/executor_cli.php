<?php
// D109 (task 215): a frozen tool of the PHP-run era. It runs the PHP executor of the frontend (CTopologyCliExecutor::run). It stays as the record of how it was checked; it is not run any more and it is not changed (README rule 8).
// Task 169: one run through the executor of the frontend (CTopologyCliExecutor::run), for the lab checks (D23 item 3: no check starts ingest.php by itself).
//   php executor_cli.php run [host ...]     a full run, or a run scoped to hosts (the ad-hoc scoping of the lab and the tests)
// Prints one JSON line: {ok, code, seconds}.
declare(strict_types=1);
$ui = dirname(__DIR__, 4).'/ui';      // the repository root from this file's place (task 187), not a path of one machine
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
$loader->addNamespace('', ["{$ui}/app/controllers"]);
$loader->register();
require 'conf/zabbix.conf.php';
global $DB;
$DB['DB'] = null;
$backend = new MysqlDbBackend();
$DB['TRANSACTIONS'] = 0; $DB['TRANSACTION_NO_FAILED_SQLS'] = true; $DB['SELECT_COUNT'] = 0; $DB['EXECUTE_COUNT'] = 0;
$DB['TYPE'] = ZBX_DB_MYSQL;
$DB['DB'] = $backend->connect($DB['SERVER'], $DB['PORT'], $DB['USER'], $DB['PASSWORD'], $DB['DATABASE'], $DB['SCHEMA']);
$backend->init();
$result = (new CTopologyCliExecutor())->run(array_slice($argv, 2));
echo json_encode(['ok' => $result['ok'], 'code' => $result['code'], 'seconds' => $result['seconds']]), "\n";
exit($result['ok'] ? 0 : 1);
