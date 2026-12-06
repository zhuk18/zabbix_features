/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software; you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

#include "zbxcommon.h"
#include "topology_dbq.h"
#include "zbxdb.h"
#include "zbxhash.h"
#include "zbxstr.h"

#include "topology_jv.h"
#include "topology_model.h"
#include "topology_normalize.h"

#include <string.h>

static int topology_model_tick(zbx_topology_model_tick_f tick, void *tick_data);

static zbx_hash_t topology_model_node_hash(const void *data)
{
	const zbx_topology_model_node_t	*node = (const zbx_topology_model_node_t *)data;

	return ZBX_DEFAULT_UINT64_HASH_FUNC(&node->id);
}

static int topology_model_node_compare(const void *d1, const void *d2)
{
	const zbx_topology_model_node_t	*a = (const zbx_topology_model_node_t *)d1;
	const zbx_topology_model_node_t	*b = (const zbx_topology_model_node_t *)d2;

	return ZBX_DEFAULT_UINT64_COMPARE_FUNC(&a->id, &b->id);
}

static zbx_hash_t topology_model_key_hash(const void *data)
{
	const zbx_topology_model_key_t	*key = (const zbx_topology_model_key_t *)data;

	return ZBX_DEFAULT_STRING_HASH_FUNC(key->key);
}

static int topology_model_key_compare(const void *d1, const void *d2)
{
	const zbx_topology_model_key_t	*a = (const zbx_topology_model_key_t *)d1;
	const zbx_topology_model_key_t	*b = (const zbx_topology_model_key_t *)d2;

	return strcmp(a->key, b->key);
}

static void topology_model_node_free(void *data)
{
	zbx_topology_model_node_t	*node = (zbx_topology_model_node_t *)data;

	zbx_free(node->type);
	zbx_free(node->attrs);
	zbx_free(node->represented_by_matched_by);
}

static void topology_model_key_record_free(void *data)
{
	zbx_topology_model_key_record_t	*record = (zbx_topology_model_key_record_t *)data;

	zbx_free(record->kind);
	zbx_free(record);
}

static void topology_model_key_free(void *data)
{
	zbx_topology_model_key_t	*key = (zbx_topology_model_key_t *)data;

	zbx_free(key->key);
	zbx_vector_uint64_destroy(&key->devices);
	zbx_vector_ptr_clear_ext(&key->records, topology_model_key_record_free);
	zbx_vector_ptr_destroy(&key->records);
}

static void topology_model_decision_free(void *data)
{
	zbx_topology_model_decision_t	*decision = (zbx_topology_model_decision_t *)data;

	zbx_free(decision->kind);
	zbx_free(decision->key_a);
	zbx_free(decision->key_b);
	zbx_free(decision->keys_b);
	zbx_free(decision);
}

static void topology_model_snapshot_free(void *data)
{
	zbx_topology_model_snapshot_t	*snapshot = (zbx_topology_model_snapshot_t *)data;

	zbx_free(snapshot->rows_hash);
	zbx_free(snapshot->rows_json);
	zbx_vector_str_clear_ext(&snapshot->rows, zbx_str_free);
	zbx_vector_str_destroy(&snapshot->rows);
	zbx_free(snapshot->item_name);
	zbx_free(snapshot);
}

/* The rows of a snapshot as PHP loadReporters reads them: *valid = 0 when the JSON text is no array (PHP skips such a
 * snapshot: it still counts in snapshots_total, but it is no snapshot of a reporter). A row that is no object or has an
 * identity that cannot be normalized is skipped and counted (rows_identity_invalid); the flag chassis_invalid of a row is
 * counted (rows_chassis_invalid) and removed from the row. */
static int topology_model_snapshot_parse_rows(zbx_topology_model_snapshot_t *snapshot,
		zbx_topology_model_tick_f tick, void *tick_data, int *valid)
{
	struct zbx_json_parse	rows_jp;
	const char		*p = NULL;

	*valid = 1;
	zbx_vector_str_create(&snapshot->rows);
	if (SUCCEED != zbx_json_open(snapshot->rows_json, &rows_jp) ||
			(ZBX_JSON_TYPE_ARRAY != zbx_json_valuetype(rows_jp.start) &&
			ZBX_JSON_TYPE_OBJECT != zbx_json_valuetype(rows_jp.start)))
	{
		*valid = 0;
		return SUCCEED;
	}
	if (ZBX_JSON_TYPE_ARRAY != zbx_json_valuetype(rows_jp.start))
		return SUCCEED;

	while (NULL != (p = zbx_json_next(&rows_jp, p)))
	{
		struct zbx_json_parse	row_jp;
		char			*raw, *normalized, *problem = NULL;
		size_t			len;

		if (1 != topology_model_tick(tick, tick_data))
			return FAIL;
		snapshot->rows_total++;
		if (ZBX_JSON_TYPE_OBJECT != zbx_json_valuetype(p) || SUCCEED != zbx_json_brackets_open(p, &row_jp))
		{
			snapshot->rows_identity_invalid++;
			continue;
		}
		len = (size_t)(row_jp.end - row_jp.start + 1);
		raw = (char *)zbx_malloc(NULL, len + 1);
		memcpy(raw, row_jp.start, len);
		raw[len] = '\0';
		normalized = zbx_topology_normalize_row_json(raw, &problem);
		zbx_free(raw);
		zbx_free(problem);
		if (NULL == normalized)
		{
			snapshot->rows_identity_invalid++;
			continue;
		}
		if (NULL != strstr(normalized, "\"chassis_invalid\""))
		{
			zbx_jv_t	*row = zbx_jv_parse(normalized);

			if (NULL != row && zbx_jv_has(row, "chassis_invalid"))
			{
				zbx_jv_del(row, "chassis_invalid");
				zbx_free(normalized);
				normalized = zbx_jv_dump(row);
				snapshot->rows_chassis_invalid++;
			}
			zbx_jv_free(row);
		}
		zbx_vector_str_append(&snapshot->rows, normalized);
	}
	return SUCCEED;
}

static void topology_model_reporter_free(void *data)
{
	zbx_topology_model_reporter_t	*reporter = (zbx_topology_model_reporter_t *)data;

	zbx_free(reporter->unit);
	zbx_free(reporter->host);
	zbx_free(reporter->name);
	zbx_free(reporter->failed_step);
	zbx_vector_ptr_clear_ext(&reporter->snapshots, topology_model_snapshot_free);
	zbx_vector_ptr_destroy(&reporter->snapshots);
	zbx_free(reporter);
}

void zbx_topology_model_clear(zbx_topology_model_t *model)
{
	zbx_hashset_iter_t		iter;
	zbx_topology_model_node_t	*node;
	zbx_topology_model_key_t	*key;

	if (0 == model->initialized)
		return;

	zbx_hashset_iter_reset(&model->nodes_by_id, &iter);
	while (NULL != (node = (zbx_topology_model_node_t *)zbx_hashset_iter_next(&iter)))
		topology_model_node_free(node);
	zbx_hashset_destroy(&model->nodes_by_id);
	{
		zbx_topology_model_device_ports_t	*entry;

		zbx_hashset_iter_reset(&model->ports_by_device, &iter);
		while (NULL != (entry = (zbx_topology_model_device_ports_t *)zbx_hashset_iter_next(&iter)))
			zbx_vector_uint64_destroy(&entry->ports);
		zbx_hashset_destroy(&model->ports_by_device);
	}
	zbx_hashset_iter_reset(&model->keys_by_natural_key, &iter);
	while (NULL != (key = (zbx_topology_model_key_t *)zbx_hashset_iter_next(&iter)))
		topology_model_key_free(key);
	zbx_hashset_destroy(&model->keys_by_natural_key);
	zbx_vector_ptr_clear_ext(&model->decisions, topology_model_decision_free);
	zbx_vector_ptr_destroy(&model->decisions);
	zbx_vector_ptr_clear_ext(&model->reporters, topology_model_reporter_free);
	zbx_vector_ptr_destroy(&model->reporters);
	memset(model, 0, sizeof(*model));
}

const zbx_topology_model_node_t *zbx_topology_model_node(const zbx_topology_model_t *model, zbx_uint64_t id)
{
	zbx_topology_model_node_t	key;

	memset(&key, 0, sizeof(key));
	key.id = id;
	return (const zbx_topology_model_node_t *)zbx_hashset_search(&model->nodes_by_id, &key);
}

const zbx_topology_model_key_t *zbx_topology_model_key(const zbx_topology_model_t *model, const char *key)
{
	zbx_topology_model_key_t	search;

	search.key = (char *)key;
	return (const zbx_topology_model_key_t *)zbx_hashset_search(&model->keys_by_natural_key, &search);
}

zbx_topology_model_node_t *zbx_topology_model_host_node(const zbx_topology_model_t *model, zbx_uint64_t hostid)
{
	zbx_hashset_iter_t		iter;
	zbx_topology_model_node_t	*node;

	zbx_hashset_iter_reset((zbx_hashset_t *)&model->nodes_by_id, &iter);
	while (NULL != (node = (zbx_topology_model_node_t *)zbx_hashset_iter_next(&iter)))
	{
		if (0 != node->has_host_ref && hostid == node->host_ref && 0 == strcmp(node->type, "host"))
			return node;
	}
	return NULL;
}

static zbx_hash_t	topology_model_device_ports_hash(const void *data)
{
	return ZBX_DEFAULT_UINT64_HASH_FUNC(&((const zbx_topology_model_device_ports_t *)data)->device_id);
}

static int	topology_model_device_ports_compare(const void *d1, const void *d2)
{
	ZBX_RETURN_IF_NOT_EQUAL(((const zbx_topology_model_device_ports_t *)d1)->device_id,
			((const zbx_topology_model_device_ports_t *)d2)->device_id);
	return 0;
}

static void	topology_model_index_port(zbx_topology_model_t *model, const zbx_topology_model_node_t *node)
{
	zbx_topology_model_device_ports_t	search, *entry;

	if (0 != strcmp(node->type, "port") || 0 == node->has_device_id)
		return;
	search.device_id = node->device_id;
	if (NULL == (entry = (zbx_topology_model_device_ports_t *)zbx_hashset_search(&model->ports_by_device, &search)))
	{
		entry = (zbx_topology_model_device_ports_t *)zbx_hashset_insert(&model->ports_by_device, &search,
				sizeof(search));
		zbx_vector_uint64_create(&entry->ports);
	}
	zbx_vector_uint64_append(&entry->ports, node->id);
}

const zbx_vector_uint64_t	*zbx_topology_model_device_ports(const zbx_topology_model_t *model, zbx_uint64_t device_id)
{
	zbx_topology_model_device_ports_t	search, *entry;

	search.device_id = device_id;
	entry = (zbx_topology_model_device_ports_t *)zbx_hashset_search((zbx_hashset_t *)&model->ports_by_device, &search);
	return NULL != entry ? &entry->ports : NULL;
}

zbx_topology_model_node_t *zbx_topology_model_add_node(zbx_topology_model_t *model, zbx_uint64_t id,
		const char *type, const char *attrs, zbx_uint64_t host_ref, zbx_uint64_t device_id,
		zbx_uint64_t represented_by_node_id, const char *matched_by)
{
	zbx_topology_model_node_t	input, *node;

	memset(&input, 0, sizeof(input));
	input.id = id;
	input.type = zbx_strdup(NULL, type);
	input.attrs = zbx_strdup(NULL, attrs);
	if (0 != host_ref)
	{
		input.host_ref = host_ref;
		input.has_host_ref = 1;
	}
	if (0 != device_id)
	{
		input.device_id = device_id;
		input.has_device_id = 1;
	}
	if (0 != represented_by_node_id)
	{
		input.represented_by_node_id = represented_by_node_id;
		input.has_represented_by = 1;
	}
	input.represented_by_matched_by = NULL != matched_by ? zbx_strdup(NULL, matched_by) : NULL;
	if (NULL != (node = (zbx_topology_model_node_t *)zbx_hashset_search(&model->nodes_by_id, &input)))
	{
		zbx_free(input.type);
		zbx_free(input.attrs);
		zbx_free(input.represented_by_matched_by);
		return node;
	}
	node = (zbx_topology_model_node_t *)zbx_hashset_insert(&model->nodes_by_id, &input, sizeof(input));
	topology_model_index_port(model, node);
	return node;
}

void zbx_topology_model_add_key(zbx_topology_model_t *model, zbx_uint64_t device_id,
		const char *key_value, const char *kind, int replaced)
{
	zbx_topology_model_key_t	search, *key;
	zbx_topology_model_key_record_t	*record;

	memset(&search, 0, sizeof(search));
	search.key = (char *)key_value;
	if (NULL == (key = (zbx_topology_model_key_t *)zbx_hashset_search(&model->keys_by_natural_key, &search)))
	{
		key = (zbx_topology_model_key_t *)zbx_hashset_insert(&model->keys_by_natural_key, &search, sizeof(*key));
		key->key = zbx_strdup(NULL, key_value);
		zbx_vector_uint64_create(&key->devices);
		zbx_vector_ptr_create(&key->records);
	}
	for (int i = 0; i < key->records.values_num; i++)
	{
		const zbx_topology_model_key_record_t	*existing =
				(const zbx_topology_model_key_record_t *)key->records.values[i];

		if (device_id == existing->device_id && replaced == existing->replaced)
			return;
	}
	zbx_vector_uint64_append(&key->devices, device_id);
	record = (zbx_topology_model_key_record_t *)zbx_malloc(NULL, sizeof(*record));
	record->device_id = device_id;
	record->kind = zbx_strdup(NULL, kind);
	record->replaced = replaced;
	zbx_vector_ptr_append(&key->records, record);
}

static int topology_model_tick(zbx_topology_model_tick_f tick, void *tick_data)
{
	return NULL == tick ? 1 : tick(tick_data);
}

static int topology_model_count(zbx_dbconn_t *db, zbx_topology_model_tick_f tick, void *tick_data,
		const char *table, zbx_uint64_t *count)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	int		ret;

	if (1 != (ret = topology_model_tick(tick, tick_data)))
		return ret;
	result = zbx_dbconn_select(db, "select count(*) from %s", table);
	if (NULL == result)
		return FAIL;
	if (NULL == (row = zbx_db_fetch(result)))
	{
		zbx_db_free_result(result);
		return FAIL;
	}
	*count = 0;
	ZBX_STR2UINT64(*count, row[0]);
	zbx_db_free_result(result);
	zabbix_log(LOG_LEVEL_DEBUG, "topology model rows: table:%s count:" ZBX_FS_UI64, table, *count);
	return 1;
}

/* Kept as one point for the later topology-12 memory limit. */
static int topology_model_memory_check(const zbx_topology_model_t *model)
{
	ZBX_UNUSED(model);
	return SUCCEED;
}

int zbx_topology_model_load(zbx_dbconn_t *db, zbx_topology_model_tick_f tick, void *tick_data,
		zbx_topology_model_t *model)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	int		ret = FAIL;

	memset(model, 0, sizeof(*model));
	zbx_hashset_create(&model->nodes_by_id, 0, topology_model_node_hash, topology_model_node_compare);
	zbx_hashset_create(&model->ports_by_device, 0, topology_model_device_ports_hash,
			topology_model_device_ports_compare);
	zbx_hashset_create(&model->keys_by_natural_key, 0, topology_model_key_hash, topology_model_key_compare);
	zbx_vector_ptr_create(&model->decisions);
	zbx_vector_ptr_create(&model->reporters);
	model->initialized = 1;

	if (1 != topology_model_count(db, tick, tick_data, "topo_lld_snapshot", &model->snapshots_count) ||
			1 != topology_model_count(db, tick, tick_data, "topo_nodes", &model->nodes_count) ||
			1 != topology_model_count(db, tick, tick_data, "topo_identity_keys", &model->keys_count) ||
			1 != topology_model_count(db, tick, tick_data, "topo_decision", &model->decisions_count) ||
			SUCCEED != topology_model_memory_check(model))
		goto out;

	if (1 != topology_model_tick(tick, tick_data))
		goto out;
	result = zbx_dbconn_select(db, "select count(*) from topo_lld_snapshot s join items i on i.itemid=s.itemid"
			" join hosts h on h.hostid=s.hostid where i.status=0 and h.status=0"
			" and i.topology_type<>s.topology_type");
	if (NULL == result)
		goto out;
	if (NULL != (row = zbx_db_fetch(result)))
		ZBX_STR2UINT64(model->load_type_mismatch, row[0]);
	zbx_db_free_result(result);

	if (1 != topology_model_tick(tick, tick_data))
		goto out;
	result = zbx_dbconn_select(db, "select s.itemid,s.hostid,s.unit,s.topology_type,s.clock,s.rows_hash,s.rows_json,i.name,i.type,"
			"h.host,h.name from topo_lld_snapshot s join items i on i.itemid=s.itemid"
			" join hosts h on h.hostid=s.hostid where i.status=0 and h.status=0"
			" and i.topology_type=s.topology_type order by s.hostid,s.unit,s.topology_type,s.itemid");
	if (NULL == result)
		goto out;
	{
		zbx_topology_model_reporter_t	*reporter = NULL;
		zbx_uint64_t			last_hostid = 0;
		const char				*last_unit = NULL;

		while (NULL != (row = zbx_db_fetch(result)))
		{
			zbx_uint64_t			hostid;
			const char			*unit = NULL != row[2] ? row[2] : "";
			zbx_topology_model_snapshot_t	*snapshot;
			int					state;

			if (1 != (state = topology_model_tick(tick, tick_data)))
			{
				zbx_db_free_result(result);
				ret = FAIL;
				goto out;
			}
			int					valid;

			ZBX_STR2UINT64(hostid, row[1]);
			snapshot = (zbx_topology_model_snapshot_t *)zbx_malloc(NULL, sizeof(*snapshot));
			memset(snapshot, 0, sizeof(*snapshot));
			ZBX_STR2UINT64(snapshot->itemid, row[0]);
			snapshot->topology_type = atoi(row[3]);
			snapshot->clock = atoi(row[4]);
			snapshot->rows_hash = zbx_strdup(NULL, row[5]);
			snapshot->rows_json = zbx_strdup(NULL, row[6]);
			snapshot->item_name = zbx_strdup(NULL, row[7]);
			snapshot->rule_type = atoi(row[8]);
			if (SUCCEED != topology_model_snapshot_parse_rows(snapshot, tick, tick_data, &valid))
			{
				topology_model_snapshot_free(snapshot);
				zbx_db_free_result(result);
				goto out;
			}
			model->load_snapshots++;
			model->load_snapshot_bytes += strlen(snapshot->rows_json);
			model->load_snapshot_rows += snapshot->rows_total;
			if (0 == valid)
			{
				/* PHP: "SKIP: snapshot ... holds invalid JSON": counted, no snapshot of a reporter */
				topology_model_snapshot_free(snapshot);
				continue;
			}
			if (NULL == reporter || hostid != last_hostid || 0 != strcmp(unit, last_unit))
			{
				reporter = (zbx_topology_model_reporter_t *)zbx_malloc(NULL, sizeof(*reporter));
				memset(reporter, 0, sizeof(*reporter));
				reporter->hostid = hostid;
				reporter->unit = zbx_strdup(NULL, unit);
				reporter->host = zbx_strdup(NULL, row[9]);
				reporter->name = zbx_strdup(NULL, row[10]);
				zbx_vector_ptr_create(&reporter->snapshots);
				zbx_vector_ptr_append(&model->reporters, reporter);
				last_hostid = hostid;
				last_unit = reporter->unit;
			}
			zbx_vector_ptr_append(&reporter->snapshots, snapshot);
		}
	}
	zbx_db_free_result(result);

	if (1 != topology_model_tick(tick, tick_data))
		goto out;
	result = zbx_dbconn_select(db, "select id,type,device_id,lag_id,represented_by_node_id,represented_by_matched_by,attrs,host_ref"
			" from topo_nodes order by id");
	if (NULL == result)
		goto out;
	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_topology_model_node_t	input, *node;
		int					state;

		if (1 != (state = topology_model_tick(tick, tick_data)))
		{
			zbx_db_free_result(result);
			ret = FAIL;
			goto out;
		}
		memset(&input, 0, sizeof(input));
		ZBX_STR2UINT64(input.id, row[0]);
		input.type = zbx_strdup(NULL, row[1]);
		input.attrs = zbx_strdup(NULL, row[6]);
		if (NULL != row[2])
		{
			ZBX_STR2UINT64(input.device_id, row[2]);
			input.has_device_id = 1;
		}
		if (NULL != row[3])
		{
			ZBX_STR2UINT64(input.lag_id, row[3]);
			input.has_lag_id = 1;
		}
		if (NULL != row[4])
		{
			ZBX_STR2UINT64(input.represented_by_node_id, row[4]);
			input.has_represented_by = 1;
		}
		if (NULL != row[5])
			input.represented_by_matched_by = zbx_strdup(NULL, row[5]);
		if (NULL != row[7])
		{
			ZBX_STR2UINT64(input.host_ref, row[7]);
			input.has_host_ref = 1;
		}
		if (NULL != (node = (zbx_topology_model_node_t *)zbx_hashset_search(&model->nodes_by_id, &input)))
		{
			zbx_free(input.type);
			zbx_free(input.attrs);
			zbx_free(input.represented_by_matched_by);
			continue;
		}
		node = (zbx_topology_model_node_t *)zbx_hashset_insert(&model->nodes_by_id, &input, sizeof(input));
		topology_model_index_port(model, node);
	}
	zbx_db_free_result(result);

	if (1 != topology_model_tick(tick, tick_data))
		goto out;
	result = zbx_dbconn_select(db, "select device_id,`key`,kind,replaced from topo_identity_keys order by device_id,`key`");
	if (NULL == result)
		goto out;
	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_topology_model_key_t	search, *key;
		zbx_uint64_t			device_id;
		int					state;

		if (1 != (state = topology_model_tick(tick, tick_data)))
		{
			zbx_db_free_result(result);
			ret = FAIL;
			goto out;
		}
		ZBX_STR2UINT64(device_id, row[0]);
		memset(&search, 0, sizeof(search));
		search.key = row[1];
		if (NULL == (key = (zbx_topology_model_key_t *)zbx_hashset_search(&model->keys_by_natural_key, &search)))
		{
			key = (zbx_topology_model_key_t *)zbx_hashset_insert(&model->keys_by_natural_key, &search,
					sizeof(*key));
			key->key = zbx_strdup(NULL, row[1]);
			zbx_vector_uint64_create(&key->devices);
			zbx_vector_ptr_create(&key->records);
		}
		zbx_vector_uint64_append(&key->devices, device_id);
		{
			zbx_topology_model_key_record_t	*record;
			record = (zbx_topology_model_key_record_t *)zbx_malloc(NULL, sizeof(*record));
			record->device_id = device_id;
			record->kind = zbx_strdup(NULL, row[2]);
			record->replaced = atoi(row[3]);
			zbx_vector_ptr_append(&key->records, record);
		}
	}
	zbx_db_free_result(result);

	if (1 != topology_model_tick(tick, tick_data))
		goto out;
	result = zbx_dbconn_select(db, "select decisionid,kind,key_a,key_b,hostid,proxyid,keys_b from topo_decision"
			" order by decisionid");
	if (NULL == result)
		goto out;
	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_topology_model_decision_t	*decision;
		int					state;

		if (1 != (state = topology_model_tick(tick, tick_data)))
		{
			zbx_db_free_result(result);
			ret = FAIL;
			goto out;
		}
		decision = (zbx_topology_model_decision_t *)zbx_malloc(NULL, sizeof(*decision));
		memset(decision, 0, sizeof(*decision));
		ZBX_STR2UINT64(decision->id, row[0]);
		decision->kind = zbx_strdup(NULL, row[1]);
		decision->key_a = zbx_strdup(NULL, row[2]);
		decision->key_b = NULL != row[3] ? zbx_strdup(NULL, row[3]) : NULL;
		if (NULL != row[4])
		{
			ZBX_STR2UINT64(decision->hostid, row[4]);
			decision->has_hostid = 1;
		}
		if (NULL != row[5])
		{
			ZBX_STR2UINT64(decision->proxyid, row[5]);
			decision->has_proxyid = 1;
		}
		decision->keys_b = NULL != row[6] ? zbx_strdup(NULL, row[6]) : NULL;
		zbx_vector_ptr_append(&model->decisions, decision);
	}
	zbx_db_free_result(result);
	ret = SUCCEED;
out:
	if (SUCCEED != ret)
		zbx_topology_model_clear(model);
	return ret;
}
