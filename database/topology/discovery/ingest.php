#!/usr/bin/env php
<?php

declare(strict_types=1);

/**
 * ingest.php — topology discovery "ingest" component (topology-1-model.md "Ingest").
 *
 * Reads the LLD snapshots (topo_lld_snapshot: the rows of discovery rules with a topology_type, written by the server, from the native step or from
 * "Topology by push"), applies the reconciliation rules (topology-1-model.md "Far Device": upsert by identity key; the inventory MAC match
 * of Devices to Hosts (§10.2); never-delete-on-unlink; manual links are never downgraded (§9.2)), and writes to topo_nodes/topo_edges.
 * There is no other input (the Trapper blob path was removed, model §5.7).
 *
 * Runs standalone against the topology tables with plain PDO — the same approach as
 * database/topology/seed.php — rather than bootstrapping Zabbix's full DB/API layer
 * (GOTCHAS.md #8) for a one-off CLI script. $promote() is a byte-for-byte-equivalent reimplementation of
 * CTopologyPrototype::promote() — see the comment on it for the exact correspondence. Keep it that way: don't let this drift into
 * a second, subtly different set of rules.
 *
 * host_inventory (macaddress_a/macaddress_b) is read by SQL: a run has no Zabbix API user, only the database.
 *
 * Reporters are the hosts that have a usable snapshot (topology-1-model.md "Reporters and usable snapshots"), found in the database.
 * --zabbix-host is an optional operator filter to scope a run to specific host(s) (e.g. ad-hoc testing); omitting it runs everything.
 *
 * Usage:
 *   ingest.php [--zabbix-conf <file>] [--zabbix-host <host> ...] [--if-requested] [--memory-limit <size>]   (the connection: ui/conf/zabbix.conf.php; for the lab and the tests --pdo-dsn <dsn> --pdo-user <user>
 *   [--pdo-password <password>] override the server, database and login)
 *   --if-requested: run only when a run is requested (the UI button, "accept discovery"); else exit 0 at once. The process that executes the runs calls it (model §6.1; which process is open, FR-0 question 13).
 *   (the same settings may come from TOPOLOGY_PDO_DSN / _USER / _PASSWORD; since task 157 they only OVERRIDE the settings of ui/conf/zabbix.conf.php, which the run reads itself, so nothing
 *   secret is on the command line.)
 */

function fail(string $message): void {
	fwrite(STDERR, $message."\n");
	exit(1);
}

$options = getopt('', ['pdo-dsn:', 'pdo-user:', 'pdo-password:',
	'memory-limit:', 'worker', 'worker-poll:', 'worker-min-interval:', 'zabbix-conf:', 'zabbix-host:', 'profile:', 'reporter-order:', 'fail-pass-b:', 'pause-before-pass-b:', 'if-requested', 'help']);

if (isset($options['help'])) {
	fwrite(STDOUT, "See the file header for usage.\n");
	exit(0);
}

// The memory limit of the run (task 157 part 4; server/003: a run that hits a too small `memory_limit` dies in the middle with a fatal error). `--memory-limit <size>` or TOPOLOGY_MEMORY_LIMIT
// ("512M", "2G", "-1" for none), set here, at the very start, whatever php.ini says (the CLI of the web image has 128M, the frontend's own minimum, which a run of 300 reporters passes at 262 MB).
// Default 2G: the run needs about 0.4 GB at 300 reporters and 0.8 GB at 600 (task 154: the data of the run is kept in memory; the estimate at the release 1 target of 1 000 reporters is 0.8 to 1 GB),
// so 2G is twice the estimate; the limit is a ceiling, not an allocation.
const INGEST_MEMORY_LIMIT_DEFAULT = '2G';
$memory_limit = (string) ($options['memory-limit'] ?? (getenv('TOPOLOGY_MEMORY_LIMIT') ?: INGEST_MEMORY_LIMIT_DEFAULT));
if (preg_match('/^(-1|[1-9][0-9]*[KMGkmg]?)$/', $memory_limit) !== 1) {
	fail("--memory-limit \"{$memory_limit}\" is not a size (a number with K, M or G, or -1).");
}
if (ini_set('memory_limit', $memory_limit) === false) {
	fail("The memory limit \"{$memory_limit}\" could not be set.");
}

// ---- Run exclusion + status (topology-1-model.md "Runs", "Run summary"). The run lock is the row of the table topo_run (task 087, §6.1): one conditional UPDATE takes it, the heartbeat
// keeps it, and a lock whose heartbeat is older than the timeout is free. The database is the one thing every caller shares (the CLI and the web server's PHP-FPM have different
// temporary directories). The status of the run is in the same row (the page reads it there); the status FILE in sys_get_temp_dir() is kept for the CLI's own caller (the lab, the tests). ----

require_once __DIR__.'/../topology_contradiction.inc.php';
require_once __DIR__.'/../topology_freshness.inc.php';        // the one definition of the freshness threshold (§8.8)
require_once __DIR__.'/../topology_json.inc.php';              // the SQL conditions on JSON attrs that give one result on MariaDB and MySQL 8.4 (§18, 2.111)
require_once __DIR__.'/../topology_run.inc.php';               // the run row: the run lock, the request, the heartbeat (§6.1)
require_once __DIR__.'/ingest/TopologyNormalize.php';          // the step Normalize (model §6.0)
require_once __DIR__.'/ingest/IngestProfile.php';
require_once __DIR__.'/ingest/IngestWorker.php';                // the worker (task 159): `--worker`
require_once __DIR__.'/ingest/IngestDb.php';                    // the database connection of the run over the layer of the frontend (task 157)              // --profile <file>: the time of the statements per stage and step (task 146); timing only
require_once __DIR__.'/ingest/IngestRun.php';                  // the state of a run, the step modules
require_once __DIR__.'/ingest/IngestKeys.php';
require_once __DIR__.'/ingest/IngestStore.php';
require_once __DIR__.'/ingest/IngestData.php';
require_once __DIR__.'/ingest/IngestDecisions.php';
require_once __DIR__.'/ingest/IngestIdentify.php';
require_once __DIR__.'/ingest/IngestFarPort.php';
require_once __DIR__.'/ingest/IngestLinks.php';
require_once __DIR__.'/ingest/IngestObserve.php';
require_once __DIR__.'/ingest/IngestSelf.php';
require_once __DIR__.'/ingest/IngestMarks.php';

// task 157 part 3: CTopologyRunSummary, CTopologyDecisionRules and CTopologyAddress (the run summary, the natural key of a Device, the decoder of the addresses) are shared with the page: they stay in
// ui/include/classes/topology/, the one place the frontend's autoloader loads them from (IngestDb::load() registers it, before the connection); the run names no file of ui/ any more
define('TOPOLOGY_INGEST_RUNTIME_DIR', sys_get_temp_dir());
const INGEST_STATUS_FILE = TOPOLOGY_INGEST_RUNTIME_DIR.'/topology-ingest-status.json';
// Identifies this run in the status file: a caller that has just started a run can tell "my run" from the previous
// one (started_at has a resolution of one second, so two runs can share it).
define('INGEST_RUN_ID', bin2hex(random_bytes(6)));
define('INGEST_STARTED_FLOAT', microtime(true));
// Who started the run (§12.7; 2.149, FR-C V-18): the web user name that the page passes in the environment, else Zabbix server (a run is requested by a user or by Zabbix server; it is not "started by CLI").
define('INGEST_STARTED_BY', (string) (getenv('TOPOLOGY_STARTED_BY') ?: 'Zabbix server'));

/** The lock connection (a second connection of the run: its UPDATEs are never part of a transaction of the run) and the owner token of the lock this run holds; null: not held. */
$lock_pdo = null;
$run_owner = null;
$last_heartbeat = 0;

/** The longest time between two heartbeat updates of this run (the take of the lock and the final status count as updates), and the step whose tick closed it (§6.1 "Heartbeat gap"). */
$heartbeat_gap_max = 0;
$heartbeat_gap_step = '';

/** The heartbeat of the run (§6.1), at most every TOPOLOGY_RUN_HEARTBEAT_EVERY seconds; a run whose lock was taken by another (the timeout passed) stops. $step names the place of the tick. */
function ingest_tick(string $step = ''): void {
	global $lock_pdo, $run_owner, $last_heartbeat, $heartbeat_gap_max, $heartbeat_gap_step;

	if ($run_owner === null || time() - $last_heartbeat < TOPOLOGY_RUN_HEARTBEAT_EVERY) {
		return;
	}
	$now = time();
	if ($now - $last_heartbeat > $heartbeat_gap_max) {
		$heartbeat_gap_max = $now - $last_heartbeat;
		$heartbeat_gap_step = $step;
	}
	$last_heartbeat = $now;
	$profile_at = microtime(true);
	$alive = TopologyRunRow::heartbeat($lock_pdo, $run_owner, $last_heartbeat);
	IngestProfile::coordination('heartbeat: UPDATE topo_run', microtime(true) - $profile_at);
	if (!$alive) {
		$run_owner = null;
		fail('The run lock was taken by another run (the heartbeat timed out); this run stops.');
	}
}

/**
 * The time of each ingest stage (model §6.0, §6.11 `stats.stages`, 2.110): the clock of the run is always in one of the stages Normalize, Self, Observe, Reconcile and the closing work; a call
 * moves it to the next one and adds the time since the last call to the stage that ends. Normalize = from the start of the run to pass A (reading and normalizing the snapshots, the claims of
 * the reporters' own keys); Self = pass A; Observe = pass B (the rows of every reporter up to the link decision); Reconcile = the link decision of all claims (`resolveLinks`); the closing work
 * = everything after it (the stale observations, the inventory match, last seen, the duplicate candidates, `topo_run_input`, the run summary). The sum is `stats.seconds`.
 */
$ingest_stage = 'normalize';
$ingest_stage_at = INGEST_STARTED_FLOAT;
$ingest_stages = ['normalize' => 0.0, 'self' => 0.0, 'observe' => 0.0, 'reconcile' => 0.0, 'closing' => 0.0];
if (isset($options['profile'])) {
	IngestProfile::start((string) $options['profile'], INGEST_STARTED_FLOAT);
}
function ingest_stage(string $to): void {
	global $ingest_stage, $ingest_stage_at, $ingest_stages;

	$now = microtime(true);
	$ingest_stages[$ingest_stage] += $now - $ingest_stage_at;
	$ingest_stage = $to;
	$ingest_stage_at = $now;
	IngestProfile::stage($to);
}

function write_status(array $status): void {
	global $lock_pdo, $run_owner, $zabbix_host_filter;

	global $run_started_reason, $run_started_by;
	$status['run_id'] = INGEST_RUN_ID;
	$status['started_by'] = $run_started_by ?? INGEST_STARTED_BY;      // 2.149: the user of a `user` request, else Zabbix server (the status file and the text say what the row says)
	$status['started_reason'] = $run_started_reason !== '' ? $run_started_reason : null;      // 2.146: the reason of the request that this run took (data, timer, user)
	// the run row, for the run that holds the lock: the final status also frees the lock
	$profile_at = microtime(true);
	if ($run_owner !== null && $lock_pdo !== null) {
		try {
			// task 187: the final status and the release of the lock are one statement (a run that is still `running` only writes the status); a partial run is not the last run of the page
			// (§6.1, §12.7): the run row keeps the last full run
			if ($status['status'] !== 'running') {
				TopologyRunRow::finish($lock_pdo, $run_owner, !$zabbix_host_filter, (string) $status['status'], (int) ($status['finished_at'] ?? 0), $status['error'] ?? null,
					$status['summary'] === null ? null : json_encode($status['summary'], JSON_INVALID_UTF8_SUBSTITUTE | JSON_PARTIAL_OUTPUT_ON_ERROR));
				$run_owner = null;
			}
			elseif (!$zabbix_host_filter) {
				TopologyRunRow::write($lock_pdo, $run_owner, (string) $status['status'], (int) ($status['finished_at'] ?? 0), $status['error'] ?? null,
					$status['summary'] === null ? null : json_encode($status['summary'], JSON_INVALID_UTF8_SUBSTITUTE | JSON_PARTIAL_OUTPUT_ON_ERROR));
			}
		}
		catch (Throwable $exception) {
			fwrite(STDERR, 'WARNING: the run row was not written: '.$exception->getMessage()."\n");
		}
	}
	// Atomic-ish: write to a temp file then rename, so a concurrent GET /topo/ingest/status read never
	// sees a half-written file.
	$tmp = INGEST_STATUS_FILE.'.tmp';
	file_put_contents($tmp, json_encode($status, JSON_THROW_ON_ERROR));
	rename($tmp, INGEST_STATUS_FILE);
	IngestProfile::coordination('run row and status file', microtime(true) - $profile_at);      // the run row, the heartbeat and the serialization of the summary: coordination
}

/**
 * The end of a run (§12.7): the list "Needs attention" is added to the summary, the final status is written, the run summary is printed as text, and the exit code says
 * the result: 0 done, 3 done with warnings (the list is not empty), 1 failed.
 */
function finish_run(string $status, array $summary, ?string $error): void {
	global $pdo, $run_started_at;

	$rules = [];
	if ($ids = CTopologyRunSummary::itemIds($summary)) {
		try {
			foreach ($pdo->query('SELECT i.itemid, i.hostid, i.name AS rule, h.name AS host FROM items i JOIN hosts h ON h.hostid = i.hostid WHERE i.itemid IN ('.implode(',', $ids).')')
					->fetchAll(IngestDb::FETCH_ASSOC) as $row) {
				$rules[(int) $row['itemid']] = $row;
			}
		}
		catch (PDOException|IngestDbException $exception) {
			// a database that is only a stand-in of the Zabbix tables (a test): no names, the ids still tell where to look
			foreach ($pdo->query('SELECT itemid, hostid FROM items WHERE itemid IN ('.implode(',', $ids).')')->fetchAll(IngestDb::FETCH_ASSOC) as $row) {
				$rules[(int) $row['itemid']] = ['hostid' => $row['hostid'], 'host' => 'host '.$row['hostid'], 'rule' => 'rule '.$row['itemid']];
			}
		}
	}
	$summary['attention'] = CTopologyRunSummary::attention($summary, $rules);
	// the final status is the last heartbeat update (§6.1 "Heartbeat gap")
	global $last_heartbeat, $heartbeat_gap_max, $heartbeat_gap_step;
	if (time() - $last_heartbeat > $heartbeat_gap_max) {
		$heartbeat_gap_max = time() - $last_heartbeat;
		$heartbeat_gap_step = 'final';
	}
	global $ingest_stages;
	ingest_stage('closing');      // the clock stops here: the stages add up to `seconds`
	$summary['stats'] = ['seconds' => round(microtime(true) - INGEST_STARTED_FLOAT, 2), 'stages' => array_map(static fn (float $seconds): float => round($seconds, 2), $ingest_stages), 'peak_memory_bytes' => memory_get_peak_usage(true), 'memory_limit' => ini_get('memory_limit'), 'sql_queries' => IngestDb::$queries,
		'reporters' => $summary['reporters_processed'] ?? 0, 'heartbeat_gap_max_seconds' => $heartbeat_gap_max, 'heartbeat_gap_step' => $heartbeat_gap_step] + ($summary['snapshots_total'] ?? []);
	$final = ['status' => $status, 'started_at' => $run_started_at, 'finished_at' => time(), 'summary' => $summary, 'error' => $error];
	write_status($final);
	IngestProfile::finish($summary['stats']);
	$final['started_by'] = $GLOBALS['run_started_by'] ?? INGEST_STARTED_BY;
	$final['started_reason'] = $GLOBALS['run_started_reason'] !== '' ? $GLOBALS['run_started_reason'] : null;
	// task 169 (D53 item 3, API §9, FR-C V-20 item 1): the audit record of the run, by the run itself after its final status; not for a run scoped with --zabbix-host (the lab and the tests); a failure to
	// write it is a warning and never fails the run (CTopologyRunAudit)
	if (!$GLOBALS['zabbix_host_filter']) {
		// a database that is only a stand-in of the Zabbix tables (a test) has no audit log and no settings: no record, no warning
		$has_audit = true;
		try {
			$GLOBALS['pdo']->query('SELECT auditid FROM auditlog WHERE 1=0');
			$GLOBALS['pdo']->query('SELECT name FROM settings WHERE 1=0');
		}
		catch (Throwable $exception) {
			$has_audit = false;
		}
		$audit_error = $has_audit ? CTopologyRunAudit::record($final, INGEST_RUN_ID) : null;
		if ($audit_error !== null) {
			fwrite(STDERR, 'WARNING: the audit record of the run was not written: '.$audit_error."\n");
		}
	}
	echo "\n".CTopologyRunSummary::text($final);
	exit(CTopologyRunSummary::exitCode(CTopologyRunSummary::result($status, $summary)));
}

// The connection (task 157 part 1, D43): the run connects as the frontend does, with `ui/conf/zabbix.conf.php` (`--zabbix-conf` or TOPOLOGY_ZABBIX_CONF name another file), through the database
// layer of the frontend (IngestDb): TLS, the PostgreSQL schema and Vault are the frontend's. `--pdo-dsn`, `--pdo-user` and `--pdo-password` (and TOPOLOGY_PDO_DSN / _USER / _PASSWORD) stay as an
// OVERRIDE of the server, the port, the database and the user of that connection, for the lab and the tests (a test database has only the tables of the topology): the layer is still the frontend's,
// there is no PDO. The DSN is read for `host`, `port`, `dbname` and `unix_socket` (the socket is the default socket of mysqli).
$pdo_dsn = $options['pdo-dsn'] ?? getenv('TOPOLOGY_PDO_DSN') ?: null;
$pdo_user = $options['pdo-user'] ?? getenv('TOPOLOGY_PDO_USER') ?: null;
$pdo_password = $options['pdo-password'] ?? getenv('TOPOLOGY_PDO_PASSWORD') ?: '';
$zabbix_conf = $options['zabbix-conf'] ?? getenv('TOPOLOGY_ZABBIX_CONF') ?: __DIR__.'/../../../ui/conf/zabbix.conf.php';

$db_override = IngestDb::overrideFrom($pdo_dsn, $pdo_user, $pdo_password);

// Optional operator scoping — a filter on top of dynamic discovery, never a substitute for it (see the
// file header). Empty means "no filter": every host with a usable snapshot is a reporter.
$zabbix_host_filter = isset($options['zabbix-host']) ? (array) $options['zabbix-host'] : [];

// ---- Connect, then take the run lock (the very first thing a run does with the database) ----

try {
	IngestDb::load(__DIR__.'/../../../ui');
	$db_settings = IngestDb::settings($zabbix_conf, $db_override);
	$pdo = IngestDb::connect($db_settings, $db_override === []);
}
catch (Throwable $exception) {
	fail('Cannot connect to the database: '.$exception->getMessage());
}

// --worker (task 159 part 4, model 2.146 §6.1): the executor on the frontend side: it polls the run row and starts one full run at a time as a child process (`--if-requested`); no run here
if (isset($options['worker'])) {
	try {
		$worker_db = IngestDb::connect($db_settings, false)->unmeasured();
		TopologyRunRow::ensure($worker_db);
	}
	catch (Throwable $exception) {
		fail('Cannot use the run row (is the table topo_run there? mysql_migrate_run_row.sql): '.$exception->getMessage());
	}
	$passthrough = [];
	foreach (['zabbix-conf', 'pdo-dsn', 'pdo-user', 'memory-limit'] as $name) {
		if (isset($options[$name])) {
			array_push($passthrough, '--'.$name, (string) $options[$name]);
		}
	}
	$worker = new IngestWorker($worker_db, __FILE__, $passthrough, (int) ($options['worker-poll'] ?? TOPOLOGY_WORKER_POLL), (int) ($options['worker-min-interval'] ?? TOPOLOGY_WORKER_MIN_INTERVAL));
	exit($worker->run());
}

// The measures of a run (task 078 §5): the number of SQL statements the run sent (a statement counts when it is executed), the time, the peak memory. Written into the run summary.
try {
	$lock_pdo = IngestDb::connect($db_settings, false)->unmeasured();      // the second connection of the run: the lock and its heartbeat do not wait for the transactions of the run
	TopologyRunRow::ensure($lock_pdo);
}
catch (Throwable $exception) {
	fail('Cannot use the run row (is the table topo_run there? mysql_migrate_run_row.sql): '.$exception->getMessage());
}
// --if-requested (the scheduled job, each minute; the child of the worker): the executor is seen now (`executor_seen_at`, model 2.146 §6.1), then run only when a run is requested
if (isset($options['if-requested'])) {
	TopologyRunRow::seen($lock_pdo, time());
}
if (isset($options['if-requested']) && !TopologyRunRow::requested($lock_pdo)) {
	echo "No run is requested.\n";
	exit(0);
}
$owner_token = (gethostname() ?: 'host').':'.getmypid().':'.INGEST_RUN_ID;
// A run takes the request it was started for (--if-requested), and a full run takes a waiting request too: it does what the request asks. A partial run does not (it is not the full run).
// who started the run: the user whose request this run takes, else Zabbix server (2.149)
$run_started_by = (!$zabbix_host_filter && ($requester = TopologyRunRow::requestedBy($lock_pdo)) !== '') ? $requester : INGEST_STARTED_BY;
// A run scoped with --zabbix-host (an ad-hoc scoping for the lab and the tests; release 1 has no partial run, task 158) only holds the lock: it is not the last run of the page, so it does not touch the status, the start, `started_by` or the summary of the run row.
$lock_at = microtime(true);
// one start time for the run row (the lock writes started_at), the status file and the audit record of the run (task 176: two calls of time() could fall in two seconds, and
// api_stage4b_check saw the start of the audit record one second after the start of topologyrun.get)
$run_started_at = time();
$run_started_reason = '';      // set below, from the run row, when this run took a request
$request_before = $zabbix_host_filter ? null : TopologyRunRow::fetch($lock_pdo);      // the run row as it was before the take (the request and the result of the last run), put back by a run that cannot write the fence (D101, D103 item 7)
$lock_taken = TopologyRunRow::lock($lock_pdo, $owner_token, $run_started_at, $zabbix_host_filter ? null : [$run_started_by, INGEST_RUN_ID], !$zabbix_host_filter);
if ($lock_taken && !$zabbix_host_filter) {
	$run_started_reason = (string) (TopologyRunRow::fetch($lock_pdo)['started_reason'] ?? '');      // the lock copied the reason of the request that it took (2.146)
}
IngestProfile::coordination('take the run lock', microtime(true) - $lock_at);
if (!$lock_taken) {
	$message = 'Ingest already running (the run lock is held) — exiting rather than running concurrently or '.
		'blocking. Try again once the in-progress run finishes.';
	if (isset($options['if-requested'])) {
		echo $message."\n";      // the request stays; the next start of the job takes it after the run
		exit(0);
	}
	// the temporary directory of this process has its own status file: record the refusal there (the run row belongs to the run that holds the lock)
	$current = is_file(INGEST_STATUS_FILE) ? json_decode((string) @file_get_contents(INGEST_STATUS_FILE), true) : null;
	if (($current['status'] ?? null) !== 'running') {
		write_status(['status' => 'error', 'started_at' => time(), 'finished_at' => time(), 'summary' => null,
			'error' => $message]);
	}
	fail($message);
}
$run_owner = $owner_token;
$last_heartbeat = time();
// The fence (D101, topology-10 §2 "Run lock"): the token goes into topo_run_mark.owner in a short transaction of its own, and nothing is written to the model before that commit. The write waits for a step of the old owner
// that is still open. When it times out the run frees the lease and does not start: the request is back, the next start tries again.
if (!TopologyRunRow::fence($lock_pdo, $owner_token, (int) (getenv('TOPOLOGY_FENCE_WAIT') ?: TOPOLOGY_FENCE_WAIT))) {
	$message = 'The run did not start: a step of the previous run is still open (the write of the fence timed out). The lease is freed; the next run tries again.';
	$zabbix_host_filter ? TopologyRunRow::release($lock_pdo, $owner_token) : TopologyRunRow::unstart($lock_pdo, $owner_token, $request_before);
	$run_owner = null;
	echo $message."\n";
	exit(isset($options['if-requested']) ? 0 : 1);
}
$pdo->fenceOwner($owner_token);      // every transaction of the run starts with the check of the fence (IngestDb::beginTransaction)
IngestDb::$on_fence_lost = static function (): void {
	global $run_owner;
	$run_owner = null;      // the lease is another run's: this run writes nothing more, not even the final status
	fail('Lost the run lock at the fence (topo_run_mark.owner is not this run\'s token); this run stops.');
};
// The lock is the row: it is freed by the final status of the run (write_status), or by the timeout when the process dies.

write_status(['status' => 'running', 'started_at' => $run_started_at, 'finished_at' => null, 'summary' => null]);

// One normalization version for the installation (model §6.7.8, 2.133): a run does not start while the stored version of the keys and records is not the version of the code. A full run says so in its
// status and error (the run row, the page); the conversion is normalization_upgrade.php. Nothing of the data is touched before this check.
try {
	$stored_norm_version = TopologyRunRow::normVersion($lock_pdo);
}
catch (PDOException|IngestDbException $exception) {
	$stored_norm_version = null;
	$norm_error = 'The run row has no normalization version (topo_run.norm_version): run database/topology/mysql_migrate_norm_version.sql ('.$exception->getMessage().')';
}
if ($stored_norm_version !== null && $stored_norm_version !== CTopologyDecisionRules::NORM_VERSION) {
	$norm_error = $stored_norm_version < CTopologyDecisionRules::NORM_VERSION
		? 'The stored identity keys and decision records have the normalization version '.$stored_norm_version.'; this code has '.CTopologyDecisionRules::NORM_VERSION.'. Run database/topology/discovery/normalization_upgrade.php, then the run.'
		: 'The stored identity keys and decision records have the normalization version '.$stored_norm_version.', newer than this code ('.CTopologyDecisionRules::NORM_VERSION.'): use the code that wrote them.';
}
if (isset($norm_error)) {
	write_status(['status' => 'error', 'started_at' => $run_started_at, 'finished_at' => time(), 'summary' => null, 'error' => $norm_error]);
	fail($norm_error);
}

register_shutdown_function(static function () use ($run_started_at) {
	// Catches every path that doesn't already write a terminal status itself: an uncaught Throwable
	// escaping the whole script, a PHP fatal error (e.g. OOM), or an early fail()/exit(1) — all would otherwise
	// leave the status file stuck on "running" forever, wedging the UI's poll loop. Registered only after the
	// lock is held, so a run that lost it can never overwrite the status of the one that holds it.
	$error = error_get_last();
	$current = @file_get_contents(INGEST_STATUS_FILE);
	$current = $current ? json_decode($current, true) : null;
	if ($current !== null && $current['status'] === 'running') {
		write_status(['status' => 'error', 'started_at' => $run_started_at, 'finished_at' => time(),
			'summary' => null,
			'error' => $error ? $error['message'] : 'ingest.php exited without reporting a final status']);
	}
});

// ---- DB layer: mirrors seed.php's upsert helpers, plus the two pieces seed.php doesn't need
// (physical_link's no-downgrade rule, and Device<->Host/Proxy reconciliation) ----

$now = time();

// ---- Identity keys and segments (topology-1-model.md §6.7.0) ----
// A Device holds a set of identity keys (topo_identity_keys). The scope belongs to the key: a MAC chassis is global (`chassis:mac:<mac>`), any other
// chassis subtype and a management IP are scoped to the segment of the reporter that saw them (`chassis:<type>:<segment>:<value>`,
// `ip:<segment>:<addr>`). Segment of a reporter: its proxy group, else its proxy, else `server` (`pg:<id>`, `proxy:<id>`, `server`).
// attrs.chassis_id and attrs.mgmt_ip stay what the UI shows; identity is the key set.
$q_key = $pdo->getAttribute(IngestDb::ATTR_DRIVER_NAME) === 'pgsql' ? '"key"' : '`key`';
// the state of the run and the step modules (ingest/): what the closures shared is a property of $run
$run = new IngestRun($pdo, $now, $q_key);
$run->run_id = INGEST_RUN_ID;
// The freshness threshold (§8.8), read once per run from the global macro through the one definition; a rejected value gives the default and a warning (escaped by the definition).
try {
	$fresh_stmt = $pdo->prepare('SELECT value FROM globalmacro WHERE macro = ?');
	$fresh_stmt->execute([TOPOLOGY_FRESH_MACRO]);
	$fresh_raw = $fresh_stmt->fetchColumn();
}
catch (PDOException|IngestDbException $exception) {
	$fresh_raw = false;      // a database that is only a stand-in of the Zabbix tables (a test): no macro, the default
}
[$run->fresh_seconds, $fresh_warning] = topology_fresh_seconds($fresh_raw === false ? null : (string) $fresh_raw);
if ($fresh_warning !== null) {
	fwrite(STDERR, 'WARNING: '.$fresh_warning."\n");
}
// The limit of neighbors on one reporter port (§6.7.7), read the same way, once per run.
try {
	$limit_stmt = $pdo->prepare('SELECT value FROM globalmacro WHERE macro = ?');
	$limit_stmt->execute([TOPOLOGY_PORT_NEIGHBORS_MACRO]);
	$limit_raw = $limit_stmt->fetchColumn();
}
catch (PDOException|IngestDbException $exception) {
	$limit_raw = false;
}
[$run->port_neighbors_max, $limit_warning] = topology_port_neighbors_max($limit_raw === false ? null : (string) $limit_raw);
if ($limit_warning !== null) {
	fwrite(STDERR, 'WARNING: '.$limit_warning."\n");
}
$run->keys = new IngestKeys($run);
$run->store = new IngestStore($run);
$run->data = new IngestData($run);      // task 154: the data that the run asks for again and again, read once and kept up to date by the writes
IngestDb::$on_rollback = static function () use ($run): void {
	$run->data->invalidate();      // the writes of the transaction are undone: the structure is read again at its next use
};
$run->identify = new IngestIdentify($run);
$run->farport = new IngestFarPort($run);
$run->links = new IngestLinks($run);
$run->observe = new IngestObserve($run);
$run->own = new IngestSelf($run);
$run->marks = new IngestMarks($run);
$run->decisions = new IngestDecisions($run);
// the state of the run is bound BEFORE any closure captures it by reference: the closures, the modules and the frame write the same arrays
$summary = &$run->summary;
$duplicate_candidates = &$run->duplicate_candidates;
$chassis_changes = &$run->chassis_changes;
$port_scope = &$run->port_scope;
$port_chassis_claims = &$run->port_chassis_claims;
$reporter_by_address = &$run->reporter_by_address;
$reporter_device_of = &$run->reporter_device_of;
$link_candidates = &$run->link_candidates;
$neighbor_snapshots = &$run->neighbor_snapshots;
$failed_hosts = &$run->failed_hosts;
$frozen_itemids = &$run->frozen_itemids;
$segment_of = [$run->keys, 'segmentOf'];
$mac_like = static fn (string $value): bool => TopologyNormalize::macLike($value);
/** normalization §4.1 "Placeholder MAC": the one predicate (TopologyNormalize::isPlaceholderMac) */
$is_placeholder_mac = static fn (?string $mac): bool => TopologyNormalize::isPlaceholderMac($mac);
$chassis_key = [$run->keys, 'chassisKey'];
$ip_key = [$run->keys, 'ipKey'];

$key_holders = [$run->keys, 'keyHolders'];
$device_has_kind = [$run->keys, 'deviceHasKind'];
$device_holds_key = [$run->keys, 'deviceHoldsKey'];
$insert_key = [$run->keys, 'insertKey'];
$register_keys = [$run->keys, 'registerKeys'];

$build_identity_keys = [$run->keys, 'buildIdentityKeys'];

$note_shared = [$run->identify, 'noteShared'];

$resolve_device = [$run->identify, 'resolveDevice'];

$find_port = [$run->store, 'findPort'];

$insert_node = $pdo->prepare('INSERT INTO topo_nodes (type, attrs, created_at, updated_at) VALUES (?, ?, ?, ?)');
$run->insert_node = $insert_node;
$insert_port_node = $pdo->prepare('INSERT INTO topo_nodes (type, device_id, attrs, created_at, updated_at) VALUES (?, ?, ?, ?, ?)');
$run->insert_port_node = $insert_port_node;
$update_node = $pdo->prepare('UPDATE topo_nodes SET attrs = ?, updated_at = ? WHERE id = ?');
$run->update_node = $update_node;
$insert_edge = $pdo->prepare('INSERT INTO topo_edges (type, src_id, dst_id, attrs, created_at) VALUES (?, ?, ?, ?, ?)');
$run->insert_edge = $insert_edge;
$last_insert_id = [$run->store, 'lastInsertId'];

// topology-1-model.md "Far Device" (§6.7.1, 2.47): a Device is found by its chassis key, or (a claim without a chassis) by the match of a port; there is no matched_by.
// $summary tallies create-vs-update counts for the /topo/ingest/status endpoint (topology-1-model.md "Run summary"). Just counting,
// no change to the matching/upsert rules themselves.
$summary = ['devices_created' => 0, 'devices_updated' => 0, 'ports_created' => 0, 'links_created' => 0,
	// Ports made from neighbor advertisements on a Device that has since become a reporter (its own walk returned real
	// ports), each counted once: ambiguous (several pseudo ports match one real port, so none was merged), move_failed (the
	// real port already had another link), kept_manual (a manual link sits on it, so the port stays), converted (its links
	// became device_links, the port was deleted), removed (no link at all). `pseudo_ports` lists them with the details.
	'pseudo_ports_converted' => 0, 'pseudo_ports_ambiguous' => 0, 'pseudo_ports_move_failed' => 0,
	'pseudo_ports_kept_manual' => 0, 'pseudo_ports_removed' => 0, 'pseudo_ports' => []];
$pseudo_note = [$run->farport, 'pseudoNote'];

$promote = [$run->store, 'promote'];

$find_or_create_host_node = [$run->store, 'findOrCreateHostNode'];

$associate_hosts_by_mac = [$run->marks, 'associateHostsByMac'];


// The ONE normalization of a port name: real ports ($find_matching_real_port), pseudo ports ($snap_pseudo_port) and the pseudo-port merge
// all compare names through it.
// ---- topology-6-normalization.md §3-§4: the same functions as the native step (preproc_topology.c) and push.py; normalization_cases.json tests all three ----
$norm_text_or_hex = static fn (string $raw): string => TopologyNormalize::textOrHex($raw);
$norm_clean = static fn (string $value): ?string => TopologyNormalize::clean($value);
$norm_name_key = static fn (string $value): ?string => TopologyNormalize::nameKey($value);
$norm_cdp_id = static fn (string $value): array => TopologyNormalize::cdpDeviceId($value);
$norm_numeric_id = static fn (string $value): ?int => TopologyNormalize::numericId($value);
$norm_port_mac = static fn (string $mac, array $port_macs): ?int => TopologyNormalize::portMac($mac, $port_macs);
$norm_ip_text = static fn (string $text): ?string => TopologyNormalize::ipText($text);
$norm_man_addrs = static fn (string $entries): ?string => TopologyNormalize::manAddrs($entries);
$resolve_local_port = [$run->observe, 'resolveLocalPort'];
$normalize_port_name = [$run->farport, 'normalizePortName'];

$pseudo_local_if_index = [$run->farport, 'pseudoLocalIfIndex'];

// topology-1-model.md "Pseudo-port merge": run ONLY right after upserting a reporter's own real Port (never from the neighbor
// pseudo-Port creation path below — that path is unaffected, per scope). Looks for an existing pseudo-Port
// (attrs.pseudo = true, topology-1-model.md "Nodes: Attributes by type") on the same Device whose name normalizes to the same thing as the real Port
// just upserted. Exactly one match: the pseudo-Port was standing in for this exact physical port before
// this Device ever pushed its own data — re-point its physical_link edge(s) onto the real Port and delete
// it. Zero or more-than-one match: do nothing (never guess — the explicit instruction of topology-1-model.md "Pseudo-port merge"), just log it
// so it isn't silently missed either way.

$merge_pseudo_port = [$run->farport, 'mergePseudoPort'];

$identify_far_port = [$run->farport, 'identifyFarPort'];

$far_pseudo_name = [$run->farport, 'farPseudoName'];

// ============================================================================================================
// LLD snapshot path (topology-1-model.md "Ingest"). A host with rows in topo_lld_snapshot is a reporter whose
// data comes from discovery rules with a topology_type (the only input). It reuses the closures defined earlier
// (pseudo-port merge, promote, keys). Every last_seen written here comes from the snapshot's own
// clock, never from $now (topology-1-model.md "Snapshot rules", rule 3): running ingest twice over unchanged snapshots changes nothing.
// ============================================================================================================

const TOPO_TYPE_PORTS = 1;
const TOPO_TYPE_NEIGHBORS = 2;
const TOPO_TYPE_LEARNED_MACS = 3;
const TOPO_TYPE_LAG = 4;
const TOPO_TYPE_DEVICE = 5;      // 2.96, FR-B D-53: the reporter itself, one row

// topology-1-model.md "`device_link` (Port → Device)": why a link ends at a Device instead of a Port. fdb_mac_only is
// reserved: validation accepts it, nothing in this script produces it.
const TOPO_FAR_PORT_REASONS = ['port_unmatched', 'port_shared_id', 'lag_ambiguous', 'manual', 'fdb_mac_only', 'lldp_cdp_ports_differ'];

$summary += [
	'pseudo_ports_reindexed' => 0,
	// topology-1-model.md §6.7.1 "Join of a split identity": Devices merged (kept, removed, key, value) and joins refused because both had a represented_by
	'reporters_processed' => 0,
	'reporters_skipped' => [],
	'reporters_skipped_list' => [],      // hostid, host, reason of each skipped reporter (the list "Needs attention", §12.7)
	// identity keys built from the attributes of Devices that had none (data written before the key table; topology-1-model.md §6.7.0): the Devices
	// done, the keys written, and the Devices whose scoped keys could not be built because no segment is known (no reporter, no observation)
	'identity_keys_built' => ['devices' => 0, 'keys' => 0, 'skipped' => []],
	// topology-1-model.md §6.7.0 / §6.8 / §6.11: key rows whose Device is gone (removed at the start of a run; above 0 means a bug elsewhere), the
	// `ip:` keys no current input gives any more (removed at the end of a full run), and the reporters with a failed step (host, step, error)
	'identity_keys_orphaned' => 0,
	'reporters_failed' => ['count' => 0, 'list' => []],
	'snapshots_ignored_type_mismatch' => 0,
	// model §6.2 (2.59): the NEIGHBORS snapshots older than the freshness threshold (hostid, itemid, clock); their rows are observations `old_snapshot`; the threshold of the run
	'snapshots_old' => [],
	// model §6.7.7 (2.65): the reporter ports with more neighbors than the limit: [{hostid, local_port_ref, neighbors}]
	'ports_neighbor_limit' => [],
	// model §6.6 (2.65): the Ports that took the ifIndex of their row by name, and the Ports that lost an index another Port took
	// model §6.6 (2.69): the hosts whose two PORTS snapshots disagree and none is newer (equal clocks, or a trapper rule): their Ports do not change in this run
	'hosts_ports_disagree' => ['count' => 0, 'list' => []],
	'ports_index_followed' => 0,
	'ports_index_dropped' => 0,
	'snapshots_total' => ['snapshots' => 0, 'snapshot_rows' => 0, 'snapshot_bytes' => 0],      // what the run read from topo_lld_snapshot (task 078 §5)
	'fresh_seconds' => $run->fresh_seconds,
	'freshness_warning' => $fresh_warning,
	'observations' => ['applied' => 0, 'device_only' => 0, 'shadowed' => 0, 'conflict' => 0, 'ambiguous' => 0, 'old_snapshot' => 0, 'port_limit' => 0, 'local_port_unresolved' => 0],
	// topology-1-model.md "Run summary": per-run counts of the discovered-vs-discovered replacement rule.
	'links_superseded' => 0,
	'links_revived' => 0,
	'ports_ambiguous' => 0,
	'links_ports_differ' => 0,
	// topology-1-model.md "Run summary": manual links that discovery contradicts and nobody acknowledged.
	'manual_links_contradicted' => 0,
	'manual_links_accepted_deleted' => 0,
	'associations_orphaned_cleared' => 0,      // task 160: Devices whose Host or Proxy was deleted in Zabbix: the stale matched_by and time cleared at the start of the run      // task 158: the accepted manual links that the run deleted at its start
	// Observations of rules that have no usable snapshot any more (rule or host disabled, topology type changed, reporter skipped,
	// snapshot gone): removed by a full run, see $clean_stale_observations.
	'observations_removed' => 0,
	// topology-1-model.md "Run summary": active device-level links at the end of the run, links converted to
	// port level (topology-1-model.md "Refinement: device-level → port-level") in this run, and the device-level links per reason.
	'links_device_level' => 0,
	// topology-1-model.md "Identity normalization": snapshot rows skipped because an identity field could not be normalized (per
	// rule: itemid => count), and hosts that report one topology type through both transports (SNMP rule and trapper rule).
	'rows_identity_invalid' => [],
	// 2.112 (§5.6): rows with a macAddress chassis id that is not a MAC: kept as rows without a chassis (itemid => count)
	'rows_chassis_invalid' => [],
	// model §6.7.1: neighbor rows with no key at all (no Device, no observation): the total and per rule (itemid => count)
	'rows_no_identity' => ['count' => 0, 'by_rule' => []],
	'rows_duplicate_claim' => ['count' => 0, 'by_rule' => []],
	'rows_local_port_unresolved' => ['count' => 0, 'by_reason' => ['name_on_several_ports' => 0, 'if_index_missing' => 0, 'no_ports' => 0, 'name_not_found' => 0], 'by_rule' => []],
	// topology-1-model.md "Shared identifier (FR 4.h)": an identifier that matches more than one node identifies none of them.
	// A count and a list (key kind, value as received, node ids) of the chassis ids / IPs found on several Devices by this run
	// (neighbor rows and reporters), and of the MACs found on several Devices or in the inventory of several Hosts.
	'identity_keys_shared' => ['count' => 0, 'list' => []],
	'macs_shared' => ['count' => 0, 'list' => []],
	// topology-1-model.md §10.2: new Host associations by inventory MAC in this run (host id, Host node id, Device id)
	'hosts_associated_by_mac' => ['count' => 0, 'list' => []],
	'hosts_duplicate_transport' => [],
	'links_refined' => 0,
	'device_level_reasons' => [],
];

$snap_node_attrs = [$run->store, 'nodeAttrs'];

$snap_write_attrs = [$run->store, 'writeAttrs'];

$validate_edge = [$run->store, 'validateEdge'];

$convert_leftover_pseudo_ports = [$run->farport, 'convertLeftoverPseudoPorts'];

// IANA ifType 161 = ieee8023adLag; anything else is "physical" (same classification as push.py — there is no
// SNMP signal for "mgmt"). A value that is already one of the model's own labels passes through.
// topology-1-model.md §6.6 "Port class" — the ONE table of port classes (push.py and the native step follow it; the native step passes the IANA
// number through in {#IFTYPE}, this function decides). An already-classified value (physical, lag, mgmt, virtual) is kept.
//   lag      IANA 161
//   virtual  IANA 24 softwareLoopback, 53 propVirtual, 131 tunnel, 135 l2vlan, 136 l3ipvlan, 150 mplsTunnel, 166 mpls, 209 bridge (2.189, D140)
//   mgmt     any other type whose normalized name starts with one of TOPO_MGMT_NAME_PREFIXES
//   physical everything else, including IANA 1 (other) and a missing type
// The name list is data: extending it is a change of this list only (and of push.py's PORT_CLASS_MGMT_NAME_PREFIXES).
const TOPO_PORT_CLASSES = ['physical', 'lag', 'mgmt', 'virtual'];
const TOPO_PORT_CLASS_LAG = [161];
const TOPO_PORT_CLASS_VIRTUAL = [24, 53, 131, 135, 136, 150, 166, 209];
const TOPO_MGMT_NAME_PREFIXES = ['mgmt', 'management', 'fxp0', 'me0', 'oob'];
$snap_if_type = [$run->farport, 'ifType'];

$snap_status = [$run->farport, 'status'];

$snap_port = [$run->store, 'port'];

// topology-1-model.md §6.7.5 "Duplicate candidates": evidence of two Devices that may be one, collected in the collect phase and written to
// attrs.duplicate_candidates at the end of every FULL run (a partial run leaves the list alone). [device id on which it is shown => key => entry].
$duplicate_candidates = [];
$note_duplicate = [$run->identify, 'noteDuplicate'];

// A reporter whose host reports chassis Y while its Device S has another chassis (§6.4 step 1): [S id => Y]. The candidates are derived at the
// end of the run (below), when every Device that has chassis Y exists.
$chassis_changes = [];
$note_chassis_change = [$run->identify, 'noteChassisChange'];

$snap_device = [$run->identify, 'device'];

$snap_link = [$run->links, 'link'];

$snap_device_link = [$run->links, 'deviceLink'];

$snap_link_confirm_lower = [$run->store, 'confirmLower'];

$snap_other_links = [$run->store, 'otherLinks'];

$snap_link_reporter_self = [$run->links, 'linkReporterSelf'];

$snap_observation = [$run->store, 'observation'];

$snap_remote_key = [$run->observe, 'remoteKey'];

// Reporters = hosts with at least one usable snapshot. Snapshots of disabled rules are skipped; a snapshot
// written under a topology type the rule no longer has is ignored (the API also deletes it on a change of the topology type — this is
// the defense in depth from topology-2-lld-delivery.md "Topology type change"). Returns [hostid => reporter].
// Identity normalization of a snapshot row: TopologyNormalize::row (ingest/TopologyNormalize.php), the step "Normalize" of model §6.0.
$snap_normalize_row = static fn (array $row): array => TopologyNormalize::row($row);

$snap_load_reporters = [$run->own, 'loadReporters'];

// ---- Reporters: identity in two passes (topology-1-model.md §6.4, §6.5, §6.8) ----
// Pass A: the own identity of every reporter ($snap_reporter_identity), then per reporter PORTS -> LAG -> LEARNED_MACS ($snap_reporter_tables).
// Pass B: the NEIGHBORS rows of all reporters ($snap_reporter_neighbors), reporters in hostid order, rows sorted. So the result does not
// depend on the order in which the reporters happen to be listed. Each step returns ['status' => 'ok', ...] or ['status' => 'skipped', 'reason' => ...];
// the caller owns the transaction of each step. Nothing is written for a skipped reporter.
$link_candidates = [];
$neighbor_snapshots = [];

$reporter_own = [$run->own, 'reporterOwn'];

$snap_reporter_identity = [$run->own, 'reporterIdentity'];

$snap_reporter_tables = [$run->own, 'reporterTables'];

// ============================================================================================================
// The Device of a claim without a chassis (topology-1-model.md §6.7.1, 2.47). Addresses and names are attributes, matched within one reporter port.
//  - $reporter_by_address: segment => address => [hostid => true]: the SNMP interface addresses of the reporters identified in this run (filled after pass A);
//    $reporter_device_of: hostid => the id of that reporter's Device.
//  - $port_scope: local port node id => [Device id => ['addrs' => [address => true], 'name' => text]]: the Devices without a chassis and without an association that
//    have attrs.scope_port = that port, with their addresses (attrs.mgmt_ip and the addresses of their observations of the PREVIOUS run: the observations are written
//    at the end of the run, so during pass B the table still holds them) and their name (attrs.sysname). Loaded by two queries when the first claim without a chassis
//    needs it (no query per claim) and kept up to date by the claims of this run (a claim never makes a second Device, §6.7.1).
//  - $port_chassis_claims: "hostid|local port" => [the claims with a chassis of this run]: pass B resolves them first (rank 0, §6.5).
$reporter_by_address = [];
$reporter_device_of = [];
$port_scope = null;
$port_chassis_claims = [];
$load_port_scope = [$run->identify, 'loadPortScope'];
$register_port_device = [$run->identify, 'registerPortDevice'];
$find_chassisless_device = [$run->identify, 'findChassisless'];

$snap_reporter_neighbors = [$run->observe, 'reporterNeighbors'];

$alloc_pseudo_index = [$run->farport, 'allocPseudoIndex'];

$snap_pseudo_port = [$run->farport, 'pseudoPort'];

$reindex_pseudo_ports = [$run->farport, 'reindexPseudoPorts'];

$snap_classify_candidates = [$run->farport, 'classifyCandidates'];

$snap_resolve_links = [$run->links, 'resolveLinks'];

// ---- Testability hook, no effect on a normal CLI invocation (the constant is never defined
// there) ----
//
// test_normalization.php, test_identity_normalization.php and test_device_link_validation.php include this script with TOPOLOGY_INGEST_TEST_HOOK defined
// as a callable, so it can exercise the exact upsert/matching closures above ($device, $port,
// $find_device, $ensure_physical_link, $promote, $merge_pseudo_port, ...) against a throwaway DB
// without going through the Zabbix API, the file lock, or the per-reporter loop below — none of
// which a pure DB-layer reconciliation test needs or can safely drive in an automated run. This
// runs after every closure is defined and before $api is ever touched, so nothing below this
// point executes when the hook is present.
if (defined('TOPOLOGY_INGEST_TEST_HOOK')) {
	(TOPOLOGY_INGEST_TEST_HOOK)(get_defined_vars());
	return;
}

$processed = 0;
$skipped = 0;

// ---- LLD snapshot reporters (topology-1-model.md "Reporters and usable snapshots") ----
// D101: the writes of the Normalize stage and of the operator records are transactions too, so that each starts with the check of the fence (they were statements of their own)
$in_fenced_transaction = static function (callable $work) use ($pdo): void {
	$pdo->beginTransaction();
	try {
		$work();
		$pdo->commit();
	}
	catch (Throwable $exception) {
		if ($pdo->inTransaction()) {
			$pdo->rollBack();
		}
		throw $exception;
	}
};
IngestProfile::step('normalize: reindex pseudo ports');
$in_fenced_transaction($reindex_pseudo_ports);
$snapshot_reporters = $snap_load_reporters($zabbix_host_filter);
IngestProfile::step('normalize: identity keys');
$in_fenced_transaction($build_identity_keys);
IngestProfile::step('normalize: decision records');
// §6.7.8 (2.106, task 129): the operator's decisions are read here, before any Device is found or made (stage Normalize): the keys of a merge class find one Device
$run->decisions->load();

$count_contradicted_manual_links = [$run->links, 'countContradictedManualLinks'];

$clean_stale_observations = [$run->marks, 'cleanStaleObservations'];

// Test hook: --reporter-order <hostid,hostid,...> walks the reporters in that order (the rest after them), to show
// that the result does not depend on it. Normal runs go by hostid.
if (isset($options['reporter-order'])) {
	$order = array_map('intval', explode(',', (string) $options['reporter-order']));
	uksort($snapshot_reporters, static function (int $x, int $y) use ($order): int {
		$px = array_search($x, $order, true);
		$py = array_search($y, $order, true);
		return ($px === false ? PHP_INT_MAX : $px) <=> ($py === false ? PHP_INT_MAX : $py) ?: $x <=> $y;
	});
}
else {
	ksort($snapshot_reporters);       // §6.5: the reporters are processed in hostid order
}

$link_candidates = [];
$neighbor_snapshots = [];
// A reporter with a failed step is failed for the rest of the run (§6.8): its later steps do not run, the run summary lists it (reporters_failed), and
// Resolve changes nothing that depends on its NEIGHBORS rows: its observations stay, and the links they stand for are held (not superseded, not touched).
$failed_hosts = [];
$frozen_itemids = [];
$note_failed_reporter = [$run->own, 'noteFailedReporter'];
// ---- the claims: a chassis that two reporters claim by their own data identifies neither (§6.4 step 5) ----
$reporter_own_of = [];
$claimants = [];
foreach ($snapshot_reporters as $hostid => $reporter) {
	ingest_tick('reporters');
	$reporter_own_of[$hostid] = $reporter_own($reporter);
	if ($reporter_own_of[$hostid]['skip'] !== null) {
		continue;
	}
	if (($claimed_key = $reporter_own_of[$hostid]['lookup_key']) !== null) {
		$claimants[$claimed_key][$hostid] = true;
	}
}
$claimed_keys = [];
foreach ($claimants as $claimed_key => $hosts) {
	if (count($hosts) > 1) {
		$claimed_keys[$claimed_key] = array_keys($hosts);
	}
}
// A reporter whose own chassis finds several stored Devices gets a Device of its own (§6.4 step 2). Decided here, before pass A, from the stored state, so the
// result does not depend on the order of the reporters.
$key_shared_hosts = [];
foreach ($snapshot_reporters as $hostid => $reporter) {
	ingest_tick('reporters');
	$own = $reporter_own_of[$hostid];
	if ($own['skip'] !== null || $own['lookup_key'] === null || isset($claimed_keys[$own['lookup_key']])) {
		continue;
	}
	$has_device = $pdo->prepare("SELECT 1 FROM topo_nodes h JOIN topo_nodes d ON d.represented_by_node_id = h.id WHERE h.type = 'host' AND h.host_ref = ?");
	$has_device->execute([$hostid]);
	if ($has_device->fetchColumn() !== false) {
		continue;
	}
	$match = $resolve_device(['chassis' => [$own['lookup_key'], $own['lookup_raw'], $own['lookup_kind']]], true);
	if ($match !== null && $match[0] === 'shared') {
		$key_shared_hosts[(int) $hostid] = $match;      // the reporter's own chassis finds several Devices
	}
}

// Accept discovery (task 158, D42, model 2.145 §9.6): a full run deletes the manual links that the operator accepted discovery for at its start, before Observe, and then runs as usual.
if (!$zabbix_host_filter) {
	$pdo->beginTransaction();
	try {
		$summary['manual_links_accepted_deleted'] = $run->marks->deleteAcceptedManualLinks();
		$summary['associations_orphaned_cleared'] = $run->marks->clearOrphanedAssociations();      // task 160: the provenance of an association that a delete in Zabbix removed
		$pdo->commit();
	}
	catch (Throwable $exception) {
		$pdo->rollBack();
		fail('Cannot delete the accepted manual links: '.$exception->getMessage());
	}
}

ingest_stage('self');
IngestProfile::step('self: pass A step 1 (own identity)');
// ---- pass A, step 1: the own identity of every reporter ----
$identified = [];
$reporter_seen = [];          // hostid of a reporter => newest clock of its usable snapshots (§8.7)
foreach ($snapshot_reporters as $hostid => $reporter) {
	ingest_tick('reporters');
	echo "--- {$reporter['host']} (LLD snapshots) ---\n";
	try {
		$pdo->beginTransaction();
		$result = $snap_reporter_identity($reporter, $reporter_own_of[$hostid], $claimed_keys, isset($key_shared_hosts[$hostid]));
		if ($result['status'] === 'ok') {
			$pdo->commit();
			$identified[$hostid] = $result;
			$reporter_seen[(int) $hostid] = (int) $reporter_own_of[$hostid]['seen'];      // §8.7: the clock of its usable snapshots, kept if a later step fails
			if (isset($key_shared_hosts[$hostid])) {
				$note_shared($key_shared_hosts[$hostid][1], (string) $key_shared_hosts[$hostid][2], $key_shared_hosts[$hostid][3]);
			}
		}
		else {
			$pdo->rollBack();
			$summary['reporters_skipped'][$result['reason']] = ($summary['reporters_skipped'][$result['reason']] ?? 0) + 1;
			$summary['reporters_skipped_list'][] = ['hostid' => (int) $hostid, 'host' => (string) $reporter['host'], 'reason' => (string) $result['reason']];
			$skipped++;
		}
	}
	catch (Throwable $exception) {
		if ($pdo->inTransaction()) {
			$pdo->rollBack();
		}
		fwrite(STDERR, "ERROR: failed to ingest the identity of '{$reporter['host']}': {$exception->getMessage()}\n");
		$summary['reporters_skipped']['error'] = ($summary['reporters_skipped']['error'] ?? 0) + 1;
		$skipped++;
		$note_failed_reporter($hostid, $reporter, 'identity', $exception->getMessage());
	}
}
// the SNMP interface addresses of the reporters (§6.7.1: a claim without a chassis finds the Device of the one reporter that has its address in the segment)
foreach ($identified as $hostid => $result) {
	ingest_tick('pass A');
	$own = $reporter_own_of[$hostid];
	$reporter_device_of[(int) $hostid] = (int) $result['device_id'];
	if ($own['mgmt_ip'] !== null && ($text = CTopologyAddress::ipText((string) $own['mgmt_ip'])) !== null && CTopologyAddress::countsAsIdentity($text)) {
		$reporter_by_address[$own['segment']][$text][(int) $hostid] = true;
	}
}
// `reporters_share_key` (§6.7.5): the reporters that claim one key get the candidate on their Devices, and the key is reported as shared (§6.7.4)
foreach ($claimed_keys as $claimed_key => $hosts) {
	$devices = [];
	foreach ($hosts as $hostid) {
		if (isset($identified[$hostid])) {
			$devices[$hostid] = (int) $identified[$hostid]['device_id'];
		}
	}
	$first_own = $reporter_own_of[array_key_first($devices) ?? $hosts[0]];
	$raw_value = (string) $first_own['lookup_raw'];
	$kind_name = $first_own['lookup_kind'];
	$device_ids = array_values(array_unique($devices));
	foreach ($device_ids as $one) {
		foreach ($device_ids as $other) {
			if ($one !== $other) {
				$note_duplicate($one, $other, 'reporters_share_key', $kind_name, $raw_value);
			}
		}
	}
	if (count($device_ids) > 1) {
		$note_shared($kind_name, $raw_value, $device_ids);
	}
}
// `reporter_key_shared` (§6.4 step 2, §6.7.5; the chassis only since 2.47): the evidence is current: a reporter's `loc_chassis` is on two or more Devices besides the
// reporter's own Device. A chassis that two reporters claim is `reporters_share_key`. Computed here for every reporter, so the next runs (which find the Device by
// step 1) keep the candidate.
foreach ($identified as $hostid => $result) {
	ingest_tick('pass A');
	$own = $reporter_own_of[$hostid];
	$device = (int) $result['device_id'];
	if ($own['lookup_key'] === null || isset($claimed_keys[$own['lookup_key']])) {
		continue;
	}
	$others = array_values(array_diff($key_holders($own['lookup_key']), [$device]));
	if (count($others) > 1) {
		foreach ($others as $other) {
			$note_duplicate($device, $other, 'reporter_key_shared', $own['lookup_kind'], $own['lookup_raw']);
			$note_duplicate($other, $device, 'reporter_key_shared', $own['lookup_kind'], $own['lookup_raw']);
		}
	}
}
// `reporter_cdp_key` (§6.4 step 8, §6.7.5, 2.96): the reporter's own CDP device ID key is on another Device without a host (made from CDP-only neighbor reports) while the reporter's Device
// was found by its chassis, so it did not take the key; the candidate goes on both. The evidence is current: computed from the stored keys in every full run. No merge by ingest (FR-0 decision 11).
foreach ($identified as $hostid => $result) {
	ingest_tick('pass A');
	$own = $reporter_own_of[$hostid];
	$device = (int) $result['device_id'];
	if ($own['cdp_key'] === null || $device_holds_key($device, $own['cdp_key'])) {
		continue;
	}
	$others = array_values(array_diff($key_holders($own['cdp_key']), [$device]));
	if (count($others) === 1) {
		$note_duplicate($device, $others[0], 'reporter_cdp_key', 'cdp_key', (string) $own['cdp_name']);
		$note_duplicate($others[0], $device, 'reporter_cdp_key', 'cdp_key', (string) $own['cdp_name']);
	}
}
IngestProfile::step('self: pass A step 2 (PORTS, LAG, LEARNED_MACS)');
// ---- pass A, step 2: PORTS, LAG, LEARNED_MACS of every identified reporter ----
foreach ($identified as $hostid => $result) {
	ingest_tick('pass A');
	$reporter = $snapshot_reporters[$hostid];
	try {
		$pdo->beginTransaction();
		$snap_reporter_tables($reporter, (int) $result['device_id']);
		$pdo->commit();
	}
	catch (Throwable $exception) {
		if ($pdo->inTransaction()) {
			$pdo->rollBack();
		}
		fwrite(STDERR, "ERROR: failed to ingest the ports of '{$reporter['host']}': {$exception->getMessage()}\n");
		$summary['reporters_skipped']['error'] = ($summary['reporters_skipped']['error'] ?? 0) + 1;
		$skipped++;
		unset($identified[$hostid]);
		$note_failed_reporter($hostid, $reporter, 'tables', $exception->getMessage());
	}
}
$run->identify->buildPortMacs(array_intersect_key($snapshot_reporters, $identified));      // §6.7.1 row 1 (2.169): the port MACs of the reporters that pass A kept, before pass B
// test hook --pause-before-pass-b <file> (task 192): the run writes <file>.waiting and waits for <file>.go before pass B, with the heartbeat going on; a test changes the fence in between
if (isset($options['pause-before-pass-b'])) {
	file_put_contents($options['pause-before-pass-b'].'.waiting', '1');
	for ($waited = 0; !is_file($options['pause-before-pass-b'].'.go') && $waited < 600; $waited++) {
		usleep(100000);
		ingest_tick('pause');
	}
}
ingest_stage('observe');
// ---- pass B: the NEIGHBORS rows of all reporters ----
// §6.5, §6.7.1 "Order" (2.56, task 075): first the claims with a chassis of ALL reporters, then the claims without a chassis of all reporters, so that the same-port join and the
// device id key do not depend on the order of the reporters (G-8). The claims without a chassis come in two parts: the ones that join a Device (rows 4 and 5 of the lookup) of every
// reporter, then the rest (they find a Device by its key or make one): a reporter that makes the Device of a new key must not come before another reporter's join gave that key to a Device. Within a group the reporters come in hostid order, whatever order pass A used (the test hook --reporter-order
// changes only pass A). Each part of a reporter is its own transaction (§6.8): a reporter whose part 1 failed does not run part 2; a failed part leaves the earlier parts written
// and the reporter's candidates and snapshots are dropped from Phase 2.
$pass_b_reporters = $identified;
ksort($pass_b_reporters);
$pass_b_failed = [];
foreach ([0, 1, 2, 3] as $group) {
	foreach ($pass_b_reporters as $hostid => $result) {
		ingest_tick('pass B part '.$group);
		if (isset($pass_b_failed[$hostid])) {
			continue;
		}
		$reporter = $snapshot_reporters[$hostid];
		try {
			$pdo->beginTransaction();
			$snap_reporter_neighbors($reporter, (int) $result['device_id'], (string) $result['segment'], $group);
			if ($group === 0 && isset($options['fail-pass-b']) && (int) $options['fail-pass-b'] === (int) $hostid) {
				throw new RuntimeException('forced failure in pass B (test hook --fail-pass-b)');
			}
			$pdo->commit();
			if ($group === 3) {
				$summary['reporters_processed']++;
				$processed++;
				echo "OK: ingested LLD snapshots for '{$reporter['host']}' — device #{$result['device_id']}, topology types: ".
					implode(',', array_keys($reporter['snapshots']))."\n";
			}
		}
		catch (Throwable $exception) {
			if ($pdo->inTransaction()) {
				$pdo->rollBack();
			}
			$pass_b_failed[$hostid] = true;
			$link_candidates = array_values(array_filter($link_candidates, static fn (array $c): bool => (string) $c['hostid'] !== (string) $hostid));
			$neighbor_snapshots = array_filter($neighbor_snapshots, static fn (array $s): bool => (string) $s['hostid'] !== (string) $hostid);
			fwrite(STDERR, "ERROR: failed to ingest the neighbors of '{$reporter['host']}': {$exception->getMessage()}\n");
			$summary['reporters_skipped']['error'] = ($summary['reporters_skipped']['error'] ?? 0) + 1;
			$skipped++;
			$note_failed_reporter($hostid, $reporter, 'neighbors', $exception->getMessage());
		}
	}
}

ingest_stage('reconcile');
IngestProfile::step('reconcile: operator records');
// §6.7.8: `associate` and `accept_chassis` apply to the Devices that pass A and pass B made (counted in the stage Reconcile)
$in_fenced_transaction(static fn () => $run->decisions->applyOperatorRecords());      // D101: a transaction that starts with the check of the fence
// Phase 2: links and observations, decided once for all reporters (topology-1-model.md "Two phases").
$phase_2_done = true;
IngestProfile::step('reconcile: frozen edges');
if ($link_candidates || $neighbor_snapshots) {
	try {
		$pdo->beginTransaction();
		$frozen_edges = [];
		if ($frozen_itemids) {
			$frozen_edges = array_map('intval', $pdo->query('SELECT DISTINCT edge_id FROM topo_observations WHERE edge_id IS NOT NULL AND itemid IN ('.
				implode(',', array_map('intval', array_keys($frozen_itemids))).')')->fetchAll(IngestDb::FETCH_COLUMN));
		}
		IngestProfile::step('reconcile: resolveLinks (before step 1)');
		$snap_resolve_links($link_candidates, $neighbor_snapshots, !$zabbix_host_filter, $frozen_edges);
		IngestProfile::step('reconcile: commit');
		$pdo->commit();
	}
	catch (Throwable $exception) {
		if ($pdo->inTransaction()) {
			$pdo->rollBack();
		}
		$phase_2_done = false;
		fwrite(STDERR, "ERROR: failed to resolve the neighbor links: {$exception->getMessage()}\n");
		$summary['reporters_skipped']['error'] = ($summary['reporters_skipped']['error'] ?? 0) + 1;
		$skipped++;
	}
}
ingest_stage('closing');
IngestProfile::step('closing: stale observations');
if ($phase_2_done && !$zabbix_host_filter) {
	try {
		$pdo->beginTransaction();
		$clean_stale_observations(array_merge(array_keys($neighbor_snapshots), array_keys($frozen_itemids)));
		$pdo->commit();
	}
	catch (Throwable $exception) {
		if ($pdo->inTransaction()) {
			$pdo->rollBack();
		}
		fwrite(STDERR, "ERROR: failed to remove stale observations: {$exception->getMessage()}\n");
	}
}

IngestProfile::step('closing: inventory MAC match');
// ---- topology-1-model.md §10.2: the inventory MAC match, part of every run, after pass B ----
try {
	$pdo->beginTransaction();
	$associate_hosts_by_mac();
	$pdo->commit();
}
catch (Throwable $exception) {
	if ($pdo->inTransaction()) {
		$pdo->rollBack();
	}
	fwrite(STDERR, "ERROR: the inventory MAC match failed: {$exception->getMessage()}\n");
}

if (!$snapshot_reporters) {
	// Zero reporters is a normal "nothing onboarded yet" state (topology-1-model.md "Reporters and usable snapshots"), not an error — succeed with
	// nothing to do rather than failing the run.
	echo "No reporters found (no host has an LLD snapshot yet — nothing onboarded, or --zabbix-host didn't match any onboarded ".
		"reporter). Nothing to ingest.\n";
	if (!$zabbix_host_filter) {
		$clean_stale_observations([]);
	}
	finish_run('done', $summary, null);
}

echo "\nDone: {$processed} reporter(s) ingested, {$skipped} skipped/failed.\n";

// topology-1-model.md §6.7.5: every FULL run rewrites attrs.duplicate_candidates on every Device from the evidence of this run (an entry whose
// evidence is gone disappears); a pair that either Device lists in attrs.duplicate_dismissed is not listed. A partial run does not touch the lists.
// Ingest never writes duplicate_dismissed.
// topology-1-model.md §8.7 "Device not seen": attrs.last_seen of a Device = the max of (a) the clock of the usable snapshots of the host of its
// `represented_by` (any matched_by) and (b) last_seen of the observations whose device_id is this Device, whatever the outcome. It only moves
// forward, so two runs without new snapshots change nothing and an older snapshot never makes it smaller. "Not seen" is computed by the reader.
IngestProfile::step('closing: devices last seen');
$observed = [];
foreach ($pdo->query('SELECT device_id, MAX(last_seen) AS seen FROM topo_observations WHERE device_id IS NOT NULL GROUP BY device_id')->fetchAll(IngestDb::FETCH_ASSOC) as $row) {
	ingest_tick('closing: devices last seen');
	$observed[(int) $row['device_id']] = (int) $row['seen'];
}
$summary['devices_last_seen_moved'] = 0;
// 2.114 (task 136): set-based. The value of every Device is worked out first (no attrs are read or decoded), then written by one UPDATE for each batch of Devices, with the same value and the same
// condition as the loop of one UPDATE for each Device had: only a Device whose wanted clock is newer than its attrs.last_seen is written (the key only moves forward, no threshold).
$last_seen_wanted = [];
foreach ($pdo->query("SELECT d.id, h.host_ref FROM topo_nodes d LEFT JOIN topo_nodes h ON h.id = d.represented_by_node_id AND h.type = 'host'".
		" WHERE d.type = 'device'")->fetchAll(IngestDb::FETCH_ASSOC) as $row) {
	ingest_tick('closing: devices last seen');
	$id = (int) $row['id'];
	// (a): the host of the Device's `represented_by`, whatever `matched_by` is (reporter_self, manual, mac); a host without a usable snapshot gives nothing
	$own = $row['host_ref'] !== null ? ($reporter_seen[(int) $row['host_ref']] ?? 0) : 0;
	if (($wanted = max($own, $observed[$id] ?? 0)) > 0) {
		$last_seen_wanted[$id] = $wanted;
	}
}
$last_seen_now = TopologyJson::number('attrs', '$.last_seen');
// D101: the batches are one transaction that starts with the check of the fence (they were statements of their own, outside any transaction)
if ($last_seen_wanted) {
	$pdo->beginTransaction();
}
try {
foreach (array_chunk($last_seen_wanted, 1000, true) as $batch) {
	ingest_tick('closing: devices last seen');
	$cases = '';
	// no tick: at most 1000 iterations, each one string append (the tick of the batch is the line above)
	foreach ($batch as $id => $wanted) {
		$cases .= ' WHEN '.(int) $id.' THEN '.(int) $wanted;      // integers of the code, written into the statement: the stored value is a JSON number
	}
	$case = 'CASE id'.$cases.' END';
	$moved = $pdo->prepare('UPDATE topo_nodes SET attrs = '.TopologyJson::setNumber('attrs', '$.last_seen', $case).', updated_at = ?'.
		' WHERE type = \'device\' AND id IN ('.implode(',', array_map('intval', array_keys($batch))).') AND COALESCE('.$last_seen_now.', 0) < '.$case);
	$moved->execute([$run->now]);
	$run->data->invalidate();      // task 154: attrs were written by SQL
	$summary['devices_last_seen_moved'] += $moved->rowCount();
}
if ($pdo->inTransaction()) {
	$pdo->commit();
}
}
catch (Throwable $exception) {
	if ($pdo->inTransaction()) {
		$pdo->rollBack();
	}
	throw $exception;
}

$summary['duplicate_candidates'] = ['count' => 0, 'pairs' => 0, 'new' => 0];
IngestProfile::step('closing: duplicate candidates');
$candidate_pairs_before = [];
$candidate_pairs_after = [];
if (!$zabbix_host_filter) {
	// `same_address` and `same_name` (§6.7.5, 2.47), from the current evidence: two Devices that have one address in one segment (the addresses of their current
	// observations: `rem_mgmt_ip` and every entry of `rem_man_addrs`, and a reporter's SNMP interface address; unspecified, loopback, multicast and link-local addresses do not
	// count); two Devices without a chassis with equal name keys. A pair with the address only when one of the two has no MAC chassis (2.48). Read from the tables as the run leaves them: the observations
	// of a failed reporter are the ones of its last good snapshot.
	$by_address = [];      // "segment|address" => [device id => true]
	$device_segments = []; // device id => [segment => true]: where the Device is seen from (its observations, its own host, the port it is scoped to)
	foreach ($pdo->query('SELECT o.device_id, o.remote_attrs, i.hostid FROM topo_observations o JOIN items i ON i.itemid = o.itemid WHERE o.device_id IS NOT NULL AND o.outcome <> \'old_snapshot\'')->fetchAll(IngestDb::FETCH_ASSOC) as $row) {
		ingest_tick('closing: duplicate candidates');
		$device_segments[(int) $row['device_id']][$segment_of($row['hostid'])] = true;
		foreach (CTopologyAddress::claimAddresses(json_decode((string) $row['remote_attrs'], true) ?: []) as $address) {
			ingest_tick('closing: duplicate candidates');
			$by_address[$segment_of($row['hostid']).'|'.$address][(int) $row['device_id']] = true;
		}
	}
	foreach ($identified as $hostid => $result) {
		ingest_tick('closing: duplicate candidates');
		$device_segments[(int) $result['device_id']][$reporter_own_of[$hostid]['segment']] = true;
	}
	// a Device without a chassis that no row sees now ("not seen") still has its last address (attrs.mgmt_ip), in the segment of the reporter whose port it is scoped to
	$port_hosts = [];
	foreach ($pdo->query("SELECT p.id, h.host_ref FROM topo_nodes p JOIN topo_nodes d ON d.id = p.device_id JOIN topo_nodes h ON h.id = d.represented_by_node_id AND h.type = 'host'".
			" WHERE p.type = 'port'")->fetchAll(IngestDb::FETCH_ASSOC) as $row) {
		ingest_tick('closing: duplicate candidates');
		$port_hosts[(int) $row['id']] = (int) $row['host_ref'];
	}
	// 2.114 (task 136): the Devices are read and decoded ONCE for the whole section (they were read four times: the scope ports, the addresses, the names, the lists of candidates; nothing in the
	// section writes the attrs of a Device before the lists at the end, so the one read is what each of those reads saw)
	$all_attrs = [];       // Device id => decoded attrs
	foreach ($pdo->query("SELECT id, attrs FROM topo_nodes WHERE type = 'device' ORDER BY id")->fetchAll(IngestDb::FETCH_ASSOC) as $row) {
		ingest_tick('closing: duplicate candidates');
		$all_attrs[(int) $row['id']] = json_decode($row['attrs'], true) ?: [];
	}
	foreach ($all_attrs as $device_id => $device_attrs) {
		ingest_tick('closing: duplicate candidates');
		foreach (CTopologyAddress::scopePorts($device_attrs) as $scope_port) {
			ingest_tick('closing: duplicate candidates');
			if (isset($port_hosts[$scope_port])) {
				$device_segments[$device_id][$segment_of($port_hosts[$scope_port])] = true;
			}
		}
	}
	foreach ($all_attrs as $device_id => $device_attrs) {
		ingest_tick('closing: duplicate candidates');
		if (is_string($device_attrs['mgmt_ip'] ?? null) && ($text = CTopologyAddress::ipText($device_attrs['mgmt_ip'])) !== null && CTopologyAddress::countsAsIdentity($text)) {
			foreach (array_keys($device_segments[$device_id] ?? []) as $segment) {
				ingest_tick('closing: duplicate candidates');
				$by_address[$segment.'|'.$text][$device_id] = true;
			}
		}
	}
	foreach ($identified as $hostid => $result) {
		ingest_tick('closing: duplicate candidates');
		$own = $reporter_own_of[$hostid];
		if ($own['mgmt_ip'] !== null && ($text = CTopologyAddress::ipText((string) $own['mgmt_ip'])) !== null && CTopologyAddress::countsAsIdentity($text)) {
			$by_address[$own['segment'].'|'.$text][(int) $result['device_id']] = true;
		}
	}
	// 2.48: a pair is marked only when at least one of the two Devices has no MAC chassis (four FortiAP with four MAC chassis and one factory address are four devices)
	$mac_chassis = array_flip(array_map('intval', $pdo->query("SELECT DISTINCT device_id FROM topo_identity_keys WHERE kind = 'chassis' AND replaced = 0".
		" AND {$q_key} LIKE 'chassis:mac:%'")->fetchAll(IngestDb::FETCH_COLUMN)));
	foreach ($by_address as $key => $device_ids) {
		ingest_tick('closing: duplicate candidates');
		$device_ids = array_keys($device_ids);
		$address = substr($key, strpos($key, '|') + 1);
		foreach ($device_ids as $one) {
			ingest_tick('closing: duplicate candidates');
			foreach ($device_ids as $other) {
				ingest_tick('closing: duplicate candidates');
				if ($one !== $other && !(isset($mac_chassis[$one]) && isset($mac_chassis[$other]))) {
					$note_duplicate($one, $other, 'same_address', 'address', $address);
				}
			}
		}
	}
	$by_name = [];         // name key => [device id => true], the Devices without a chassis
	$has_chassis_key = array_flip(array_map('intval', $pdo->query("SELECT DISTINCT device_id FROM topo_identity_keys WHERE kind = 'chassis'")->fetchAll(IngestDb::FETCH_COLUMN)));
	foreach ($all_attrs as $device_id => $device_attrs) {
		ingest_tick('closing: duplicate candidates');
		if (!isset($has_chassis_key[$device_id]) && ($device_attrs['chassis_id'] ?? '') === '' && ($name_key = CTopologyAddress::nameKey((string) ($device_attrs['sysname'] ?? ''))) !== '') {
			$by_name[$name_key][$device_id] = true;
		}
	}
	foreach ($by_name as $name_key => $device_ids) {
		ingest_tick('closing: duplicate candidates');
		$device_ids = array_keys($device_ids);
		foreach ($device_ids as $one) {
			ingest_tick('closing: duplicate candidates');
			foreach ($device_ids as $other) {
				ingest_tick('closing: duplicate candidates');
				if ($one !== $other) {
					$note_duplicate($one, $other, 'same_name', 'sysname', $name_key);
				}
			}
		}
	}
	// 2.80 (§9.7, task 099): a manual Device without a hardware ID (no chassis key) is marked "same name" with any other Device that has an equal name key, also one that has a chassis:
	// the operator named it by hand and the device reports under that name later. Both sides get the mark; nothing is merged (the operator merges, O-5).
	$manual_names = [];    // name key => [manual Device id => true]
	foreach ($by_name as $name_key => $ids) {
		ingest_tick('closing: duplicate candidates');
		foreach (array_keys($ids) as $id) {
			ingest_tick('closing: duplicate candidates');
			if (($all_attrs[$id]['source'] ?? null) === 'manual') {
				$manual_names[$name_key][$id] = true;
			}
		}
	}
	if ($manual_names) {
		foreach ($all_attrs as $device_id => $device_attrs) {
			ingest_tick('closing: duplicate candidates');
			$name_key = CTopologyAddress::nameKey((string) ($device_attrs['sysname'] ?? ''));
			foreach (array_keys($manual_names[$name_key] ?? []) as $manual_id) {
				ingest_tick('closing: duplicate candidates');
				if ($device_id !== $manual_id && !isset($by_name[$name_key][$device_id])) {
					$note_duplicate($manual_id, $device_id, 'same_name', 'sysname', $name_key);
					$note_duplicate($device_id, $manual_id, 'same_name', 'sysname', $name_key);
				}
			}
		}
	}
	foreach ($chassis_changes as $s_id => [$chassis, $chassis_key_y]) {
		ingest_tick('closing: duplicate candidates');
		$found_c = array_values(array_diff($key_holders($chassis_key_y), [$s_id]));
		if (!$found_c) {
			$note_duplicate($s_id, null, 'reporter_chassis_change', 'chassis_id', $chassis);
		}
		foreach ($found_c as $c) {
			ingest_tick('closing: duplicate candidates');
			$note_duplicate($s_id, $c, 'reporter_chassis_change', 'chassis_id', $chassis);
			$note_duplicate($c, $s_id, 'reporter_chassis_change', 'chassis_id', $chassis);
		}
	}
	$exists = array_fill_keys(array_keys($all_attrs), 0);
	// §6.7.8 (2.106, task 129): "Not the same device" is a record; `attrs.duplicate_dismissed` is computed from the records in every full run (it is what the page reads); a pair that the records
	// name is no candidate. The old entries of an earlier build that no record names are counted (`decisions_unrecorded_dismissals`) and dropped: the upgrade of the prototype data writes them as
	// records first (discovery/decisions_upgrade.php).
	$dismissed = [];
	$dismissed_entries = [];      // Device id => the entries of its attrs.duplicate_dismissed
	$user_names = [];
	try {
		$user_names = $pdo->query('SELECT userid, username FROM users')->fetchAll(IngestDb::FETCH_KEY_PAIR);
	}
	catch (PDOException|IngestDbException $exception) {
		$user_names = [];      // a database that is only a stand-in of the Zabbix tables (a test)
	}
	foreach ($run->decisions->dismissedPairs() as $pair => $record) {
		ingest_tick('closing: duplicate candidates');
		[$x, $y] = array_map('intval', explode('|', $pair));
		$dismissed[$x.'|'.$y] = true;
		$dismissed[$y.'|'.$x] = true;
		// no tick: two iterations
		foreach ([[$x, $y], [$y, $x]] as [$on, $other]) {
			$dismissed_entries[$on][$other] = ['device_id' => $other, 'at' => (int) ($record['created_at'] ?? 0), 'by' => (string) ($user_names[$record['created_by'] ?? 0] ?? '')];
		}
	}
	$summary['decisions_unrecorded_dismissals'] = 0;
	foreach ($all_attrs as $device_id => $device_attrs) {
		ingest_tick('closing: duplicate candidates');
		foreach (($device_attrs['duplicate_dismissed'] ?? []) as $entry) {
			ingest_tick('closing: duplicate candidates');
			if (!isset($dismissed[$device_id.'|'.(int) ($entry['device_id'] ?? 0)])) {
				$summary['decisions_unrecorded_dismissals']++;
			}
		}
	}
	$list_writes = [];     // Device id => the new attrs text, written in batches after the loop (one UPDATE for each batch, not for each Device)
	foreach ($all_attrs as $id => $attrs) {
		ingest_tick('closing: duplicate candidates');
		$want = [];
		foreach ($duplicate_candidates[$id] ?? [] as $entry) {
			ingest_tick('closing: duplicate candidates');
			if ($entry['device_id'] !== null && (!isset($exists[$entry['device_id']]) || isset($dismissed[$id.'|'.$entry['device_id']]))) {
				continue;
			}
			$want[] = $entry;
		}
		usort($want, static fn (array $a, array $b): int => [$a['reason'], $a['device_id'] ?? 0, $a['value']] <=> [$b['reason'], $b['device_id'] ?? 0, $b['value']]);
		$summary['duplicate_candidates']['count'] += count($want);
		// pairs (a pair is listed on both Devices; an entry with no other Device stands alone) and the pairs that the Devices did not list before this run (§12.7)
		$pair_of = static fn (array $entry): string => $entry['reason'].'|'.min($id, (int) ($entry['device_id'] ?? 0)).'|'.max($id, (int) ($entry['device_id'] ?? 0)).'|'.($entry['device_id'] === null ? $entry['value'] : '');
		foreach ($attrs['duplicate_candidates'] ?? [] as $entry) {
			ingest_tick('closing: duplicate candidates');
			$candidate_pairs_before[$pair_of($entry + ['device_id' => null])] = true;
		}
		foreach ($want as $entry) {
			ingest_tick('closing: duplicate candidates');
			$candidate_pairs_after[$pair_of($entry)] = true;
		}
		// the entries that the actions wrote stay as they are (their time and user) while a record names the pair; entries of new records are added; the others go
		$want_dismissed = [];
		foreach ($attrs['duplicate_dismissed'] ?? [] as $entry) {
			ingest_tick('closing: duplicate candidates');
			if (isset($dismissed_entries[$id][(int) ($entry['device_id'] ?? 0)])) {
				$want_dismissed[] = $entry;
				unset($dismissed_entries[$id][(int) ($entry['device_id'] ?? 0)]);
			}
		}
		foreach ($dismissed_entries[$id] ?? [] as $entry) {
			ingest_tick('closing: duplicate candidates');
			$want_dismissed[] = $entry;
		}
		$dismissed_same = array_values($attrs['duplicate_dismissed'] ?? []) === $want_dismissed;
		if (($attrs['duplicate_candidates'] ?? []) === $want && $dismissed_same) {
			continue;
		}
		if ($want) {
			$attrs['duplicate_candidates'] = $want;
		}
		else {
			unset($attrs['duplicate_candidates']);
		}
		if ($want_dismissed) {
			$attrs['duplicate_dismissed'] = $want_dismissed;
		}
		else {
			unset($attrs['duplicate_dismissed']);
		}
		$list_writes[$id] = json_encode($attrs, JSON_THROW_ON_ERROR);
	}
	// D101: the batches are one transaction that starts with the check of the fence (they were statements of their own, outside any transaction)
	$list_writes && $pdo->beginTransaction();
	try {
	foreach (array_chunk($list_writes, 500, true) as $batch) {
		ingest_tick('closing: duplicate candidates');
		$cases = '';
		$parameters = [];
		// no tick: at most 500 iterations, each one string append (the tick of the batch is the line above)
		foreach ($batch as $id => $text) {
			$cases .= ' WHEN '.(int) $id.' THEN ?';
			$parameters[] = $text;
		}
		$pdo->prepare('UPDATE topo_nodes SET attrs = CASE id'.$cases.' END WHERE id IN ('.implode(',', array_map('intval', array_keys($batch))).')')->execute($parameters);
		$run->data->invalidate();      // task 154
	}
	$pdo->inTransaction() && $pdo->commit();
	}
	catch (Throwable $exception) {
		$pdo->inTransaction() && $pdo->rollBack();
		throw $exception;
	}
}

IngestProfile::step('closing: manual links contradicted, summary');
$summary['duplicate_candidates']['pairs'] = count($candidate_pairs_after);
$summary['duplicate_candidates']['new'] = count(array_diff_key($candidate_pairs_after, $candidate_pairs_before));
$summary['manual_links_contradicted'] = $count_contradicted_manual_links();
$ok = $processed > 0 || $skipped === 0;
// model §12.7 (2.67, task 088): the hashes of the snapshots this run read, for "reporters with new data". A run that fails writes nothing; a reporter with a failed step gets no rows; a full run
// replaces all rows, a partial run the rows of its reporters.
IngestProfile::step('closing: topo_run_input');
if ($ok && $phase_2_done) {
	try {
		$pdo->beginTransaction();
		if ($zabbix_host_filter) {
			if ($snapshot_reporters) {
				$pdo->exec('DELETE FROM topo_run_input WHERE itemid IN (SELECT itemid FROM items WHERE hostid IN ('.implode(',', array_map('intval', array_keys($snapshot_reporters))).'))');
			}
		}
		else {
			$pdo->exec('DELETE FROM topo_run_input');
		}
		$input_rows = [];      // task 154: one multi-row INSERT for each 500 rules (was one for each rule); nothing reads the table before the commit
		foreach ($snapshot_reporters as $hostid => $reporter) {
			ingest_tick('closing: topo_run_input');
			if (isset($run->failed_hosts[(int) $hostid]) || isset($pass_b_failed[$hostid])) {
				continue;
			}
			foreach ($reporter['snapshots'] as $by_type) {
				ingest_tick('closing: topo_run_input');
				foreach ($by_type as $snapshot) {
					ingest_tick('closing: topo_run_input');
					$input_rows[] = [(int) $snapshot['itemid'], $snapshot['rows_hash']];
				}
			}
		}
		// task 160 (D45 item 2): the rules that a delete in Zabbix itself removed while the run worked are left out (one query for the rules that are still there: a row of a deleted rule would fail the whole insert)
		if ($input_rows) {
			$live_items = array_flip($pdo->query('SELECT itemid FROM items WHERE itemid IN ('.implode(',', array_map(static fn (array $row): int => $row[0], $input_rows)).')')->fetchAll(IngestDb::FETCH_COLUMN));
			$input_rows = array_values(array_filter($input_rows, static fn (array $row): bool => isset($live_items[$row[0]])));
		}
		foreach (array_chunk($input_rows, 500) as $chunk) {
			ingest_tick('closing: topo_run_input');
			$pdo->prepare('INSERT INTO topo_run_input (itemid, rows_hash) VALUES '.implode(', ', array_fill(0, count($chunk), '(?, ?)')))
				->execute(array_merge(...$chunk));
		}
		$pdo->commit();
	}
	catch (Throwable $exception) {
		if ($pdo->inTransaction()) {
			$pdo->rollBack();
		}
		fwrite(STDERR, 'WARNING: the hashes of the snapshots were not written (is the table topo_run_input there? mysql_migrate_run_input.sql): '.$exception->getMessage()."\n");
	}
}
IngestProfile::step('closing: run summary');
finish_run($ok ? 'done' : 'error', $summary, $ok ? null : "{$skipped} reporter(s) failed and none succeeded — see stderr/run log for details.");
