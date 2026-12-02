<?php
/**
 * Task 157 part 1 (D43): the run connects as the frontend does. Without a database: the settings of `zabbix.conf.php` (TLS, the PostgreSQL schema, the server and the port) reach the connection;
 * the override of `--pdo-dsn` / `--pdo-user` / `--pdo-password` changes only the server, the port, the database, the user and the password; a database type other than MySQL is refused with a message;
 * the placeholders of a statement are replaced as PDO with emulated prepares does (every value a string literal, NULL, a `?` in a quoted text is no placeholder, a count that does not fit is an error).
 * Usage: test_ingest_connection.php
 */
$ui = realpath(__DIR__.'/../../../ui');
chdir($ui);
require_once __DIR__.'/ingest/IngestProfile.php';
require_once __DIR__.'/ingest/IngestDb.php';
IngestDb::load($ui);

$failures = 0;
function check(bool $ok, string $what, $detail = null): void {
	global $failures;
	$failures += $ok ? 0 : 1;
	echo ($ok ? '  ok: ' : '  FAIL: ').$what.(!$ok && $detail !== null ? "\n        ".(is_string($detail) ? $detail : json_encode($detail)) : '')."\n";
}

$file = tempnam(sys_get_temp_dir(), 'zbxconf');
$write = static function (array $db) use ($file): void {
	$lines = ["<?php", '$DB[\'TYPE\'] = '.var_export($db['TYPE'], true).';'];
	foreach ($db as $key => $value) {
		$lines[] = '$DB['.var_export($key, true).'] = '.var_export($value, true).';';
	}
	$lines[] = '$ZBX_SERVER_NAME = \'\';';
	$lines[] = '$IMAGE_FORMAT_DEFAULT = IMAGE_FORMAT_PNG;';
	file_put_contents($file, implode("\n", $lines)."\n");
};
$base = ['TYPE' => 'MYSQL', 'SERVER' => 'db.example', 'PORT' => '3307', 'DATABASE' => 'zbx', 'USER' => 'zbxuser', 'PASSWORD' => 'secret', 'SCHEMA' => '', 'ENCRYPTION' => false,
	'KEY_FILE' => '', 'CERT_FILE' => '', 'CA_FILE' => '', 'VERIFY_HOST' => true, 'CIPHER_LIST' => '', 'VAULT' => '', 'VAULT_URL' => '', 'VAULT_PREFIX' => '', 'VAULT_DB_PATH' => '',
	'VAULT_TOKEN' => '', 'VAULT_APP_ROLE_ID' => '', 'VAULT_APP_SECRET_ID' => '', 'VAULT_CERT_FILE' => '', 'VAULT_KEY_FILE' => '', 'VAULT_CACHE' => true, 'DOUBLE_IEEE754' => true];

echo "=== the settings of the frontend ===\n";
$write($base);
$s = IngestDb::settings($file);
check($s['SERVER'] === 'db.example' && $s['PORT'] === '3307' && $s['DATABASE'] === 'zbx' && $s['USER'] === 'zbxuser' && $s['PASSWORD'] === 'secret' && $s['ENCRYPTION'] === false, 'the server, the port, the database and the login of zabbix.conf.php', $s);

$tls = ['ENCRYPTION' => true, 'KEY_FILE' => '/etc/zbx/key.pem', 'CERT_FILE' => '/etc/zbx/cert.pem', 'CA_FILE' => '/etc/zbx/ca.pem', 'VERIFY_HOST' => false, 'CIPHER_LIST' => 'ECDHE-RSA-AES256-GCM-SHA384', 'SCHEMA' => 'zbx_schema'] + $base;
$write($tls);
$s = IngestDb::settings($file);
check($s['ENCRYPTION'] === true && $s['KEY_FILE'] === '/etc/zbx/key.pem' && $s['CERT_FILE'] === '/etc/zbx/cert.pem' && $s['CA_FILE'] === '/etc/zbx/ca.pem' && $s['VERIFY_HOST'] === false
	&& $s['CIPHER_LIST'] === 'ECDHE-RSA-AES256-GCM-SHA384', 'TLS: the files, the host check and the cipher list reach the settings (DBconnect gives them to the backend)', $s);
check($s['SCHEMA'] === 'zbx_schema', 'the schema of PostgreSQL reaches the settings', $s['SCHEMA']);

echo "\n=== the override of --pdo-dsn, --pdo-user, --pdo-password ===\n";
check(IngestDb::overrideFrom(null, null, '') === [], 'no DSN and no user: no override');
$o = IngestDb::overrideFrom('mysql:host=db1;port=3308;dbname=topo_t_x;charset=utf8mb4', 'tester', 'pw');
$s = IngestDb::settings($file, $o);
check($s['SERVER'] === 'db1' && $s['PORT'] === '3308' && $s['DATABASE'] === 'topo_t_x' && $s['USER'] === 'tester' && $s['PASSWORD'] === 'pw' && $s['ENCRYPTION'] === false && $s['SCHEMA'] === 'zbx_schema',
	'the DSN and the user replace the server, port, database, login (no TLS for a test database); what the file says besides stays', $s);
$o = IngestDb::overrideFrom('mysql:unix_socket=/run/mysqld/test.sock;dbname=zabbix', 'zabbix', '');
check($o['SERVER'] === 'localhost' && $o['DATABASE'] === 'zabbix' && ini_get('mysqli.default_socket') === '/run/mysqld/test.sock', 'a DSN with a socket: localhost and the default socket of mysqli', $o);
$write(['VAULT' => 'HashiCorp', 'VAULT_URL' => 'http://127.0.0.1:1', 'VAULT_DB_PATH' => 'secret/zabbix', 'VAULT_TOKEN' => 'x'] + $base);
$threw = null;
try {
	IngestDb::settings($file, IngestDb::overrideFrom('mysql:host=db1;dbname=t', 'u', 'p'));
}
catch (Throwable $e) {
	$threw = $e->getMessage();
}
check($threw === null, 'with an override the run does not ask Vault for a login (a test database has its own)', $threw);

echo "\n=== another database type ===\n";
$threw = null;
try {
	IngestDb::connect(['TYPE' => 'POSTGRESQL'] + $base);
}
catch (IngestDbException $e) {
	$threw = $e->getMessage();
}
check($threw !== null && str_contains($threw, 'MySQL and MariaDB'), 'PostgreSQL is refused with a message (the prototype of the run is for MySQL and MariaDB)', $threw);

echo "\n=== the placeholders ===\n";
$stub = new class extends IngestDb {
	public function escape(string $value): string {
		return "'".addslashes($value)."'";
	}
};
$bind = static fn (string $sql, array $params): string => $stub->prepare($sql)->bind($sql, $params);
check($bind('SELECT 1 FROM t WHERE a = ? AND b = ?', [5, 'x']) === "SELECT 1 FROM t WHERE a = '5' AND b = 'x'", 'a number is a string literal, as PDO with emulated prepares binds it');
check($bind('UPDATE t SET a = ?, b = ?, c = ?', [null, true, false]) === "UPDATE t SET a = NULL, b = '1', c = ''", 'NULL is NULL; true is 1 and false is the empty string (PDO)');
check($bind("SELECT '?' AS q, \"?\" AS r, `?` FROM t WHERE a = ?", ['z']) === "SELECT '?' AS q, \"?\" AS r, `?` FROM t WHERE a = 'z'", 'a `?` inside a quoted text or an identifier is no placeholder');
check($bind('SELECT ?', ["it's \"x\" \\ end"]) === "SELECT 'it\\'s \\\"x\\\" \\\\ end'", 'a value is escaped by the escape function of the layer');
foreach ([['SELECT ?, ?', [1]], ['SELECT ?', [1, 2]]] as [$sql, $params]) {
	$threw = null;
	try {
		$bind($sql, $params);
	}
	catch (IngestDbException $e) {
		$threw = $e->getMessage();
	}
	check($threw !== null, 'a count of values that does not fit the placeholders is an error: '.$sql.' with '.count($params), $threw);
}
echo "\n=== no ctype (task 157 part 2) ===\n";
$sources = array_merge([__DIR__.'/ingest.php'], glob(__DIR__.'/ingest/*.php'), glob(__DIR__.'/../topology_*.inc.php'), [$ui.'/include/classes/topology/CTopologyRunSummary.php', $ui.'/include/classes/topology/CTopologyDecisionRules.php', $ui.'/include/classes/topology/CTopologyAddress.php']);
$uses = [];
foreach ($sources as $source) {
	foreach (file($source) as $n => $line) {
		if (preg_match('/\bctype_[a-z]+\s*\(/', $line) === 1 && !preg_match('~^\s*(//|\*|/\*)~', $line)) {
			$uses[] = basename($source).':'.($n + 1);
		}
	}
}
check($uses === [], 'no file of the run (and the three classes it loads from the frontend) calls a ctype function (the web image has no ctype)', $uses);
mt_srand(11);
$alphabet = ['0', '1', '9', 'a', ' ', "\n", '-', '.', "\0", "\xD9\xA3"];
$bad = 0;
for ($i = 0; $i < 200000; $i++) {
	$text = '';
	for ($j = mt_rand(0, 5); $j > 0; $j--) {
		$text .= $alphabet[mt_rand(0, count($alphabet) - 1)];
	}
	$bad += ctype_digit($text) === (preg_match('/^[0-9]+$/D', $text) === 1) ? 0 : 1;
}
check($bad === 0, 'the regular expression of ifType() gives what ctype_digit() gave for 200 000 random texts (digits, space, a new line, NUL, a minus, a dot, a non-ASCII digit)', $bad);
unlink($file);
echo $failures ? "\nFAILED: {$failures}\n" : "\nOK: all checks passed\n";
exit($failures ? 1 : 0);
