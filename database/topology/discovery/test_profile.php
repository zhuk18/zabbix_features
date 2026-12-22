#!/usr/bin/env php
<?php


/**
 * test_profile.php — task 146 part 1: `ingest.php --profile <file>` measures a run (the time of the statements per stage and step, per call site) and changes nothing else: the stored topology and
 * the run summary (without `stats`) are the same as without the option; no file is written without it; the file is valid and its numbers add up (the four shares make the wall time; every
 * statement is in one step and one call site; the run touches all five stages). Timing only (D24): no rule changes.
 *
 * Usage: test_profile.php <PDO DSN> <database user> [password]
 * Expects a THROWAWAY database (see test_old_snapshot.php).
 */
function fail_test(string $message): void {
	fwrite(STDERR, "FAIL: {$message}\n");
	exit(1);
}

function check(bool $condition, string $description, $detail = null): void {
	if (!$condition) {
		fail_test($description.($detail !== null ? " ".json_encode($detail) : ""));
	}
	echo "  ok: {$description}\n";
}

require_once __DIR__.'/../topology_json.inc.php';

$args = array_slice($argv, 1);
if (count($args) < 2 || count($args) > 3) {
	fwrite(STDERR, "Usage: {$argv[0]} <PDO DSN> <database user> [password]\n");
	exit(1);
}
[$dsn, $user] = $args;
$password = $args[2] ?? '';

$pdo = new PDO($dsn, $user, $password, [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
$pdo->exec('SET FOREIGN_KEY_CHECKS = 0');
foreach (['topo_identity_keys', 'topo_observations', 'topo_edges', 'topo_nodes', 'topo_lld_row', 'topology_prototype', 'topo_lld_snapshot', 'host_inventory', 'interface',
		'items', 'proxy', 'hosts', 'globalmacro'] as $table) {
	$pdo->exec("DROP TABLE IF EXISTS {$table}");
}
$pdo->exec('SET FOREIGN_KEY_CHECKS = 1');
$pdo->exec("CREATE TABLE hosts (hostid BIGINT UNSIGNED PRIMARY KEY, host VARCHAR(128) NOT NULL, name VARCHAR(128) NOT NULL DEFAULT '', status INT NOT NULL DEFAULT 0)");
$pdo->exec('CREATE TABLE proxy (proxyid BIGINT UNSIGNED PRIMARY KEY)');
$pdo->exec('CREATE TABLE globalmacro (globalmacroid BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT, macro VARCHAR(255) NOT NULL, value VARCHAR(2048) NOT NULL DEFAULT \'\')');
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

function run_ingest(string $dsn, string $user, string $password, array $extra = [], array $options = [], array $env = []): array {
	$cmd = [PHP_BINARY, __DIR__.'/ingest.php', '--pdo-dsn', $dsn, '--pdo-user', $user, '--pdo-password', $password];
	foreach ($options as $name => $value) {
		array_push($cmd, '--'.$name, $value);
	}
	foreach ($extra as $host) {
		array_push($cmd, '--zabbix-host', $host);
	}
	// A private temp dir keeps the run lock and status file away from any real ingest's.
	$tmp = sys_get_temp_dir().'/topology-snapshot-ingest-test';
	@mkdir($tmp);
	$process = proc_open($cmd, [1 => ['pipe', 'w'], 2 => ['pipe', 'w']], $pipes, null, ['TMPDIR' => $tmp] + $env);
	$stdout = stream_get_contents($pipes[1]);
	$stderr = stream_get_contents($pipes[2]);
	fclose($pipes[1]);
	fclose($pipes[2]);
	$code = proc_close($process);
	$status = json_decode((string) @file_get_contents($tmp.'/topology-ingest-status.json'), true);
	return ['code' => $code, 'out' => $stdout, 'err' => $stderr, 'summary' => $status['summary'] ?? [], 'status' => $status ?? []];
}

function scalar(PDO $pdo, string $sql, array $params = []) {
	$stmt = $pdo->prepare($sql);
	$stmt->execute($params);
	return $stmt->fetchColumn();
}



const OLD = 3600;
$NOW = time();
$C1 = 'a0:00:00:00:00:01';
$C2 = 'a0:00:00:00:00:02';
$C3 = 'a0:00:00:00:00:03';

function reset_all(PDO $pdo): void {
	// the clock of a scenario starts here, not at the start of the test: a scenario with a short threshold (the macro 60 s) must not see its fresh rows turn old because the machine was slow (task 116)
	global $NOW;
	$NOW = time();
	$pdo->exec('SET FOREIGN_KEY_CHECKS = 0');
	foreach (['topo_identity_keys', 'topo_observations', 'topo_edges', 'topo_nodes', 'topo_lld_snapshot', 'host_inventory', 'interface', 'items', 'hosts', 'globalmacro'] as $t) {
		$pdo->exec("DELETE FROM {$t}");
	}
	$pdo->exec('SET FOREIGN_KEY_CHECKS = 1');
}

function macro(PDO $pdo, ?string $value): void {
	$pdo->exec('DELETE FROM globalmacro');
	if ($value !== null) {
		$pdo->prepare('INSERT INTO globalmacro (macro, value) VALUES (?, ?)')->execute(['{$TOPOLOGY.LINK.FRESH.SECONDS}', $value]);
	}
}

/** A reporter with 4 ports: PORTS rule H*10+1 (a fresh clock), NEIGHBORS rule H*10+2 with the given rows and clock. */
function reporter(PDO $pdo, int $hostid, string $chassis, array $neighbors, int $clock): void {
	global $NOW;
	add_host($pdo, $hostid, 'SW'.$hostid, 'Switch '.$hostid, '10.0.0.'.$hostid);
	$ports = array_map(static fn (int $i): array => ['if_index' => $i, 'name' => 'Gi0/'.$i, 'loc_chassis' => $chassis, 'itemids' => [$hostid * 100 + $i]], range(1, 4));
	snapshot($pdo, $hostid * 10 + 1, $hostid, 1, $NOW, $ports);
	snapshot($pdo, $hostid * 10 + 2, $hostid, 2, $clock, array_map(static fn (array $r): array => $r + ['loc_chassis' => $chassis, 'source' => 'lldp'], $neighbors));
}

function sees(int $if, string $chassis, string $port): array {
	return ['if_index' => $if, 'rem_chassis' => $chassis, 'rem_chassis_type' => 'macAddress', 'rem_port' => $port, 'rem_port_type' => 'interfaceName'];
}

function topology_state(PDO $pdo): string {
	// the stored topology without the clocks of the run itself
	$edges = $pdo->query('SELECT id, src_id, dst_id, attrs FROM topo_edges ORDER BY id')->fetchAll(PDO::FETCH_ASSOC);
	$obs = $pdo->query('SELECT id, itemid, local_port_id, remote_key, outcome, edge_id, device_id, last_seen FROM topo_observations ORDER BY id')->fetchAll(PDO::FETCH_ASSOC);
	$nodes = $pdo->query('SELECT id, type, attrs FROM topo_nodes ORDER BY id')->fetchAll(PDO::FETCH_ASSOC);
	$keys = $pdo->query('SELECT * FROM topo_identity_keys ORDER BY 1, 2, 3')->fetchAll(PDO::FETCH_ASSOC);
	return md5(json_encode([$edges, $obs, $nodes, $keys]));
}

function strip_run_clocks(array $summary): array {
	unset($summary['stats'], $summary['attention']);
	return $summary;
}

function empty_topology(PDO $pdo): void {
	$pdo->exec('SET FOREIGN_KEY_CHECKS = 0');
	foreach (['topo_identity_keys', 'topo_observations', 'topo_edges', 'topo_nodes', 'topo_run_input'] as $t) {
		$pdo->exec("TRUNCATE TABLE {$t}");
	}
	$pdo->exec('SET FOREIGN_KEY_CHECKS = 1');
}

require_once __DIR__.'/../topology_run.inc.php';

reset_all($pdo);
$NOW = time();
reporter($pdo, 10, $C1, [sees(1, $C2, 'Gi0/1'), sees(2, $C3, 'Gi0/9')], $NOW);
reporter($pdo, 11, $C2, [sees(1, $C1, 'Gi0/1')], $NOW);
reporter($pdo, 12, $C3, [sees(9, $C1, 'Gi0/2')], $NOW);

$profile_file = sys_get_temp_dir().'/topology-profile-test-'.getmypid().'.json';
@unlink($profile_file);

echo "1. a run without the option\n";
$plain = run_ingest($dsn, $user, $password);
check($plain['code'] === 0 || $plain['code'] === 3, 'the run ends', $plain['err']);
check(!is_file($profile_file) && strpos($plain['out'], 'profile') === false, 'no profile file and no text of it without the option');
$state_plain = topology_state($pdo);
check((int) scalar($pdo, 'SELECT COUNT(*) FROM topo_edges') > 0, 'the run made links (the data is not empty)');

echo "2. the same data, the run with --profile\n";
empty_topology($pdo);
$profiled = run_ingest($dsn, $user, $password, [], ['profile' => $profile_file]);
check($profiled['code'] === $plain['code'], 'the same exit code', [$plain['code'], $profiled['code']]);
check(topology_state($pdo) === $state_plain, 'the stored topology is the same as without the option');
check(strip_run_clocks($profiled['summary']) === strip_run_clocks($plain['summary']), 'the run summary is the same (without stats)');
check(array_keys($profiled['summary']['stats']) === array_keys($plain['summary']['stats']), 'the keys of stats are the same: the profile adds nothing to the summary');

echo "3. the file\n";
$profile = json_decode((string) @file_get_contents($profile_file), true);
check(is_array($profile) && isset($profile['steps'], $profile['sites'], $profile['totals']), 'valid JSON with steps, sites and totals');
$stages = array_values(array_unique(array_column($profile['steps'], 'stage')));
check($stages === ['normalize', 'self', 'observe', 'reconcile', 'closing'], 'the five stages of §6.0, in order', $stages);
$steps = array_column($profile['steps'], 'step');
foreach (['normalize: identity keys', 'self: pass A step 2 (PORTS, LAG, LEARNED_MACS)', 'reconcile: commit', 'closing: topo_run_input'] as $name) {
	check(in_array($name, $steps, true), 'the step "'.$name.'" is there', $steps);
}
$t = $profile['totals'];
check(abs($t['reads_s'] + $t['writes_s'] + $t['coord_s'] + $t['php_s'] - $t['wall_s']) < 0.01, 'reads + writes + coordination + PHP = the wall time', $t);
check(array_sum(array_column($profile['sites'], 'n')) === $t['queries'] && array_sum(array_column($profile['steps'], 'queries')) === $t['queries'], 'every statement is in one step and one call site');
check($t['queries'] >= $profiled['summary']['stats']['sql_queries'], 'the profile counts the statements of stats.sql_queries and the transaction calls', [$t['queries'], $profiled['summary']['stats']['sql_queries']]);
$kinds = array_unique(array_column($profile['sites'], 'kind'));
sort($kinds);
check($kinds === ['coord', 'read', 'write'], 'the statements are read, write or coordination', $kinds);
check($t['read_rows'] > 0 && $t['write_rows'] > 0, 'rows read and rows written are counted', $t);
$with_site = array_filter($profile['sites'], static fn (array $s): bool => (bool) preg_match('/^Ingest\w+\.php:\d+$|^ingest\.php:\d+$/', $s['site']));
check(count($with_site) > 0.9 * count($profile['sites']), 'the call sites are file:line of the ingest code', array_slice(array_column($profile['sites'], 'site'), 0, 5));
check($profile['peak_memory_bytes'] > 0 && $profile['profile_overhead_seconds'] >= 0, 'peak memory and the cost of the profile are there');

echo "4. a partial run with the option\n";
$partial = run_ingest($dsn, $user, $password, ['SW10'], ['profile' => $profile_file]);
$p = json_decode((string) file_get_contents($profile_file), true);
check($partial['code'] === 0 || $partial['code'] === 3, 'the partial run ends');
check($p['totals']['queries'] > 0 && $p['totals']['queries'] < $t['queries'], 'the partial run is profiled too, with fewer statements', [$p['totals']['queries'], $t['queries']]);

// task 157 part 4: the memory limit of the run: --memory-limit or TOPOLOGY_MEMORY_LIMIT, default 2G, set at the start of the run and written to stats.memory_limit
echo "5. the memory limit\n";
$r = run_ingest($dsn, $user, $password);
check(($r['summary']['stats']['memory_limit'] ?? null) === '2G', 'the default memory limit of the run is 2G (whatever php.ini says)', $r['summary']['stats']['memory_limit'] ?? null);
$r = run_ingest($dsn, $user, $password, [], ['memory-limit' => '300M']);
check(($r['summary']['stats']['memory_limit'] ?? null) === '300M', '--memory-limit 300M sets it', $r['summary']['stats']['memory_limit'] ?? null);
$r = run_ingest($dsn, $user, $password, [], [], ['TOPOLOGY_MEMORY_LIMIT' => '512M']);
check(($r['summary']['stats']['memory_limit'] ?? null) === '512M', 'TOPOLOGY_MEMORY_LIMIT sets it', $r['summary']['stats']['memory_limit'] ?? null);
$r = run_ingest($dsn, $user, $password, [], ['memory-limit' => '300M'], ['TOPOLOGY_MEMORY_LIMIT' => '512M']);
check(($r['summary']['stats']['memory_limit'] ?? null) === '300M', 'the option wins over the variable', $r['summary']['stats']['memory_limit'] ?? null);
$r = run_ingest($dsn, $user, $password, [], ['memory-limit' => 'lots']);
check($r['code'] === 1 && str_contains($r['err'], 'is not a size'), 'a value that is no size is refused at once (exit 1, a message)', [$r['code'], $r['err']]);

@unlink($profile_file);
echo "\nAll profile checks passed.\n";
