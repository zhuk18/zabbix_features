/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software; you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

#include "topology_run.h"

#include <string.h>

/*
 * server/011: the state of one run (PHP IngestRun and the summary of ingest.php, "$summary = [...]" and "$summary += [...]").
 */

static zbx_jv_t	*topology_zero_obj(const char *const *keys)
{
	zbx_jv_t	*object = zbx_jv_obj();

	for (; NULL != *keys; keys++)
		zbx_jv_set(object, *keys, zbx_jv_int(0));

	return object;
}

/* { "count": 0, "list": [] } */
static zbx_jv_t	*topology_count_list(void)
{
	zbx_jv_t	*object = zbx_jv_obj();

	zbx_jv_set(object, "count", zbx_jv_int(0));
	zbx_jv_set(object, "list", zbx_jv_arr());

	return object;
}

/* { "count": 0, "<name>": {} } */
static zbx_jv_t	*topology_count_map(const char *name)
{
	zbx_jv_t	*object = zbx_jv_obj();

	zbx_jv_set(object, "count", zbx_jv_int(0));
	zbx_jv_set(object, name, zbx_jv_obj());

	return object;
}

/* ingest.php: $summary = [...]; $summary += [...] (the first block first, then the second, in the PHP order) */
zbx_jv_t	*zbx_topology_summary_new(void)
{
	static const char *const	first[] = {"devices_created", "devices_updated", "ports_created", "links_created",
			"pseudo_ports_converted", "pseudo_ports_ambiguous", "pseudo_ports_move_failed",
			"pseudo_ports_kept_manual", "pseudo_ports_removed", NULL};
	static const char *const	observations[] = {"applied", "device_only", "shadowed", "conflict", "ambiguous",
			"old_snapshot", "port_limit", "local_port_unresolved", NULL};
	static const char *const	reasons[] = {"name_on_several_ports", "if_index_missing", "no_ports",
			"name_not_found", NULL};
	zbx_jv_t			*s = zbx_jv_obj(), *o;

	for (int i = 0; NULL != first[i]; i++)
		zbx_jv_set(s, first[i], zbx_jv_int(0));
	zbx_jv_set(s, "pseudo_ports", zbx_jv_arr());

	zbx_jv_set(s, "pseudo_ports_reindexed", zbx_jv_int(0));
	zbx_jv_set(s, "reporters_processed", zbx_jv_int(0));
	zbx_jv_set(s, "reporters_skipped", zbx_jv_obj());		/* reason => count */
	zbx_jv_set(s, "reporters_skipped_list", zbx_jv_arr());

	o = zbx_jv_set(s, "identity_keys_built", zbx_jv_obj());
	zbx_jv_set(o, "devices", zbx_jv_int(0));
	zbx_jv_set(o, "keys", zbx_jv_int(0));
	zbx_jv_set(o, "skipped", zbx_jv_arr());

	zbx_jv_set(s, "identity_keys_orphaned", zbx_jv_int(0));

	o = zbx_jv_set(s, "reporters_failed", zbx_jv_obj());
	zbx_jv_set(o, "count", zbx_jv_int(0));
	zbx_jv_set(o, "list", zbx_jv_arr());

	zbx_jv_set(s, "snapshots_ignored_type_mismatch", zbx_jv_int(0));
	zbx_jv_set(s, "snapshots_old", zbx_jv_arr());
	zbx_jv_set(s, "ports_neighbor_limit", zbx_jv_arr());
	zbx_jv_set(s, "hosts_ports_disagree", topology_count_list());
	zbx_jv_set(s, "ports_index_followed", zbx_jv_int(0));
	zbx_jv_set(s, "ports_index_dropped", zbx_jv_int(0));

	o = zbx_jv_set(s, "snapshots_total", zbx_jv_obj());
	zbx_jv_set(o, "snapshots", zbx_jv_int(0));
	zbx_jv_set(o, "snapshot_rows", zbx_jv_int(0));
	zbx_jv_set(o, "snapshot_bytes", zbx_jv_int(0));

	zbx_jv_set(s, "fresh_seconds", zbx_jv_int(604800));	/* run_init sets the value of the run */
	zbx_jv_set(s, "freshness_warning", zbx_jv_null());	/* PHP: the text of the warning or null */
	zbx_jv_set(s, "observations", topology_zero_obj(observations));

	zbx_jv_set(s, "links_superseded", zbx_jv_int(0));
	zbx_jv_set(s, "links_revived", zbx_jv_int(0));
	zbx_jv_set(s, "ports_ambiguous", zbx_jv_int(0));
	zbx_jv_set(s, "links_ports_differ", zbx_jv_int(0));
	zbx_jv_set(s, "manual_links_contradicted", zbx_jv_int(0));
	zbx_jv_set(s, "manual_links_accepted_deleted", zbx_jv_int(0));
	zbx_jv_set(s, "associations_orphaned_cleared", zbx_jv_int(0));
	zbx_jv_set(s, "observations_removed", zbx_jv_int(0));
	zbx_jv_set(s, "links_device_level", zbx_jv_int(0));
	zbx_jv_set(s, "rows_identity_invalid", zbx_jv_obj());	/* itemid => count */
	zbx_jv_set(s, "rows_chassis_invalid", zbx_jv_obj());	/* itemid => count */
	zbx_jv_set(s, "rows_no_identity", topology_count_map("by_rule"));
	zbx_jv_set(s, "rows_duplicate_claim", topology_count_map("by_rule"));

	o = zbx_jv_set(s, "rows_local_port_unresolved", zbx_jv_obj());
	zbx_jv_set(o, "count", zbx_jv_int(0));
	zbx_jv_set(o, "by_reason", topology_zero_obj(reasons));
	zbx_jv_set(o, "by_rule", zbx_jv_obj());		/* itemid => { reason => count } */

	zbx_jv_set(s, "identity_keys_shared", topology_count_list());
	zbx_jv_set(s, "macs_shared", topology_count_list());
	zbx_jv_set(s, "hosts_associated_by_mac", topology_count_list());
	zbx_jv_set(s, "hosts_duplicate_transport", zbx_jv_arr());
	zbx_jv_set(s, "links_refined", zbx_jv_int(0));
	zbx_jv_set(s, "device_level_reasons", zbx_jv_obj());	/* reason => count */

	return s;
}

void	zbx_topology_run_init(zbx_topology_run_t *run, zbx_dbconn_t *db, int now, zbx_topology_run_tick_f tick,
		void *tick_data)
{
	memset(run, 0, sizeof(*run));

	run->db = db;
	run->now = now;
	run->fresh_seconds = 604800;
	run->port_neighbors_max = 32;
	run->tick = tick;
	run->tick_data = tick_data;
	run->full_run = 1;

	run->summary = zbx_topology_summary_new();

	run->duplicate_candidates = zbx_jv_obj();
	run->chassis_changes = zbx_jv_obj();
	run->port_scope = NULL;
	run->port_chassis_claims = zbx_jv_obj();
	run->pass_b_done = zbx_jv_obj();
	run->reporter_by_address = zbx_jv_obj();
	run->reporter_device_of = zbx_jv_obj();
	run->port_macs = NULL;
	run->bridge_ports = NULL;
	run->link_candidates = zbx_jv_arr();
	run->neighbor_snapshots = zbx_jv_obj();
	run->failed_hosts = zbx_jv_obj();
	run->frozen_itemids = zbx_jv_obj();
	run->limited_ports = zbx_jv_obj();
	run->run_segments = zbx_jv_obj();
	run->decisions = NULL;
}

void	zbx_topology_run_clear(zbx_topology_run_t *run)
{
	zbx_topology_store_forget_all(run);
	zbx_topology_store_forget_keys(run);
	zbx_topology_ports_cache_clear(run, 1);
	zbx_topology_store_forget_observations(run, 1);
	if (0 != run->nodes_cached)
	{
		zbx_hashset_destroy(&run->node_attrs);
		zbx_hashset_destroy(&run->port_by_index);
		zbx_hashset_destroy(&run->ports_read);
		run->nodes_cached = 0;
	}
	zbx_jv_free(run->summary);
	zbx_jv_free(run->duplicate_candidates);
	zbx_jv_free(run->chassis_changes);
	zbx_jv_free(run->port_scope);
	zbx_jv_free(run->port_chassis_claims);
	zbx_jv_free(run->pass_b_done);
	zbx_jv_free(run->reporter_by_address);
	zbx_jv_free(run->reporter_device_of);
	zbx_jv_free(run->port_macs);
	zbx_jv_free(run->bridge_ports);
	zbx_jv_free(run->link_candidates);
	zbx_jv_free(run->neighbor_snapshots);
	zbx_jv_free(run->failed_hosts);
	zbx_jv_free(run->frozen_itemids);
	zbx_jv_free(run->limited_ports);
	zbx_jv_free(run->run_segments);
	zbx_jv_free(run->decisions);

	run->summary = run->duplicate_candidates = run->chassis_changes = run->port_scope = NULL;
	run->port_chassis_claims = run->pass_b_done = run->reporter_by_address = run->reporter_device_of = NULL;
	run->link_candidates = run->neighbor_snapshots = run->failed_hosts = run->frozen_itemids = NULL;
	run->limited_ports = run->run_segments = run->decisions = run->port_macs = NULL;
}

/* 1 = go on, 0 = stopped, -1 = lock lost; run->stopped is 1 after a stop and -1 after a lock loss */
int	zbx_topology_run_tick(zbx_topology_run_t *run)
{
	int	ret;

	if (0 != run->stopped)
		return 1 == run->stopped ? 0 : -1;

	if (NULL == run->tick)
		return 1;

	if (1 == (ret = run->tick(run->tick_data)))
		return 1;

	run->stopped = -1 == ret ? -1 : 1;

	return ret;
}

int	zbx_topology_begin(zbx_topology_run_t *run)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	int		ret = SUCCEED;

	if (ZBX_DB_OK != zbx_dbconn_begin(run->db))
		return FAIL;

	if ('\0' == *run->fence_owner)
		return SUCCEED;

	if (NULL == (result = zbx_dbconn_select(run->db, "select owner from topo_run_mark where id=1 for update")))
	{
		zbx_dbconn_rollback(run->db);
		return FAIL;
	}

	if (NULL == (row = zbx_db_fetch(result)) || 0 != strcmp(row[0], run->fence_owner))
		ret = FAIL;

	zbx_db_free_result(result);

	if (SUCCEED != ret)
	{
		zbx_dbconn_rollback(run->db);
		zabbix_log(LOG_LEVEL_WARNING, "topology manager lost the run lock at the fence; stopping without further writes");
		run->stopped = -1;
	}

	return ret;
}
