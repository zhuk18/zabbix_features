/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software; you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

/*
 * server/011, part 3: the closing work of a run in C.
 *
 * PHP: PHP IngestMarks (clearOrphanedAssociations, deleteAcceptedManualLinks,
 * associateHostsByMac, cleanStaleObservations) and the tail of the PHP run from
 * ingest_stage('closing') to the end (stale observations, inventory MAC match, devices last seen, duplicate
 * candidates, manual links contradicted, topo_run_input, finish_run() as far as it makes summary content: the list
 * "Needs attention" and `stats`).
 */

#include "topology_run.h"

#include "zbxalgo.h"
#include "topology_dbq.h"
#include "zbxdb.h"
#include "zbxnum.h"
#include "zbxstr.h"

#include "topology_normalize.h"

#include <ctype.h>
#include <string.h>
#include <time.h>
#include <sys/resource.h>

/* ingest_tick(): FAIL-free stop. Returns 1 when the run was stopped (the caller leaves with SUCCEED, no more writes). */
static int	close_stopped(zbx_topology_run_t *run)
{
	if (0 != run->stopped)
		return 1;

	zbx_topology_run_tick(run);

	return 0 != run->stopped ? 1 : 0;
}

#define CLOSE_TICK(run)				\
	do					\
	{					\
		if (0 != close_stopped(run))	\
		{				\
			ret = SUCCEED;		\
			goto out;		\
		}				\
	}					\
	while (0)

/* ------------------------------------------------------------------------------------------------ */
/* small containers: a text key => ordered set of ids (PHP: $a[$key][$id] = true); insertion order kept */
/* ------------------------------------------------------------------------------------------------ */

typedef struct
{
	char			*key;
	zbx_vector_uint64_t	ids;
}
close_group_t;

typedef struct
{
	zbx_hashset_t		hs;
	zbx_vector_ptr_t	order;	/* close_group_t *, in order of insertion of the key */
}
close_groups_t;

static zbx_hash_t	close_group_hash(const void *data)
{
	return ZBX_DEFAULT_STRING_HASH_FUNC(((const close_group_t *)data)->key);
}

static int	close_group_compare(const void *d1, const void *d2)
{
	return strcmp(((const close_group_t *)d1)->key, ((const close_group_t *)d2)->key);
}

static void	close_groups_create(close_groups_t *g)
{
	zbx_hashset_create(&g->hs, 0, close_group_hash, close_group_compare);
	zbx_vector_ptr_create(&g->order);
}

static void	close_groups_destroy(close_groups_t *g)
{
	for (int i = 0; i < g->order.values_num; i++)
	{
		close_group_t	*group = (close_group_t *)g->order.values[i];

		zbx_free(group->key);
		zbx_vector_uint64_destroy(&group->ids);
	}
	zbx_vector_ptr_destroy(&g->order);
	zbx_hashset_destroy(&g->hs);
}

static close_group_t	*close_groups_find(const close_groups_t *g, const char *key)
{
	close_group_t	search;

	search.key = (char *)key;

	return (close_group_t *)zbx_hashset_search(&g->hs, &search);
}

static close_group_t	*close_groups_get(close_groups_t *g, const char *key)
{
	close_group_t	*group, search;

	if (NULL != (group = close_groups_find(g, key)))
		return group;

	search.key = zbx_strdup(NULL, key);
	group = (close_group_t *)zbx_hashset_insert(&g->hs, &search, sizeof(search));
	zbx_vector_uint64_create(&group->ids);
	zbx_vector_ptr_append(&g->order, group);

	return group;
}

/* $a[$key][$id] = true */
static void	close_groups_add(close_groups_t *g, const char *key, zbx_uint64_t id)
{
	close_group_t	*group = close_groups_get(g, key);

	if (FAIL == zbx_vector_uint64_search(&group->ids, id, ZBX_DEFAULT_UINT64_COMPARE_FUNC))
		zbx_vector_uint64_append(&group->ids, id);
}

/* ------------------------------------------------------------------------------------------------ */
/* IngestMarks                                                                                        */
/* ------------------------------------------------------------------------------------------------ */

/* IngestMarks::clearOrphanedAssociations (task 160). Sets summary.associations_orphaned_cleared (the PHP caller stores
 * the returned number there). The caller owns the transaction. */
int	zbx_topology_close_clear_orphaned_associations(zbx_topology_run_t *run)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	zbx_int64_t	count = 0;

	if (NULL == (result = zbx_dbconn_select(run->db, "select count(*) from topo_nodes where type='device'"
			" and represented_by_node_id is null and (represented_by_matched_by is not null"
			" or represented_by_at is not null)")))
		return FAIL;
	if (NULL != (row = zbx_db_fetch(result)) && NULL != row[0])
		count = atoi(row[0]);
	zbx_db_free_result(result);

	if (0 < count && ZBX_DB_OK > zbx_dbconn_execute(run->db, "update topo_nodes set represented_by_matched_by=null,"
			"represented_by_at=null where type='device' and represented_by_node_id is null"
			" and (represented_by_matched_by is not null or represented_by_at is not null)"))
		return FAIL;

	zbx_jv_set(run->summary, "associations_orphaned_cleared", zbx_jv_int(count));

	return SUCCEED;
}

/* IngestMarks::deleteAcceptedManualLinks (task 158, D42). Sets summary.manual_links_accepted_deleted. The caller owns
 * the transaction. */
int	zbx_topology_close_delete_accepted_manual_links(zbx_topology_run_t *run)
{
	zbx_db_result_t		result;
	zbx_db_row_t		row;
	zbx_vector_uint64_t	ids;
	int			ret = FAIL;

	zbx_vector_uint64_create(&ids);

	if (NULL == (result = zbx_dbconn_select(run->db, "select id from topo_edges where type in ('physical_link',"
			"'device_link') and (JSON_EXTRACT(attrs,'$.accepted_at') is not null)"
			" and COALESCE(JSON_UNQUOTE(JSON_EXTRACT(attrs,'$.discovered_via')),'manual')='manual'"
			" order by id")))
		goto out;
	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_uint64_t	id;

		ZBX_STR2UINT64(id, row[0]);
		zbx_vector_uint64_append(&ids, id);
	}
	zbx_db_free_result(result);

	for (int i = 0; i < ids.values_num; i++)
	{
		CLOSE_TICK(run);

		zbx_topology_store_forget_observations(run, 0);
		if (ZBX_DB_OK > zbx_dbconn_execute(run->db, "delete from topo_edges where id=" ZBX_FS_UI64, ids.values[i]))
			goto out;
	}

	zbx_jv_set(run->summary, "manual_links_accepted_deleted", zbx_jv_int(ids.values_num));
	ret = SUCCEED;
out:
	zbx_vector_uint64_destroy(&ids);

	return ret;
}

/* mac_text() of associateHostsByMac: a 12-digit MAC as aa:bb:cc:dd:ee:ff or NULL (also a placeholder) */
static char	*close_mac_text(const char *value, char *buf)
{
	char	digit[12];
	int	n = 0;

	if (NULL == value)
		return NULL;

	for (const char *p = value; '\0' != *p; p++)
	{
		if (NULL == strchr("0123456789abcdefABCDEF:.- ", *p))
			return NULL;
		if (0 != isxdigit((unsigned char)*p))
		{
			if (12 <= n)
				return NULL;
			digit[n++] = (char)tolower((unsigned char)*p);
		}
	}
	if (12 != n)
		return NULL;

	{
		char	*out = buf;

		for (int i = 0; i < 12; i++)
		{
			if (0 != i && 0 == i % 2)
				*out++ = ':';
			*out++ = digit[i];
		}
		*out = '\0';
	}

	return 0 != zbx_topology_normalize_is_placeholder_mac(buf) ? NULL : buf;
}

typedef struct
{
	char		mac[18];
	zbx_uint64_t	id;
	int		seq;
}
close_mac_pair_t;

static int	close_mac_pair_compare(const void *d1, const void *d2)
{
	const close_mac_pair_t	*a = *(const close_mac_pair_t * const *)d1;
	const close_mac_pair_t	*b = *(const close_mac_pair_t * const *)d2;
	int			c;

	if (0 != (c = strcmp(a->mac, b->mac)))
		return c;

	return a->seq < b->seq ? -1 : (a->seq > b->seq);
}

static int	close_mac_pair_id_compare(const void *d1, const void *d2)
{
	const close_mac_pair_t	*a = *(const close_mac_pair_t * const *)d1;
	const close_mac_pair_t	*b = *(const close_mac_pair_t * const *)d2;
	int			c;

	if (0 != (c = strcmp(a->mac, b->mac)))
		return c;
	if (a->id != b->id)
		return a->id < b->id ? -1 : 1;

	return a->seq < b->seq ? -1 : (a->seq > b->seq);
}

/* the macs of the sorted pair vector: the first index of mac and the number of pairs (ids are unique per mac) */
static int	close_mac_range(const zbx_vector_ptr_t *pairs, const char *mac, int *first)
{
	int	lo = 0, hi = pairs->values_num;

	while (lo < hi)
	{
		int	mid = (lo + hi) / 2;

		if (0 > strcmp(((const close_mac_pair_t *)pairs->values[mid])->mac, mac))
			lo = mid + 1;
		else
			hi = mid;
	}
	*first = lo;

	{
		int	n = 0;

		while (lo + n < pairs->values_num && 0 == strcmp(((const close_mac_pair_t *)pairs->values[lo + n])->mac, mac))
			n++;

		return n;
	}
}

static void	close_mac_note_shared(zbx_topology_run_t *run, const char *kind, const char *mac,
		const zbx_vector_ptr_t *pairs, int first, int n)
{
	zbx_jv_t	*shared = zbx_jv_obj_at(run->summary, "macs_shared"), *list;

	zbx_jv_inc(shared, "count", 1);
	list = zbx_jv_arr_at(shared, "list");

	if (200 > zbx_jv_len(list))
	{
		zbx_jv_t	*entry = zbx_jv_push(list, zbx_jv_obj()), *ids;

		zbx_jv_set(entry, "kind", zbx_jv_str(kind));
		zbx_jv_set(entry, "value", zbx_jv_str(mac));
		ids = zbx_jv_set(entry, 0 == strcmp(kind, "host") ? "host_ids" : "node_ids", zbx_jv_arr());
		for (int i = 0; i < n; i++)
		{
			zbx_jv_push(ids, zbx_jv_int((zbx_int64_t)((const close_mac_pair_t *)
					pairs->values[first + i])->id));
		}
	}
}

typedef struct
{
	zbx_uint64_t	device_id;	/* the key */
	zbx_uint64_t	node_id;
	zbx_uint64_t	hostid;
	int		held;		/* the inventory of the host has a MAC of the Device */
}
close_mac_assoc_t;

/* D227: the inventory of the host has a MAC, and one of them is a MAC of another Device */
static void	close_mac_host_state(const zbx_vector_ptr_t *hosts, const zbx_vector_ptr_t *devices,
		const zbx_vector_ptr_t *old_macs, const close_mac_assoc_t *assoc, int *has_mac, int *moved)
{
	for (int i = 0; i < hosts->values_num; i++)
	{
		const close_mac_pair_t	*host = (const close_mac_pair_t *)hosts->values[i];
		const zbx_vector_ptr_t	*sets[] = {devices, old_macs};

		if (host->id != assoc->hostid)
			continue;

		*has_mac = 1;

		for (size_t set = 0; set < ARRSIZE(sets); set++)
		{
			int	first, n = close_mac_range(sets[set], host->mac, &first);

			for (int j = 0; j < n; j++)
			{
				if (((const close_mac_pair_t *)sets[set]->values[first + j])->id != assoc->device_id)
					*moved = 1;
			}
		}
	}
}

/* D225 (model 10.2): an association with matched_by `mac` follows the inventory. It ends when the inventory of the host
 * has none of the MACs of the Device; a MAC that several hosts or Devices have does not end it. A reporter keeps it: the
 * association is its own. D227: a missing neighbor does not end it either - `old_macs`, the neighbor MACs of old results,
 * count here, and when no MAC matches, the association ends only if the inventory has no MAC, or a MAC of it is one of
 * another Device, or the Device has a current result (`current`). `hosts`, `devices` and `old_macs` are sorted by MAC. */
static int	close_mac_dissociate(zbx_topology_run_t *run, const zbx_vector_ptr_t *hosts,
		const zbx_vector_ptr_t *devices, const zbx_vector_ptr_t *old_macs, const zbx_vector_uint64_t *current)
{
	zbx_db_result_t		result;
	zbx_db_row_t		row;
	zbx_hashset_t		assocs;
	zbx_hashset_iter_t	iter;
	zbx_vector_uint64_t	ended;
	close_mac_assoc_t	*assoc;
	int			ret = FAIL;

	zbx_hashset_create(&assocs, 0, ZBX_DEFAULT_UINT64_HASH_FUNC, ZBX_DEFAULT_UINT64_COMPARE_FUNC);
	zbx_vector_uint64_create(&ended);

	if (NULL == (result = zbx_dbconn_select(run->db, "select d.id,n.id,n.host_ref from topo_nodes d"
			" join topo_nodes n on n.id=d.represented_by_node_id where d.type='device'"
			" and d.represented_by_matched_by='mac' and n.type='host' and not exists (select 1"
			" from topo_lld_snapshot s join items i on i.itemid=s.itemid join hosts h on h.hostid=s.hostid"
			" where s.hostid=n.host_ref and i.status=0 and h.status=0)")))
		goto out;

	while (NULL != (row = zbx_db_fetch(result)))
	{
		close_mac_assoc_t	entry = {0};

		ZBX_STR2UINT64(entry.device_id, row[0]);
		ZBX_STR2UINT64(entry.node_id, row[1]);
		ZBX_STR2UINT64(entry.hostid, row[2]);
		zbx_hashset_insert(&assocs, &entry, sizeof(entry));
	}
	zbx_db_free_result(result);

	for (int i = 0; i < devices->values_num + old_macs->values_num && 0 != assocs.num_data; i++)
	{
		const close_mac_pair_t	*device = (const close_mac_pair_t *)(i < devices->values_num ?
				devices->values[i] : old_macs->values[i - devices->values_num]);
		int			first, n;

		if (NULL == (assoc = (close_mac_assoc_t *)zbx_hashset_search(&assocs, &device->id)))
			continue;

		n = close_mac_range(hosts, device->mac, &first);

		for (int j = 0; j < n; j++)
		{
			if (((const close_mac_pair_t *)hosts->values[first + j])->id == assoc->hostid)
				assoc->held = 1;
		}
	}

	zbx_hashset_iter_reset(&assocs, &iter);
	while (NULL != (assoc = (close_mac_assoc_t *)zbx_hashset_iter_next(&iter)))
	{
		int	has_mac = 0, moved = 0;

		if (0 != assoc->held)
			continue;

		close_mac_host_state(hosts, devices, old_macs, assoc, &has_mac, &moved);

		if (0 == has_mac || 0 != moved || FAIL != zbx_vector_uint64_bsearch(current, assoc->device_id,
				ZBX_DEFAULT_UINT64_COMPARE_FUNC))
		{
			zbx_vector_uint64_append(&ended, assoc->device_id);
		}
	}
	zbx_vector_uint64_sort(&ended, ZBX_DEFAULT_UINT64_COMPARE_FUNC);

	for (int i = 0; i < ended.values_num; i++)
	{
		zbx_jv_t	*counter, *list;

		CLOSE_TICK(run);

		assoc = (close_mac_assoc_t *)zbx_hashset_search(&assocs, &ended.values[i]);

		if (SUCCEED != zbx_topology_store_depromote(run, assoc->device_id, assoc->node_id))
			goto out;

		counter = zbx_jv_obj_at(run->summary, "hosts_dissociated_by_mac");
		zbx_jv_inc(counter, "count", 1);
		list = zbx_jv_arr_at(counter, "list");

		if (200 > zbx_jv_len(list))
		{
			zbx_jv_t	*entry = zbx_jv_push(list, zbx_jv_obj());

			zbx_jv_set(entry, "host_id", zbx_jv_int((zbx_int64_t)assoc->hostid));
			zbx_jv_set(entry, "node_id", zbx_jv_int((zbx_int64_t)assoc->node_id));
			zbx_jv_set(entry, "device_id", zbx_jv_int((zbx_int64_t)assoc->device_id));
		}
	}

	ret = SUCCEED;
out:
	zbx_vector_uint64_destroy(&ended);
	zbx_hashset_destroy(&assocs);

	return ret;
}

/* IngestMarks::associateHostsByMac (model 10.2): see the PHP comment. `ok` of the PHP function is "returns nothing";
 * FAIL here is a failed statement (PHP: the exception rolls the transaction back and the run goes on). */
int	zbx_topology_close_associate_hosts_by_mac(zbx_topology_run_t *run)
{
	zbx_db_result_t		result;
	zbx_db_row_t		row;
	zbx_vector_ptr_t	hosts, devices, old_macs;
	zbx_vector_uint64_t	current;
	close_mac_pair_t	*pair;
	int			seq = 0, ret = FAIL;
	char			buf[32];

	zbx_vector_ptr_create(&hosts);
	zbx_vector_ptr_create(&devices);
	zbx_vector_ptr_create(&old_macs);
	zbx_vector_uint64_create(&current);

	/* a database without the inventory table (a test stand-in): nothing to match */
	if (NULL == (result = zbx_dbconn_select(run->db, "select hi.hostid,hi.macaddress_a,hi.macaddress_b from"
			" host_inventory hi join hosts h on h.hostid=hi.hostid where h.status in (0,1)"
			" and (hi.macaddress_a<>'' or hi.macaddress_b<>'') order by hi.hostid")))
	{
		ret = SUCCEED;
		goto out;
	}

	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_uint64_t	hostid;

		ZBX_STR2UINT64(hostid, row[0]);

		for (int field = 1; field <= 2; field++)
		{
			char	*mac;

			if (0 != close_stopped(run))
			{
				zbx_db_free_result(result);
				ret = SUCCEED;
				goto out;
			}

			if (NULL == (mac = close_mac_text(row[field], buf)))
				continue;

			/* $hosts_by_mac[$mac][$hostid]: a host is one row, so a repeat is the previous pair */
			if (0 < hosts.values_num && ((const close_mac_pair_t *)hosts.values[hosts.values_num - 1])->id ==
					hostid && 0 == strcmp(((const close_mac_pair_t *)hosts.values[hosts.values_num - 1])->mac, mac))
				continue;

			pair = (close_mac_pair_t *)zbx_malloc(NULL, sizeof(*pair));
			zbx_strlcpy(pair->mac, mac, sizeof(pair->mac));
			pair->id = hostid;
			pair->seq = seq++;
			zbx_vector_ptr_append(&hosts, pair);
		}
	}
	zbx_db_free_result(result);

	/* no host has a MAC and no association came from one: nothing to match and nothing to end */
	if (0 == hosts.values_num)
	{
		int	associated;

		if (NULL == (result = zbx_dbconn_select(run->db, "select 1 from topo_nodes where type='device'"
				" and represented_by_matched_by='mac' limit 1")))
			goto out;
		associated = NULL != zbx_db_fetch(result);
		zbx_db_free_result(result);

		if (0 == associated)
		{
			ret = SUCCEED;
			goto out;
		}
	}

	if (NULL == (result = zbx_dbconn_select(run->db, "select id,device_id,type,JSON_UNQUOTE(JSON_EXTRACT(attrs,'$.mac'))"
			" from topo_nodes where type in ('device','port') and (JSON_EXTRACT(attrs,'$.mac') is not null)"
			" order by id")))
		goto out;

	seq = 0;
	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_uint64_t	device_id;
		char		*mac;

		if (0 != close_stopped(run))
		{
			zbx_db_free_result(result);
			ret = SUCCEED;
			goto out;
		}

		if (0 == strcmp(row[2], "device"))
			ZBX_STR2UINT64(device_id, row[0]);
		else if (SUCCEED != zbx_db_is_null(row[1]))
			ZBX_STR2UINT64(device_id, row[1]);
		else
			continue;

		if (NULL == (mac = close_mac_text(row[3], buf)))
			continue;

		pair = (close_mac_pair_t *)zbx_malloc(NULL, sizeof(*pair));
		zbx_strlcpy(pair->mac, mac, sizeof(pair->mac));
		pair->id = device_id;
		pair->seq = seq++;
		zbx_vector_ptr_append(&devices, pair);
	}
	zbx_db_free_result(result);

	/* D225: the MAC of a neighbor's port, `rem_port` with the type macAddress of the current results of the Device.
	 * D227: those of old results are kept apart, they only keep an association */
	if (NULL == (result = zbx_dbconn_select(run->db, "select o.device_id,o.remote_attrs,o.outcome from topo_link_state o"
			" join topo_lld_row r on r.topo_lld_rowid=o.row_id where o.device_id is not null"
			" and r.status=0 and r.disabled=0 order by o.row_id")))
		goto out;

	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_uint64_t	device_id;
		zbx_jv_t	*remote;
		char		*mac = NULL;
		int		old;

		if (0 != close_stopped(run))
		{
			zbx_db_free_result(result);
			ret = SUCCEED;
			goto out;
		}

		ZBX_STR2UINT64(device_id, row[0]);
		old = 0 == strcmp(row[2], "old_snapshot");

		if (0 == old)
			zbx_vector_uint64_append(&current, device_id);

		remote = zbx_jv_parse_obj(row[1]);

		if (0 == strcmp(zbx_jv_get_str(remote, "rem_port_type", ""), "macAddress"))
			mac = close_mac_text(zbx_jv_get_str(remote, "rem_port", ""), buf);

		zbx_jv_free(remote);

		if (NULL == mac)
			continue;

		pair = (close_mac_pair_t *)zbx_malloc(NULL, sizeof(*pair));
		zbx_strlcpy(pair->mac, mac, sizeof(pair->mac));
		pair->id = device_id;
		pair->seq = seq++;
		zbx_vector_ptr_append(0 == old ? &devices : &old_macs, pair);
	}
	zbx_db_free_result(result);

	zbx_vector_uint64_sort(&current, ZBX_DEFAULT_UINT64_COMPARE_FUNC);
	zbx_vector_uint64_uniq(&current, ZBX_DEFAULT_UINT64_COMPARE_FUNC);
	zbx_vector_ptr_sort(&old_macs, close_mac_pair_compare);

	/* $devices_by_mac[$mac][$device_id]: one entry for each Device (the first seen), then the order of $mac and of first sight */
	zbx_vector_ptr_sort(&devices, close_mac_pair_id_compare);
	for (int i = devices.values_num - 1; i > 0; i--)
	{
		const close_mac_pair_t	*a = (const close_mac_pair_t *)devices.values[i - 1];
		close_mac_pair_t	*b = (close_mac_pair_t *)devices.values[i];

		if (a->id == b->id && 0 == strcmp(a->mac, b->mac))
		{
			zbx_free(b);
			zbx_vector_ptr_remove(&devices, i);
		}
	}
	zbx_vector_ptr_sort(&hosts, close_mac_pair_compare);	/* ksort($hosts_by_mac); hosts keep their order */
	zbx_vector_ptr_sort(&devices, close_mac_pair_compare);

	/* before the match, so a MAC that moved to another host gives the new association in the same run */
	if (SUCCEED != close_mac_dissociate(run, &hosts, &devices, &old_macs, &current))
		goto out;

	for (int i = 0; i < hosts.values_num;)
	{
		const close_mac_pair_t	*first_host = (const close_mac_pair_t *)hosts.values[i];
		int			hosts_n, devices_first, devices_n;
		zbx_uint64_t		device_id, hostid, node_id;
		zbx_db_result_t		res;

		hosts_n = close_mac_range(&hosts, first_host->mac, &i);
		devices_n = close_mac_range(&devices, first_host->mac, &devices_first);

		CLOSE_TICK(run);

		if (1 < hosts_n)
		{
			close_mac_note_shared(run, "host", first_host->mac, &hosts, i, hosts_n);
			i += hosts_n;
			continue;
		}
		if (1 < devices_n)
		{
			close_mac_note_shared(run, "device", first_host->mac, &devices, devices_first, devices_n);
			i += hosts_n;
			continue;
		}
		i += hosts_n;
		if (0 == devices_n)
			continue;

		device_id = ((const close_mac_pair_t *)devices.values[devices_first])->id;
		hostid = first_host->id;

		if (NULL == (res = zbx_dbconn_select(run->db, "select 1 from topo_nodes where id=" ZBX_FS_UI64
				" and represented_by_node_id is not null", device_id)))
			goto out;
		if (NULL != zbx_db_fetch(res))
		{
			zbx_db_free_result(res);
			continue;	/* an existing association is never replaced */
		}
		zbx_db_free_result(res);

		if (NULL == (res = zbx_dbconn_select(run->db, "select id from topo_nodes where type='host'"
				" and host_ref=" ZBX_FS_UI64, hostid)))
			goto out;
		if (NULL != (row = zbx_db_fetch(res)))
		{
			zbx_db_result_t	taken;
			int		is_taken;

			ZBX_STR2UINT64(node_id, row[0]);
			zbx_db_free_result(res);

			if (NULL == (taken = zbx_dbconn_select(run->db, "select 1 from topo_nodes where type='device'"
					" and represented_by_node_id=" ZBX_FS_UI64, node_id)))
				goto out;
			is_taken = NULL != zbx_db_fetch(taken);
			zbx_db_free_result(taken);

			if (0 != is_taken)
				continue;	/* this Host represents another Device already */
		}
		else
			zbx_db_free_result(res);

		if (0 == (node_id = zbx_topology_store_find_or_create_host_node(run, hostid)))
			goto out;

		int	promoted;

		if (-1 == (promoted = zbx_topology_store_promote(run, device_id, node_id, "mac")))
			goto out;

		if (1 == promoted)
		{
			zbx_jv_t	*assoc = zbx_jv_obj_at(run->summary, "hosts_associated_by_mac"), *list;

			zbx_jv_inc(assoc, "count", 1);
			list = zbx_jv_arr_at(assoc, "list");
			if (200 > zbx_jv_len(list))
			{
				zbx_jv_t	*entry = zbx_jv_push(list, zbx_jv_obj());

				zbx_jv_set(entry, "host_id", zbx_jv_int((zbx_int64_t)hostid));
				zbx_jv_set(entry, "node_id", zbx_jv_int((zbx_int64_t)node_id));
				zbx_jv_set(entry, "device_id", zbx_jv_int((zbx_int64_t)device_id));
			}
		}
	}

	ret = SUCCEED;
out:
	zbx_vector_ptr_clear_ext(&hosts, zbx_ptr_free);
	zbx_vector_ptr_clear_ext(&devices, zbx_ptr_free);
	zbx_vector_ptr_destroy(&hosts);
	zbx_vector_ptr_destroy(&devices);
	zbx_vector_ptr_clear_ext(&old_macs, zbx_ptr_free);
	zbx_vector_ptr_destroy(&old_macs);
	zbx_vector_uint64_destroy(&current);

	return ret;
}

/* IngestMarks::cleanStaleObservations. Adds the number removed to summary.observations_removed. The caller owns the
 * transaction. */
int	zbx_topology_close_clean_stale_observations(zbx_topology_run_t *run, const zbx_vector_uint64_t *usable_itemids)
{
	zbx_db_result_t		result;
	zbx_db_row_t		row;
	zbx_vector_uint64_t	usable, stale;
	int			ret = FAIL;

	zbx_vector_uint64_create(&usable);
	zbx_vector_uint64_create(&stale);

	if (NULL != usable_itemids)
		zbx_vector_uint64_append_array(&usable, usable_itemids->values, usable_itemids->values_num);
	zbx_vector_uint64_sort(&usable, ZBX_DEFAULT_UINT64_COMPARE_FUNC);

	if (NULL == (result = zbx_dbconn_select(run->db, "select o.row_id,r.itemid from topo_link_state o join topo_lld_row r on r.topo_lld_rowid=o.row_id")))
		goto out;

	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_uint64_t	id, itemid;

		if (0 != close_stopped(run))
		{
			zbx_db_free_result(result);
			ret = SUCCEED;
			goto out;
		}

		ZBX_STR2UINT64(id, row[0]);
		ZBX_STR2UINT64(itemid, row[1]);

		if (FAIL == zbx_vector_uint64_bsearch(&usable, itemid, ZBX_DEFAULT_UINT64_COMPARE_FUNC))
			zbx_vector_uint64_append(&stale, id);
	}
	zbx_db_free_result(result);

	for (int offset = 0; offset < stale.values_num; offset += 500)
	{
		char	*sql = NULL;
		size_t	sql_alloc = 0, sql_offset = 0;
		int	end = offset + 500 < stale.values_num ? offset + 500 : stale.values_num, rc;

		CLOSE_TICK(run);

		zbx_strcpy_alloc(&sql, &sql_alloc, &sql_offset, "delete from topo_link_state where row_id in (");
		for (int i = offset; i < end; i++)
			zbx_snprintf_alloc(&sql, &sql_alloc, &sql_offset, "%s" ZBX_FS_UI64, i > offset ? "," : "",
					stale.values[i]);
		zbx_chrcpy_alloc(&sql, &sql_alloc, &sql_offset, ')');
		rc = zbx_dbconn_execute(run->db, "%s", sql);
		zbx_topology_store_forget_observations(run, 0);
		zbx_free(sql);
		if (ZBX_DB_OK > rc)
			goto out;
	}

	zbx_jv_inc(run->summary, "observations_removed", stale.values_num);
	ret = SUCCEED;
out:
	zbx_vector_uint64_destroy(&usable);
	zbx_vector_uint64_destroy(&stale);

	return ret;
}

/* ------------------------------------------------------------------------------------------------ */
/* the tail of the PHP run                                                                             */
/* ------------------------------------------------------------------------------------------------ */

typedef struct
{
	zbx_uint64_t	id;
	char		*name;
}
close_user_t;	/* hashset: userid => username */

typedef struct
{
	zbx_uint64_t	id;
	zbx_uint64_t	value;
}
close_pair_t;	/* hashset: id => value */

typedef struct
{
	zbx_uint64_t	id;
	zbx_jv_t	*attrs;		/* decoded attrs of the Device */
	zbx_jv_t	*cands;		/* run->duplicate_candidates[id] (not owned) or NULL */
}
close_dev_t;

typedef struct
{
	zbx_uint64_t	hostid;
	zbx_uint64_t	device_id;
	const char	*segment;
	char		*mgmt_ip;	/* the address text that counts as identity, or NULL */
}
close_identified_t;

typedef struct
{
	zbx_uint64_t		id;
	zbx_vector_ptr_t	entries;	/* close_dismissed_t *, in order of insertion */
}
close_dentries_t;

typedef struct
{
	zbx_uint64_t	other;
	zbx_int64_t	at;
	char		*by;
	int		used;
}
close_dismissed_t;

/* "segment|address" */
static void	close_by_address_add(close_groups_t *g, const char *segment, const char *address, zbx_uint64_t id)
{
	char	*key = zbx_dsprintf(NULL, "%s|%s", segment, address);

	close_groups_add(g, key, id);
	zbx_free(key);
}

/* PHP string conversion of a scalar JSON value ((string) $v for a string or number), "" for anything else */
static char	*close_as_text(const zbx_jv_t *value)
{
	char	*text = zbx_jv_text(value);

	return NULL != text ? text : zbx_strdup(NULL, "");
}

/* CTopologyAddress::nameKey((string) ($attrs['sysname'] ?? '')); allocated, "" when none */
static char	*close_name_key_of(const zbx_jv_t *attrs)
{
	char	*text = close_as_text(zbx_jv_get(attrs, "sysname")), *key = zbx_topology_addr_name_key(text);

	zbx_free(text);

	return NULL != key ? key : zbx_strdup(NULL, "");
}

/* PHP 8 comparison of two strings: numeric strings by value, else bytewise */
static int	close_php_numeric(const char *s, double *value)
{
	const char	*p = s;
	char		*end;

	while (0 != isspace((unsigned char)*p))
		p++;
	if ('+' == *p || '-' == *p)
		p++;
	if (0 == isdigit((unsigned char)*p) && ('.' != *p || 0 == isdigit((unsigned char)p[1])))
		return 0;
	if (NULL != strpbrk(s, "xXnN"))
		return 0;
	*value = strtod(s, &end);
	while (0 != isspace((unsigned char)*end))
		end++;

	return '\0' == *end;
}

static int	close_php_strcmp(const char *a, const char *b)
{
	double	x, y;
	int	c;

	if (0 != close_php_numeric(a, &x) && 0 != close_php_numeric(b, &y))
		return x < y ? -1 : (x > y);

	c = strcmp(a, b);

	return c < 0 ? -1 : (c > 0);
}

typedef struct
{
	zbx_jv_t	*entry;
	int		seq;
}
close_want_t;

/* usort: [$a['reason'], $a['device_id'] ?? 0, $a['value']] <=> ...; usort of PHP 8 is stable (seq) */
static int	close_want_compare(const void *d1, const void *d2)
{
	const close_want_t	*a = (const close_want_t *)d1, *b = (const close_want_t *)d2;
	zbx_int64_t		x, y;
	int			c;

	if (0 != (c = close_php_strcmp(zbx_jv_get_str(a->entry, "reason", ""), zbx_jv_get_str(b->entry, "reason", ""))))
		return c;

	x = zbx_jv_get_int(a->entry, "device_id", 0);
	y = zbx_jv_get_int(b->entry, "device_id", 0);
	if (x != y)
		return x < y ? -1 : 1;

	if (0 != (c = close_php_strcmp(zbx_jv_get_str(a->entry, "value", ""), zbx_jv_get_str(b->entry, "value", ""))))
		return c;

	return a->seq < b->seq ? -1 : (a->seq > b->seq);
}

/* $pair_of: reason|min|max|(device_id null ? value : '') */
static char	*close_pair_of(zbx_uint64_t id, const zbx_jv_t *entry)
{
	const zbx_jv_t	*dev = zbx_jv_get(entry, "device_id");
	zbx_uint64_t	other = (zbx_uint64_t)zbx_jv_as_int(dev, 0);

	return zbx_dsprintf(NULL, "%s|" ZBX_FS_UI64 "|" ZBX_FS_UI64 "|%s", zbx_jv_get_str(entry, "reason", ""),
			id < other ? id : other, id < other ? other : id,
			zbx_jv_is_null(dev) ? zbx_jv_get_str(entry, "value", "") : "");
}

/* one batch of UPDATE topo_nodes SET attrs = CASE id WHEN ... END WHERE id IN (...) of the lists of candidates */
static int	close_write_lists(zbx_topology_run_t *run, const zbx_vector_ptr_t *ids, const zbx_vector_str_t *texts,
		int from, int to)
{
	char	*sql = NULL, *in = NULL;
	size_t	sql_alloc = 0, sql_offset = 0, in_alloc = 0, in_offset = 0;
	int	rc;

	zbx_strcpy_alloc(&sql, &sql_alloc, &sql_offset, "update topo_nodes set attrs=CASE id");
	for (int i = from; i < to; i++)
	{
		char	*esc = zbx_dbconn_dyn_escape_string(run->db, texts->values[i]);

		zbx_snprintf_alloc(&sql, &sql_alloc, &sql_offset, " when " ZBX_FS_UI64 " then '%s'",
				*(const zbx_uint64_t *)ids->values[i], esc);
		zbx_snprintf_alloc(&in, &in_alloc, &in_offset, "%s" ZBX_FS_UI64, i > from ? "," : "",
				*(const zbx_uint64_t *)ids->values[i]);
		zbx_free(esc);
	}
	zbx_snprintf_alloc(&sql, &sql_alloc, &sql_offset, " end where id in (%s)", in);
	rc = zbx_dbconn_execute(run->db, "%s", sql);
	zbx_topology_store_forget_all(run);
	zbx_free(sql);
	zbx_free(in);

	return ZBX_DB_OK > rc ? FAIL : SUCCEED;
}

static void	close_dentries_free(close_dentries_t *d)
{
	for (int i = 0; i < d->entries.values_num; i++)
	{
		zbx_free(((close_dismissed_t *)d->entries.values[i])->by);
		zbx_free(d->entries.values[i]);
	}
	zbx_vector_ptr_destroy(&d->entries);
}

/* dismissed_entries[$on][$other] = [...]: a later assignment keeps the place of the key */
static void	close_dentries_set(zbx_hashset_t *hs, zbx_uint64_t on, zbx_uint64_t other, zbx_int64_t at, const char *by)
{
	close_dentries_t	*d, search;
	close_dismissed_t	*entry;

	search.id = on;
	if (NULL == (d = (close_dentries_t *)zbx_hashset_search(hs, &search)))
	{
		d = (close_dentries_t *)zbx_hashset_insert(hs, &search, sizeof(search));
		zbx_vector_ptr_create(&d->entries);
	}
	for (int i = 0; i < d->entries.values_num; i++)
	{
		entry = (close_dismissed_t *)d->entries.values[i];
		if (entry->other == other)
		{
			entry->at = at;
			zbx_free(entry->by);
			entry->by = zbx_strdup(NULL, by);
			return;
		}
	}
	entry = (close_dismissed_t *)zbx_malloc(NULL, sizeof(*entry));
	entry->other = other;
	entry->at = at;
	entry->by = zbx_strdup(NULL, by);
	entry->used = 0;
	zbx_vector_ptr_append(&d->entries, entry);
}

/* the "closing: duplicate candidates" section of the PHP run (a full run only); `identified` as the PHP $identified with
 * the segment and the own address of each reporter */
static int	close_duplicates(zbx_topology_run_t *run, const zbx_vector_ptr_t *identified,
		zbx_int64_t *pairs_after, zbx_int64_t *pairs_new)
{
	zbx_db_result_t		result;
	zbx_db_row_t		row;
	close_groups_t		by_address, by_name, manual_names, dismissed, before, after;
	zbx_hashset_t		devices, dentries;
	zbx_vector_ptr_t	dev_order, list_ids;
	zbx_vector_str_t	list_texts, pairs;
	zbx_vector_uint64_t	mac_chassis, has_chassis_key, ids_tmp;
	zbx_hashset_t		users;
	zbx_int64_t		unrecorded = 0;
	int			ret = FAIL, list_txn = 0;

	*pairs_after = 0;
	*pairs_new = 0;

	close_groups_create(&by_address);
	close_groups_create(&by_name);
	close_groups_create(&manual_names);
	close_groups_create(&dismissed);
	close_groups_create(&before);
	close_groups_create(&after);
	zbx_hashset_create(&devices, 0, ZBX_DEFAULT_UINT64_HASH_FUNC, ZBX_DEFAULT_UINT64_COMPARE_FUNC);
	zbx_hashset_create(&dentries, 0, ZBX_DEFAULT_UINT64_HASH_FUNC, ZBX_DEFAULT_UINT64_COMPARE_FUNC);
	zbx_hashset_create(&users, 0, ZBX_DEFAULT_UINT64_HASH_FUNC, ZBX_DEFAULT_UINT64_COMPARE_FUNC);
	zbx_vector_ptr_create(&dev_order);
	zbx_vector_ptr_create(&list_ids);
	zbx_vector_str_create(&list_texts);
	zbx_vector_str_create(&pairs);
	zbx_vector_uint64_create(&mac_chassis);
	zbx_vector_uint64_create(&has_chassis_key);
	zbx_vector_uint64_create(&ids_tmp);

	/* by_address from the current observations (no ORDER BY, as PHP) */
	if (NULL == (result = zbx_dbconn_select(run->db, "select o.device_id,o.remote_attrs,i.hostid from topo_link_state o join topo_lld_row r on r.topo_lld_rowid=o.row_id"
			" join items i on i.itemid=r.itemid where o.device_id is not null and o.outcome<>'old_snapshot'")))
		goto out;

	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_uint64_t	device_id, hostid;
		const char	*segment;
		zbx_jv_t	*remote;
		zbx_vector_str_t	addresses;

		if (0 != close_stopped(run))
		{
			zbx_db_free_result(result);
			ret = SUCCEED;
			goto out;
		}

		ZBX_STR2UINT64(device_id, row[0]);
		ZBX_STR2UINT64(hostid, row[2]);
		segment = zbx_topology_keys_segment_of(run, hostid);

		remote = zbx_jv_parse_obj(row[1]);
		zbx_vector_str_create(&addresses);
		zbx_topology_addr_claim_addresses(remote, &addresses);
		for (int i = 0; i < addresses.values_num; i++)
		{
			if (0 != close_stopped(run))
			{
				zbx_vector_str_clear_ext(&addresses, zbx_str_free);
				zbx_vector_str_destroy(&addresses);
				zbx_jv_free(remote);
				zbx_db_free_result(result);
				ret = SUCCEED;
				goto out;
			}
			close_by_address_add(&by_address, segment, addresses.values[i], device_id);
		}
		zbx_vector_str_clear_ext(&addresses, zbx_str_free);
		zbx_vector_str_destroy(&addresses);
		zbx_jv_free(remote);
	}
	zbx_db_free_result(result);

	/* the Devices are read and decoded once for the whole section (2.114) */
	if (NULL == (result = zbx_dbconn_select(run->db, "select id,attrs from topo_nodes where type='device' order by id")))
		goto out;
	while (NULL != (row = zbx_db_fetch(result)))
	{
		close_dev_t	dev, *stored;

		if (0 != close_stopped(run))
		{
			zbx_db_free_result(result);
			ret = SUCCEED;
			goto out;
		}
		ZBX_STR2UINT64(dev.id, row[0]);
		dev.attrs = zbx_jv_parse_obj(row[1]);
		dev.cands = NULL;
		stored = (close_dev_t *)zbx_hashset_insert(&devices, &dev, sizeof(dev));
		zbx_vector_ptr_append(&dev_order, stored);
	}
	zbx_db_free_result(result);

	/* 2.187 (D138): the scope belongs to each address: `mgmt_ip` in its own `mgmt_ip_scope` (no scope: not compared; `scope_ports` is not used here); the addresses of the current
	   observations are in the scope of their reporter (above), the SNMP interface address of a reporter in the scope of its host (below) */
	for (int i = 0; i < dev_order.values_num; i++)
	{
		const close_dev_t	*dev = (const close_dev_t *)dev_order.values[i];
		const zbx_jv_t		*mgmt = zbx_jv_get(dev->attrs, "mgmt_ip"), *scope = zbx_jv_get(dev->attrs, "mgmt_ip_scope");
		char			*text;

		CLOSE_TICK(run);

		/* 2.194 (D149): a Device that has the scope and no mgmt_ip (an old run wrote it so, or the address went away) loses the scope; no database patch */
		if (NULL != scope && (ZBX_JV_STR != zbx_jv_type(mgmt) || '\0' == *zbx_jv_as_str(mgmt, "")))
		{
			zbx_jv_t	*before = zbx_topology_store_node_attrs(run, dev->id), *attrs = zbx_jv_clone(before);

			zbx_jv_del(attrs, "mgmt_ip_scope");
			if (SUCCEED != zbx_topology_store_write_attrs(run, dev->id, attrs, before, NULL))
			{
				zbx_jv_free(attrs);
				zbx_jv_free(before);
				goto out;
			}
			zbx_jv_free(attrs);
			zbx_jv_free(before);
			continue;
		}

		if (ZBX_JV_STR != zbx_jv_type(mgmt) || ZBX_JV_STR != zbx_jv_type(scope) || '\0' == *zbx_jv_as_str(scope, "") ||
				NULL == (text = zbx_topology_normalize_ip(zbx_jv_as_str(mgmt, ""))))
		{
			continue;
		}

		if (0 != zbx_topology_addr_counts_as_identity(text))
			close_by_address_add(&by_address, zbx_jv_as_str(scope, ""), text, dev->id);

		zbx_free(text);
	}

	for (int i = 0; i < identified->values_num; i++)
	{
		const close_identified_t	*id = (const close_identified_t *)identified->values[i];

		CLOSE_TICK(run);
		if (NULL != id->mgmt_ip)
			close_by_address_add(&by_address, id->segment, id->mgmt_ip, id->device_id);
	}

	/* 2.48: a pair is marked only when at least one of the two Devices has no MAC chassis */
	zbx_dbconn_select_uint64(run->db, "select distinct device_id from topo_identity_keys where kind='chassis'"
			" and replaced=0 and key_ like 'chassis:mac:%'", &mac_chassis);
	zbx_vector_uint64_sort(&mac_chassis, ZBX_DEFAULT_UINT64_COMPARE_FUNC);

	for (int i = 0; i < by_address.order.values_num; i++)
	{
		const close_group_t	*group = (const close_group_t *)by_address.order.values[i];
		const char		*address = strchr(group->key, '|') + 1;

		CLOSE_TICK(run);
		for (int a = 0; a < group->ids.values_num; a++)
		{
			CLOSE_TICK(run);
			for (int b = 0; b < group->ids.values_num; b++)
			{
				zbx_uint64_t	one = group->ids.values[a], other = group->ids.values[b];

				CLOSE_TICK(run);
				if (one != other && !(FAIL != zbx_vector_uint64_bsearch(&mac_chassis, one,
						ZBX_DEFAULT_UINT64_COMPARE_FUNC) && FAIL != zbx_vector_uint64_bsearch(
						&mac_chassis, other, ZBX_DEFAULT_UINT64_COMPARE_FUNC)))
					zbx_topology_identify_note_duplicate(run, one, other, "same_address", "address", address);
			}
		}
	}

	/* the Devices without a chassis, by name key */
	zbx_dbconn_select_uint64(run->db, "select distinct device_id from topo_identity_keys where kind='chassis'",
			&has_chassis_key);
	zbx_vector_uint64_sort(&has_chassis_key, ZBX_DEFAULT_UINT64_COMPARE_FUNC);

	for (int i = 0; i < dev_order.values_num; i++)
	{
		const close_dev_t	*dev = (const close_dev_t *)dev_order.values[i];
		const zbx_jv_t		*chassis_id = zbx_jv_get(dev->attrs, "chassis_id");
		char			*name_key;

		CLOSE_TICK(run);

		if (FAIL != zbx_vector_uint64_bsearch(&has_chassis_key, dev->id, ZBX_DEFAULT_UINT64_COMPARE_FUNC))
			continue;
		if (!(zbx_jv_is_null(chassis_id) || (ZBX_JV_STR == zbx_jv_type(chassis_id) &&
				'\0' == *zbx_jv_as_str(chassis_id, ""))))
			continue;

		name_key = close_name_key_of(dev->attrs);
		if ('\0' != *name_key)
			close_groups_add(&by_name, name_key, dev->id);
		zbx_free(name_key);
	}

	for (int i = 0; i < by_name.order.values_num; i++)
	{
		const close_group_t	*group = (const close_group_t *)by_name.order.values[i];

		CLOSE_TICK(run);
		for (int a = 0; a < group->ids.values_num; a++)
		{
			CLOSE_TICK(run);
			for (int b = 0; b < group->ids.values_num; b++)
			{
				CLOSE_TICK(run);
				if (group->ids.values[a] != group->ids.values[b])
					zbx_topology_identify_note_duplicate(run, group->ids.values[a],
							group->ids.values[b], "same_name", "sysname", group->key);
			}
		}
	}

	/* 2.80: a manual Device without a hardware ID is "same name" with any other Device of an equal name key */
	for (int i = 0; i < by_name.order.values_num; i++)
	{
		const close_group_t	*group = (const close_group_t *)by_name.order.values[i];

		CLOSE_TICK(run);
		for (int a = 0; a < group->ids.values_num; a++)
		{
			close_dev_t	*dev, search;

			CLOSE_TICK(run);
			search.id = group->ids.values[a];
			dev = (close_dev_t *)zbx_hashset_search(&devices, &search);
			if (NULL != dev && 0 == strcmp(zbx_jv_get_str(dev->attrs, "source", "\x01"), "manual"))
				close_groups_add(&manual_names, group->key, dev->id);
		}
	}
	if (0 < manual_names.order.values_num)
	{
		for (int i = 0; i < dev_order.values_num; i++)
		{
			const close_dev_t	*dev = (const close_dev_t *)dev_order.values[i];
			const close_group_t	*manual, *named;
			char			*name_key;

			CLOSE_TICK(run);
			name_key = close_name_key_of(dev->attrs);
			manual = close_groups_find(&manual_names, name_key);
			named = close_groups_find(&by_name, name_key);
			zbx_free(name_key);

			if (NULL == manual)
				continue;

			for (int m = 0; m < manual->ids.values_num; m++)
			{
				zbx_uint64_t	manual_id = manual->ids.values[m];

				CLOSE_TICK(run);
				if (dev->id != manual_id && (NULL == named || FAIL == zbx_vector_uint64_search(
						&named->ids, dev->id, ZBX_DEFAULT_UINT64_COMPARE_FUNC)))
				{
					zbx_topology_identify_note_duplicate(run, manual_id, dev->id, "same_name", "sysname",
							manual->key);
					zbx_topology_identify_note_duplicate(run, dev->id, manual_id, "same_name", "sysname",
							manual->key);
				}
			}
		}
	}

	/* chassis changes (6.4 step 1): the candidates are derived here, when every Device that has chassis Y exists */
	if (NULL != run->chassis_changes)
	{
		for (int i = 0; i < zbx_jv_len(run->chassis_changes); i++)
		{
			zbx_uint64_t		s_id;
			const zbx_jv_t		*change = zbx_jv_val_at(run->chassis_changes, i);
			const char		*chassis = zbx_jv_as_str(zbx_jv_val_at(change, 0), "");
			const char		*key = zbx_jv_as_str(zbx_jv_val_at(change, 1), "");
			int			found = 0;

			CLOSE_TICK(run);
			ZBX_STR2UINT64(s_id, zbx_jv_key_at(run->chassis_changes, i));

			zbx_vector_uint64_clear(&ids_tmp);
			if (SUCCEED != zbx_topology_keys_holders(run, key, 0, &ids_tmp))
				goto out;

			for (int j = 0; j < ids_tmp.values_num; j++)
			{
				zbx_uint64_t	c = ids_tmp.values[j];

				if (c == s_id)
					continue;
				found = 1;
			}
			if (0 == found)
				zbx_topology_identify_note_duplicate(run, s_id, 0, "reporter_chassis_change", "chassis_id",
						chassis);
			for (int j = 0; j < ids_tmp.values_num; j++)
			{
				zbx_uint64_t	c = ids_tmp.values[j];

				if (c == s_id)
					continue;
				CLOSE_TICK(run);
				zbx_topology_identify_note_duplicate(run, s_id, c, "reporter_chassis_change", "chassis_id",
						chassis);
				zbx_topology_identify_note_duplicate(run, c, s_id, "reporter_chassis_change", "chassis_id",
						chassis);
			}
		}
	}

	/* 6.7.8: the records of "Not the same device"; a database without the users table (a test): no names */
	{
		zbx_db_result_t	ures = zbx_dbconn_select(run->db, "select userid,username from users");

		while (NULL != ures && NULL != (row = zbx_db_fetch(ures)))
		{
			close_user_t	user;

			ZBX_STR2UINT64(user.id, row[0]);
			user.name = zbx_strdup(NULL, row[1]);
			zbx_hashset_insert(&users, &user, sizeof(user));
		}
		zbx_db_free_result(ures);
	}

	{
		zbx_vector_ptr_t	pairs;

		zbx_vector_ptr_create(&pairs);
		zbx_topology_decisions_dismissed_pairs(run, &pairs);

		for (int i = 0; i < pairs.values_num; i++)
		{
			const zbx_topology_dismissed_t	*pair = (const zbx_topology_dismissed_t *)pairs.values[i];
			const char			*by = "";
			char				key[64];
			close_user_t			*user, usearch;

			if (0 != close_stopped(run))
			{
				zbx_vector_ptr_clear_ext(&pairs, zbx_ptr_free);
				zbx_vector_ptr_destroy(&pairs);
				ret = SUCCEED;
				goto out;
			}

			zbx_snprintf(key, sizeof(key), ZBX_FS_UI64 "|" ZBX_FS_UI64, pair->a, pair->b);
			close_groups_get(&dismissed, key);
			zbx_snprintf(key, sizeof(key), ZBX_FS_UI64 "|" ZBX_FS_UI64, pair->b, pair->a);
			close_groups_get(&dismissed, key);

			usearch.id = pair->created_by;
			if (NULL != (user = (close_user_t *)zbx_hashset_search(&users, &usearch)))
				by = user->name;

			close_dentries_set(&dentries, pair->a, pair->b, pair->created_at, by);
			close_dentries_set(&dentries, pair->b, pair->a, pair->created_at, by);
		}
		zbx_vector_ptr_clear_ext(&pairs, zbx_ptr_free);
		zbx_vector_ptr_destroy(&pairs);
	}

	/* the entries of an earlier build that no record names */
	for (int i = 0; i < dev_order.values_num; i++)
	{
		const close_dev_t	*dev = (const close_dev_t *)dev_order.values[i];
		const zbx_jv_t		*list = zbx_jv_get(dev->attrs, "duplicate_dismissed");

		CLOSE_TICK(run);
		for (int j = 0; j < zbx_jv_len(list); j++)
		{
			char	key[64];

			CLOSE_TICK(run);
			zbx_snprintf(key, sizeof(key), ZBX_FS_UI64 "|" ZBX_FS_I64, dev->id,
					zbx_jv_get_int(zbx_jv_val_at(list, j), "device_id", 0));
			if (NULL == close_groups_find(&dismissed, key))
				unrecorded++;
		}
	}
	zbx_jv_set(run->summary, "decisions_unrecorded_dismissals", zbx_jv_int(unrecorded));

	/* attach the entries of this run to the Devices (nothing writes a note any more) */
	if (NULL != run->duplicate_candidates)
	{
		for (int i = 0; i < zbx_jv_len(run->duplicate_candidates); i++)
		{
			close_dev_t	*dev, search;

			ZBX_STR2UINT64(search.id, zbx_jv_key_at(run->duplicate_candidates, i));
			if (NULL != (dev = (close_dev_t *)zbx_hashset_search(&devices, &search)))
				dev->cands = zbx_jv_val_at(run->duplicate_candidates, i);
		}
	}

	for (int i = 0; i < dev_order.values_num; i++)
	{
		close_dev_t		*dev = (close_dev_t *)dev_order.values[i];
		zbx_jv_t		*attrs = dev->attrs, *stored;
		close_want_t		*want = NULL;
		int			want_num = 0, want_alloc = 0, same_cands = 0, same_dismissed, dismissed_num = 0;
		zbx_vector_ptr_t	want_dismissed;	/* zbx_jv_t * (clones), owned */
		close_dentries_t	*de, desearch;
		zbx_jv_t		*stored_dismissed;

		CLOSE_TICK(run);

		for (int j = 0; NULL != dev->cands && j < zbx_jv_len(dev->cands); j++)
		{
			zbx_jv_t	*entry = zbx_jv_val_at(dev->cands, j);
			const zbx_jv_t	*other = zbx_jv_get(entry, "device_id");
			char		key[64];

			if (!zbx_jv_is_null(other))
			{
				close_dev_t	osearch;

				osearch.id = (zbx_uint64_t)zbx_jv_as_int(other, 0);
				zbx_snprintf(key, sizeof(key), ZBX_FS_UI64 "|" ZBX_FS_UI64, dev->id, osearch.id);
				if (NULL == zbx_hashset_search(&devices, &osearch) || NULL != close_groups_find(&dismissed, key))
					continue;
			}
			if (want_num == want_alloc)
			{
				want_alloc = 0 == want_alloc ? 8 : want_alloc * 2;
				want = (close_want_t *)zbx_realloc(want, (size_t)want_alloc * sizeof(*want));
			}
			want[want_num].entry = entry;
			want[want_num].seq = want_num;
			want_num++;
		}
		if (1 < want_num)
			qsort(want, (size_t)want_num, sizeof(*want), close_want_compare);
		zbx_jv_inc(zbx_jv_get(run->summary, "duplicate_candidates"), "count", want_num);

		stored = zbx_jv_get(attrs, "duplicate_candidates");
		for (int j = 0; j < zbx_jv_len(stored); j++)
		{
			char	*pair = close_pair_of(dev->id, zbx_jv_val_at(stored, j));

			close_groups_get(&before, pair);
			zbx_free(pair);
		}
		for (int j = 0; j < want_num; j++)
		{
			char	*pair = close_pair_of(dev->id, want[j].entry);

			close_groups_get(&after, pair);
			zbx_free(pair);
		}

		/* the entries that the actions wrote stay while a record names the pair; entries of new records are added; the others go */
		zbx_vector_ptr_create(&want_dismissed);
		desearch.id = dev->id;
		de = (close_dentries_t *)zbx_hashset_search(&dentries, &desearch);
		stored_dismissed = zbx_jv_get(attrs, "duplicate_dismissed");
		for (int j = 0; j < zbx_jv_len(stored_dismissed); j++)
		{
			zbx_jv_t	*entry = zbx_jv_val_at(stored_dismissed, j);
			zbx_uint64_t	other = (zbx_uint64_t)zbx_jv_get_int(entry, "device_id", 0);

			for (int k = 0; NULL != de && k < de->entries.values_num; k++)
			{
				close_dismissed_t	*e = (close_dismissed_t *)de->entries.values[k];

				if (0 == e->used && e->other == other)
				{
					zbx_vector_ptr_append(&want_dismissed, zbx_jv_clone(entry));
					e->used = 1;
					break;
				}
			}
		}
		for (int k = 0; NULL != de && k < de->entries.values_num; k++)
		{
			close_dismissed_t	*e = (close_dismissed_t *)de->entries.values[k];
			zbx_jv_t		*entry;

			if (0 != e->used)
				continue;
			entry = zbx_jv_obj();
			zbx_jv_set(entry, "device_id", zbx_jv_int((zbx_int64_t)e->other));
			zbx_jv_set(entry, "at", zbx_jv_int(e->at));
			zbx_jv_set(entry, "by", zbx_jv_str(e->by));
			zbx_vector_ptr_append(&want_dismissed, entry);
		}
		dismissed_num = want_dismissed.values_num;

		/* ($attrs['duplicate_candidates'] ?? []) === $want and the dismissed list the same */
		same_cands = zbx_jv_len(stored) == want_num;
		for (int j = 0; 0 != same_cands && j < want_num; j++)
		{
			if (0 == zbx_jv_equal(zbx_jv_val_at(stored, j), want[j].entry))
				same_cands = 0;
		}
		same_dismissed = zbx_jv_len(stored_dismissed) == dismissed_num;
		for (int j = 0; 0 != same_dismissed && j < dismissed_num; j++)
		{
			if (0 == zbx_jv_equal(zbx_jv_val_at(stored_dismissed, j), (zbx_jv_t *)want_dismissed.values[j]))
				same_dismissed = 0;
		}

		if (0 == same_cands || 0 == same_dismissed)
		{
			if (0 < want_num)
			{
				zbx_jv_t	*array = zbx_jv_arr();

				for (int j = 0; j < want_num; j++)
					zbx_jv_push(array, zbx_jv_clone(want[j].entry));
				zbx_jv_set(attrs, "duplicate_candidates", array);
			}
			else
				zbx_jv_del(attrs, "duplicate_candidates");

			if (0 < dismissed_num)
			{
				zbx_jv_t	*array = zbx_jv_arr();

				for (int j = 0; j < dismissed_num; j++)
					zbx_jv_push(array, (zbx_jv_t *)want_dismissed.values[j]);
				zbx_vector_ptr_clear(&want_dismissed);
				zbx_jv_set(attrs, "duplicate_dismissed", array);
			}
			else
				zbx_jv_del(attrs, "duplicate_dismissed");

			zbx_vector_ptr_append(&list_ids, &dev->id);
			zbx_vector_str_append(&list_texts, zbx_jv_dump(attrs));
		}
		for (int j = 0; j < want_dismissed.values_num; j++)
			zbx_jv_free((zbx_jv_t *)want_dismissed.values[j]);
		zbx_vector_ptr_destroy(&want_dismissed);
		zbx_free(want);
	}

	/* D101: the batches are one transaction that starts with the check of the fence (they were statements of their own, outside any transaction) */
	if (0 < list_ids.values_num)
	{
		if (SUCCEED != zbx_topology_begin(run))
			goto out;
		list_txn = 1;
	}

	for (int offset = 0; offset < list_ids.values_num; offset += 500)
	{
		CLOSE_TICK(run);
		if (SUCCEED != close_write_lists(run, &list_ids, &list_texts, offset,
				offset + 500 < list_ids.values_num ? offset + 500 : list_ids.values_num))
			goto out;
	}

	if (0 != list_txn)
	{
		list_txn = 0;
		if (SUCCEED != zbx_dbconn_commit(run->db))
		{
			zbx_dbconn_rollback(run->db);
			goto out;
		}
	}

	*pairs_after = after.order.values_num;
	for (int i = 0; i < after.order.values_num; i++)
	{
		if (NULL == close_groups_find(&before, ((const close_group_t *)after.order.values[i])->key))
			(*pairs_new)++;
	}
	ret = SUCCEED;
out:
	if (0 != list_txn)
		zbx_dbconn_rollback(run->db);
	{
		zbx_hashset_iter_t	iter;
		close_dev_t		*dev;
		close_dentries_t	*de;
		close_user_t		*user;

		zbx_hashset_iter_reset(&devices, &iter);
		while (NULL != (dev = (close_dev_t *)zbx_hashset_iter_next(&iter)))
			zbx_jv_free(dev->attrs);
		zbx_hashset_iter_reset(&dentries, &iter);
		while (NULL != (de = (close_dentries_t *)zbx_hashset_iter_next(&iter)))
			close_dentries_free(de);
		zbx_hashset_iter_reset(&users, &iter);
		while (NULL != (user = (close_user_t *)zbx_hashset_iter_next(&iter)))
			zbx_free(user->name);
	}
	zbx_hashset_destroy(&devices);
	zbx_hashset_destroy(&dentries);
	zbx_hashset_destroy(&users);
	zbx_vector_ptr_destroy(&dev_order);
	zbx_vector_ptr_destroy(&list_ids);
	zbx_vector_str_clear_ext(&list_texts, zbx_str_free);
	zbx_vector_str_destroy(&list_texts);
	zbx_vector_str_destroy(&pairs);
	zbx_vector_uint64_destroy(&mac_chassis);
	zbx_vector_uint64_destroy(&has_chassis_key);
	zbx_vector_uint64_destroy(&ids_tmp);
	close_groups_destroy(&by_address);
	close_groups_destroy(&by_name);
	close_groups_destroy(&manual_names);
	close_groups_destroy(&dismissed);
	close_groups_destroy(&before);
	close_groups_destroy(&after);

	return ret;
}

/* "closing: devices last seen" (model 8.7, 2.114): set-based. `seen` = hostid => the newest clock of its usable snapshots */
static int	close_devices_last_seen(zbx_topology_run_t *run, const zbx_hashset_t *seen)
{
	zbx_db_result_t		result;
	zbx_db_row_t		row;
	zbx_hashset_t		observed;
	zbx_vector_uint64_t	wanted_ids, wanted_clocks;
	int			ret = FAIL, in_txn = 0;

	zbx_hashset_create(&observed, 0, ZBX_DEFAULT_UINT64_HASH_FUNC, ZBX_DEFAULT_UINT64_COMPARE_FUNC);
	zbx_vector_uint64_create(&wanted_ids);
	zbx_vector_uint64_create(&wanted_clocks);

	if (NULL == (result = zbx_dbconn_select(run->db, "select device_id,MAX(last_seen) from topo_link_state"
			" where device_id is not null group by device_id")))
		goto out;
	while (NULL != (row = zbx_db_fetch(result)))
	{
		close_pair_t	pair;

		if (0 != close_stopped(run))
		{
			zbx_db_free_result(result);
			ret = SUCCEED;
			goto out;
		}
		ZBX_STR2UINT64(pair.id, row[0]);
		pair.value = SUCCEED == zbx_db_is_null(row[1]) ? 0 : (zbx_uint64_t)atoll(row[1]);
		zbx_hashset_insert(&observed, &pair, sizeof(pair));
	}
	zbx_db_free_result(result);

	zbx_jv_set(run->summary, "devices_last_seen_moved", zbx_jv_int(0));

	if (NULL == (result = zbx_dbconn_select(run->db, "select d.id,h.host_ref from topo_nodes d left join topo_nodes h"
			" on h.id=d.represented_by_node_id and h.type='host' where d.type='device'")))
		goto out;
	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_uint64_t	id, own = 0, obs = 0, wanted;
		close_pair_t	*found, search;

		if (0 != close_stopped(run))
		{
			zbx_db_free_result(result);
			ret = SUCCEED;
			goto out;
		}
		ZBX_STR2UINT64(id, row[0]);
		if (SUCCEED != zbx_db_is_null(row[1]))
		{
			ZBX_STR2UINT64(search.id, row[1]);
			if (NULL != (found = (close_pair_t *)zbx_hashset_search(seen, &search)))
				own = found->value;
		}
		search.id = id;
		if (NULL != (found = (close_pair_t *)zbx_hashset_search(&observed, &search)))
			obs = found->value;
		wanted = own > obs ? own : obs;
		if (0 < wanted)
		{
			zbx_vector_uint64_append(&wanted_ids, id);
			zbx_vector_uint64_append(&wanted_clocks, wanted);
		}
	}
	zbx_db_free_result(result);

	/* D101: the batches are one transaction that starts with the check of the fence (they were statements of their own, outside any transaction) */
	if (0 < wanted_ids.values_num)
	{
		if (SUCCEED != zbx_topology_begin(run))
			goto out;
		in_txn = 1;
	}

	for (int offset = 0; offset < wanted_ids.values_num; offset += 1000)
	{
		char	*cases = NULL, *in = NULL, *sql = NULL;
		size_t	cases_alloc = 0, cases_offset = 0, in_alloc = 0, in_offset = 0, sql_alloc = 0, sql_offset = 0;
		int	end = offset + 1000 < wanted_ids.values_num ? offset + 1000 : wanted_ids.values_num, rc;

		CLOSE_TICK(run);

		zbx_strcpy_alloc(&cases, &cases_alloc, &cases_offset, "CASE id");
		for (int i = offset; i < end; i++)
		{
			zbx_snprintf_alloc(&cases, &cases_alloc, &cases_offset, " WHEN " ZBX_FS_UI64 " THEN " ZBX_FS_UI64,
					wanted_ids.values[i], wanted_clocks.values[i]);
			zbx_snprintf_alloc(&in, &in_alloc, &in_offset, "%s" ZBX_FS_UI64, i > offset ? "," : "",
					wanted_ids.values[i]);
		}
		zbx_strcpy_alloc(&cases, &cases_alloc, &cases_offset, " END");

		/* the same SQL as TopologyJson::setNumber and TopologyJson::number */
		zbx_snprintf_alloc(&sql, &sql_alloc, &sql_offset, "update topo_nodes set attrs=JSON_SET(COALESCE(attrs,'{}'),"
				"'$.last_seen',CAST(%s AS SIGNED)),updated_at=%d where type='device' and id in (%s)"
				" and COALESCE(CAST(JSON_UNQUOTE(JSON_EXTRACT(attrs,'$.last_seen')) AS SIGNED),0)<%s",
				cases, run->now, in, cases);
		rc = zbx_dbconn_execute(run->db, "%s", sql);
		zbx_topology_store_forget_all(run);
		zbx_free(sql);
		zbx_free(cases);
		zbx_free(in);
		if (ZBX_DB_OK > rc)
			goto out;
		zbx_jv_inc(run->summary, "devices_last_seen_moved", rc);
	}

	if (0 != in_txn)
	{
		in_txn = 0;
		if (SUCCEED != zbx_dbconn_commit(run->db))
		{
			zbx_dbconn_rollback(run->db);
			goto out;
		}
	}

	ret = SUCCEED;
out:
	if (0 != in_txn)
		zbx_dbconn_rollback(run->db);
	zbx_hashset_destroy(&observed);
	zbx_vector_uint64_destroy(&wanted_ids);
	zbx_vector_uint64_destroy(&wanted_clocks);

	return ret;
}

/* "closing: topo_run_input" (model 12.7). Failure is a warning in PHP (the run goes on). */
static int	close_run_input(zbx_topology_run_t *run, const zbx_topology_model_t *model)
{
	zbx_vector_uint64_t	itemids;
	zbx_vector_ptr_t	hashes;	/* const char *, same index as itemids */
	zbx_vector_uint64_t	live;
	int			ret = FAIL, in_txn = 0;

	zbx_vector_uint64_create(&itemids);
	zbx_vector_ptr_create(&hashes);
	zbx_vector_uint64_create(&live);

	if (SUCCEED != zbx_topology_begin(run))
		goto out;
	in_txn = 1;

	if (0 == run->full_run)
	{
		if (0 < model->reporters.values_num)
		{
			char	*sql = NULL;
			size_t	sql_alloc = 0, sql_offset = 0;
			int	rc;

			zbx_strcpy_alloc(&sql, &sql_alloc, &sql_offset, "delete from topo_run_input where itemid in"
					" (select itemid from items where hostid in (");
			for (int i = 0; i < model->reporters.values_num; i++)
			{
				zbx_snprintf_alloc(&sql, &sql_alloc, &sql_offset, "%s" ZBX_FS_UI64, 0 < i ? "," : "",
						((const zbx_topology_model_reporter_t *)model->reporters.values[i])->hostid);
			}
			zbx_strcpy_alloc(&sql, &sql_alloc, &sql_offset, "))");
			rc = zbx_dbconn_execute(run->db, "%s", sql);
			zbx_free(sql);
			if (ZBX_DB_OK > rc)
				goto out;
		}
	}
	else if (ZBX_DB_OK > zbx_dbconn_execute(run->db, "delete from topo_run_input"))
		goto out;

	for (int i = 0; i < model->reporters.values_num; i++)
	{
		const zbx_topology_model_reporter_t	*reporter = (const zbx_topology_model_reporter_t *)model->reporters.values[i];
		char					key[32];

		CLOSE_TICK(run);

		zbx_snprintf(key, sizeof(key), ZBX_FS_UI64, reporter->hostid);
		if (NULL != run->failed_hosts && zbx_jv_has(run->failed_hosts, key))
			continue;

		for (int j = 0; j < reporter->snapshots.values_num; j++)
		{
			const zbx_topology_model_snapshot_t	*snapshot =
					(const zbx_topology_model_snapshot_t *)reporter->snapshots.values[j];

			CLOSE_TICK(run);
			zbx_vector_uint64_append(&itemids, snapshot->itemid);
			zbx_vector_ptr_append(&hashes, snapshot->rows_hash);
		}
	}

	/* task 160: the rules that a delete in Zabbix itself removed while the run worked are left out */
	for (int offset = 0; offset < itemids.values_num; offset += 1000)
	{
		char		*sql = NULL;
		size_t		sql_alloc = 0, sql_offset = 0;
		int		end = offset + 1000 < itemids.values_num ? offset + 1000 : itemids.values_num;
		zbx_db_result_t	result;
		zbx_db_row_t	row;

		CLOSE_TICK(run);
		zbx_strcpy_alloc(&sql, &sql_alloc, &sql_offset, "select itemid from items where itemid in (");
		for (int i = offset; i < end; i++)
			zbx_snprintf_alloc(&sql, &sql_alloc, &sql_offset, "%s" ZBX_FS_UI64, i > offset ? "," : "",
					itemids.values[i]);
		zbx_chrcpy_alloc(&sql, &sql_alloc, &sql_offset, ')');
		result = zbx_dbconn_select(run->db, "%s", sql);
		zbx_free(sql);
		if (NULL == result)
			goto out;
		while (NULL != (row = zbx_db_fetch(result)))
		{
			zbx_uint64_t	id;

			ZBX_STR2UINT64(id, row[0]);
			zbx_vector_uint64_append(&live, id);
		}
		zbx_db_free_result(result);
	}
	zbx_vector_uint64_sort(&live, ZBX_DEFAULT_UINT64_COMPARE_FUNC);

	{
		zbx_vector_ptr_t	rows;	/* indexes (as pointers to ints are avoided): positions in itemids */
		zbx_vector_uint64_t	pos;

		(void)rows;
		zbx_vector_uint64_create(&pos);
		for (int i = 0; i < itemids.values_num; i++)
		{
			if (FAIL != zbx_vector_uint64_bsearch(&live, itemids.values[i], ZBX_DEFAULT_UINT64_COMPARE_FUNC))
				zbx_vector_uint64_append(&pos, (zbx_uint64_t)i);
		}

		for (int offset = 0; offset < pos.values_num; offset += 500)
		{
			char	*sql = NULL;
			size_t	sql_alloc = 0, sql_offset = 0;
			int	end = offset + 500 < pos.values_num ? offset + 500 : pos.values_num, rc;

			if (0 != close_stopped(run))
			{
				zbx_vector_uint64_destroy(&pos);
				ret = SUCCEED;
				goto out;
			}

			zbx_strcpy_alloc(&sql, &sql_alloc, &sql_offset, "insert into topo_run_input (itemid,rows_hash) values ");
			for (int i = offset; i < end; i++)
			{
				char	*esc = zbx_dbconn_dyn_escape_string(run->db,
						ZBX_NULL2EMPTY_STR((const char *)hashes.values[pos.values[i]]));

				zbx_snprintf_alloc(&sql, &sql_alloc, &sql_offset, "%s(" ZBX_FS_UI64 ",'%s')",
						i > offset ? "," : "", itemids.values[pos.values[i]], esc);
				zbx_free(esc);
			}
			rc = zbx_dbconn_execute(run->db, "%s", sql);
			zbx_free(sql);
			if (ZBX_DB_OK > rc)
			{
				zbx_vector_uint64_destroy(&pos);
				goto out;
			}
		}
		zbx_vector_uint64_destroy(&pos);
	}

	if (SUCCEED != zbx_dbconn_commit(run->db))
		goto out;
	in_txn = 0;
	ret = SUCCEED;
out:
	if (0 != in_txn)
		zbx_dbconn_rollback(run->db);
	zbx_vector_uint64_destroy(&itemids);
	zbx_vector_ptr_destroy(&hashes);
	zbx_vector_uint64_destroy(&live);

	return ret;
}

/* ------------------------------------------------------------------------------------------------ */
/* finish_run(): the summary content: "Needs attention" (CTopologyRunSummary::attention) and `stats`   */
/* ------------------------------------------------------------------------------------------------ */

typedef struct
{
	zbx_uint64_t	itemid;
	zbx_uint64_t	hostid;
	char		*host;
	char		*rule;
}
close_rule_t;

static const close_rule_t	*close_rule_of(const zbx_vector_ptr_t *rules, zbx_uint64_t itemid)
{
	for (int i = 0; i < rules->values_num; i++)
	{
		if (((const close_rule_t *)rules->values[i])->itemid == itemid)
			return (const close_rule_t *)rules->values[i];
	}

	return NULL;
}

static zbx_jv_t	*close_attention_entry(zbx_jv_t *list, const char *kind, const char *reason, zbx_int64_t count,
		int has_hostid, zbx_uint64_t hostid, const char *host, int has_itemid, zbx_uint64_t itemid,
		const char *rule, int has_clock, zbx_int64_t clock)
{
	zbx_jv_t	*entry = zbx_jv_push(list, zbx_jv_obj());

	zbx_jv_set(entry, "kind", zbx_jv_str(kind));
	zbx_jv_set(entry, "reason", zbx_jv_str(reason));
	zbx_jv_set(entry, "count", zbx_jv_int(count));
	zbx_jv_set(entry, "hostid", 0 != has_hostid ? zbx_jv_int((zbx_int64_t)hostid) : zbx_jv_null());
	zbx_jv_set(entry, "host", NULL != host ? zbx_jv_str(host) : zbx_jv_null());
	zbx_jv_set(entry, "itemid", 0 != has_itemid ? zbx_jv_int((zbx_int64_t)itemid) : zbx_jv_null());
	zbx_jv_set(entry, "rule", NULL != rule ? zbx_jv_str(rule) : zbx_jv_null());
	zbx_jv_set(entry, "clock", 0 != has_clock ? zbx_jv_int(clock) : zbx_jv_null());

	return entry;
}

/* an entry of a rule: hostid, host, itemid, rule as the database has them now */
static void	close_attention_rule_entry(zbx_jv_t *list, const zbx_vector_ptr_t *rules, const char *kind,
		const char *reason, zbx_int64_t count, zbx_uint64_t itemid)
{
	const close_rule_t	*rule = close_rule_of(rules, itemid);

	close_attention_entry(list, kind, reason, count, NULL != rule, NULL != rule ? rule->hostid : 0,
			NULL != rule ? rule->host : NULL, 1, itemid, NULL != rule ? rule->rule : NULL, 0, 0);
}

static void	close_add_itemids(zbx_vector_uint64_t *ids, const zbx_jv_t *map)
{
	for (int i = 0; i < zbx_jv_len(map); i++)
	{
		zbx_uint64_t	id;

		if (SUCCEED == zbx_is_uint64(zbx_jv_key_at(map, i), &id))
			zbx_vector_uint64_append(ids, id);
	}
}

/* CTopologyRunSummary::itemIds() + the SQL of finish_run() + CTopologyRunSummary::attention() */
static void	close_attention(zbx_topology_run_t *run)
{
	zbx_jv_t		*summary = run->summary, *list = zbx_jv_arr();
	zbx_vector_uint64_t	ids;
	zbx_vector_ptr_t	rules;
	const zbx_jv_t		*node;

	zbx_vector_uint64_create(&ids);
	zbx_vector_ptr_create(&rules);

	close_add_itemids(&ids, zbx_jv_get(zbx_jv_get(summary, "rows_no_identity"), "by_rule"));
	close_add_itemids(&ids, zbx_jv_get(summary, "rows_chassis_invalid"));
	close_add_itemids(&ids, zbx_jv_get(zbx_jv_get(summary, "rows_local_port_unresolved"), "by_rule"));
	node = zbx_jv_get(summary, "snapshots_old");
	for (int i = 0; i < zbx_jv_len(node); i++)
		zbx_vector_uint64_append(&ids, (zbx_uint64_t)zbx_jv_get_int(zbx_jv_val_at(node, i), "itemid", 0));
	zbx_vector_uint64_sort(&ids, ZBX_DEFAULT_UINT64_COMPARE_FUNC);
	zbx_vector_uint64_uniq(&ids, ZBX_DEFAULT_UINT64_COMPARE_FUNC);

	if (0 < ids.values_num)
	{
		char		*sql = NULL;
		size_t		sql_alloc = 0, sql_offset = 0;
		zbx_db_result_t	result;
		zbx_db_row_t	row;

		zbx_strcpy_alloc(&sql, &sql_alloc, &sql_offset, "select i.itemid,i.hostid,i.name,h.name from items i"
				" join hosts h on h.hostid=i.hostid where i.itemid in (");
		for (int i = 0; i < ids.values_num; i++)
			zbx_snprintf_alloc(&sql, &sql_alloc, &sql_offset, "%s" ZBX_FS_UI64, 0 < i ? "," : "", ids.values[i]);
		zbx_chrcpy_alloc(&sql, &sql_alloc, &sql_offset, ')');
		result = zbx_dbconn_select(run->db, "%s", sql);
		zbx_free(sql);
		while (NULL != result && NULL != (row = zbx_db_fetch(result)))
		{
			close_rule_t	*rule = (close_rule_t *)zbx_malloc(NULL, sizeof(*rule));

			ZBX_STR2UINT64(rule->itemid, row[0]);
			ZBX_STR2UINT64(rule->hostid, row[1]);
			rule->rule = zbx_strdup(NULL, row[2]);
			rule->host = zbx_strdup(NULL, row[3]);
			zbx_vector_ptr_append(&rules, rule);
		}
		zbx_db_free_result(result);
	}

	node = zbx_jv_get(summary, "reporters_skipped_list");
	for (int i = 0; i < zbx_jv_len(node); i++)
	{
		const zbx_jv_t	*s = zbx_jv_val_at(node, i);

		close_attention_entry(list, "reporter_skipped", zbx_jv_get_str(s, "reason", ""), 1, 1,
				(zbx_uint64_t)zbx_jv_get_int(s, "hostid", 0), zbx_jv_get_str(s, "host", ""), 0, 0, NULL, 0, 0);
	}
	node = zbx_jv_get(zbx_jv_get(summary, "reporters_failed"), "list");
	for (int i = 0; i < zbx_jv_len(node); i++)
	{
		const zbx_jv_t	*f = zbx_jv_val_at(node, i);
		char		*reason = zbx_dsprintf(NULL, "%s: %s", zbx_jv_get_str(f, "step", ""),
						zbx_jv_get_str(f, "error", ""));

		close_attention_entry(list, "reporter_failed", reason, 1, 1, (zbx_uint64_t)zbx_jv_get_int(f, "hostid", 0),
				zbx_jv_get_str(f, "host", ""), 0, 0, NULL, 0, 0);
		zbx_free(reason);
	}
	node = zbx_jv_get(zbx_jv_get(summary, "rows_local_port_unresolved"), "by_rule");
	for (int i = 0; i < zbx_jv_len(node); i++)
	{
		const zbx_jv_t	*reasons = zbx_jv_val_at(node, i);
		zbx_uint64_t	itemid = 0;

		zbx_is_uint64(zbx_jv_key_at(node, i), &itemid);
		for (int j = 0; j < zbx_jv_len(reasons); j++)
		{
			zbx_int64_t	count = zbx_jv_as_int(zbx_jv_val_at(reasons, j), 0);

			if (0 < count)
				close_attention_rule_entry(list, &rules, "local_port_unresolved",
						zbx_jv_key_at(reasons, j), count, itemid);
		}
	}
	node = zbx_jv_get(zbx_jv_get(summary, "rows_no_identity"), "by_rule");
	for (int i = 0; i < zbx_jv_len(node); i++)
	{
		zbx_int64_t	count = zbx_jv_as_int(zbx_jv_val_at(node, i), 0);
		zbx_uint64_t	itemid = 0;

		zbx_is_uint64(zbx_jv_key_at(node, i), &itemid);
		if (0 < count)
			close_attention_rule_entry(list, &rules, "rows_no_identity", "rows_no_identity", count, itemid);
	}
	node = zbx_jv_get(summary, "rows_chassis_invalid");
	for (int i = 0; i < zbx_jv_len(node); i++)
	{
		zbx_int64_t	count = zbx_jv_as_int(zbx_jv_val_at(node, i), 0);
		zbx_uint64_t	itemid = 0;

		zbx_is_uint64(zbx_jv_key_at(node, i), &itemid);
		if (0 < count)
			close_attention_rule_entry(list, &rules, "rows_chassis_invalid", "rows_chassis_invalid", count,
					itemid);
	}
	node = zbx_jv_get(summary, "decisions_conflict");
	for (int i = 0; i < zbx_jv_len(node); i++)
	{
		const zbx_jv_t	*c = zbx_jv_val_at(node, i);
		char		*reason = zbx_dsprintf(NULL, "merge record " ZBX_FS_I64 " is not applied: \"Not the same"
				" device\" record " ZBX_FS_I64 " wins", zbx_jv_get_int(c, "merge", 0),
				zbx_jv_get_int(c, "not_same", 0));

		close_attention_entry(list, "decision_conflict", reason, 1, 0, 0, NULL, 0, 0, NULL, 0, 0);
		zbx_free(reason);
	}
	node = zbx_jv_get(summary, "decisions_ambiguous");
	for (int i = 0; i < zbx_jv_len(node); i++)
	{
		const zbx_jv_t	*a = zbx_jv_val_at(node, i), *device_ids = zbx_jv_get(a, "device_ids");
		char		*joined = NULL, *reason;
		size_t		joined_alloc = 0, joined_offset = 0;

		for (int j = 0; j < zbx_jv_len(device_ids); j++)
			zbx_snprintf_alloc(&joined, &joined_alloc, &joined_offset, "%s" ZBX_FS_I64, 0 < j ? ", " : "",
					zbx_jv_as_int(zbx_jv_val_at(device_ids, j), 0));
		reason = zbx_dsprintf(NULL, "the key %s finds several Devices (%s): the record does nothing",
				zbx_jv_get_str(a, "key", ""), ZBX_NULL2EMPTY_STR(joined));
		close_attention_entry(list, "decision_ambiguous", reason, 1, 0, 0, NULL, 0, 0, NULL, 0, 0);
		zbx_free(reason);
		zbx_free(joined);
	}
	node = zbx_jv_get(summary, "decisions_not_applied");
	for (int i = 0; i < zbx_jv_len(node); i++)
	{
		const zbx_jv_t	*n = zbx_jv_val_at(node, i);
		char		*why = zbx_strdup(NULL, zbx_jv_get_str(n, "reason", "")), *reason;

		for (char *p = why; '\0' != *p; p++)
		{
			if ('_' == *p)
				*p = ' ';
		}
		reason = zbx_dsprintf(NULL, "%s record " ZBX_FS_I64 " is not applied: %s", zbx_jv_get_str(n, "kind", ""),
				zbx_jv_get_int(n, "decisionid", 0), why);
		close_attention_entry(list, "decision_not_applied", reason, 1, 0, 0, NULL, 0, 0, NULL, 0, 0);
		zbx_free(reason);
		zbx_free(why);
	}
	if (0 < zbx_jv_get_int(summary, "decisions_unrecorded_dismissals", 0))
		close_attention_entry(list, "decision_unrecorded", "Devices list a dismissed pair that no record names:"
				" run discovery/decisions_upgrade.php before the run",
				zbx_jv_get_int(summary, "decisions_unrecorded_dismissals", 0), 0, 0, NULL, 0, 0, NULL, 0, 0);

	node = zbx_jv_get(summary, "snapshots_old");
	for (int i = 0; i < zbx_jv_len(node); i++)
	{
		const zbx_jv_t	*old = zbx_jv_val_at(node, i);
		zbx_uint64_t	itemid = (zbx_uint64_t)zbx_jv_get_int(old, "itemid", 0);
		const close_rule_t	*rule = close_rule_of(&rules, itemid);
		zbx_int64_t	clock = zbx_jv_get_int(old, "clock", 0);
		time_t		t = (time_t)clock;
		struct tm	tm;
		char		date[64] = "", allowed[64] = "", *reason;

		gmtime_r(&t, &tm);
		strftime(date, sizeof(date), "%Y-%m-%d %H:%M:%S UTC", &tm);
		if (zbx_jv_has(old, "allowed_age") && !zbx_jv_is_null(zbx_jv_get(old, "allowed_age")))
			zbx_snprintf(allowed, sizeof(allowed), ", allowed age " ZBX_FS_I64 " s",
					zbx_jv_get_int(old, "allowed_age", 0));
		reason = zbx_dsprintf(NULL, "old snapshot of %s%s", date, allowed);
		close_attention_entry(list, "snapshot_old", reason, 1, 1, NULL != rule ? rule->hostid :
				(zbx_uint64_t)zbx_jv_get_int(old, "hostid", 0), NULL != rule ? rule->host : NULL, 1, itemid,
				NULL != rule ? rule->rule : NULL, 1, clock);
		zbx_free(reason);
	}
	node = zbx_jv_get(summary, "ports_neighbor_limit");
	for (int i = 0; i < zbx_jv_len(node); i++)
	{
		const zbx_jv_t	*l = zbx_jv_val_at(node, i);
		char		*reason = zbx_dsprintf(NULL, "port %s: " ZBX_FS_I64 " neighbors",
				zbx_jv_get_str(l, "local_port_ref", ""), zbx_jv_get_int(l, "neighbors", 0));

		close_attention_entry(list, "port_neighbor_limit", reason, 1, 1, (zbx_uint64_t)zbx_jv_get_int(l, "hostid", 0),
				zbx_jv_get_str(l, "host", ""), 0, 0, NULL, 0, 0);
		zbx_free(reason);
	}
	node = zbx_jv_get(zbx_jv_get(summary, "hosts_ports_disagree"), "list");
	for (int i = 0; i < zbx_jv_len(node); i++)
	{
		const zbx_jv_t	*h = zbx_jv_val_at(node, i);

		close_attention_entry(list, "hosts_ports_disagree", "hosts_ports_disagree", 1, 1,
				(zbx_uint64_t)zbx_jv_get_int(h, "hostid", 0), zbx_jv_get_str(h, "host", ""), 0, 0, NULL, 0, 0);
	}

	zbx_jv_set(summary, "attention", list);

	for (int i = 0; i < rules.values_num; i++)
	{
		close_rule_t	*rule = (close_rule_t *)rules.values[i];

		zbx_free(rule->host);
		zbx_free(rule->rule);
		zbx_free(rule);
	}
	zbx_vector_ptr_destroy(&rules);
	zbx_vector_uint64_destroy(&ids);
}

/* `stats` of finish_run() (what the closing code knows; the manager may have set others before: those stay) and "executor" */
static void	close_stats(zbx_topology_run_t *run)
{
	zbx_jv_t	*stats = zbx_jv_obj_at(run->summary, "stats");
	const zbx_jv_t	*total = zbx_jv_get(run->summary, "snapshots_total");
	struct rusage	usage;

	if (!zbx_jv_has(stats, "seconds"))
	{
		int	seconds = (int)time(NULL) - run->now;

		zbx_jv_set(stats, "seconds", zbx_jv_int(0 < seconds ? seconds : 0));
	}
	if (!zbx_jv_has(stats, "stages"))
		zbx_jv_set(stats, "stages", zbx_jv_obj());
	if (!zbx_jv_has(stats, "peak_memory_bytes"))
	{
		zbx_jv_set(stats, "peak_memory_bytes", zbx_jv_int(0 == getrusage(RUSAGE_SELF, &usage) ?
				(zbx_int64_t)usage.ru_maxrss * 1024 : 0));
	}
	if (!zbx_jv_has(stats, "memory_limit"))
		zbx_jv_set(stats, "memory_limit", zbx_jv_str(""));
	if (!zbx_jv_has(stats, "sql_queries"))
		zbx_jv_set(stats, "sql_queries", zbx_jv_int(0));
	zbx_jv_set(stats, "reporters", zbx_jv_int(zbx_jv_get_int(run->summary, "reporters_processed", 0)));
	if (!zbx_jv_has(stats, "heartbeat_gap_max_seconds"))
		zbx_jv_set(stats, "heartbeat_gap_max_seconds", zbx_jv_int(0));
	if (!zbx_jv_has(stats, "heartbeat_gap_step"))
		zbx_jv_set(stats, "heartbeat_gap_step", zbx_jv_str(""));
	/* `+ ($summary['snapshots_total'] ?? [])`: the keys that the left side does not have */
	for (int i = 0; i < zbx_jv_len(total); i++)
	{
		if (!zbx_jv_has(stats, zbx_jv_key_at(total, i)))
			zbx_jv_set(stats, zbx_jv_key_at(total, i), zbx_jv_clone(zbx_jv_val_at(total, i)));
	}

	zbx_jv_set(run->summary, "executor", zbx_jv_str("c-full"));
}

/* ------------------------------------------------------------------------------------------------ */

static void	close_step_log(const char *what)
{
	zabbix_log(LOG_LEVEL_WARNING, "topology closing: %s failed", what);
}

static int	close_in_txn(zbx_topology_run_t *run, int (*func)(zbx_topology_run_t *), const char *what)
{
	int	rc;

	if (SUCCEED != zbx_topology_begin(run))
	{
		close_step_log(what);
		return FAIL;
	}
	rc = func(run);
	if (0 != run->stopped || SUCCEED != rc)
	{
		zbx_dbconn_rollback(run->db);
		if (0 == run->stopped)
			close_step_log(what);
		return FAIL;
	}
	if (SUCCEED != zbx_dbconn_commit(run->db))
	{
		zbx_dbconn_rollback(run->db);
		close_step_log(what);
		return FAIL;
	}

	return SUCCEED;
}

static int	close_clean_stale(zbx_topology_run_t *run, int usable_from_run)
{
	zbx_vector_uint64_t	usable;
	int			rc;

	zbx_vector_uint64_create(&usable);
	if (0 != usable_from_run)
	{
		close_add_itemids(&usable, run->neighbor_snapshots);
		close_add_itemids(&usable, run->frozen_itemids);
	}
	rc = zbx_topology_close_clean_stale_observations(run, &usable);
	zbx_vector_uint64_destroy(&usable);

	return rc;
}

static int	close_clean_stale_run(zbx_topology_run_t *run)
{
	return close_clean_stale(run, 1);
}

/* the reporters' usable-snapshot clock: reporter_seen[hostid] (PHP: set when pass A step 1 identified the reporter) */
static void	close_reporter_seen(const zbx_topology_model_t *model, zbx_hashset_t *seen)
{
	for (int i = 0; i < model->reporters.values_num; i++)
	{
		const zbx_topology_model_reporter_t	*reporter = (const zbx_topology_model_reporter_t *)model->reporters.values[i];
		close_pair_t				pair;

		if (0 == reporter->has_device_id)
			continue;

		pair.id = reporter->hostid;
		pair.value = 0;
		for (int j = 0; j < reporter->snapshots.values_num; j++)
		{
			const zbx_topology_model_snapshot_t	*s = (const zbx_topology_model_snapshot_t *)reporter->snapshots.values[j];

			if ((zbx_uint64_t)s->clock > pair.value)
				pair.value = (zbx_uint64_t)s->clock;
		}
		zbx_hashset_insert(seen, &pair, sizeof(pair));
	}
}

/* $identified at the end of pass A: identified reporters whose tables step did not fail */
static int	close_build_identified(zbx_topology_run_t *run, const zbx_topology_model_t *model, zbx_vector_ptr_t *list)
{
	for (int i = 0; i < model->reporters.values_num; i++)
	{
		const zbx_topology_model_reporter_t	*reporter = (const zbx_topology_model_reporter_t *)model->reporters.values[i];
		close_identified_t			*id;
		zbx_db_result_t				result;
		zbx_db_row_t				row;
		char					*mgmt = NULL, *text;

		if (0 == reporter->has_device_id || (0 != reporter->failed && NULL != reporter->failed_step &&
				(0 == strcmp(reporter->failed_step, "tables") || 0 == strcmp(reporter->failed_step, "ports"))))
			continue;

		if (0 != close_stopped(run))
			return SUCCEED;

		id = (close_identified_t *)zbx_malloc(NULL, sizeof(*id));
		id->hostid = reporter->hostid;
		id->device_id = reporter->device_id;
		id->segment = zbx_topology_keys_segment_of(run, reporter->hostid);
		id->mgmt_ip = NULL;
		zbx_vector_ptr_append(list, id);

		/* $own['mgmt_ip']: the SNMP interface address of the host (reporterOwn) */
		if (NULL == (result = zbx_dbconn_select(run->db, "select ip from interface where hostid=" ZBX_FS_UI64
				" and type=2 and useip=1 and ip<>'' order by main desc,interfaceid limit 1", reporter->hostid)))
			return FAIL;
		if (NULL != (row = zbx_db_fetch(result)) && SUCCEED != zbx_db_is_null(row[0]) && '\0' != *row[0])
			mgmt = zbx_strdup(NULL, row[0]);
		zbx_db_free_result(result);

		if (NULL != mgmt && NULL != (text = zbx_topology_normalize_ip(mgmt)))
		{
			if (0 != zbx_topology_addr_counts_as_identity(text))
				id->mgmt_ip = text;
			else
				zbx_free(text);
		}
		zbx_free(mgmt);
	}

	return SUCCEED;
}

/* zbx_topology_close_run: everything that PHP does after Resolve to the end of the run. Returns SUCCEED, also when
 * the run was stopped (run->stopped is set: the manager handles the stop and writes nothing more); FAIL when a
 * statement of the sections that have no catch in PHP failed. */
int	zbx_topology_close_run(zbx_topology_run_t *run, zbx_topology_model_t *model)
{
	zbx_hashset_t		seen;
	zbx_vector_ptr_t	identified;
	zbx_int64_t		processed, skipped = 0, pairs_after = 0, pairs_new = 0;
	int			ret = FAIL, phase_2_done = 0 == run->phase_2_failed, rc;
	const zbx_jv_t		*skipped_map;

	zbx_hashset_create(&seen, 0, ZBX_DEFAULT_UINT64_HASH_FUNC, ZBX_DEFAULT_UINT64_COMPARE_FUNC);
	zbx_vector_ptr_create(&identified);

	run->close_ok = 0;
	run->close_skipped = 0;

	/* closing: stale observations (a full run whose Resolve did not fail) */
	if (0 != phase_2_done && 0 != run->full_run)
	{
		CLOSE_TICK(run);
		close_in_txn(run, close_clean_stale_run, "the removal of stale observations");
		if (0 != run->stopped)
		{
			ret = SUCCEED;
			goto out;
		}
	}

	/* closing: inventory MAC match */
	CLOSE_TICK(run);
	close_in_txn(run, zbx_topology_close_associate_hosts_by_mac, "the inventory MAC match");
	if (0 != run->stopped)
	{
		ret = SUCCEED;
		goto out;
	}

	if (0 == model->reporters.values_num)
	{
		/* nothing onboarded yet: not an error, the run is done (finish_run('done')) */
		if (0 != run->full_run)
		{
			CLOSE_TICK(run);
			if (SUCCEED != close_clean_stale(run, 0) && 0 == run->stopped)
				goto out;
			if (0 != run->stopped)
			{
				ret = SUCCEED;
				goto out;
			}
		}
		run->close_ok = 1;
		close_attention(run);
		close_stats(run);
		ret = SUCCEED;
		goto out;
	}

	close_reporter_seen(model, &seen);

	if (SUCCEED != close_build_identified(run, model, &identified))
		goto out;
	if (0 != run->stopped)
	{
		ret = SUCCEED;
		goto out;
	}

	/* closing: devices last seen */
	if (SUCCEED != (rc = close_devices_last_seen(run, &seen)))
		goto out;
	if (0 != run->stopped)
	{
		ret = SUCCEED;
		goto out;
	}

	/* closing: duplicate candidates */
	{
		zbx_jv_t	*dc = zbx_jv_set(run->summary, "duplicate_candidates", zbx_jv_obj());

		zbx_jv_set(dc, "count", zbx_jv_int(0));
		zbx_jv_set(dc, "pairs", zbx_jv_int(0));
		zbx_jv_set(dc, "new", zbx_jv_int(0));
	}
	if (0 != run->full_run)
	{
		if (SUCCEED != close_duplicates(run, &identified, &pairs_after, &pairs_new))
			goto out;
		if (0 != run->stopped)
		{
			ret = SUCCEED;
			goto out;
		}
	}

	/* closing: manual links contradicted, summary */
	{
		zbx_jv_t	*dc = zbx_jv_obj_at(run->summary, "duplicate_candidates");

		zbx_jv_set(dc, "pairs", zbx_jv_int(pairs_after));
		zbx_jv_set(dc, "new", zbx_jv_int(pairs_new));
	}
	if (0 > (rc = zbx_topology_links_count_contradicted_manual(run)))
		goto out;
	zbx_jv_set(run->summary, "manual_links_contradicted", zbx_jv_int(rc));

	processed = zbx_jv_get_int(run->summary, "reporters_processed", 0);
	skipped_map = zbx_jv_get(run->summary, "reporters_skipped");
	for (int i = 0; i < zbx_jv_len(skipped_map); i++)
		skipped += zbx_jv_as_int(zbx_jv_val_at(skipped_map, i), 0);
	run->close_skipped = (int)skipped;
	run->close_ok = 0 < processed || 0 == skipped ? 1 : 0;

	/* closing: topo_run_input (a failure is a warning only) */
	if (0 != run->close_ok && 0 != phase_2_done)
	{
		CLOSE_TICK(run);
		if (SUCCEED != close_run_input(run, model) && 0 == run->stopped)
			zabbix_log(LOG_LEVEL_WARNING, "topology: the hashes of the snapshots were not written to"
					" topo_run_input");
		if (0 != run->stopped)
		{
			ret = SUCCEED;
			goto out;
		}
	}

	/* closing: run summary */
	close_attention(run);
	close_stats(run);
	ret = SUCCEED;
out:
	for (int i = 0; i < identified.values_num; i++)
	{
		zbx_free(((close_identified_t *)identified.values[i])->mgmt_ip);
		zbx_free(identified.values[i]);
	}
	zbx_vector_ptr_destroy(&identified);
	zbx_hashset_destroy(&seen);

	return ret;
}
