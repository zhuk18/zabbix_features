CREATE TABLE IF NOT EXISTS topo_nodes (
	id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
	type VARCHAR(32) NOT NULL,
	host_ref BIGINT UNSIGNED NULL,
	proxy_ref BIGINT UNSIGNED NULL,
	-- Set only when type='port' — the owning Device's topo_nodes.id. Port->Device is a stable 1:many
	-- relationship, so it's a plain FK column rather than a generic topo_edges row (see
	-- mysql_migrate_device_id.sql's header comment for why this replaced the old 'part_of' edge type).
	device_id BIGINT UNSIGNED NULL,
	-- Set only when type='port' and it is a member of a LAG — the LAG Port's topo_nodes.id. ON DELETE SET
	-- NULL, not CASCADE: member ports are real interfaces that survive their LAG (see
	-- mysql_migrate_lag_id.sql). Target's attrs.if_type = 'lag' is enforced by ingest.php, not here.
	lag_id BIGINT UNSIGNED NULL,
	-- Set only when type='device' — the Host/Proxy topo_nodes.id this Device is represented by. Plain
	-- self-referential FK, not a topo_edges row (see mysql_migrate_represented_by.sql's header comment
	-- for why this replaced the old 'represented_by' edge type). matched_by/at are provenance for the
	-- CURRENT representation only — both NULL exactly when represented_by_node_id is NULL (topology-1-model.md "`represented_by` (Device → Host or Proxy)").
	represented_by_node_id BIGINT UNSIGNED NULL,
	represented_by_matched_by VARCHAR(16) NULL,
	represented_by_at INT UNSIGNED NULL,
	attrs JSON NOT NULL,
	created_at INT UNSIGNED NOT NULL DEFAULT 0,
	updated_at INT UNSIGNED NOT NULL DEFAULT 0,
	PRIMARY KEY (id),
	KEY topo_nodes_1 (type),
	KEY idx_topo_nodes_device_id (device_id),
	KEY idx_topo_nodes_lag_id (lag_id),
	UNIQUE KEY topo_nodes_host_ref_uq (host_ref),
	UNIQUE KEY topo_nodes_proxy_ref_uq (proxy_ref),
	UNIQUE KEY topo_nodes_represented_by_node_id_uq (represented_by_node_id),
	CONSTRAINT topo_nodes_1 FOREIGN KEY (host_ref) REFERENCES hosts (hostid) ON DELETE CASCADE,
	CONSTRAINT topo_nodes_3 FOREIGN KEY (proxy_ref) REFERENCES proxy (proxyid) ON DELETE CASCADE,
	CONSTRAINT topo_nodes_4 FOREIGN KEY (device_id) REFERENCES topo_nodes (id) ON DELETE CASCADE,
	CONSTRAINT topo_nodes_5 FOREIGN KEY (represented_by_node_id) REFERENCES topo_nodes (id) ON DELETE SET NULL,
	CONSTRAINT topo_nodes_6 FOREIGN KEY (lag_id) REFERENCES topo_nodes (id) ON DELETE SET NULL
) ENGINE=InnoDB;

-- The old physical_link_src/physical_link_dst STORED GENERATED COLUMNS (MySQL has no partial unique
-- index, so a constrained edge type used to be projected into its own column with the UNIQUE on
-- that — see mysql_migrate_uniqueness.sql's header comment for the original rationale) are gone:
-- `represented_by` has since moved off topo_edges entirely onto topo_nodes.represented_by_node_id
-- (see the comment above and mysql_migrate_represented_by.sql), so topo_edges effectively holds only
-- `physical_link` rows now — `member_of_lag` (as written by database/topology/seed.php) is stale,
-- dead-on-write code that nothing in the read path (CTopologyPrototype.php, ingest.php) queries for;
-- flagged separately, not fixed here, since it's a different problem than this schema simplification.
-- With one live edge type left, generating a type-filtered duplicate of src_id/dst_id just to hang a
-- UNIQUE off of achieves nothing a plain UNIQUE(src_id, dst_id) doesn't already give for free — see
-- mysql_migrate_simplify_physical_link_uniqueness.sql for the migration off the old columns.
CREATE TABLE IF NOT EXISTS topo_edges (
	id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
	type VARCHAR(32) NOT NULL,
	src_id BIGINT UNSIGNED NOT NULL,
	dst_id BIGINT UNSIGNED NOT NULL,
	attrs JSON NOT NULL,
	created_at INT UNSIGNED NOT NULL DEFAULT 0,
	PRIMARY KEY (id),
	KEY topo_edges_1 (src_id, type),
	KEY topo_edges_2 (dst_id, type),
	UNIQUE KEY topo_edges_src_dst_uq (src_id, dst_id),
	CONSTRAINT topo_edges_1 FOREIGN KEY (src_id) REFERENCES topo_nodes (id) ON DELETE CASCADE,
	CONSTRAINT topo_edges_2 FOREIGN KEY (dst_id) REFERENCES topo_nodes (id) ON DELETE CASCADE
) ENGINE=InnoDB;

-- topo_observations: the evidence behind NEIGHBORS rows of LLD snapshots (topology-1-model.md "Observations").
-- Edges are results, observations are evidence: one row per (rule, local port, remote identity), mirroring
-- the LATEST snapshot of each NEIGHBORS rule. Rows are written by ingest.php only.
--
-- edge_id/device_id are ON DELETE SET NULL (a deleted edge or Device must not delete the evidence that
-- pointed at it); itemid/local_port_id cascade (the rule or the local port is gone, so is its evidence).
CREATE TABLE IF NOT EXISTS topo_observations (
	id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
	itemid BIGINT UNSIGNED NOT NULL,
	-- task 213: the observation row (topo_lld_row, written by LLD) that this result is of; the result goes with the row (CASCADE). Written by the run only.
	row_id BIGINT UNSIGNED NOT NULL,
	-- task 214: the row that holds the claim when this result is a `duplicate_claim` (the first row by the LLD sort order); NULL otherwise
	claim_row_id BIGINT UNSIGNED NULL,
	-- the claim: the row's reference to the reporter's port (`ifindex:<n>` or `num:<n>`), as the row gives it, normalized (topology-1-model.md §6.7.6, §7.1)
	local_port_ref VARCHAR(64) NOT NULL,
	-- the reporter's Port as §6.7.6 resolves it; NULL only for a row that is not resolved (an `old_snapshot` row; `local_port_unresolved` is not an observation yet)
	local_port_id BIGINT UNSIGNED NULL,
	remote_key VARCHAR(300) NOT NULL,
	remote_attrs JSON NOT NULL,
	outcome VARCHAR(32) NOT NULL,
	edge_id BIGINT UNSIGNED NULL,
	device_id BIGINT UNSIGNED NULL,
	-- topology-1-model.md "Observations": how precisely the far end was identified ('port' / 'device'; NULL when
	-- no link was made) and, for 'device', why the far port is unknown (the link's far_port_reason).
	-- precision_lower = 1: the observation confirms a port-level link only at device level (topology-1-model.md "Lost precision").
	link_precision VARCHAR(8) NULL,
	far_port_reason VARCHAR(32) NULL,
	precision_lower TINYINT UNSIGNED NOT NULL DEFAULT 0,
	first_seen INT UNSIGNED NOT NULL,
	last_seen INT UNSIGNED NOT NULL,
	PRIMARY KEY (id),
	KEY topo_observations_claim (itemid, local_port_ref, remote_key),
	UNIQUE KEY topo_observations_5 (row_id),
	KEY topo_observations_1 (outcome),
	KEY topo_observations_2 (local_port_id),
	KEY topo_observations_3 (edge_id),
	KEY topo_observations_4 (device_id),
	CONSTRAINT topo_observations_1 FOREIGN KEY (itemid) REFERENCES items (itemid) ON DELETE CASCADE,
	CONSTRAINT topo_observations_2 FOREIGN KEY (local_port_id) REFERENCES topo_nodes (id) ON DELETE CASCADE,
	CONSTRAINT topo_observations_3 FOREIGN KEY (edge_id) REFERENCES topo_edges (id) ON DELETE SET NULL,
	CONSTRAINT topo_observations_4 FOREIGN KEY (device_id) REFERENCES topo_nodes (id) ON DELETE SET NULL,
	CONSTRAINT topo_observations_5 FOREIGN KEY (row_id) REFERENCES topo_lld_row (topo_lld_rowid) ON DELETE CASCADE,
	CONSTRAINT topo_observations_6 FOREIGN KEY (claim_row_id) REFERENCES topo_lld_row (topo_lld_rowid) ON DELETE SET NULL
) ENGINE=InnoDB;

-- topo_identity_keys: the identity keys of a Device (topology-1-model.md "Identity keys and segments"). One Device holds a set of keys; the scope belongs to
-- the key: `chassis:mac:<mac>` (global), `chassis:<type>:<segment>:<value>`, `ip:<segment>:<addr>`. Not unique on the key itself, so a value that
-- several Devices already hold (old data) stays representable. `replaced` = 1: a chassis the Device had before an operator merge or
-- "accept new chassis"; it finds the Device only when no other key does. Rows go with the Device (ON DELETE CASCADE).
CREATE TABLE IF NOT EXISTS topo_identity_keys (
	device_id BIGINT UNSIGNED NOT NULL,
	`key` VARCHAR(300) NOT NULL,
	kind VARCHAR(16) NOT NULL,
	first_seen INT UNSIGNED NOT NULL DEFAULT 0,
	replaced TINYINT NOT NULL DEFAULT 0,
	PRIMARY KEY (device_id, `key`),
	KEY topo_identity_keys_1 (`key`),
	CONSTRAINT topo_identity_keys_1 FOREIGN KEY (device_id) REFERENCES topo_nodes (id) ON DELETE CASCADE
) ENGINE=InnoDB;

-- topo_run: the run row (topology-1-model.md §6.1, 2.65, task 087). One row (id 1). The run lock: a run or an operator write action takes it with one conditional UPDATE
-- (`owner` = '' or `heartbeat` older than the timeout) and updates `heartbeat` while it works. `requested_at` > 0: a run is requested and no run has taken the request.
-- `status`, `started_at`, `finished_at`, `started_by`, `run_id`, `error`, `summary` are the last run (the source of GET /topo/ingest/status); `summary` is the run summary of §6.11 as JSON.
CREATE TABLE IF NOT EXISTS topo_run (
	id TINYINT UNSIGNED NOT NULL,
	status VARCHAR(16) NOT NULL DEFAULT 'idle',
	owner VARCHAR(190) NOT NULL DEFAULT '',
	heartbeat INT UNSIGNED NOT NULL DEFAULT 0,
	requested_at INT UNSIGNED NOT NULL DEFAULT 0,
	requested_by VARCHAR(100) NOT NULL DEFAULT '',
	-- 2.146 (task 159): why a run is requested ('data', 'timer', 'user'), why the last run started (the reason of the request it took), when the executor was last seen (`executor_missing`)
	requested_reason VARCHAR(16) NOT NULL DEFAULT '',
	executor_seen_at INT UNSIGNED NOT NULL DEFAULT 0,
	started_at INT UNSIGNED NOT NULL DEFAULT 0,
	finished_at INT UNSIGNED NOT NULL DEFAULT 0,
	started_by VARCHAR(100) NOT NULL DEFAULT '',
	started_reason VARCHAR(16) NOT NULL DEFAULT '',
	-- topology-12 §7.1: automatic-run crash guard; the mark is JSON retained after crash detection until a new run starts.
	automatic_runs_stopped TINYINT UNSIGNED NOT NULL DEFAULT 0,
	crash_mark LONGTEXT NULL,
	run_id VARCHAR(32) NOT NULL DEFAULT '',
	error TEXT NULL,
	summary LONGTEXT NULL,
	-- 2.133 (task 145; model §6.7.8 "One version for the installation"): the version of the normalization rules of the stored identity keys and decision records. It must equal
	-- CTopologyDecisionRules::NORM_VERSION (the default here is that constant: test_norm_version.php checks it); a run does not start while it is older (normalization_upgrade.php converts and writes the new one).
	norm_version INT NOT NULL DEFAULT 1,
	PRIMARY KEY (id)
) ENGINE=InnoDB;
INSERT IGNORE INTO topo_run (id) VALUES (1);

-- topo_run_mark: the crash mark of the run that the C topology manager (server/012) keeps while it works (topology-12 §7.1). One row (id 1). The manager writes the mark of the next step in the transaction
-- that commits a step, so the mark is not in `topo_run`: a work transaction must not lock the run row, which the heartbeat is written to. After a crash is detected the mark goes into `topo_run.crash_mark`.
-- `owner` is the fence (topology-10 §2 "Run lock", topology-12 §7.1 item 1, D101): the token of the run or the action that holds the lease. A run or an action writes its token here (a short transaction of its own)
-- right after it takes the lease, and every transaction that writes the model starts with `SELECT owner FROM topo_run_mark WHERE id=1 FOR UPDATE` and stops when the value is not its token.
CREATE TABLE IF NOT EXISTS topo_run_mark (
	id TINYINT UNSIGNED NOT NULL,
	crash_mark LONGTEXT NULL,
	owner VARCHAR(190) NOT NULL DEFAULT '',
	PRIMARY KEY (id)
) ENGINE=InnoDB;
INSERT IGNORE INTO topo_run_mark (id) VALUES (1);

-- topo_run_input: the rows_hash of each snapshot that the last runs read (topology-1-model.md §12.7 "Behind the data", 2.67, task 088). A full run replaces all rows, a partial run the rows of
-- its reporters, a failed run writes nothing, a reporter with a failed step gets no rows. GET /topo/ingest/status counts the hosts whose usable snapshot has another hash or no row.
CREATE TABLE IF NOT EXISTS topo_run_input (
	itemid BIGINT UNSIGNED NOT NULL,
	rows_hash VARCHAR(64) NOT NULL DEFAULT '',
	PRIMARY KEY (itemid),
	CONSTRAINT topo_run_input_1 FOREIGN KEY (itemid) REFERENCES items (itemid) ON DELETE CASCADE
) ENGINE=InnoDB;

-- topo_decision: the identity decisions of the operator as records by natural keys (topology-1-model.md §6.7.8, 2.106, task 129; FR-0 decisions 12, 13, 18). Ingest reads them in every run;
-- only operator actions write them. A record never names a nodeid: key_a and key_b are natural keys of a Device (§6.7.8: its strongest identity key, else `port:<reporter hostid>:<port name key>:<name key>`).
--   merge          key_a = the kept Device, key_b = the removed one, keys_b = every key of the removed Device at the time of the merge (JSON list)
--   not_same       key_a, key_b = the two Devices that are not the same device
--   accept_chassis key_a = the old chassis key of the reporter's Device, key_b = its new chassis key
--   associate      key_a = the Device, hostid or proxyid = the host or proxy that represents it (represented_by_matched_by = manual)
-- 2.133 (task 145): no version per record. The version of the normalization rules is one value for the installation, `topo_run.norm_version`. The rows of hostid and proxyid go with the host or proxy.
CREATE TABLE IF NOT EXISTS topo_decision (
	decisionid BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
	kind VARCHAR(16) NOT NULL,
	key_a VARCHAR(255) NOT NULL,
	key_b VARCHAR(255) NULL,
	hostid BIGINT UNSIGNED NULL,
	proxyid BIGINT UNSIGNED NULL,
	keys_b TEXT NULL,
	created_at INT UNSIGNED NOT NULL,
	created_by BIGINT UNSIGNED NULL,
	PRIMARY KEY (decisionid),
	KEY topo_decision_1 (kind),
	KEY topo_decision_2 (key_a),
	KEY topo_decision_3 (hostid),
	KEY topo_decision_4 (proxyid),
	CONSTRAINT topo_decision_1 FOREIGN KEY (hostid) REFERENCES hosts (hostid) ON DELETE CASCADE,
	CONSTRAINT topo_decision_2 FOREIGN KEY (proxyid) REFERENCES proxy (proxyid) ON DELETE CASCADE
) ENGINE=InnoDB;

-- 2.195 (task 055, §6.12): -- topo_crawl_target: one row per discovery rule in topology mode and Device, replaced for a rule by the run manager after each run (zbx_topology_targets_record). Not a history: only the last run.
-- reason: target | has_host | no_host | duplicate | no_address | not_routable | outside | in_use | other; address = the address that was looked at (NULL: the Device has none); clock = the run.
CREATE TABLE IF NOT EXISTS topo_crawl_target (
	druleid BIGINT UNSIGNED NOT NULL,
	deviceid BIGINT UNSIGNED NOT NULL,
	address VARCHAR(255) NULL,
	reason VARCHAR(16) NOT NULL,
	clock INT UNSIGNED NOT NULL,
	PRIMARY KEY (druleid, deviceid),
	KEY topo_crawl_target_1 (deviceid),
	KEY topo_crawl_target_2 (druleid, reason),
	CONSTRAINT topo_crawl_target_1 FOREIGN KEY (druleid) REFERENCES drules (druleid) ON DELETE CASCADE,
	CONSTRAINT topo_crawl_target_2 FOREIGN KEY (deviceid) REFERENCES topo_nodes (id) ON DELETE CASCADE
) ENGINE=InnoDB;
