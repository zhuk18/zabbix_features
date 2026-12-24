<?php
/**
 * Task 146 part 5/6: how long it takes to read the topology tables ONCE into PHP arrays (what "read once, then look up in memory" costs), on the data that is there. Read only.
 * Usage: php read_once_probe.php <PDO DSN> <user> [password]   — prints JSON: rows, seconds (read + decode of the JSON attrs), bytes and the PHP peak for each table, and a loop of
 * 20 000 single-row lookups by id (the way the run does it today) for comparison.
 */
$pdo = new PDO($argv[1], $argv[2], $argv[3] ?? '', [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
$out = [];
$time = static function (string $name, callable $f) use (&$out): void {
	$t = microtime(true);
	$rows = $f();
	$out[$name] = ['rows' => $rows, 'seconds' => round(microtime(true) - $t, 3), 'php_peak_mb' => round(memory_get_peak_usage(true) / 1048576)];
};
foreach (['SELECT id, type, device_id, lag_id, represented_by_node_id, represented_by_matched_by, attrs FROM topo_nodes' => 'topo_nodes (with attrs decoded)',
		'SELECT id, type, src_id, dst_id, attrs FROM topo_edges' => 'topo_edges (with attrs decoded)',
		'SELECT * FROM topo_identity_keys' => 'topo_identity_keys',
		'SELECT o.row_id, w.itemid, o.local_port_id, o.local_port_ref, o.remote_key, o.outcome, o.edge_id, o.device_id, o.remote_attrs, o.last_seen FROM topo_link_state o JOIN topo_lld_row w ON w.topo_lld_rowid=o.row_id' => 'topo_link_state (with remote_attrs decoded)'] as $sql => $name) {
	$time($name, static function () use ($pdo, $sql): int {
		$all = [];
		foreach ($pdo->query($sql, PDO::FETCH_ASSOC) as $row) {
			foreach (['attrs', 'remote_attrs'] as $json) {
				if (isset($row[$json])) {
					$row[$json] = json_decode((string) $row[$json], true);
				}
			}
			$all[] = $row;
		}
		return count($all);
	});
}
$ids = array_map('intval', $pdo->query("SELECT id FROM topo_nodes WHERE type = 'port' LIMIT 20000")->fetchAll(PDO::FETCH_COLUMN));
$time('20000 lookups of one port by id (SELECT device_id ... WHERE id = ?)', static function () use ($pdo, $ids): int {
	foreach ($ids as $id) {
		$s = $pdo->prepare("SELECT device_id FROM topo_nodes WHERE id = ? AND type = 'port'");
		$s->execute([$id]);
		$s->fetchColumn();
	}
	return count($ids);
});
$time('one set read of the same ports (WHERE id IN (...) in batches of 1000)', static function () use ($pdo, $ids): int {
	$n = 0;
	foreach (array_chunk($ids, 1000) as $batch) {
		$n += count($pdo->query('SELECT id, device_id FROM topo_nodes WHERE id IN ('.implode(',', $batch).')')->fetchAll());
	}
	return $n;
});
echo json_encode($out, JSON_PRETTY_PRINT), "\n";
