#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * test_partial_run.php — task 142 part 2, topology-1-model.md §6.1 "Partial run" (2.132; FR-0 decision 7, FR-A "Partial run"): a run with --zabbix-host (and the partial run of Accept discovery,
 * one code path) is not the last run of the page (§12.7): the run row (status, start, finished, `started_by`, summary) stays that of the last full run; it does not take a waiting run request; it
 * never supersedes a link (§8.4), never deletes observations (§7.3) and does not change the duplicate candidates or `duplicate_dismissed` (§6.7.5); it holds the same run lock as a full run.
 * A full run after it gives the same result as a full run alone.
 *
 * Usage: test_partial_run.php <PDO DSN> <database user> [password]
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
foreach (['topo_identity_keys', 'topo_observations', 'topo_edges', 'topo_nodes', 'topo_lld_snapshot', 'host_inventory', 'interface',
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

function links(PDO $pdo): array {
	$out = [];
	foreach ($pdo->query("SELECT e.id, e.attrs, a.device_id AS da, a.attrs AS pa, b.device_id AS db, b.attrs AS pb FROM topo_edges e JOIN topo_nodes a ON a.id = e.src_id JOIN topo_nodes b ON b.id = e.dst_id WHERE e.type = 'physical_link'")->fetchAll(PDO::FETCH_ASSOC) as $row) {
		$attrs = json_decode($row['attrs'], true);
		$name = static function ($device, $port_attrs) use ($pdo): string {
			$d = json_decode((string) $pdo->query('SELECT attrs FROM topo_nodes WHERE id = '.(int) $device)->fetchColumn(), true);
			return ($d['chassis_id'] ?? '?').'/'.(json_decode($port_attrs, true)['name'] ?? '?');
		};
		$out[] = ['id' => (int) $row['id'], 'ends' => [$name($row['da'], $row['pa']), $name($row['db'], $row['pb'])], 'superseded' => isset($attrs['superseded_at']), 'last_seen' => $attrs['last_seen'] ?? null];
	}
	return $out;
}

function active(PDO $pdo): array {
	$ends = [];
	foreach (links($pdo) as $link) {
		if (!$link['superseded']) {
			sort($link['ends']);
			$ends[] = implode(' - ', $link['ends']);
		}
	}
	sort($ends);
	return $ends;
}

function outcomes(PDO $pdo, int $itemid): array {
	$rows = $pdo->prepare('SELECT outcome FROM topo_observations WHERE itemid = ? ORDER BY id');
	$rows->execute([$itemid]);
	return array_values(array_unique($rows->fetchAll(PDO::FETCH_COLUMN)));
}

function fingerprint(PDO $pdo): string {
	$edges = $pdo->query('SELECT id, src_id, dst_id, attrs FROM topo_edges ORDER BY id')->fetchAll(PDO::FETCH_ASSOC);
	$obs = $pdo->query('SELECT id, itemid, local_port_id, remote_key, outcome, edge_id, device_id, first_seen, last_seen FROM topo_observations ORDER BY id')->fetchAll(PDO::FETCH_ASSOC);
	$nodes = $pdo->query('SELECT id, type, attrs FROM topo_nodes ORDER BY id')->fetchAll(PDO::FETCH_ASSOC);
	return md5(json_encode([$edges, $obs, $nodes]));
}

/** The rows of a snapshot replaced without REPLACE INTO items (that would delete the observations of the item by the foreign key). */
function resnap(PDO $pdo, int $itemid, array $rows, ?int $clock = null): void {
	$json = json_encode($rows, JSON_THROW_ON_ERROR);
	$pdo->prepare('UPDATE topo_lld_snapshot SET rows_json = ?, rows_hash = ?, rows_total = ?, rows_valid = ?'.($clock !== null ? ', clock = '.(int) $clock : '').' WHERE itemid = ?')
		->execute([$json, hash('sha256', $json), count($rows), count($rows), $itemid]);
}

function neighbors_of(int $hostid, string $chassis, array $rows): array {
	return array_map(static fn (array $r): array => $r + ['loc_chassis' => $chassis, 'source' => 'lldp'], $rows);
}

function run_row(PDO $pdo): array {
	return $pdo->query('SELECT status, started_at, finished_at, started_by, run_id, error, summary, owner, requested_at, requested_by FROM topo_run WHERE id = 1')->fetch(PDO::FETCH_ASSOC);
}

function count_obs(PDO $pdo, int $itemid): int {
	return (int) scalar($pdo, 'SELECT COUNT(*) FROM topo_observations WHERE itemid = ?', [$itemid]);
}

require_once __DIR__.'/../topology_run.inc.php';

echo "\n=== 1. a partial run is not the last run of the page ===\n";
reset_all($pdo);
$pdo->exec('DELETE FROM topo_run');
reporter($pdo, 101, $C1, [sees(1, $C2, 'Gi0/1')], $NOW);
reporter($pdo, 102, $C2, [sees(1, $C1, 'Gi0/1')], $NOW);
reporter($pdo, 103, $C3, [], $NOW);
$full = run_ingest($dsn, $user, $password, [], [], ['TOPOLOGY_STARTED_BY' => 'operator-a']);
check(in_array($full['code'], [0, 3], true) && active($pdo) === ['a0:00:00:00:00:01/Gi0/1 - a0:00:00:00:00:02/Gi0/1'], 'a full run makes the link', [$full['code'], active($pdo)]);
$last = run_row($pdo);
check($last['status'] === 'done' && $last['started_by'] === 'operator-a' && is_array(json_decode((string) $last['summary'], true)), 'the run row is that of the full run: done, started_by, summary');
$pdo->exec('UPDATE topo_run SET requested_at = '.($NOW - 5).", requested_by = 'operator-b' WHERE id = 1");
$last = run_row($pdo);
resnap($pdo, 1032, neighbors_of(103, $C3, [sees(1, $C1, 'Gi0/2')]));     // reporter 103: a new cable to reporter 101 port 2 (its rule is 1032)
resnap($pdo, 1012, neighbors_of(101, $C1, [sees(1, $C2, 'Gi0/1'), sees(2, $C3, 'Gi0/1')]));
$partial = run_ingest($dsn, $user, $password, ['SW103']);
check(in_array($partial['code'], [0, 3], true), 'a partial run of SW103 ends', [$partial['code'], $partial['err']]);
$after = run_row($pdo);
check($after === $last, 'the run row is as it was: status, start, finish, started_by, run id, summary, the waiting request and its requester', [$last, $after]);
check($after['owner'] === '', 'the lock is free again');
check(in_array('a0:00:00:00:00:01/Gi0/2 - a0:00:00:00:00:03/Gi0/1', active($pdo), true), 'the partial run did its work: the link of its reporter is made', active($pdo));
check(($partial['status']['summary']['stats']['reporters'] ?? null) === 1, 'its own result (the status file of the CLI, the text) says one reporter: the result is not lost', $partial['status']['summary']['stats'] ?? null);

echo "\n=== 2. a partial run deletes no observation (§7.3) ===\n";
reset_all($pdo);
$pdo->exec('DELETE FROM topo_run');
reporter($pdo, 101, $C1, [sees(1, $C2, 'Gi0/1'), sees(2, $C3, 'Gi0/1')], $NOW);
reporter($pdo, 102, $C2, [sees(1, $C1, 'Gi0/1')], $NOW);
reporter($pdo, 103, $C3, [sees(1, $C1, 'Gi0/2')], $NOW);
run_ingest($dsn, $user, $password);
check(count_obs($pdo, 1012) === 2, 'a full run: the rule of SW101 has two observations');
resnap($pdo, 1012, neighbors_of(101, $C1, [sees(1, $C2, 'Gi0/1')]));
$partial = run_ingest($dsn, $user, $password, ['SW101']);
check(count_obs($pdo, 1012) === 2, 'a partial run of SW101 whose snapshot lost a row: the observation of that row stays', count_obs($pdo, 1012));
run_ingest($dsn, $user, $password);
check(count_obs($pdo, 1012) === 1, 'the next full run deletes it (control)', count_obs($pdo, 1012));

echo "\n=== 3. a partial run does not change the duplicate candidates or duplicate_dismissed (§6.7.5) ===\n";
$device = (int) scalar($pdo, "SELECT id FROM topo_nodes WHERE type = 'device' ORDER BY id LIMIT 1");
$sentinel = '[{"key":"same_name:x","kind":"same_name","other_device_id":999999,"evidence":["x"]}]';
$pdo->prepare('UPDATE topo_nodes SET attrs = JSON_MERGE_PATCH(attrs, ?) WHERE id = ?')->execute([json_encode(['duplicate_candidates' => json_decode($sentinel, true), 'duplicate_dismissed' => ['dismissed:1']]), $device]);
$before = (string) scalar($pdo, 'SELECT attrs FROM topo_nodes WHERE id = ?', [$device]);
run_ingest($dsn, $user, $password, ['SW101', 'SW102']);
check((string) scalar($pdo, 'SELECT attrs FROM topo_nodes WHERE id = ?', [$device]) === $before, 'after a partial run the lists of the Device are as they were', [$before, scalar($pdo, 'SELECT attrs FROM topo_nodes WHERE id = ?', [$device])]);
run_ingest($dsn, $user, $password);
check((string) scalar($pdo, 'SELECT attrs FROM topo_nodes WHERE id = ?', [$device]) !== $before, 'the next full run recomputes them (control)');

echo "\n=== 4. a partial run never supersedes a link (§8.4); a full run after it equals a full run alone ===\n";
reset_all($pdo);
$pdo->exec('DELETE FROM topo_run');
reporter($pdo, 101, $C1, [sees(1, $C2, 'Gi0/1')], $NOW);
reporter($pdo, 102, $C2, [sees(1, $C1, 'Gi0/1')], $NOW);
reporter($pdo, 103, $C3, [], $NOW);
run_ingest($dsn, $user, $password);
$one = 'a0:00:00:00:00:01/Gi0/1 - a0:00:00:00:00:02/Gi0/1';
check(active($pdo) === [$one], 'a full run: the cable 101:1 - 102:1');
// the cable moves: SW101 port 1 now sees SW103, SW102 sees nothing
resnap($pdo, 1012, neighbors_of(101, $C1, [sees(1, $C3, 'Gi0/1')]));
resnap($pdo, 1022, []);
$partial = run_ingest($dsn, $user, $password, ['SW101']);
check(in_array($one, active($pdo), true), 'after a partial run of SW101 the old link is still active: nothing is superseded', active($pdo));
$fp_before_full = active($pdo);
run_ingest($dsn, $user, $password);
$after_partial_then_full = active($pdo);
reset_all($pdo);
$pdo->exec('DELETE FROM topo_run');
reporter($pdo, 101, $C1, [sees(1, $C2, 'Gi0/1')], $NOW);
reporter($pdo, 102, $C2, [sees(1, $C1, 'Gi0/1')], $NOW);
reporter($pdo, 103, $C3, [], $NOW);
run_ingest($dsn, $user, $password);
resnap($pdo, 1012, neighbors_of(101, $C1, [sees(1, $C3, 'Gi0/1')]));
resnap($pdo, 1022, []);
run_ingest($dsn, $user, $password);
check($after_partial_then_full === active($pdo), 'a partial run then a full run give the same links as the full run alone', [$after_partial_then_full, active($pdo)]);

echo "\n=== 5. the same lock as a full run ===\n";
$pdo->exec("UPDATE topo_run SET owner = 'someone:1:x', heartbeat = ".time().", status = 'running', started_by = 'holder' WHERE id = 1");
$refused = run_ingest($dsn, $user, $password, ['SW101']);
check($refused['code'] === 1 && str_contains($refused['out'].$refused['err'], 'Ingest already running'), 'a partial run while another run holds the lock is refused', $refused['code']);
$row = run_row($pdo);
check($row['owner'] === 'someone:1:x' && $row['status'] === 'running' && $row['started_by'] === 'holder', 'the holder\'s row is not touched');

echo "\nAll partial run tests passed.\n";
