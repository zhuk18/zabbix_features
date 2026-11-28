<?php
// task 143 part 4: calls one write function of CTopologyPrototype as a given user (no session) and prints the result as JSON. Reads the database settings of the frontend; prints no secret.
declare(strict_types=1);
$request = json_decode($argv[1], true);
$ui = realpath(__DIR__.'/../../../../ui');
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
	'api', 'api/services', 'api/helpers', 'api/item_types', 'api/managers', 'api/clients', 'api/wrappers', 'core', 'data', 'mvc', 'db', 'debug', 'validators', 'validators/schema', 'validators/string', 'validators/object',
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
CWebUser::$data = ['userid' => $request['user']['userid'], 'username' => $request['user']['username'], 'type' => $request['user']['type']];
try {
	$result = CTopologyPrototype::{$request['fn']}(...$request['args']);
	echo json_encode(['ok' => true, 'result' => $result]), "\n";
}
catch (Throwable $e) {
	echo json_encode(['ok' => false, 'error' => substr($e->getMessage(), 0, 200)]), "\n";
}
