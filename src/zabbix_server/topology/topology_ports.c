/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software; you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

/*
 * server/011: pass A, step 2: PORTS, LAG and LEARNED_MACS of one reporter.
 * PHP: database/topology/discovery/ingest/IngestSelf.php reporterTables, followNames, portSnapshots.
 * SQL on run->db through the helpers of topology_store.c and topology_farport.c.
 */

#include "zbxcommon.h"
#include "topology_dbq.h"
#include "zbxdb.h"
#include "zbxnum.h"
#include "zbxstr.h"
#include "zbxalgo.h"

#include "topology_self.h"

#include <string.h>
#include <ctype.h>

#define TOPOLOGY_SECTION_PORT		1
#define TOPOLOGY_SECTION_LEARNED_MACS	3
#define TOPOLOGY_SECTION_LAG		4

/* ---------------------------------------------------------------------------------------------------------- */
/* a map with text keys: key => text value (sval) and a list of numbers (vals)                                  */

typedef struct
{
	char			*key;
	char			*sval;
	zbx_vector_uint64_t	vals;
}
smap_t;

static zbx_hash_t	smap_hash(const void *data)
{
	return ZBX_DEFAULT_STRING_HASH_FUNC(((const smap_t *)data)->key);
}

static int	smap_compare(const void *d1, const void *d2)
{
	return strcmp(((const smap_t *)d1)->key, ((const smap_t *)d2)->key);
}

static void	smap_create(zbx_hashset_t *map)
{
	zbx_hashset_create(map, 0, smap_hash, smap_compare);
}

static void	smap_destroy(zbx_hashset_t *map)
{
	zbx_hashset_iter_t	iter;
	smap_t			*entry;

	zbx_hashset_iter_reset(map, &iter);
	while (NULL != (entry = (smap_t *)zbx_hashset_iter_next(&iter)))
	{
		zbx_free(entry->key);
		zbx_free(entry->sval);
		zbx_vector_uint64_destroy(&entry->vals);
	}
	zbx_hashset_destroy(map);
}

static smap_t	*smap_get(zbx_hashset_t *map, const char *key)
{
	smap_t	search;

	search.key = (char *)key;
	return (smap_t *)zbx_hashset_search(map, &search);
}

static smap_t	*smap_entry(zbx_hashset_t *map, const char *key)
{
	smap_t	*entry, search;

	if (NULL != (entry = smap_get(map, key)))
		return entry;

	memset(&search, 0, sizeof(search));
	search.key = zbx_strdup(NULL, key);
	entry = (smap_t *)zbx_hashset_insert(map, &search, sizeof(search));
	zbx_vector_uint64_create(&entry->vals);

	return entry;
}

static void	smap_set_text(smap_t *entry, const char *value)
{
	zbx_free(entry->sval);
	entry->sval = zbx_strdup(NULL, value);
}

static void	idx_text(char *buffer, size_t size, zbx_int64_t index)
{
	zbx_snprintf(buffer, size, ZBX_FS_I64, index);
}

/* ---------------------------------------------------------------------------------------------------------- */
/* row fields as PHP reads them                                                                                  */

/* (int) $row[$key]: PHP int is 64 bit (an ifIndex above 2^31 stays as it is) */
static zbx_int64_t	row_int(const zbx_jv_t *row, const char *key)
{
	const zbx_jv_t	*value = zbx_jv_get(row, key);

	if (NULL == value)
		return 0;

	switch (zbx_jv_type(value))
	{
		case ZBX_JV_INT:
		case ZBX_JV_BOOL:
		case ZBX_JV_DBL:
			return zbx_jv_as_int(value, 0);
		case ZBX_JV_STR:
			return (zbx_int64_t)strtoll(zbx_jv_as_str(value, "0"), NULL, 10);
		default:
			return 0;
	}
}

/* isset($row[$key]): present and not null */
static int	row_isset(const zbx_jv_t *row, const char *key)
{
	const zbx_jv_t	*value = zbx_jv_get(row, key);

	return NULL != value && ZBX_JV_NULL != zbx_jv_type(value);
}

/* ($row[$key] ?? '') !== '' */
static int	row_nonempty(const zbx_jv_t *row, const char *key)
{
	const zbx_jv_t	*value = zbx_jv_get(row, key);

	if (NULL == value || ZBX_JV_NULL == zbx_jv_type(value))
		return 0;

	return ZBX_JV_STR != zbx_jv_type(value) || '\0' != *zbx_jv_as_str(value, "");
}

/* (string) $row[$key], '' when absent or null; allocated */
static char	*row_text(const zbx_jv_t *row, const char *key)
{
	const zbx_jv_t	*value = zbx_jv_get(row, key);
	char		buffer[64];

	if (NULL == value)
		return zbx_strdup(NULL, "");

	switch (zbx_jv_type(value))
	{
		case ZBX_JV_STR:
			return zbx_strdup(NULL, zbx_jv_as_str(value, ""));
		case ZBX_JV_INT:
			zbx_snprintf(buffer, sizeof(buffer), ZBX_FS_I64, zbx_jv_as_int(value, 0));
			return zbx_strdup(NULL, buffer);
		case ZBX_JV_BOOL:
			return zbx_strdup(NULL, 0 != zbx_jv_as_bool(value, 0) ? "1" : "");
		case ZBX_JV_DBL:
		{
			char	*text = zbx_jv_dump(value);

			return text;
		}
		default:
			return zbx_strdup(NULL, "");
	}
}

/* the port's display name: ifName, else ifDescr (allocated) */
static char	*row_port_name(const zbx_jv_t *row)
{
	if (row_nonempty(row, "name"))
		return row_text(row, "name");

	return row_text(row, "descr");
}

/* PHP !empty($attrs['pseudo']) */
static int	attrs_pseudo(const zbx_jv_t *attrs)
{
	const zbx_jv_t	*value = zbx_jv_get(attrs, "pseudo");

	if (NULL == value)
		return 0;

	switch (zbx_jv_type(value))
	{
		case ZBX_JV_BOOL:
			return zbx_jv_as_bool(value, 0);
		case ZBX_JV_INT:
			return 0 != zbx_jv_as_int(value, 0);
		case ZBX_JV_STR:
			return '\0' != *zbx_jv_as_str(value, "") && 0 != strcmp(zbx_jv_as_str(value, ""), "0");
		case ZBX_JV_ARR:
		case ZBX_JV_OBJ:
			return 0 != zbx_jv_len(value);
		default:
			return 0;
	}
}

static int	port_tick(zbx_topology_run_t *run, zbx_topology_self_tick_f tick, void *data)
{
	int	state = NULL == tick ? 1 : tick(data);

	ZBX_UNUSED(run);

	return 1 == state ? SUCCEED : (0 == state ? 1 : FAIL);
}

/* ---------------------------------------------------------------------------------------------------------- */
/* the PORTS snapshots of a reporter, rows parsed                                                                */

typedef struct
{
	zbx_vector_ptr_t	rows;	/* zbx_jv_t * */
}
port_snapshot_t;

static void	port_snapshot_free(void *data)
{
	port_snapshot_t	*snapshot = (port_snapshot_t *)data;

	zbx_vector_ptr_clear_ext(&snapshot->rows, (zbx_clean_func_t)zbx_jv_free);
	zbx_vector_ptr_destroy(&snapshot->rows);
	zbx_free(snapshot);
}

static void	rows_parse(const zbx_topology_model_snapshot_t *source, int section, zbx_vector_ptr_t *rows)
{
	for (int i = 0; i < source->rows.values_num; i++)
	{
		zbx_jv_t	*row;

		if ((zbx_uint64_t)section != source->row_sections.values[i])
			continue;

		row = zbx_jv_parse(source->rows.values[i]);

		if (NULL == row || ZBX_JV_OBJ != zbx_jv_type(row))
		{
			zbx_jv_free(row);
			continue;
		}
		zbx_vector_ptr_append(rows, row);
	}
}

/* IngestSelf::portSnapshots: 1 when the PORTS snapshots of the host disagree (the Ports do not change), else 0 */
static int	port_snapshots_disagree(const zbx_vector_ptr_t *snapshots)
{
	zbx_hashset_t	*by_name, *by_index;
	int		disagree = 0, n = snapshots->values_num;

	if (n < 2)
		return 0;

	by_name = (zbx_hashset_t *)zbx_calloc(NULL, (size_t)n, sizeof(zbx_hashset_t));
	by_index = (zbx_hashset_t *)zbx_calloc(NULL, (size_t)n, sizeof(zbx_hashset_t));

	for (int k = 0; k < n; k++)
	{
		const port_snapshot_t	*snapshot = (const port_snapshot_t *)snapshots->values[k];

		smap_create(&by_name[k]);
		smap_create(&by_index[k]);

		for (int r = 0; r < snapshot->rows.values_num; r++)
		{
			const zbx_jv_t	*row = (const zbx_jv_t *)snapshot->rows.values[r];
			char		*name = row_port_name(row), key[32];
			zbx_int64_t	index = row_int(row, "if_index");
			smap_t		*entry;

			if ('\0' != *name)
			{
				entry = smap_entry(&by_name[k], name);
				zbx_vector_uint64_clear(&entry->vals);
				zbx_vector_uint64_append(&entry->vals, (zbx_uint64_t)(zbx_int64_t)index);
			}
			idx_text(key, sizeof(key), index);
			entry = smap_entry(&by_index[k], key);
			smap_set_text(entry, name);
			zbx_free(name);
		}
	}

	for (int a = 0; a < n && 0 == disagree; a++)
	{
		for (int b = a + 1; b < n && 0 == disagree; b++)
		{
			zbx_hashset_iter_t	iter;
			smap_t			*entry, *other;

			zbx_hashset_iter_reset(&by_name[a], &iter);
			while (NULL != (entry = (smap_t *)zbx_hashset_iter_next(&iter)))
			{
				if (NULL != (other = smap_get(&by_name[b], entry->key)) &&
						other->vals.values[0] != entry->vals.values[0])
					disagree = 1;
			}

			zbx_hashset_iter_reset(&by_index[a], &iter);
			while (NULL != (entry = (smap_t *)zbx_hashset_iter_next(&iter)))
			{
				if (NULL != (other = smap_get(&by_index[b], entry->key)) && '\0' != *entry->sval &&
						'\0' != *other->sval && 0 != strcmp(other->sval, entry->sval))
					disagree = 1;
			}
		}
	}

	for (int k = 0; k < n; k++)
	{
		smap_destroy(&by_name[k]);
		smap_destroy(&by_index[k]);
	}
	zbx_free(by_name);
	zbx_free(by_index);

	return disagree;
}

/* ---------------------------------------------------------------------------------------------------------- */
/* IngestSelf::followNames                                                                                      */

typedef struct
{
	zbx_uint64_t	id;
	zbx_jv_t	*attrs;
}
port_attrs_t;

static void	port_attrs_free(void *data)
{
	port_attrs_t	*port = (port_attrs_t *)data;

	zbx_jv_free(port->attrs);
	zbx_free(port);
}

/* the real and pseudo Ports of a Device with their attrs, by id */
static int	device_ports_load(zbx_topology_run_t *run, zbx_uint64_t device_id, zbx_vector_ptr_t *ports)
{
	zbx_vector_uint64_t	ids;

	zbx_vector_uint64_create(&ids);
	if (SUCCEED != zbx_topology_store_ports_of(run, device_id, &ids))
	{
		zbx_vector_uint64_destroy(&ids);
		return FAIL;
	}

	for (int i = 0; i < ids.values_num; i++)
	{
		port_attrs_t	*port = (port_attrs_t *)zbx_malloc(NULL, sizeof(*port));

		port->id = ids.values[i];
		port->attrs = zbx_topology_store_node_attrs(run, port->id);
		zbx_vector_ptr_append(ports, port);
	}
	zbx_vector_uint64_destroy(&ids);

	return SUCCEED;
}

static int	follow_names(zbx_topology_run_t *run, zbx_uint64_t device_id, const zbx_vector_ptr_t *snapshots)
{
	zbx_hashset_t		row_name, rows_with_name, real_by_name, index_holder, taken;
	zbx_vector_ptr_t	ports, names;
	zbx_vector_uint64_t	order_index, move_ids, move_indexes;
	int			ret = FAIL;

	smap_create(&row_name);
	smap_create(&rows_with_name);
	smap_create(&real_by_name);
	smap_create(&index_holder);
	smap_create(&taken);
	zbx_vector_ptr_create(&ports);
	zbx_vector_ptr_create(&names);
	zbx_vector_uint64_create(&order_index);
	zbx_vector_uint64_create(&move_ids);
	zbx_vector_uint64_create(&move_indexes);

	/* if_index => the port name of the row (ifName, else ifDescr); rows of several rules join by if_index, the
	   first value wins */
	for (int s = 0; s < snapshots->values_num; s++)
	{
		const port_snapshot_t	*snapshot = (const port_snapshot_t *)snapshots->values[s];

		for (int r = 0; r < snapshot->rows.values_num; r++)
		{
			const zbx_jv_t	*row = (const zbx_jv_t *)snapshot->rows.values[r];
			char		*name = row_port_name(row), key[32];
			zbx_int64_t	index = row_int(row, "if_index");
			smap_t		*entry;

			idx_text(key, sizeof(key), index);
			if (NULL == (entry = smap_get(&row_name, key)))
			{
				entry = smap_entry(&row_name, key);
				smap_set_text(entry, name);
				zbx_vector_uint64_append(&order_index, (zbx_uint64_t)(zbx_int64_t)index);
			}
			else if ('\0' == *entry->sval)
				smap_set_text(entry, name);
			zbx_free(name);
		}
	}
	if (0 == order_index.values_num)
	{
		ret = SUCCEED;
		goto out;
	}

	for (int i = 0; i < order_index.values_num; i++)
	{
		char		key[32];
		const smap_t	*entry;

		idx_text(key, sizeof(key), (zbx_int64_t)order_index.values[i]);
		entry = smap_get(&row_name, key);
		if ('\0' != *entry->sval)
		{
			smap_t	*with = smap_get(&rows_with_name, entry->sval);

			if (NULL == with)
			{
				with = smap_entry(&rows_with_name, entry->sval);
				zbx_vector_ptr_append(&names, with->key);
			}
			zbx_vector_uint64_append(&with->vals, order_index.values[i]);
		}
	}

	if (SUCCEED != device_ports_load(run, device_id, &ports))
		goto out;

	for (int i = 0; i < ports.values_num; i++)
	{
		const port_attrs_t	*port = (const port_attrs_t *)ports.values[i];
		const char		*name = zbx_jv_get_str(port->attrs, "name", "");

		if (row_isset(port->attrs, "if_index"))
		{
			char	key[32];

			idx_text(key, sizeof(key), row_int(port->attrs, "if_index"));
			zbx_vector_uint64_append(&smap_entry(&index_holder, key)->vals, port->id);
		}
		if (0 == attrs_pseudo(port->attrs) && '\0' != *name)
			zbx_vector_uint64_append(&smap_entry(&real_by_name, name)->vals, port->id);
	}

	/* the moves: port id => the new if_index */
	for (int i = 0; i < names.values_num; i++)
	{
		const char		*name = (const char *)names.values[i];
		const smap_t		*indexes = smap_get(&rows_with_name, name), *real = smap_get(&real_by_name, name);
		const port_attrs_t	*port = NULL;
		zbx_uint64_t		id;
		zbx_int64_t		index;
		int			skip = 0;
		char			key[32];
		const smap_t		*holders;

		if (1 != indexes->vals.values_num || NULL == real || 1 != real->vals.values_num)
			continue;	/* the name is on several rows or on several stored Ports (or on none) */

		id = real->vals.values[0];
		index = (zbx_int64_t)indexes->vals.values[0];

		for (int p = 0; p < ports.values_num; p++)
		{
			if (((const port_attrs_t *)ports.values[p])->id == id)
			{
				port = (const port_attrs_t *)ports.values[p];
				break;
			}
		}
		if (NULL != port && row_isset(port->attrs, "if_index") && row_int(port->attrs, "if_index") == index)
			continue;

		idx_text(key, sizeof(key), index);
		if (NULL != (holders = smap_get(&index_holder, key)))
		{
			for (int h = 0; h < holders->vals.values_num && 0 == skip; h++)
			{
				for (int p = 0; p < ports.values_num; p++)
				{
					const port_attrs_t	*holder = (const port_attrs_t *)ports.values[p];

					if (holder->id == holders->vals.values[h] && 0 != attrs_pseudo(holder->attrs))
					{
						skip = 1;	/* a pseudo port holds the index: the row goes by if_index */
						break;
					}
				}
			}
		}
		if (0 != skip)
			continue;

		zbx_vector_uint64_append(&move_ids, id);
		zbx_vector_uint64_append(&move_indexes, (zbx_uint64_t)(zbx_int64_t)index);
	}

	if (0 == move_ids.values_num)
	{
		ret = SUCCEED;
		goto out;
	}

	for (int i = 0; i < move_ids.values_num; i++)	/* array_flip: the new index => the port id, the last wins */
	{
		char	key[32];
		smap_t	*entry;

		idx_text(key, sizeof(key), (zbx_int64_t)move_indexes.values[i]);
		entry = smap_entry(&taken, key);
		zbx_vector_uint64_clear(&entry->vals);
		zbx_vector_uint64_append(&entry->vals, move_ids.values[i]);
	}

	for (int i = 0; i < move_ids.values_num; i++)
	{
		const port_attrs_t	*port = NULL;
		zbx_jv_t		*attrs;

		for (int p = 0; p < ports.values_num; p++)
		{
			if (((const port_attrs_t *)ports.values[p])->id == move_ids.values[i])
			{
				port = (const port_attrs_t *)ports.values[p];
				break;
			}
		}
		attrs = zbx_jv_clone(port->attrs);
		zbx_jv_set(attrs, "if_index", zbx_jv_int((zbx_int64_t)move_indexes.values[i]));
		if (SUCCEED != zbx_topology_store_write_attrs(run, port->id, attrs, port->attrs, NULL))
		{
			zbx_jv_free(attrs);
			goto out;
		}
		zbx_jv_free(attrs);
		zbx_jv_inc(run->summary, "ports_index_followed", 1);
	}

	for (int p = 0; p < ports.values_num; p++)
	{
		const port_attrs_t	*port = (const port_attrs_t *)ports.values[p];
		char			key[32];
		zbx_jv_t		*attrs;
		int			moved = 0;

		for (int i = 0; i < move_ids.values_num; i++)
		{
			if (move_ids.values[i] == port->id)
				moved = 1;
		}
		if (0 != moved || 0 == row_isset(port->attrs, "if_index") || 0 != attrs_pseudo(port->attrs))
			continue;

		idx_text(key, sizeof(key), row_int(port->attrs, "if_index"));
		if (NULL == smap_get(&taken, key))
			continue;

		/* the Port is gone (its name is not in the snapshot, or the name is not unique): it stays, without an
		   index */
		attrs = zbx_jv_clone(port->attrs);
		zbx_jv_del(attrs, "if_index");
		if (SUCCEED != zbx_topology_store_write_attrs(run, port->id, attrs, port->attrs, NULL))
		{
			zbx_jv_free(attrs);
			goto out;
		}
		zbx_jv_free(attrs);
		zbx_jv_inc(run->summary, "ports_index_dropped", 1);
	}
	ret = SUCCEED;
out:
	zbx_vector_ptr_clear_ext(&ports, port_attrs_free);
	zbx_vector_ptr_destroy(&ports);
	zbx_vector_ptr_destroy(&names);
	zbx_vector_uint64_destroy(&order_index);
	zbx_vector_uint64_destroy(&move_ids);
	zbx_vector_uint64_destroy(&move_indexes);
	smap_destroy(&row_name);
	smap_destroy(&rows_with_name);
	smap_destroy(&real_by_name);
	smap_destroy(&index_holder);
	smap_destroy(&taken);

	return ret;
}

/* ---------------------------------------------------------------------------------------------------------- */
/* PORTS                                                                                                        */

typedef struct
{
	zbx_uint64_t	lag_id;
	zbx_uint64_t	count;
}
lag_count_t;

void	zbx_topology_ports_cache_clear(zbx_topology_run_t *run, int destroy)
{
	if (0 == run->lag_cached)
		return;

	zbx_hashset_clear(&run->lag_counts);
	zbx_hashset_clear(&run->lag_read);

	if (0 != destroy)
	{
		zbx_hashset_destroy(&run->lag_counts);
		zbx_hashset_destroy(&run->lag_read);
		run->lag_cached = 0;
	}
}

/* the number of Ports whose lag_id is this Port (IngestData::lagMembers): the members of an aggregate are Ports of its own Device, so the counts of a
 * Device are read by one statement; the LAG pass of the Device drops them, as it is the only writer of lag_id */
static int	lag_members(zbx_topology_run_t *run, zbx_uint64_t device_id, zbx_uint64_t port_id, zbx_uint64_t *count)
{
	const lag_count_t	*entry;

	if (0 == run->lag_cached)
	{
		zbx_hashset_create(&run->lag_counts, 256, ZBX_DEFAULT_UINT64_HASH_FUNC, ZBX_DEFAULT_UINT64_COMPARE_FUNC);
		zbx_hashset_create(&run->lag_read, 256, ZBX_DEFAULT_UINT64_HASH_FUNC, ZBX_DEFAULT_UINT64_COMPARE_FUNC);
		run->lag_cached = 1;
	}

	if (NULL == zbx_hashset_search(&run->lag_read, &device_id))
	{
		zbx_db_result_t	result;
		zbx_db_row_t	row;

		if (NULL == (result = zbx_dbconn_select(run->db, "select lag_id,count(*) from topo_nodes where device_id="
				ZBX_FS_UI64 " and lag_id is not null group by lag_id", device_id)))
		{
			return FAIL;
		}

		while (NULL != (row = zbx_db_fetch(result)))
		{
			lag_count_t	local;

			ZBX_STR2UINT64(local.lag_id, row[0]);
			ZBX_STR2UINT64(local.count, row[1]);
			zbx_hashset_insert(&run->lag_counts, &local, sizeof(local));
		}
		zbx_db_free_result(result);
		zbx_hashset_insert(&run->lag_read, &device_id, sizeof(device_id));
	}

	*count = NULL != (entry = (const lag_count_t *)zbx_hashset_search(&run->lag_counts, &port_id)) ? entry->count : 0;

	return SUCCEED;
}

static int	ports_rows(zbx_topology_run_t *run, zbx_uint64_t device_id, const zbx_vector_ptr_t *snapshots,
		zbx_topology_self_tick_f tick, void *tick_data)
{
	for (int s = 0; s < snapshots->values_num; s++)
	{
		const port_snapshot_t	*snapshot = (const port_snapshot_t *)snapshots->values[s];

		for (int r = 0; r < snapshot->rows.values_num; r++)
		{
			const zbx_jv_t	*row = (const zbx_jv_t *)snapshot->rows.values[r];
			zbx_jv_t	*overlay, *taken, *became;
			zbx_uint64_t	port_id, existing, members = 0;
			char		*name, *type_text;
			const char	*port_name;
			zbx_int64_t	if_index = row_int(row, "if_index");
			int		ret;

			if (SUCCEED != (ret = port_tick(run, tick, tick_data)))
				return ret;

			overlay = zbx_jv_obj();
			zbx_jv_set(overlay, "if_index", zbx_jv_int(if_index));
			zbx_jv_set(overlay, "pseudo", zbx_jv_bool(0));

			/* the port's display name: ifName, else ifDescr */
			name = row_port_name(row);
			if ('\0' != *name)
				zbx_jv_set(overlay, "name", zbx_jv_str(name));
			if (row_nonempty(row, "mac"))
				zbx_jv_set(overlay, "mac", zbx_jv_clone(zbx_jv_get(row, "mac")));
			if (row_nonempty(row, "speed"))
				zbx_jv_set(overlay, "speed", zbx_jv_clone(zbx_jv_get(row, "speed")));

			if (zbx_jv_has(row, "if_type") || '\0' != *name)
			{
				type_text = row_text(row, "if_type");
				zbx_jv_set(overlay, "if_type", zbx_jv_str(zbx_topology_farport_if_type(type_text, name)));
				zbx_free(type_text);
			}
			for (int k = 0; k < 2; k++)
			{
				const char	*key = 0 == k ? "admin_status" : "oper_status";

				if (zbx_jv_has(row, key))
				{
					type_text = row_text(row, key);
					zbx_jv_set(overlay, key, zbx_jv_str(zbx_topology_farport_status(type_text)));
					zbx_free(type_text);
				}
			}
			zbx_free(name);

			/* a port that is the target of a LAG membership stays typed "lag" */
			if (0 != (existing = zbx_topology_store_find_port(run, device_id, if_index)))
			{
				if (SUCCEED != lag_members(run, device_id, existing, &members))
				{
					zbx_jv_free(overlay);
					return FAIL;
				}
				if (0 < members)
					zbx_jv_del(overlay, "if_type");
			}

			port_id = zbx_topology_store_port(run, device_id, if_index, overlay, NULL);
			zbx_jv_free(overlay);
			if (0 == port_id)
				return FAIL;

			/* model 9.7 (2.92): a manual Port that a row takes is a reported port from now on; 6.6 (2.100): the
			   alias is stored as the row gives it, an empty or missing value clears it */
			taken = zbx_topology_store_node_attrs(run, port_id);
			became = zbx_jv_clone(taken);
			if (0 == strcmp(zbx_jv_get_str(taken, "source", ""), "manual") && zbx_jv_has(taken, "source"))
			{
				zbx_jv_set(became, "source", zbx_jv_str("reported"));
				zbx_jv_del(became, "interface_name");
			}
			if (row_nonempty(row, "alias"))
			{
				char	*alias = row_text(row, "alias");

				zbx_jv_set(became, "alias", zbx_jv_str(alias));
				zbx_free(alias);
			}
			else
				zbx_jv_del(became, "alias");

			if (0 == zbx_jv_equal(became, taken) &&
					SUCCEED != zbx_topology_store_write_attrs(run, port_id, became, taken, NULL))
			{
				zbx_jv_free(became);
				zbx_jv_free(taken);
				return FAIL;
			}
			zbx_jv_free(became);
			zbx_jv_free(taken);

			/* the name of the Port as stored now */
			taken = zbx_topology_store_node_attrs(run, port_id);
			port_name = zbx_jv_get_str(taken, "name", "");
			if ('\0' != *port_name &&
					SUCCEED != zbx_topology_farport_merge_pseudo_port(run, device_id, port_id, port_name))
			{
				zbx_jv_free(taken);
				return FAIL;
			}
			zbx_jv_free(taken);
		}
	}

	return SUCCEED;
}

/* ---------------------------------------------------------------------------------------------------------- */
/* LAG                                                                                                          */

static int	lag_rows(zbx_topology_run_t *run, zbx_uint64_t device_id, const zbx_topology_model_reporter_t *reporter,
		zbx_topology_self_tick_f tick, void *tick_data)
{
	zbx_vector_uint64_t	member_ids;
	char			*sql = NULL;
	size_t			sql_alloc = 0, sql_offset = 0;
	int			ret = FAIL;

	zbx_vector_uint64_create(&member_ids);

	for (int i = 0; i < reporter->snapshots.values_num; i++)
	{
		const zbx_topology_model_snapshot_t	*source =
				(const zbx_topology_model_snapshot_t *)reporter->snapshots.values[i];
		zbx_vector_ptr_t			rows;

		if (!ZBX_TOPOLOGY_HAS_SECTION(source, TOPOLOGY_SECTION_LAG))
			continue;

		zbx_vector_ptr_create(&rows);
		rows_parse(source, TOPOLOGY_SECTION_LAG, &rows);

		for (int r = 0; r < rows.values_num; r++)
		{
			const zbx_jv_t	*row = (const zbx_jv_t *)rows.values[r];
			zbx_int64_t	member_index = row_int(row, "if_index"), lag_index = row_int(row, "lag_if_index");
			zbx_uint64_t	lag_port_id, member_id;
			zbx_jv_t	*overlay;
			int		state;

			if (SUCCEED != (state = port_tick(run, tick, tick_data)))
			{
				ret = state;
				zbx_vector_ptr_clear_ext(&rows, (zbx_clean_func_t)zbx_jv_free);
				zbx_vector_ptr_destroy(&rows);
				goto out;
			}
			if (member_index == lag_index)
				continue;	/* attached to itself = not aggregated */

			/* the aggregate exists (typed "lag") before any member points at it */
			overlay = zbx_jv_obj();
			zbx_jv_set(overlay, "if_index", zbx_jv_int(lag_index));
			zbx_jv_set(overlay, "if_type", zbx_jv_str("lag"));
			zbx_jv_set(overlay, "pseudo", zbx_jv_bool(0));
			lag_port_id = zbx_topology_store_port(run, device_id, lag_index, overlay, NULL);
			zbx_jv_free(overlay);

			overlay = zbx_jv_obj();
			zbx_jv_set(overlay, "if_index", zbx_jv_int(member_index));
			zbx_jv_set(overlay, "pseudo", zbx_jv_bool(0));
			member_id = zbx_topology_store_port(run, device_id, member_index, overlay, NULL);
			zbx_jv_free(overlay);

			if (0 == lag_port_id || 0 == member_id || ZBX_DB_OK > zbx_dbconn_execute(run->db,
					"update topo_nodes set lag_id=" ZBX_FS_UI64 " where id=" ZBX_FS_UI64
					" and (lag_id is null or lag_id<>" ZBX_FS_UI64 ")", lag_port_id, member_id,
					lag_port_id))
			{
				zbx_vector_ptr_clear_ext(&rows, (zbx_clean_func_t)zbx_jv_free);
				zbx_vector_ptr_destroy(&rows);
				goto out;
			}
			zbx_vector_uint64_append(&member_ids, member_id);
		}
		zbx_vector_ptr_clear_ext(&rows, (zbx_clean_func_t)zbx_jv_free);
		zbx_vector_ptr_destroy(&rows);
	}

	/* silence overwrites: members of this Device that no longer appear in the snapshot leave the LAG */
	zbx_snprintf_alloc(&sql, &sql_alloc, &sql_offset, "update topo_nodes set lag_id=null where device_id="
			ZBX_FS_UI64 " and type='port' and lag_id is not null", device_id);
	if (0 != member_ids.values_num)
	{
		zbx_strcpy_alloc(&sql, &sql_alloc, &sql_offset, " and id not in (");
		for (int i = 0; i < member_ids.values_num; i++)
			zbx_snprintf_alloc(&sql, &sql_alloc, &sql_offset, "%s" ZBX_FS_UI64, 0 == i ? "" : ",",
					member_ids.values[i]);
		zbx_chrcpy_alloc(&sql, &sql_alloc, &sql_offset, ')');
	}
	if (ZBX_DB_OK > zbx_dbconn_execute(run->db, "%s", sql))
		goto out;

	ret = SUCCEED;
out:
	zbx_topology_ports_cache_clear(run, 0);
	zbx_free(sql);
	zbx_vector_uint64_destroy(&member_ids);

	return ret;
}

/* ---------------------------------------------------------------------------------------------------------- */
/* LEARNED_MACS                                                                                                 */

typedef struct
{
	zbx_int64_t		if_index;
	zbx_vector_str_t	macs;
	int			count;	/* -1 = PHP null */
}
learned_t;

static void	learned_free(void *data)
{
	learned_t	*entry = (learned_t *)data;

	zbx_vector_str_clear_ext(&entry->macs, zbx_str_free);
	zbx_vector_str_destroy(&entry->macs);
	zbx_free(entry);
}

static int	learned_rows(zbx_topology_run_t *run, zbx_uint64_t device_id,
		const zbx_topology_model_reporter_t *reporter, zbx_topology_self_tick_f tick, void *tick_data)
{
	zbx_vector_ptr_t	per_port, ports, order;
	zbx_hashset_t		by_index, seen_mac;
	int			ret = FAIL;

	zbx_vector_ptr_create(&per_port);
	zbx_vector_ptr_create(&ports);
	zbx_vector_ptr_create(&order);
	smap_create(&by_index);
	smap_create(&seen_mac);

	for (int i = 0; i < reporter->snapshots.values_num; i++)
	{
		const zbx_topology_model_snapshot_t	*source =
				(const zbx_topology_model_snapshot_t *)reporter->snapshots.values[i];
		zbx_vector_ptr_t			rows;

		if (!ZBX_TOPOLOGY_HAS_SECTION(source, TOPOLOGY_SECTION_LEARNED_MACS))
			continue;

		zbx_vector_ptr_create(&rows);
		rows_parse(source, TOPOLOGY_SECTION_LEARNED_MACS, &rows);

		for (int r = 0; r < rows.values_num; r++)
		{
			const zbx_jv_t	*row = (const zbx_jv_t *)rows.values[r];
			zbx_int64_t	index = row_int(row, "if_index");
			int		state;
			char		key[32];
			smap_t		*entry;
			learned_t	*learned;

			if (SUCCEED != (state = port_tick(run, tick, tick_data)))
			{
				ret = state;
				zbx_vector_ptr_clear_ext(&rows, (zbx_clean_func_t)zbx_jv_free);
				zbx_vector_ptr_destroy(&rows);
				goto out;
			}

			idx_text(key, sizeof(key), index);
			if (NULL == (entry = smap_get(&by_index, key)))
			{
				entry = smap_entry(&by_index, key);
				learned = (learned_t *)zbx_malloc(NULL, sizeof(*learned));
				learned->if_index = index;
				learned->count = -1;
				zbx_vector_str_create(&learned->macs);
				zbx_vector_ptr_append(&per_port, learned);
				zbx_vector_uint64_append(&entry->vals, (zbx_uint64_t)(per_port.values_num - 1));
			}
			learned = (learned_t *)per_port.values[entry->vals.values[0]];

			if (row_nonempty(row, "mac"))
			{
				char	*mac = row_text(row, "mac"), *seen_key;

				for (char *p = mac; '\0' != *p; p++)
					*p = (char)tolower((unsigned char)*p);

				seen_key = zbx_dsprintf(NULL, ZBX_FS_I64 "|%s", index, mac);
				if (NULL == smap_get(&seen_mac, seen_key))
				{
					(void)smap_entry(&seen_mac, seen_key);
					zbx_vector_str_append(&learned->macs, mac);
				}
				else
					zbx_free(mac);
				zbx_free(seen_key);
			}
			else if (row_isset(row, "port_mac_count"))
			{
				int	count = row_int(row, "port_mac_count");

				if (count < 0)
					count = 0;
				if (count > learned->count)
					learned->count = count;
			}
		}
		zbx_vector_ptr_clear_ext(&rows, (zbx_clean_func_t)zbx_jv_free);
		zbx_vector_ptr_destroy(&rows);
	}

	for (int i = 0; i < per_port.values_num; i++)
	{
		zbx_jv_t	*overlay = zbx_jv_obj();
		zbx_uint64_t	id;

		zbx_jv_set(overlay, "if_index", zbx_jv_int(((const learned_t *)per_port.values[i])->if_index));
		zbx_jv_set(overlay, "pseudo", zbx_jv_bool(0));
		id = zbx_topology_store_port(run, device_id, ((const learned_t *)per_port.values[i])->if_index, overlay,
				NULL);
		zbx_jv_free(overlay);
		if (0 == id)
			goto out;
	}

	if (SUCCEED != device_ports_load(run, device_id, &ports))
		goto out;

	for (int p = 0; p < ports.values_num; p++)
	{
		const port_attrs_t	*port = (const port_attrs_t *)ports.values[p];
		zbx_jv_t		*attrs = zbx_jv_clone(port->attrs), *list;
		const smap_t		*entry;
		const learned_t		*learned = NULL;
		char			key[32];
		zbx_int64_t		index = row_isset(port->attrs, "if_index") ? row_int(port->attrs, "if_index") : -1;
		int			state;

		if (SUCCEED != (state = port_tick(run, tick, tick_data)))
		{
			zbx_jv_free(attrs);
			ret = state;
			goto out;
		}

		idx_text(key, sizeof(key), index);
		if (NULL != (entry = smap_get(&by_index, key)))
			learned = (const learned_t *)per_port.values[entry->vals.values[0]];

		zbx_jv_del(attrs, "learned_mac_count");
		list = zbx_jv_arr();
		if (NULL == learned)
		{
			zbx_jv_set(attrs, "learned_macs", list);
		}
		else if (0 != learned->macs.values_num)
		{
			zbx_vector_str_t	sorted;

			zbx_vector_str_create(&sorted);
			zbx_vector_str_append_array(&sorted, learned->macs.values, learned->macs.values_num);
			zbx_vector_str_sort(&sorted, ZBX_DEFAULT_STR_COMPARE_FUNC);
			for (int m = 0; m < sorted.values_num; m++)
				zbx_jv_push(list, zbx_jv_str(sorted.values[m]));
			zbx_vector_str_destroy(&sorted);
			zbx_jv_set(attrs, "learned_macs", list);
		}
		else
		{
			zbx_jv_set(attrs, "learned_macs", list);
			zbx_jv_set(attrs, "learned_mac_count", 0 <= learned->count ? zbx_jv_int(learned->count) :
					zbx_jv_null());
		}

		if (SUCCEED != zbx_topology_store_write_attrs(run, port->id, attrs, port->attrs, NULL))
		{
			zbx_jv_free(attrs);
			goto out;
		}
		zbx_jv_free(attrs);
	}
	ret = SUCCEED;
out:
	zbx_vector_ptr_clear_ext(&per_port, learned_free);
	zbx_vector_ptr_destroy(&per_port);
	zbx_vector_ptr_clear_ext(&ports, port_attrs_free);
	zbx_vector_ptr_destroy(&ports);
	zbx_vector_ptr_destroy(&order);
	smap_destroy(&by_index);
	smap_destroy(&seen_mac);

	return ret;
}

/* ---------------------------------------------------------------------------------------------------------- */
/* IngestSelf::reporterTables                                                                                   */

int	zbx_topology_self_ports(zbx_topology_run_t *run, zbx_dbconn_t *db, zbx_topology_model_t *model,
		zbx_topology_model_reporter_t *reporter, zbx_topology_self_tick_f tick, void *tick_data)
{
	zbx_vector_ptr_t	port_snapshots;
	zbx_uint64_t		device_id;
	int			ret = FAIL, unchanged, have_lag = 0, have_macs = 0;

	ZBX_UNUSED(db);
	ZBX_UNUSED(model);

	/* the Device is kept by the identity step by hostid: the reporter of a reloaded model has none */
	if (SUCCEED != zbx_topology_self_device_of(reporter, &device_id))
		return SUCCEED;

	zbx_vector_ptr_create(&port_snapshots);

	for (int i = 0; i < reporter->snapshots.values_num; i++)
	{
		const zbx_topology_model_snapshot_t	*source =
				(const zbx_topology_model_snapshot_t *)reporter->snapshots.values[i];

		if (ZBX_TOPOLOGY_HAS_SECTION(source, TOPOLOGY_SECTION_PORT))
		{
			port_snapshot_t	*snapshot = (port_snapshot_t *)zbx_malloc(NULL, sizeof(*snapshot));

			zbx_vector_ptr_create(&snapshot->rows);
			rows_parse(source, TOPOLOGY_SECTION_PORT, &snapshot->rows);
			zbx_vector_ptr_append(&port_snapshots, snapshot);
		}

		if (ZBX_TOPOLOGY_HAS_SECTION(source, TOPOLOGY_SECTION_LAG))
			have_lag = 1;

		if (ZBX_TOPOLOGY_HAS_SECTION(source, TOPOLOGY_SECTION_LEARNED_MACS))
			have_macs = 1;
	}

	/* ---- PORTS (model 6.6 "Two PORTS rules of one host", 2.93: when they disagree the Ports do not change) ---- */
	if (0 != (unchanged = port_snapshots_disagree(&port_snapshots)))
	{
		zbx_jv_t	*disagree = zbx_jv_obj_at(run->summary, "hosts_ports_disagree"), *list;

		zbx_jv_inc(disagree, "count", 1);
		list = zbx_jv_arr_at(disagree, "list");
		if (200 > zbx_jv_len(list))
		{
			zbx_jv_t	*entry = zbx_jv_push(list, zbx_jv_obj());

			zbx_jv_set(entry, "hostid", zbx_jv_int((zbx_int64_t)reporter->hostid));
			zbx_jv_set(entry, "host", zbx_jv_str(reporter->host));
		}
	}
	else
	{
		if (SUCCEED != (ret = follow_names(run, device_id, &port_snapshots)))
			goto out;
		if (SUCCEED != (ret = ports_rows(run, device_id, &port_snapshots, tick, tick_data)))
			goto out;

		/* a Device with real ports keeps no pseudo-Port made from an advertisement */
		if (0 != port_snapshots.values_num &&
				SUCCEED != zbx_topology_farport_convert_leftover_pseudo_ports(run, device_id))
		{
			ret = FAIL;
			goto out;
		}
	}

	/* ---- LAG: only when the reporter has a LAG snapshot, otherwise no lag_id is ever touched ---- */
	if (0 != have_lag && SUCCEED != (ret = lag_rows(run, device_id, reporter, tick, tick_data)))
		goto out;

	/* ---- LEARNED_MACS: only when the reporter has such a snapshot ---- */
	if (0 != have_macs && SUCCEED != (ret = learned_rows(run, device_id, reporter, tick, tick_data)))
		goto out;

	ret = SUCCEED;
out:
	zbx_vector_ptr_clear_ext(&port_snapshots, port_snapshot_free);
	zbx_vector_ptr_destroy(&port_snapshots);

	return ret;
}
