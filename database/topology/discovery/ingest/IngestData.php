<?php

declare(strict_types=1);

/**
 * IngestData — the data that a run asks for again and again, read ONCE into one structure at the start of the run and kept up to date by the writes of the run (task 154, D37).
 *
 * No rule is here and no rule changes: the same claims, in the same order, make the same writes and the same stored topology. What changes is how the run READS. Before, a step asked the database for the
 * attributes of a node, the Ports of a Device (by if_index, by name, pseudo, real), the holders of an identity key, the owner of a Device (its Host or Proxy), the LAG members, the Device of a Port and
 * the observation of a claim: 441 000 statements, nearly all one-row reads of rows that the run itself had written. Now the first read of each table is one statement, and an answer is a lookup.
 *
 * How it stays true: every write of the run is an SQL statement that the code sends itself, and the code that sends it calls the matching `note…()` method of this class in the same place (an explicit
 * call, never a hook that watches statements). A write that is rare or whose effect is not worth to repeat in PHP (a bulk delete of keys, the LAG of a Device) calls `refresh…()`, which reads the
 * affected rows again (one statement). A transaction that is rolled back (a reporter that failed) calls `invalidate()`: the structure is read again at its next use. The run holds the run lock, so no
 * other writer changes these tables while it runs (§6.1).
 *
 * Each answer is the answer that the statement gave (same tie-breaks: the lowest id where a statement without ORDER BY could answer with any row; the same casts of a JSON value as TopologyJson).
 */
class IngestData {
	private IngestRun $run;
	private bool $loaded = false;
	/** node id => type ('device', 'port', 'host', 'proxy') */
	private array $type = [];
	/** node id => the Device of a Port (null for the others) */
	private array $device_id = [];
	/** node id => the attributes as stored (JSON text); the decoded array is in $decoded after the first use */
	private array $raw = [];
	private array $decoded = [];
	/** Port node id => the LAG Port id, or null */
	private array $lag_id = [];
	/** LAG Port id => the number of Ports that have it */
	private array $lag_count = [];
	/** Device node id => [the Host or Proxy node id or null, matched_by or null] */
	private array $owner = [];
	/** Host or Proxy node id => the Device that it represents (the first by id) */
	private array $represented_target = [];
	/** Device node id => [Port node id => true], in the order of the ids */
	private array $ports_of = [];
	/** Device node id => [Port node id => ['if' => int|null, 'pseudo' => bool, 'real' => bool, 'name' => string|null]] built on the first use of the Device */
	private array $port_info = [];
	/** key => [replaced (0|1) => [Device node id => true]] */
	private array $key_holders = [];
	/** Device node id => [key => [kind, replaced]] */
	private array $device_keys = [];
	/** "itemid\0local_port_ref\0remote_key" => the observation row (id, local_port_id, remote_attrs (JSON text), outcome, edge_id, device_id, link_precision, far_port_reason, precision_lower, last_seen) */
	private array $obs = [];
	/** observation id => its claim key; itemid => [observation id => true] */
	private array $obs_claim = [];
	private array $obs_of_item = [];
	/** edges (task 154 part 3): "type\0src\0dst" => edge id; id => attrs JSON text. Read at the first lookup by ends; the two upserts of IngestLinks write through, every other writer calls invalidateEdges() */
	private bool $edges_loaded = false;
	private array $edge_by_ends = [];
	private array $edge_raw = [];
	/** the number of statements that the structure saved is counted by the run profile, not here */
	public int $loads = 0;

	public function __construct(IngestRun $run) {
		$this->run = $run;
	}

	/** Forget everything: the structure is read again at the next use (a rolled back transaction, a bulk rewrite of a table). */
	public function invalidate(): void {
		$this->loaded = false;
		$this->invalidateEdges();
		$this->type = $this->device_id = $this->raw = $this->decoded = $this->lag_id = $this->lag_count = $this->owner = $this->represented_target = [];
		$this->ports_of = $this->port_info = $this->key_holders = $this->device_keys = $this->obs = $this->obs_claim = $this->obs_of_item = [];
	}

	private function ensure(): void {
		if ($this->loaded) {
			return;
		}
		$this->loaded = true;
		$this->loads++;
		$pdo = $this->run->pdo;
		$q_key = $this->run->q_key;
		$stmt = $pdo->query('SELECT id, type, device_id, lag_id, represented_by_node_id, represented_by_matched_by, attrs FROM topo_nodes ORDER BY id');
		while ($row = $stmt->fetch(IngestDb::FETCH_NUM)) {
			$id = (int) $row[0];
			$this->type[$id] = $row[1];
			$this->raw[$id] = (string) $row[6];
			if ($row[1] === 'port') {
				$device = $row[2] === null ? null : (int) $row[2];
				$this->device_id[$id] = $device;
				$lag = $row[3] === null ? null : (int) $row[3];
				$this->lag_id[$id] = $lag;
				if ($lag !== null) {
					$this->lag_count[$lag] = ($this->lag_count[$lag] ?? 0) + 1;
				}
				if ($device !== null) {
					$this->ports_of[$device][$id] = true;
				}
			}
			elseif ($row[1] === 'device') {
				$this->owner[$id] = [$row[4] === null ? null : (int) $row[4], $row[5]];
				if ($row[4] !== null) {
					$this->represented_target[(int) $row[4]] ??= $id;
				}
			}
		}
		$stmt = $pdo->query("SELECT device_id, {$q_key}, kind, replaced FROM topo_identity_keys ORDER BY device_id");
		while ($row = $stmt->fetch(IngestDb::FETCH_NUM)) {
			$device = (int) $row[0];
			if (isset($this->type[$device])) {      // a key row whose Device is not there is nothing (the join of the statement that this replaces)
				$this->addKey($device, (string) $row[1], (string) $row[2], (int) $row[3]);
			}
		}
		$stmt = $pdo->query('SELECT id, itemid, row_id, local_port_ref, local_port_id, remote_key, remote_attrs, outcome, edge_id, device_id, link_precision, far_port_reason, precision_lower, last_seen FROM topo_observations');
		while ($row = $stmt->fetch(IngestDb::FETCH_ASSOC)) {
			$this->putObservation($row);
		}
	}

	// ---- edges ----

	public function invalidateEdges(): void {
		$this->edges_loaded = false;
		$this->edge_by_ends = $this->edge_raw = [];
	}

	private function ensureEdges(): void {
		if ($this->edges_loaded) {
			return;
		}
		$this->edges_loaded = true;
		$stmt = $this->run->pdo->query('SELECT id, type, src_id, dst_id, attrs FROM topo_edges ORDER BY id');
		while ($row = $stmt->fetch(IngestDb::FETCH_NUM)) {
			$this->edge_by_ends[$row[1]."\0".$row[2]."\0".$row[3]] ??= (int) $row[0];
			$this->edge_raw[(int) $row[0]] = (string) $row[4];
		}
	}

	/** The edge of a type between two ends (`SELECT id, attrs FROM topo_edges WHERE type = ? AND src_id = ? AND dst_id = ?`): ['id' => int, 'attrs' => JSON text] or null. */
	public function edgeByEnds(string $type, int $src_id, int $dst_id): ?array {
		$this->ensureEdges();
		$id = $this->edge_by_ends[$type."\0".$src_id."\0".$dst_id] ?? null;

		return $id === null ? null : ['id' => $id, 'attrs' => $this->edge_raw[$id]];
	}

	/** The attributes of an edge by its id (`SELECT attrs FROM topo_edges WHERE id = ?`), decoded; null when there is no such edge. */
	public function edgeAttrsById(int $id): ?array {
		$this->ensureEdges();
		if (!isset($this->edge_raw[$id])) {
			return null;
		}

		return $this->edge_raw[$id] === '' ? [] : (json_decode($this->edge_raw[$id], true, 512, JSON_THROW_ON_ERROR) ?: []);
	}

	public function noteEdgeInserted(int $id, string $type, int $src_id, int $dst_id, string $attrs_json): void {
		if (!$this->edges_loaded) {
			return;
		}
		$this->edge_by_ends[$type."\0".$src_id."\0".$dst_id] ??= $id;
		$this->edge_raw[$id] = $attrs_json;
	}

	public function noteEdgeAttrs(int $id, string $attrs_json): void {
		if ($this->edges_loaded && isset($this->edge_raw[$id])) {
			$this->edge_raw[$id] = $attrs_json;
		}
	}

	// ---- nodes ----

	/** The attributes of a node as an array (the statement `SELECT attrs FROM topo_nodes WHERE id = ?`); [] when the node is not there or has none. */
	public function attrs(int $id): array {
		$this->ensure();
		if (!isset($this->raw[$id])) {
			return [];
		}
		if (!isset($this->decoded[$id])) {
			$this->decoded[$id] = $this->raw[$id] === '' ? [] : (json_decode($this->raw[$id], true, 512, JSON_THROW_ON_ERROR) ?: []);
		}

		return $this->decoded[$id];
	}

	public function nodeType(int $id): ?string {
		$this->ensure();

		return $this->type[$id] ?? null;
	}

	/** The Device of a Port (`SELECT device_id FROM topo_nodes WHERE id = ? AND type = 'port'`); null when it is not a Port or has none. */
	public function deviceOfPort(int $port_id): ?int {
		$this->ensure();

		return ($this->type[$port_id] ?? null) === 'port' ? ($this->device_id[$port_id] ?? null) : null;
	}

	/** A node was inserted (the id is the one the database gave). */
	public function noteNodeInserted(int $id, string $type, ?int $device_id, string $attrs_json): void {
		if (!$this->loaded) {
			return;      // the first use reads the table, with this row in it
		}
		$this->type[$id] = $type;
		$this->raw[$id] = $attrs_json;
		unset($this->decoded[$id]);
		if ($type === 'port') {
			$this->device_id[$id] = $device_id;
			$this->lag_id[$id] = null;
			if ($device_id !== null) {
				$this->ports_of[$device_id][$id] = true;
				if (isset($this->port_info[$device_id])) {
					$this->port_info[$device_id][$id] = $this->portInfoOf($attrs_json);
				}
			}
		}
		elseif ($type === 'device') {
			$this->owner[$id] = [null, null];
		}
	}

	/** The attributes of a node were written. */
	public function noteNodeAttrs(int $id, string $attrs_json): void {
		if (!$this->loaded) {
			return;
		}
		$this->raw[$id] = $attrs_json;
		unset($this->decoded[$id]);
		if (($this->type[$id] ?? null) === 'port' && ($device = $this->device_id[$id] ?? null) !== null && isset($this->port_info[$device])) {
			$this->port_info[$device][$id] = $this->portInfoOf($attrs_json);
		}
	}

	/** A node was deleted (a Port). */
	public function noteNodeDeleted(int $id): void {
		$this->invalidateEdges();      // the edges of the node go with it (the foreign key)
		if (!$this->loaded || !isset($this->type[$id])) {
			return;
		}
		if ($this->type[$id] === 'port') {
			$device = $this->device_id[$id] ?? null;
			if ($device !== null) {
				unset($this->ports_of[$device][$id], $this->port_info[$device][$id]);
			}
			if (($lag = $this->lag_id[$id] ?? null) !== null) {
				$this->lag_count[$lag] = max(0, ($this->lag_count[$lag] ?? 1) - 1);
			}
			unset($this->device_id[$id], $this->lag_id[$id]);
		}
		unset($this->type[$id], $this->raw[$id], $this->decoded[$id]);
	}

	/** The Device was given a Host or Proxy (IngestStore::promote()). */
	public function noteOwner(int $device_id, int $target_node_id, string $matched_by): void {
		if (!$this->loaded) {
			return;
		}
		$this->owner[$device_id] = [$target_node_id, $matched_by];
		$this->represented_target[$target_node_id] ??= $device_id;
	}

	/** The owner of a Device: [the Host or Proxy node id or null, matched_by or null]; [null, null] for a node that is not a Device. */
	public function ownerOf(int $device_id): array {
		$this->ensure();

		return $this->owner[$device_id] ?? [null, null];
	}

	/** Is the Device a reporter's own (`represented_by_matched_by = 'reporter_self'` and an owner)? */
	public function isReporterSelf(int $device_id): bool {
		[$target, $matched] = $this->ownerOf($device_id);

		return $target !== null && $matched === 'reporter_self';
	}

	/** Does a Device already represent this Host or Proxy node? */
	public function isRepresented(int $target_node_id): bool {
		$this->ensure();

		return isset($this->represented_target[$target_node_id]);
	}

	// ---- the Ports of a Device ----

	/** The cast of TopologyJson::number(): the text of the JSON value as a signed integer (a missing key gives no match: null). */
	private static function castSigned($value): ?int {
		if ($value === null) {
			return 0;      // the JSON null is the text "null": CAST gives 0
		}
		if (is_int($value)) {
			return $value;
		}
		if (is_bool($value) || is_array($value)) {
			return 0;
		}

		return (int) round((float) $value);      // a number or a numeric text; a text that is no number gives 0, as the cast does
	}

	private function portInfoOf(string $attrs_json): array {
		$attrs = $attrs_json === '' ? [] : (json_decode($attrs_json, true, 512, JSON_THROW_ON_ERROR) ?: []);
		$pseudo = $attrs['pseudo'] ?? null;

		return ['if' => array_key_exists('if_index', $attrs) ? self::castSigned($attrs['if_index']) : null, 'pseudo' => $pseudo === true || $pseudo === 'true',
			'real' => $pseudo === false || $pseudo === 'false', 'name' => array_key_exists('name', $attrs) ? (is_scalar($attrs['name']) ? (string) $attrs['name'] : null) : null];
	}

	/** @return array<int, array> Port node id => info, in the order of the ids */
	private function portsOf(int $device_id): array {
		$this->ensure();
		if (!isset($this->port_info[$device_id])) {
			$info = [];
			foreach ($this->ports_of[$device_id] ?? [] as $id => $_) {
				$info[$id] = $this->portInfoOf($this->raw[$id]);
			}
			ksort($info);
			$this->port_info[$device_id] = $info;
		}

		return $this->port_info[$device_id];
	}

	/** The Port of a Device with this if_index (`SELECT id … WHERE device_id = ? AND type = 'port' AND number(attrs.if_index) = ?`): the lowest id. */
	public function findPort(int $device_id, int $if_index): ?int {
		foreach ($this->portsOf($device_id) as $id => $info) {
			if ($info['if'] === $if_index) {
				return $id;
			}
		}

		return null;
	}

	/** The pseudo Ports of a Device in the order of the ids: [id => name] (`… AND isTrue(attrs.pseudo) ORDER BY id`); $except: a Port that is not asked for. */
	public function pseudoPorts(int $device_id, ?int $except = null): array {
		$out = [];
		foreach ($this->portsOf($device_id) as $id => $info) {
			if ($info['pseudo'] && $id !== $except) {
				$out[$id] = $info['name'];
			}
		}

		return $out;
	}

	/** The real Ports of a Device with their attributes, in the order of the ids: [id => attrs] (`SELECT id, attrs … AND isFalse(attrs.pseudo) ORDER BY id`). */
	public function realPorts(int $device_id): array {
		$out = [];
		foreach ($this->portsOf($device_id) as $id => $info) {
			if ($info['real']) {
				$out[$id] = $this->attrs($id);
			}
		}

		return $out;
	}

	/** The ids of all Ports of a Device, in the order of the ids. */
	public function portIds(int $device_id): array {
		return array_keys($this->portsOf($device_id));
	}

	/** Does the Device have a real Port (`isFalse(attrs.pseudo)`: the key is there and false)? */
	public function hasRealPort(int $device_id): bool {
		foreach ($this->portsOf($device_id) as $info) {
			if ($info['real']) {
				return true;
			}
		}

		return false;
	}

	/** The number of Ports that have this Port as their LAG (`SELECT COUNT(*) FROM topo_nodes WHERE lag_id = ?`). */
	public function lagMembers(int $lag_port_id): int {
		$this->ensure();

		return $this->lag_count[$lag_port_id] ?? 0;
	}

	/** The LAG of the Ports of a Device was rewritten by SQL: read it again (one statement). */
	public function refreshDeviceLags(int $device_id): void {
		if (!$this->loaded) {
			return;
		}
		$stmt = $this->run->pdo->prepare("SELECT id, lag_id FROM topo_nodes WHERE device_id = ? AND type = 'port'");
		$stmt->execute([$device_id]);
		foreach ($stmt->fetchAll(IngestDb::FETCH_NUM) as [$id, $lag]) {
			$id = (int) $id;
			$lag = $lag === null ? null : (int) $lag;
			$before = $this->lag_id[$id] ?? null;
			if ($before === $lag) {
				continue;
			}
			if ($before !== null) {
				$this->lag_count[$before] = max(0, ($this->lag_count[$before] ?? 1) - 1);
			}
			if ($lag !== null) {
				$this->lag_count[$lag] = ($this->lag_count[$lag] ?? 0) + 1;
			}
			$this->lag_id[$id] = $lag;
		}
	}

	// ---- identity keys ----

	private function addKey(int $device_id, string $key, string $kind, int $replaced): void {
		$this->key_holders[$key][$replaced][$device_id] = true;
		$this->device_keys[$device_id][$key] = [$kind, $replaced];
	}

	/** The Devices that hold a key (`keyHolders()` of IngestKeys), ordered by id. */
	public function keyHolders(string $key, bool $replaced): array {
		$this->ensure();
		$ids = array_keys($this->key_holders[$key][$replaced ? 1 : 0] ?? []);
		sort($ids);

		return $ids;
	}

	public function deviceHasKind(int $device_id, string $kind): bool {
		$this->ensure();
		foreach ($this->device_keys[$device_id] ?? [] as [$k_kind]) {
			if ($k_kind === $kind) {
				return true;
			}
		}

		return false;
	}

	public function deviceHoldsKey(int $device_id, string $key): bool {
		$this->ensure();

		return isset($this->device_keys[$device_id][$key]);
	}

	/** A key row was inserted. */
	public function noteKeyInserted(int $device_id, string $key, string $kind, bool $replaced): void {
		if (!$this->loaded) {
			return;
		}
		if (isset($this->type[$device_id])) {
			$this->addKey($device_id, $key, $kind, $replaced ? 1 : 0);
		}
	}

	/** The key rows of a Device were rewritten by SQL (a bulk delete, `replaced` set): read them again (one statement). */
	public function refreshDeviceKeys(int $device_id): void {
		if (!$this->loaded) {
			return;
		}
		foreach ($this->device_keys[$device_id] ?? [] as $key => [$kind, $replaced]) {
			unset($this->key_holders[$key][$replaced][$device_id]);
		}
		unset($this->device_keys[$device_id]);
		$q_key = $this->run->q_key;
		$stmt = $this->run->pdo->prepare("SELECT {$q_key}, kind, replaced FROM topo_identity_keys WHERE device_id = ?");
		$stmt->execute([$device_id]);
		foreach ($stmt->fetchAll(IngestDb::FETCH_NUM) as $row) {
			if (isset($this->type[$device_id])) {
				$this->addKey($device_id, (string) $row[0], (string) $row[1], (int) $row[2]);
			}
		}
	}

	// ---- observations ----

	private function putObservation(array $row): void {
		$id = (int) $row['id'];
		$claim = $row['itemid']."\0".$row['local_port_ref']."\0".$row['remote_key'];
		$this->obs[$claim] = $row;
		$this->obs_claim[$id] = $claim;
		$this->obs_of_item[(int) $row['itemid']][$id] = true;
	}

	/** The observation of a claim (itemid, local_port_ref, remote_key) as the statement of IngestStore::observation() read it, or null. */
	public function observationOf(int $itemid, string $local_port_ref, string $remote_key): ?array {
		$this->ensure();

		return $this->obs[$itemid."\0".$local_port_ref."\0".$remote_key] ?? null;
	}

	/** The ids of the observations of a rule (`SELECT id FROM topo_observations WHERE itemid = ?`). */
	public function observationIdsOfItem(int $itemid): array {
		$this->ensure();
		$ids = array_keys($this->obs_of_item[$itemid] ?? []);
		sort($ids);

		return $ids;
	}

	/** An observation was inserted or updated: $row has the columns of the read above, with the id. */
	public function noteObservation(array $row): void {
		if (!$this->loaded) {
			return;
		}
		$this->putObservation($row);
	}

	/** Observations were deleted by id. */
	public function noteObservationsDeleted(array $ids): void {
		if (!$this->loaded) {
			return;
		}
		foreach ($ids as $id) {
			$id = (int) $id;
			if (isset($this->obs_claim[$id])) {
				$row = $this->obs[$this->obs_claim[$id]] ?? null;
				unset($this->obs[$this->obs_claim[$id]], $this->obs_claim[$id]);
				if ($row !== null) {
					unset($this->obs_of_item[(int) $row['itemid']][$id]);
				}
			}
		}
	}
}
