<?php

declare(strict_types=1);

require_once __DIR__.'/IngestDb.php';      // the constants of the fetch modes and the exception (task 157): the run and the tests that give it a PDO read the same ones

/**
 * IngestRun — the state of one run, passed to the step modules (topology-1-model.md §6.0, §6.8).
 *
 * What the closures of ingest.php shared before is a property here: the connection, the clock, the run summary (§6.11), the tables that a step fills for a later
 * step (the reporters' addresses, the claims of a port, the duplicate candidates, ...). A module reads and writes only what its input and output name.
 * The step modules are properties too (`$run->keys`, ...), so a step reaches another step through the run.
 */
class IngestRun {
	public $pdo;      // IngestDb (or a PDO in a test)
	public int $now;
	/** the quoted name of the column `key` of topo_identity_keys (it is a reserved word) */
	public string $q_key;
	/** the run summary (the status file: model "Run summary") */
	public array $summary = [];
	/** the run_id of this run (the run row, the status file): the cause of a link that this run supersedes (model §4.2 `superseded_run`, 2.159); empty in a test without a run */
	public string $run_id = '';
	/** the duplicate candidates and the chassis changes of the run (IngestIdentify; the marks, model §6.7.5, are made from them at the end) */
	public array $duplicate_candidates = [];
	public array $chassis_changes = [];
	/** local port node id => the Devices without a chassis that have it as scope_port (IngestIdentify::loadPortScope); null until the first claim without a chassis needs it */
	public ?array $port_scope = null;
	/** "hostid|local port" => the claims with a chassis of this run (pass B resolves them first, §6.5) */
	public array $port_chassis_claims = [];
	public array $pass_b_done = [];       // claim key (rule, local port, remote key) => the part of pass B that decided it (2.56: the claims without a chassis are walked in two parts)
	/** segment => address => [hostid => true]: the SNMP interface addresses of the reporters identified in this run; hostid => the Device of that reporter */
	public array $reporter_by_address = [];
	public array $reporter_device_of = [];
	/** MAC (normal form) => [hostid => true]: the port MACs of the reporters of this run (IngestIdentify::buildPortMacs, after pass A; §6.7.1 row 1, 2.169); null until built */
	public ?array $port_macs = null;
	/** the link candidates of all the reporters of the run, and their NEIGHBORS snapshots: IngestObserve fills them in pass B, IngestLinks resolves them (§6.8) */
	public array $link_candidates = [];
	public array $neighbor_snapshots = [];
	/** a reporter with a failed step is failed for the rest of the run (§6.8): hostid => true; the itemids of its NEIGHBORS snapshots whose links are held */
	public array $failed_hosts = [];
	public array $frozen_itemids = [];
	/** the freshness threshold in seconds, read once per run through topology_freshness.inc.php (§8.8); a snapshot older than that is old (§6.2) */
	public int $fresh_seconds = 604800;
	/** the limit of neighbors on one reporter port (§6.7.7), read once per run through topology_freshness.inc.php; hostid => [if_index => the number of neighbors] of the limited ports */
	public int $port_neighbors_max = 32;
	public array $limited_ports = [];
	/** hostid => segment, read once per host per run (IngestKeys::segmentOf) */
	public array $run_segments = [];

	/** the prepared statements of topo_nodes and topo_edges */
	public $insert_node;
	public $insert_port_node;
	public $update_node;
	public $insert_edge;

	public IngestKeys $keys;
	public IngestStore $store;
	public IngestData $data;      // task 154: the structure of the data that the run reads again and again (IngestData)
	public IngestIdentify $identify;
	public IngestFarPort $farport;
	public IngestLinks $links;
	public IngestObserve $observe;
	public IngestSelf $own;
	public IngestMarks $marks;
	public IngestDecisions $decisions;

	public function __construct($pdo, int $now, string $q_key) {
		$this->pdo = $pdo;
		$this->now = $now;
		$this->q_key = $q_key;
	}
}
