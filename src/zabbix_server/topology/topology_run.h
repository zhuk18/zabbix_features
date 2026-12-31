/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software; you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

#ifndef ZABBIX_TOPOLOGY_RUN_H
#define ZABBIX_TOPOLOGY_RUN_H

/*
 * The PHP run that this code was made from is at the tag topology_prototypes_final; the comments of this folder name its classes and functions.
 *
 * server/011: the state of one full run in C, the analog of the PHP class IngestRun
 * (PHP IngestRun) and the shared helpers of IngestStore and IngestKeys.
 *
 * DESIGN RULES of the port (every module follows them):
 *  - The database is the data layer. A read is an SQL statement on run->db (the work connection, inside the
 *    transaction of the step). There is NO in-memory structure like PHP's IngestData (task 154) in the port: the
 *    task is "port first, measure, then say what can be cached". What PHP read before task 154 with a SELECT, C
 *    reads with a SELECT. (The model of 009 is used by pass A only and is not kept up to date after pass A.)
 *  - The state that PHP keeps in arrays of the run is a zbx_jv_t tree with the same shape and the same keys
 *    (the summary of model section 6.11 first of all). Counters are zbx_jv_inc(); lists are zbx_jv_push().
 *    Key order in a PHP array that is iterated with ksort or in insertion order is kept.
 *  - One C function for one PHP method; the comment above it names the PHP file and method. The behavior of PHP is
 *    kept, including its order of rows and its tie-breaks (ORDER BY exactly as PHP).
 *  - A function that runs SQL returns SUCCEED/FAIL (FAIL = a statement failed; the caller rolls back the step) or a
 *    value and sets *err on failure where the signature says so. Between statements of a loop call run->tick.
 *  - SQL that works on MySQL and MariaDB; JSON in the columns is read as text and decoded by zbx_jv_parse.
 */

#include "zbxcommon.h"
#include "zbxdbhigh.h"
#include "zbxalgo.h"

#include "topology_jv.h"
#include "topology_model.h"

/* returns 1 while the run may continue, 0 when it was stopped (ZBX_IS_RUNNING), -1 on lock loss, as the 009 tick */
typedef int	(*zbx_topology_run_tick_f)(void *data);

/* CTopologyFreshness::FRESH_DEFAULT (ui/include/classes/topology/CTopologyFreshness.php) */
#define ZBX_TOPO_LINK_STALE_PERIOD	604800	/* seconds: a link is stale after 7 days */
#define ZBX_TOPO_PORT_NEIGHBORS_MAX	128	/* neighbors on a reporter port; above it the port is limited */

typedef struct
{
	zbx_dbconn_t	*db;			/* the work connection; the caller owns begin/commit/rollback */
	int		now;			/* the clock of the run (run->now in PHP), fixed at the start */
	int		max_age_seconds;	/* model 8.8: the longest allowed age of a snapshot */
	int		port_neighbors_max;	/* ZBX_TOPO_PORT_NEIGHBORS_MAX */

	zbx_topology_run_tick_f	tick;
	void			*tick_data;
	int			stopped;	/* set when tick returned 0 or -1; loops must return FAIL-free early */

	/* the run summary, model section 6.11 (PHP $run->summary), same keys */
	zbx_jv_t	*summary;

	/* PHP IngestRun properties, same shapes. "k => v" maps are objects with the key as text. */
	zbx_jv_t	*duplicate_candidates;	/* device id => { "reason|other|key|value" => {device_id, reason, key, value} } */
	zbx_jv_t	*chassis_changes;	/* device id => [chassis, key] */
	zbx_jv_t	*port_scope;		/* NULL until loaded; local port id => { device id => {addrs: {addr: true}, name} } */
	zbx_jv_t	*port_chassis_claims;	/* "hostid|local port" => [ {device_id, addrs, name, chassis} ] */
	zbx_jv_t	*pass_b_done;		/* claim key => part (int) */
	zbx_jv_t	*reporter_by_address;	/* segment => address => { hostid => true } */
	zbx_jv_t	*reporter_device_of;	/* hostid => Device id */
	zbx_jv_t	*port_macs;		/* MAC (normal form) => { hostid => true }: the port MACs of the reporters (6.7.1 row 1, 2.169); NULL until built */
	zbx_jv_t	*bridge_ports;		/* Device id => [names of its Ports whose ifType in its PORTS rows is 209]: model 6.7.2 "Bridge path", 2.192; built with port_macs, NULL until built */
	zbx_jv_t	*link_candidates;	/* array of candidate objects (every PHP key of a candidate, see IngestObserve) */
	zbx_jv_t	*neighbor_snapshots;	/* itemid => {itemid, clock, hostid} */
	zbx_jv_t	*failed_hosts;		/* hostid => true */
	zbx_jv_t	*frozen_itemids;	/* itemid => true */
	zbx_jv_t	*limited_ports;		/* hostid => { if_index => neighbors } */
	zbx_jv_t	*run_segments;		/* hostid => segment text (IngestKeys::segmentOf cache) */
	zbx_jv_t	*decisions;		/* the decision state of IngestDecisions (module-private shape, owned by topology_decisions.c) */

	int		full_run;		/* !zabbix_host_filter */
	char		fence_owner[191];	/* D101: the token of the run; when set, every work transaction starts with zbx_topology_begin() (the check of topo_run_mark.owner); empty in a test */
	char		run_id[33];		/* PHP $run->run_id: the run row's run_id (the cause of a link this run supersedes, 2.159); empty in a test */

	/* ids of topo_nodes and topo_link are taken from the `ids` table in blocks (zbx_topology_next_id) */
	zbx_uint64_t	id_next[2], id_left[2];
	int		id_block[2];

	/* what the run read of topo_nodes (topology_store.c): attrs by id, and the lowest Port id of (Device, if_index) for the Devices
	 * whose Ports were read. Kept equal to the table by every write of attrs and of a Port (zbx_topology_store_forget_*). */
	int		nodes_cached;
	int		lag_cached;
	int		obs_cached;
	void		*keys_cache;	/* topo_identity_keys of the run (topology_store.c), NULL = not read */
	zbx_hashset_t	obs, obs_items;	/* topo_link_state of the items the run read: by the row; the items read */
	zbx_hashset_t	lag_counts, lag_read;	/* topology_ports.c: LAG aggregate Port id => its members, Devices read */
	zbx_hashset_t	node_attrs, port_by_index, ports_read;	/* ports_read: device_id => the ids of its Ports, by id */

	/* closing work (topology_close.c). Must be zero after zbx_topology_run_init. */
	int		phase_2_failed;		/* PHP !$phase_2_done: set by the caller of Resolve when Resolve failed */
	int		close_ok;		/* set by zbx_topology_close_run: PHP $ok, 1 = status 'done', 0 = 'error' */
	int		close_skipped;		/* set by zbx_topology_close_run: PHP $skipped (for the error text) */
}
zbx_topology_run_t;

void	zbx_topology_run_init(zbx_topology_run_t *run, zbx_dbconn_t *db, int now, zbx_topology_run_tick_f tick,
		void *tick_data);
void	zbx_topology_run_clear(zbx_topology_run_t *run);
/* 1 = go on, 0 = stopped, -1 = lock lost; sets run->stopped. Safe to call in every loop. */
int	zbx_topology_run_tick(zbx_topology_run_t *run);
/* D101: BEGIN on the work connection, then SELECT owner FROM topo_run_mark WHERE id=1 FOR UPDATE as the first statement and a comparison with run->fence_owner. A different value: roll back, log one line,
 * run->stopped = -1 (the lock is lost; the run writes nothing more) and FAIL. Every transaction of a run that writes the model starts here. */
int	zbx_topology_begin(zbx_topology_run_t *run);
/* The summary of a fresh run with every key PHP initializes (the PHP run, "$summary = [...]"), zero counters. */
zbx_jv_t	*zbx_topology_summary_new(void);

/* ===================== topology_store.c : IngestStore + IngestKeys (SQL) ===================== */

/* the next id of topo_nodes (ZBX_TOPOLOGY_IDS_NODES) or topo_link (ZBX_TOPOLOGY_IDS_LINKS): one reservation in `ids` for a block, 0 on a database error */
#define ZBX_TOPOLOGY_IDS_NODES	0
#define ZBX_TOPOLOGY_IDS_LINKS	1
zbx_uint64_t	zbx_topology_next_id(zbx_topology_run_t *run, int which);

/* ---- links (model 3.3): the run keeps the values of a link as an object; the table has a column for each of them ---- */
/* the columns that the object is made of, in the order that zbx_topology_link_attrs() reads them */
#define ZBX_TOPOLOGY_LINK_FIELDS	"topo_linkid,src_portid,dst_deviceid,dst_portid,discovered_via,last_seen," \
		"faded,far_port_reason,far_port,far_port_descr,far_port_type,lldp_port,cdp_port"
zbx_jv_t	*zbx_topology_link_attrs(zbx_db_row_t row);
/* the object as the table keeps it: what a comparison with a stored link must use */
zbx_jv_t	*zbx_topology_link_canonical(const zbx_jv_t *attrs, int far_known);
/* "discovered_via='...',..." for an update; freed by the caller */
char		*zbx_topology_link_set(zbx_dbconn_t *db, const zbx_jv_t *attrs, int far_known);
/* a new row; dst_portid 0 = the far Port is not known. SUCCEED or FAIL */
int		zbx_topology_link_insert(zbx_topology_run_t *run, zbx_uint64_t linkid, zbx_uint64_t src_portid,
		zbx_uint64_t dst_deviceid, zbx_uint64_t dst_portid, const zbx_jv_t *attrs);

/* a node row was changed or deleted by SQL outside topology_store.c: its attrs are read again; the Port index is read again as well */
/* the Port ids of a Device in id order (`order by id`); the attrs of each come from zbx_topology_store_node_attrs */
int		zbx_topology_store_ports_of(zbx_topology_run_t *run, zbx_uint64_t device_id, zbx_vector_uint64_t *ids);
const char	*zbx_topology_store_node_type(zbx_topology_run_t *run, zbx_uint64_t node_id);
void		zbx_topology_store_forget_node(zbx_topology_run_t *run, zbx_uint64_t node_id);
/* several rows were changed by one statement */
void		zbx_topology_store_forget_all(zbx_topology_run_t *run);
void		zbx_topology_store_forget_keys(zbx_topology_run_t *run);
int		zbx_topology_exists(zbx_topology_run_t *run, int *found, const char *sql_fmt, ...)
		__zbx_attr_format_printf(3, 4);
/* observations or edges were deleted by SQL (or by a cascade): the observations read are read again; destroy = free them (end of the run) */
void		zbx_topology_store_forget_observations(zbx_topology_run_t *run, int destroy);
/* topology_ports.c: drop the LAG member counts (frees them when the run ends) */
void		zbx_topology_ports_cache_clear(zbx_topology_run_t *run, int destroy);

/* SQL text helpers: escape a value for a string literal ('...'), the result is allocated */
char		*zbx_topology_esc(zbx_dbconn_t *db, const char *value);

/* IngestStore::findPort: the Port of a Device by if_index (lowest id), 0 if none */
zbx_uint64_t	zbx_topology_store_find_port(zbx_topology_run_t *run, zbx_uint64_t device_id, zbx_int64_t if_index);
/* IngestStore::nodeAttrs: attrs of a node as an object (empty object when none); caller frees */
zbx_jv_t	*zbx_topology_store_node_attrs(zbx_topology_run_t *run, zbx_uint64_t node_id);
/* IngestStore::writeAttrs: writes attrs only when they differ from `before` (updated_at moves only then).
 * *written = 1 when it wrote. Returns SUCCEED/FAIL. */
int		zbx_topology_store_write_attrs(zbx_topology_run_t *run, zbx_uint64_t node_id, const zbx_jv_t *attrs,
		const zbx_jv_t *before, int *written);
/* IngestStore::port: merge-upsert of a Port; overlay/soft may be NULL. Returns the id, 0 on failure. */
zbx_uint64_t	zbx_topology_store_port(zbx_topology_run_t *run, zbx_uint64_t device_id, zbx_int64_t if_index,
		const zbx_jv_t *overlay, const zbx_jv_t *soft);
/* IngestStore::observation. A NULL pointer / 0 id means PHP null. Returns the observation id, 0 on failure. */
zbx_uint64_t	zbx_topology_store_observation(zbx_topology_run_t *run, zbx_uint64_t itemid, const char *local_port_ref,
		zbx_uint64_t local_port_id, const char *remote_key, const zbx_jv_t *remote_attrs, const char *outcome,
		zbx_uint64_t linkid, zbx_uint64_t device_id, int seen_at, const char *precision,
		const char *far_port_reason, zbx_uint64_t row_id);
/* "Remove association": SUCCEED or FAIL */
int		zbx_topology_store_depromote(zbx_topology_run_t *run, zbx_uint64_t device_id, zbx_uint64_t target_nodeid);

/* IngestStore::promote: 1 = promoted (PHP true), 0 = not promoted (PHP false: already represented / target taken), -1 = SQL failed */
int		zbx_topology_store_promote(zbx_topology_run_t *run, zbx_uint64_t device_id, zbx_uint64_t target_nodeid,
		const char *matched_by);
/* IngestStore::findOrCreateHostNode: returns the Host node id, 0 on failure */
zbx_uint64_t	zbx_topology_store_find_or_create_host_node(zbx_topology_run_t *run, zbx_uint64_t hostid);
/* IngestStore::confirmLower */
/* IngestStore::validateEdge: SUCCEED, or FAIL with *error set (allocated) when the ends are of a wrong type */
int		zbx_topology_store_validate_link(zbx_topology_run_t *run, zbx_uint64_t src_portid, zbx_uint64_t dst_deviceid,
		zbx_uint64_t dst_portid, const zbx_jv_t *attrs, char **error);
/* insert a topo_nodes row (type, device_id (0 = NULL), host_ref (0 = NULL), attrs); returns the new id, 0 on failure.
 * Counters of the summary are NOT touched here: the caller does it as PHP does. */
zbx_uint64_t	zbx_topology_store_insert_node(zbx_topology_run_t *run, const char *type, zbx_uint64_t device_id,
		zbx_uint64_t host_ref, const zbx_jv_t *attrs);

/* IngestKeys */
/* segmentOf: 'server', 'proxy:<id>' or 'pg:<id>'; the string lives in run->run_segments */
const char	*zbx_topology_keys_segment_of(zbx_topology_run_t *run, zbx_uint64_t hostid);
/* chassisKey: allocated key or NULL (no key) */
char		*zbx_topology_keys_chassis_key(const char *value, const char *type, const char *segment);
char		*zbx_topology_keys_ip_key(const char *addr, const char *segment);
/* keyHolders: Devices that hold a key (replaced keys only when `replaced`), ordered by id */
int		zbx_topology_keys_holders(zbx_topology_run_t *run, const char *key, int replaced,
		zbx_vector_uint64_t *ids);
/* classHolders: with the merge records of 6.7.8 (calls zbx_topology_decisions_alias_keys / note_ambiguous) */
int		zbx_topology_keys_class_holders(zbx_topology_run_t *run, const char *key, int replaced,
		zbx_vector_uint64_t *ids);
int		zbx_topology_keys_device_has_kind(zbx_topology_run_t *run, zbx_uint64_t device_id, const char *kind);
int		zbx_topology_keys_device_holds_key(zbx_topology_run_t *run, zbx_uint64_t device_id, const char *key);
int		zbx_topology_keys_insert(zbx_topology_run_t *run, zbx_uint64_t device_id, const char *key, const char *kind,
		int seen_at, int replaced);
/* registerKeys: `incoming` is the PHP $incoming array as an object (cdp_key, chassis_key, ...) */
int		zbx_topology_keys_register(zbx_topology_run_t *run, zbx_uint64_t device_id, const zbx_jv_t *incoming,
		int seen_at, int by_reporter);
/* skipReason / buildIdentityKeys are pass A (done in 009 and in the normalize stage of PHP); not ported here */

/* ===================== topology_address.c : CTopologyAddress (ui/include/classes/topology/CTopologyAddress.php) ===================== */
/* Every function is the C form of the static method of the same name. Arrays of strings are zbx_vector_str_t
 * (created by the caller); a PHP array of addresses sorted as PHP does (sortKey) is kept sorted. */
int		zbx_topology_addr_counts_as_identity(const char *address);
/* claimAddresses($attrs): `attrs` is an object with rem_mgmt_ip / rem_man_addrs (or the claim attrs); out gets the
 * sorted unique addresses */
void		zbx_topology_addr_claim_addresses(const zbx_jv_t *attrs, zbx_vector_str_t *out);
int		zbx_topology_life_apply(zbx_topology_run_t *run, zbx_dbconn_t *db);
char		*zbx_topology_addr_name_key(const char *name);
/* scopePorts($attrs): the scope_ports of a Device (also converts the old scope_port) */
void		zbx_topology_addr_scope_ports(const zbx_jv_t *attrs, zbx_vector_uint64_t *out);
/* claimsMatch($a, $b): a, b are objects {addrs: [..], name: ".."} */
int		zbx_topology_addr_claims_match(const zbx_jv_t *a, const zbx_jv_t *b);

/* ===================== topology_decisions.c : IngestDecisions (operator decision records) ===================== */
/* The module owns run->decisions. load() runs once at the start of the run (normalize stage), in PHP after the keys. */
int		zbx_topology_decisions_load(zbx_topology_run_t *run);
int		zbx_topology_decisions_has_port_classes(zbx_topology_run_t *run);
/* ownPortKey: allocated key or NULL */
char		*zbx_topology_decisions_own_port_key(zbx_topology_run_t *run, zbx_uint64_t hostid, zbx_uint64_t local_port_id,
		const char *claim_name);
/* portClassDevices: Device ids found by the other ports of the merge class of own_key (port_scope as run->port_scope) */
void		zbx_topology_decisions_port_class_devices(zbx_topology_run_t *run, const char *own_key,
		zbx_vector_uint64_t *out);
int		zbx_topology_decisions_join_scope(zbx_topology_run_t *run, zbx_uint64_t device_id, zbx_uint64_t local_port_id);
void		zbx_topology_decisions_note_kept_name(zbx_topology_run_t *run, zbx_uint64_t device_id, zbx_uint64_t hostid,
		zbx_uint64_t local_port_id, const char *name);
/* aliasKeys: the other keys of the merge class of `key` (empty when none) */
int		zbx_topology_decisions_names_key(zbx_topology_run_t *run, const char *key);
void		zbx_topology_decisions_alias_keys(zbx_topology_run_t *run, const char *key, zbx_vector_str_t *out);
void		zbx_topology_decisions_note_ambiguous(zbx_topology_run_t *run, const char *key,
		const zbx_vector_uint64_t *device_ids);
int		zbx_topology_decisions_give_keys(zbx_topology_run_t *run, zbx_uint64_t device_id, int seen_at);
int		zbx_topology_decisions_mark_port_keys(zbx_topology_run_t *run);
int		zbx_topology_decisions_release_keys(zbx_topology_run_t *run);
int		zbx_topology_decisions_apply_operator_records(zbx_topology_run_t *run);
/* dismissedPairs: the pair (a < b) with the record that names it; the last record of a pair wins, the pair keeps the
 * place of its first one, as in the PHP array */
typedef struct
{
	zbx_uint64_t	a, b;
	zbx_int64_t	created_at;
	zbx_uint64_t	created_by;
}
zbx_topology_dismissed_t;


void		zbx_topology_decisions_dismissed_pairs(zbx_topology_run_t *run, zbx_vector_ptr_t *out);

/* ===================== topology_identify.c : IngestIdentify ===================== */
/* resolveDevice/device/noteShared/noteDuplicate/noteKeyShared/noteChassisChange/loadPortScope/registerPortDevice/findChassisless.
 * `incoming` / `claim` / `identity` are the PHP arrays as objects. */
/* IngestIdentify::device. Returns the Device id, 0 when PHP returns null OR for `no_create` (see *no_create_hit), and
 * sets *failed = 1 when a statement failed. */
/* IngestIdentify::portMacDevice (6.7.1 row 1, 2.169): the Device of the one other reporter whose port MACs hold the key, else 0; *failed = 1 when a statement failed */
zbx_uint64_t	zbx_topology_identify_port_mac_device(zbx_topology_run_t *run, const char *key, zbx_uint64_t own_hostid,
		int *failed);
zbx_uint64_t	zbx_topology_identify_device(zbx_topology_run_t *run, const zbx_jv_t *incoming, zbx_uint64_t local_port_id,
		int seen_at, int for_reporter, const zbx_vector_uint64_t *exclude, int force_new, int *no_create_hit,
		int *failed);
void		zbx_topology_identify_note_duplicate(zbx_topology_run_t *run, zbx_uint64_t on, zbx_uint64_t other,
		const char *reason, const char *key, const char *value);
void		zbx_topology_identify_note_key_shared(zbx_topology_run_t *run, const zbx_vector_uint64_t *device_ids,
		const char *key, const char *value);
void		zbx_topology_identify_note_chassis_change(zbx_topology_run_t *run, zbx_uint64_t device_id, const char *chassis,
		const char *key);
/* IngestIdentify::noteShared (identity_keys_shared of the summary) and IngestIdentify::loadPortScope (fills run->port_scope
 * once; FAIL when a statement failed) */
void		zbx_topology_identify_note_shared(zbx_topology_run_t *run, const char *kind, const char *value,
		const zbx_vector_uint64_t *node_ids);
int		zbx_topology_identify_load_port_scope(zbx_topology_run_t *run);
int		zbx_topology_identify_register_port_device(zbx_topology_run_t *run, zbx_uint64_t local_port_id,
		zbx_uint64_t device_id, const zbx_vector_str_t *addrs, const char *name);
/* IngestIdentify::findChassisless: result[0] is "found" / "ambiguous" / "new" / "new_key" / "skip"; for "found" the
 * Device id is in *device_id and *by_class is 1 for the 2.126 class join. */
typedef enum { ZBX_TOPOLOGY_FOUND, ZBX_TOPOLOGY_AMBIGUOUS, ZBX_TOPOLOGY_NEW, ZBX_TOPOLOGY_NEW_KEY, ZBX_TOPOLOGY_SKIP }
zbx_topology_chassisless_t;
zbx_topology_chassisless_t	zbx_topology_identify_find_chassisless(zbx_topology_run_t *run, zbx_uint64_t hostid,
		const char *segment, zbx_uint64_t local_port_id, const zbx_jv_t *claim, int joins_only,
		zbx_uint64_t *device_id, int *by_class, int *failed);

/* ===================== topology_farport.c : IngestFarPort ===================== */
void		zbx_topology_farport_normalize_port_name(const char *name, char *out, size_t out_size);
int		zbx_topology_farport_pseudo_local_if_index(const char *remote_port_id, const char *remote_port_id_subtype,
		int *if_index);	/* SUCCEED + *if_index, or FAIL for PHP null */
char		*zbx_topology_farport_far_pseudo_name(const zbx_jv_t *row);	/* allocated */
int		zbx_topology_farport_merge_pseudo_port(zbx_topology_run_t *run, zbx_uint64_t reporter_device_id,
		zbx_uint64_t real_port_id, const char *real_port_name);
int		zbx_topology_farport_convert_leftover_pseudo_ports(zbx_topology_run_t *run, zbx_uint64_t device_id);
const char	*zbx_topology_farport_if_type(const char *value, const char *name);
const char	*zbx_topology_farport_status(const char *value);
int		zbx_topology_farport_reindex_pseudo_ports(zbx_topology_run_t *run);
/* model 8.4: the gone rows as candidates of run->link_candidates; after pass B of every reporter */
int		zbx_topology_pass_gone(zbx_topology_run_t *run, zbx_topology_model_t *model);
int		zbx_topology_farport_find(zbx_topology_run_t *run, zbx_jv_t *candidate, const zbx_jv_t *row);
zbx_uint64_t	zbx_topology_identify_lookup(zbx_topology_run_t *run, const char *key, const char *raw, int *shared,
		int *failed);

/* classifyCandidates: works on run->link_candidates in place */
int		zbx_topology_farport_classify_candidates(zbx_topology_run_t *run, zbx_jv_t *candidates);

/* ===================== topology_neighbors.c : IngestObserve (pass B) ===================== */
/* reporterNeighbors for one reporter. `reporter` is the PHP reporter array as an object:
 *   {hostid, host, snapshots: {<type>: [ {itemid, clock, old, rows: [row objects]} ]}} with type 3 NEIGHBORS = "4"? -
 * the module that builds it from the 009 model is topology_neighbors.c itself (it owns the conversion). */
/* a port of the reporter as pass B sees it: if_index and the first non-empty name, descr, mac (NULL = not set) */
typedef struct
{
	zbx_int64_t	if_index;
	char		*name;
	char		*descr;
	char		*mac;
}
zbx_topology_port_t;

void		zbx_topology_neighbors_port_add(zbx_vector_ptr_t *ports, const zbx_jv_t *row);
void		zbx_topology_neighbors_port_free(zbx_topology_port_t *port);
/* model 6.7.6: NULL and *if_index when the local port of a neighbor row is resolved, else the reason */
const char	*zbx_topology_neighbors_local_port(const zbx_jv_t *row, const zbx_vector_ptr_t *ports, zbx_int64_t *if_index);

/* IngestSelf::allowedAge: the allowed age in seconds of a snapshot of a rule (model 6.2, 2.96); the normalize stage
 * needs it for the flag "old" and summary.snapshots_old. Cached per run. */
#define ZBX_TOPO_SNAPSHOT_AGE_MIN	600	/* model 6.2: no rule allows a snapshot less than this */
int		zbx_topology_neighbors_allowed_age(zbx_topology_run_t *run, zbx_uint64_t itemid);
int		zbx_topology_pass_b_reporter(zbx_topology_run_t *run, zbx_topology_model_t *model,
		zbx_topology_model_reporter_t *reporter, zbx_uint64_t device_id,
		const char *segment, int group);

/* ===================== topology_links.c : IngestLinks (Resolve) + manual links ===================== */
int		zbx_topology_links_link_reporter_self(zbx_topology_run_t *run, zbx_uint64_t device_id, zbx_uint64_t hostid,
		const char *host_label);
int		zbx_topology_links_resolve(zbx_topology_run_t *run, const zbx_vector_uint64_t *frozen_edges);
int		zbx_topology_links_count_contradicted_manual(zbx_topology_run_t *run);

/* ===================== topology_close.c : the closing work ===================== */
/* IngestMarks */
int		zbx_topology_close_clear_orphaned_associations(zbx_topology_run_t *run);
int		zbx_topology_close_delete_accepted_manual_links(zbx_topology_run_t *run);
int		zbx_topology_close_associate_hosts_by_mac(zbx_topology_run_t *run);
int		zbx_topology_close_clean_stale_observations(zbx_topology_run_t *run, const zbx_vector_uint64_t *usable_itemids);
/* the rest of the PHP run after Resolve: devices last seen, duplicate candidates, topo_run_input, the summary */
int		zbx_topology_close_run(zbx_topology_run_t *run, zbx_topology_model_t *model);

#endif
