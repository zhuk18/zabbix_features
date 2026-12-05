/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software; you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

#include "zbxcommon.h"
#include "zbxdb.h"
#include "zbxjson.h"
#include "zbxnum.h"
#include "zbxstr.h"

#include "topology_normalize.h"
#include "topology_self.h"

#include <string.h>

#define TOPOLOGY_TYPE_DEVICE	5

static char *topology_self_row_string(const char *row, const char *name)
{
	struct zbx_json_parse	jp;
	char			*value = NULL;
	size_t			value_alloc = 0;

	if (SUCCEED == zbx_json_open(row, &jp) && SUCCEED == zbx_json_value_by_name_dyn(&jp, name, &value,
			&value_alloc, NULL))
		return value;

	zbx_free(value);
	return NULL;
}

static void topology_self_add_unique(zbx_vector_str_t *values, const char *value)
{
	if (NULL == value || '\0' == *value)
		return;
	for (int i = 0; i < values->values_num; i++)
	{
		if (0 == strcmp(values->values[i], value))
			return;
	}
	zbx_vector_str_append(values, zbx_strdup(NULL, value));
}

static char *topology_self_chassis_key(const char *value, const char *type, const char *segment)
{
	char	*mac = NULL, *key = NULL;

	if (NULL == value || '\0' == *value)
		return NULL;
	if (NULL == type || '\0' == *type || 0 == strcmp(type, "macAddress"))
	{
		if (NULL != (mac = zbx_topology_normalize_mac(value, 0)))
		{
			if (0 == zbx_topology_normalize_is_placeholder_mac(mac))
				key = zbx_dsprintf(NULL, "chassis:mac:%s", mac);
			zbx_free(mac);
			return key;
		}
	}
	if (0 == strcmp(type, "networkAddress") || 0 == strcmp(type, "local") ||
			0 == strcmp(type, "chassisComponent"))
		key = zbx_dsprintf(NULL, "chassis:%s:%s:%s", type, segment, value);

	if (NULL != key && 300 < strlen(key))
		key[300] = '\0';
	return key;
}

static zbx_uint64_t topology_self_host_node(zbx_dbconn_t *db, zbx_topology_model_t *model,
		zbx_uint64_t hostid, int now)
{
	zbx_topology_model_node_t	*node;
	zbx_uint64_t			id;
	int				ret;

	if (NULL != (node = zbx_topology_model_host_node(model, hostid)))
		return node->id;

	id = zbx_dbconn_get_maxid_num(db, "topo_nodes", 1);
	ret = zbx_dbconn_execute(db, "insert into topo_nodes (id,type,host_ref,attrs,created_at,updated_at)"
			" values (" ZBX_FS_UI64 ",'host'," ZBX_FS_UI64 ",'{}',%d,%d)", id, hostid, now, now);
	if (ZBX_DB_OK > ret)
		return 0;
	(void)zbx_topology_model_add_node(model, id, "host", "{}", hostid, 0, 0, NULL);
	return id;
}

static zbx_uint64_t topology_self_existing_device(zbx_topology_model_t *model, zbx_uint64_t host_nodeid,
		const char *key)
{
	zbx_topology_model_node_t	*node;
	const zbx_topology_model_key_t	*model_key;
	zbx_uint64_t			candidate = 0;

	{
		zbx_hashset_iter_t	iter;

		zbx_hashset_iter_reset(&model->nodes_by_id, &iter);
		while (NULL != (node = (zbx_topology_model_node_t *)zbx_hashset_iter_next(&iter)))
		{
			if (0 != strcmp(node->type, "device"))
				continue;
			if (0 != node->has_represented_by && host_nodeid == node->represented_by_node_id)
				return node->id;
		}
	}
	if (NULL == key || NULL == (model_key = zbx_topology_model_key(model, key)) || 1 != model_key->devices.values_num)
		return 0;
	candidate = model_key->devices.values[0];
	if (NULL == (node = (zbx_topology_model_node_t *)zbx_topology_model_node(model, candidate)) ||
			0 != node->has_represented_by)
		return 0;
	return candidate;
}

static int topology_self_register_key(zbx_dbconn_t *db, zbx_topology_model_t *model, zbx_uint64_t device_id,
		const char *key, const char *kind, int seen)
{
	const zbx_topology_model_key_t *holders;
	const zbx_topology_model_node_t *node;
	zbx_hashset_iter_t iter;
	zbx_topology_model_key_t *model_key;
	int has_chassis = 0;
	char *escaped;

	if (NULL == key || '\0' == *key)
		return SUCCEED;
	holders = zbx_topology_model_key(model, key);
	if (NULL != holders)
	{
		for (int i = 0; i < holders->records.values_num; i++)
		{
			const zbx_topology_model_key_record_t *record =
					(const zbx_topology_model_key_record_t *)holders->records.values[i];
			if (device_id == record->device_id)
				return SUCCEED;
		}
		/* A single chassis-less, unrepresented CDP claimant is a candidate; keep the key there. */
		if (0 == strcmp(kind, "cdp") && 1 == holders->devices.values_num &&
				NULL != (node = zbx_topology_model_node(model, holders->devices.values[0])) &&
				0 == node->has_represented_by)
			return SUCCEED;
	}
	if (0 == strcmp(kind, "chassis"))
	{
		zbx_hashset_iter_reset(&model->keys_by_natural_key, &iter);
		while (NULL != (model_key = (zbx_topology_model_key_t *)zbx_hashset_iter_next(&iter)))
		{
			for (int i = 0; i < model_key->records.values_num; i++)
			{
				const zbx_topology_model_key_record_t *record =
						(const zbx_topology_model_key_record_t *)model_key->records.values[i];
				if (device_id == record->device_id && 0 == record->replaced && 0 == strcmp(record->kind, "chassis"))
				{
					has_chassis = 1;
					break;
				}
			}
			if (0 != has_chassis)
				break;
		}
		if (0 != has_chassis)
			return SUCCEED;
	}
	escaped = zbx_dbconn_dyn_escape_string(db, key);
	if (ZBX_DB_OK > zbx_dbconn_execute(db, "insert into topo_identity_keys (device_id,`key`,kind,first_seen,replaced)"
			" values (" ZBX_FS_UI64 ",'%s','%s',%d,0)", device_id, escaped, kind, seen))
	{
		zbx_free(escaped);
		return FAIL;
	}
	zbx_free(escaped);
	zbx_topology_model_add_key(model, device_id, key, kind, 0);
	return SUCCEED;
}

static int topology_self_remove_old_cdp_keys(zbx_dbconn_t *db, zbx_topology_model_t *model,
		zbx_uint64_t device_id, const char *keep_key)
{
	zbx_vector_str_t old_keys;
	zbx_hashset_iter_t iter;
	zbx_topology_model_key_t *model_key;
	zbx_vector_str_create(&old_keys);
	zbx_hashset_iter_reset(&model->keys_by_natural_key, &iter);
	while (NULL != (model_key = (zbx_topology_model_key_t *)zbx_hashset_iter_next(&iter)))
	{
		if (NULL != keep_key && 0 == strcmp(model_key->key, keep_key))
			continue;
		for (int i = 0; i < model_key->records.values_num; i++)
		{
			zbx_topology_model_key_record_t *record =
					(zbx_topology_model_key_record_t *)model_key->records.values[i];
			if (device_id == record->device_id && 0 == strcmp(record->kind, "cdp") && 0 == record->replaced)
			{
				topology_self_add_unique(&old_keys, model_key->key);
				break;
			}
		}
	}
	for (int i = 0; i < old_keys.values_num; i++)
	{
		const char *key_text = old_keys.values[i];
		char *escaped = zbx_dbconn_dyn_escape_string(db, key_text);
		if (ZBX_DB_OK > zbx_dbconn_execute(db, "delete from topo_identity_keys where device_id=" ZBX_FS_UI64
				" and `key`='%s' and kind='cdp' and replaced=0", device_id, escaped))
		{
			zbx_free(escaped);
			zbx_vector_str_clear_ext(&old_keys, zbx_str_free);
			zbx_vector_str_destroy(&old_keys);
			return FAIL;
		}
		zbx_free(escaped);
		{
			zbx_topology_model_key_t search, *entry;
			memset(&search, 0, sizeof(search));
			search.key = (char *)key_text;
			if (NULL != (entry = (zbx_topology_model_key_t *)zbx_hashset_search(&model->keys_by_natural_key, &search)))
			{
				for (int j = 0; j < entry->records.values_num; j++)
				{
					zbx_topology_model_key_record_t *record =
							(zbx_topology_model_key_record_t *)entry->records.values[j];
					if (device_id == record->device_id && 0 == strcmp(record->kind, "cdp") && 0 == record->replaced)
					{
						zbx_free(record->kind);
						zbx_free(record);
						zbx_vector_ptr_remove(&entry->records, j);
						break;
					}
				}
				for (int j = 0; j < entry->devices.values_num; j++)
				{
					if (device_id == entry->devices.values[j])
					{
						zbx_vector_uint64_remove(&entry->devices, j);
						break;
					}
				}
				if (0 == entry->records.values_num)
				{
					zbx_vector_uint64_destroy(&entry->devices);
					zbx_vector_ptr_destroy(&entry->records);
					zbx_free(entry->key);
					zbx_hashset_remove_direct(&model->keys_by_natural_key, entry);
				}
			}
		}
	}
	zbx_vector_str_clear_ext(&old_keys, zbx_str_free);
	zbx_vector_str_destroy(&old_keys);
	return SUCCEED;
}

static char *topology_self_chassis_value_from_key(const char *key)
{
	const char *type_end, *segment;
	if (NULL == key || 0 != strncmp(key, "chassis:", 8))
		return NULL;
	if (0 == strncmp(key, "chassis:mac:", 12))
		return zbx_strdup(NULL, key + 12);
	type_end = strchr(key + 8, ':');
	if (NULL == type_end)
		return NULL;
	segment = type_end + 1;
	if (0 == strncmp(segment, "server:", 7))
		return zbx_strdup(NULL, segment + 7);
	if (0 == strncmp(segment, "pg:", 3) || 0 == strncmp(segment, "proxy:", 6))
	{
		const char *id_end = strchr(segment + (0 == strncmp(segment, "pg:", 3) ? 3 : 6), ':');
		return NULL == id_end ? NULL : zbx_strdup(NULL, id_end + 1);
	}
	return NULL;
}

static int topology_self_apply_chassis_decisions(zbx_dbconn_t *db, zbx_topology_model_t *model,
		zbx_uint64_t device_id, const char *current_key, int now)
{
	const zbx_topology_model_node_t *node = zbx_topology_model_node(model, device_id);
	if (NULL == node)
		return FAIL;
	for (int i = 0; i < model->decisions.values_num; i++)
	{
		const zbx_topology_model_decision_t *decision =
				(const zbx_topology_model_decision_t *)model->decisions.values[i];
		const zbx_topology_model_key_t *new_holders, *old_holders;
		char *old_chassis, *escaped_key, *escaped_value;
		int same_primary = 0;
		zbx_topology_model_node_t *cached = (zbx_topology_model_node_t *)node;
		zbx_db_result_t result;
		zbx_db_row_t row;
		if (0 != strcmp(decision->kind, "accept_chassis") || NULL == decision->key_a || NULL == decision->key_b ||
				NULL == current_key || 0 != strcmp(decision->key_b, current_key))
			continue;
		new_holders = zbx_topology_model_key(model, decision->key_b);
		if (NULL == new_holders || 1 != new_holders->devices.values_num || device_id != new_holders->devices.values[0])
			continue;
		old_holders = zbx_topology_model_key(model, decision->key_a);
		if (NULL != old_holders)
		{
			for (int j = 0; j < old_holders->devices.values_num; j++)
			{
				if (device_id != old_holders->devices.values[j])
					goto next_decision;
			}
		}
		old_chassis = topology_self_chassis_value_from_key(decision->key_a);
		if (NULL == old_chassis)
			continue;
		{
			struct zbx_json_parse jp;
			char chassis[512];
			if (SUCCEED == zbx_json_open(cached->attrs, &jp) && SUCCEED == zbx_json_value_by_name(&jp,
					"chassis_id", chassis, sizeof(chassis), NULL) && 0 == strcmp(chassis, old_chassis))
				same_primary = 1;
		}
		escaped_key = zbx_dbconn_dyn_escape_string(db, decision->key_a);
		escaped_value = zbx_dbconn_dyn_escape_string(db, old_chassis);
		if (0 == same_primary && ZBX_DB_OK > zbx_dbconn_execute(db, "update topo_nodes set attrs=JSON_SET(attrs,'$.replaced_chassis',"
				"JSON_ARRAY_APPEND(COALESCE(JSON_EXTRACT(attrs,'$.replaced_chassis'),JSON_ARRAY()),'$','%s')),updated_at=%d"
				" where id=" ZBX_FS_UI64 " and not JSON_CONTAINS(COALESCE(JSON_EXTRACT(attrs,'$.replaced_chassis'),JSON_ARRAY()),"
				"JSON_QUOTE('%s'))", escaped_value, now, device_id, escaped_value))
		{
			zbx_free(escaped_key); zbx_free(escaped_value); zbx_free(old_chassis);
			return FAIL;
		}
		if (NULL != old_holders)
		{
			if (ZBX_DB_OK > zbx_dbconn_execute(db, "update topo_identity_keys set replaced=1 where device_id=" ZBX_FS_UI64
					" and `key`='%s' and kind='chassis'", device_id, escaped_key))
			{
				zbx_free(escaped_key); zbx_free(escaped_value); zbx_free(old_chassis);
				return FAIL;
			}
			for (int j = 0; j < old_holders->records.values_num; j++)
			{
				zbx_topology_model_key_record_t *record =
						(zbx_topology_model_key_record_t *)old_holders->records.values[j];
				if (device_id == record->device_id && 0 == strcmp(record->kind, "chassis"))
					record->replaced = 1;
			}
		}
		else
		{
			if (ZBX_DB_OK > zbx_dbconn_execute(db, "insert into topo_identity_keys (device_id,`key`,kind,first_seen,replaced)"
					" values (" ZBX_FS_UI64 ",'%s','chassis',%d,1)", device_id, escaped_key, now))
			{
				zbx_free(escaped_key); zbx_free(escaped_value); zbx_free(old_chassis);
				return FAIL;
			}
			zbx_topology_model_add_key(model, device_id, decision->key_a, "chassis", 1);
		}
		zbx_free(escaped_key); zbx_free(escaped_value); zbx_free(old_chassis);
		if (0 == same_primary)
		{
			result = zbx_dbconn_select(db, "select attrs from topo_nodes where id=" ZBX_FS_UI64, device_id);
			if (NULL == result || NULL == (row = zbx_db_fetch(result)))
			{
				if (NULL != result) zbx_db_free_result(result);
				return FAIL;
			}
			zbx_free(cached->attrs);
			cached->attrs = zbx_strdup(NULL, row[0]);
			zbx_db_free_result(result);
		}
next_decision:
		;
	}
	return SUCCEED;
}

static int topology_self_update_node(zbx_dbconn_t *db, zbx_topology_model_t *model, zbx_uint64_t device_id,
		zbx_uint64_t host_nodeid, const char *chassis, const char *mgmt_ip, const char *sysname,
		const char *sys_cap, int now)
{
	zbx_topology_model_node_t	*node = (zbx_topology_model_node_t *)zbx_topology_model_node(model, device_id);
	char				*chassis_esc = NULL, *ip_esc = NULL, *name_esc = NULL, *cap_esc = NULL;
	char				*json;
	zbx_db_result_t		result;
	zbx_db_row_t			row;
	int				ret = FAIL;
	struct zbx_json_parse	jp;
	char			stored_chassis[512], *set_expr;

	if (NULL == node)
		return FAIL;
	if (0 == node->has_represented_by)
	{
		if (ZBX_DB_OK > zbx_dbconn_execute(db, "update topo_nodes set represented_by_node_id=" ZBX_FS_UI64
				",represented_by_matched_by='reporter_self',represented_by_at=%d where id=" ZBX_FS_UI64,
				host_nodeid, now, device_id))
			return FAIL;
		node->represented_by_node_id = host_nodeid;
		node->has_represented_by = 1;
		zbx_free(node->represented_by_matched_by);
		node->represented_by_matched_by = zbx_strdup(NULL, "reporter_self");
	}
	/* A reporter's existing chassis is stable: a changed chassis is an RMA candidate. */
	if (SUCCEED == zbx_json_open(node->attrs, &jp) && SUCCEED == zbx_json_value_by_name(&jp,
			"chassis_id", stored_chassis, sizeof(stored_chassis), NULL) && '\0' != stored_chassis[0])
		chassis = NULL;
	chassis_esc = NULL != chassis ? zbx_dbconn_dyn_escape_string(db, chassis) : NULL;
	ip_esc = NULL != mgmt_ip ? zbx_dbconn_dyn_escape_string(db, mgmt_ip) : NULL;
	name_esc = NULL != sysname ? zbx_dbconn_dyn_escape_string(db, sysname) : NULL;
	cap_esc = NULL != sys_cap ? zbx_dbconn_dyn_escape_string(db, sys_cap) : NULL;
	set_expr = zbx_dsprintf(NULL, "JSON_SET(attrs%s%s%s%s%s%s%s%s%s%s%s%s)",
			NULL != chassis_esc ? ", '$.chassis_id', '" : "",
			NULL != chassis_esc ? chassis_esc : "",
			NULL != chassis_esc ? "'" : "",
			NULL != mgmt_ip ? ", '$.mgmt_ip', '" : "",
			NULL != ip_esc ? ip_esc : "",
			NULL != ip_esc ? "'" : "",
			NULL != sysname ? ", '$.sysname', '" : "",
			NULL != name_esc ? name_esc : "",
			NULL != name_esc ? "'" : "",
			NULL != sys_cap ? ", '$.sys_cap', '" : "",
			NULL != cap_esc ? cap_esc : "",
			NULL != cap_esc ? "'" : "");
	/* updated_at moves only when attrs change (assignments run left to right, so it sees the old attrs) */
	ret = zbx_dbconn_execute(db, "update topo_nodes set updated_at=IF(%s=attrs,updated_at,%d),attrs=%s where id="
			ZBX_FS_UI64, set_expr, now, set_expr, device_id);
	zbx_free(set_expr);
	zbx_free(chassis_esc);
	zbx_free(ip_esc);
	zbx_free(name_esc);
	zbx_free(cap_esc);
	if (ZBX_DB_OK > ret)
		return FAIL;

	/* Keep this run's node cache coherent with the values written above. */
	result = zbx_dbconn_select(db, "select attrs from topo_nodes where id=" ZBX_FS_UI64, device_id);
	if (NULL == result || NULL == (row = zbx_db_fetch(result)))
	{
		if (NULL != result)
			zbx_db_free_result(result);
		return FAIL;
	}
	zbx_free(node->attrs);
	node->attrs = zbx_strdup(NULL, row[0]);
	zbx_db_free_result(result);
	return SUCCEED;
}

static int topology_self_tick(zbx_topology_self_tick_f tick, void *data)
{
	int state = NULL == tick ? 1 : tick(data);
	return 1 == state ? SUCCEED : (0 == state ? 1 : FAIL);
}

int zbx_topology_self_identity(zbx_dbconn_t *db, zbx_topology_model_t *model,
		zbx_topology_model_reporter_t *reporter, zbx_topology_self_tick_f tick, void *tick_data)
{
	zbx_topology_model_snapshot_t	*snapshot;
	zbx_db_result_t		result;
	zbx_db_row_t			row;
	zbx_uint64_t			host_nodeid, device_id;
	char				*chassis = NULL, *chassis_type = NULL, *sysname = NULL, *sys_cap = NULL;
	char				*mgmt_ip = NULL, *segment = NULL, *key = NULL, *cdp = NULL, *cdp_kind = NULL;
	char				*attrs, *chassis_esc, *lookup_key = NULL, *lookup_kind = NULL;
	int				now = (int)time(NULL), ret = FAIL;
	int				seen = 0, ambiguous = 0;
	zbx_vector_str_t		chassis_values, sysnames, capabilities, cdp_keys;
	zbx_vector_str_create(&chassis_values);
	zbx_vector_str_create(&sysnames);
	zbx_vector_str_create(&capabilities);
	zbx_vector_str_create(&cdp_keys);

	for (int i = 0; i < reporter->snapshots.values_num; i++)
	{
		snapshot = (zbx_topology_model_snapshot_t *)reporter->snapshots.values[i];
		if (snapshot->clock > seen)
			seen = snapshot->clock;
		if (TOPOLOGY_TYPE_DEVICE != snapshot->topology_type)
			continue;
		for (int j = 0; j < snapshot->rows.values_num; j++)
		{
			if (SUCCEED != (ret = topology_self_tick(tick, tick_data)))
				goto out;
			char *value = topology_self_row_string(snapshot->rows.values[j], "loc_chassis");
			char *type = topology_self_row_string(snapshot->rows.values[j], "loc_chassis_type");
			if (NULL != value && '\0' != *value)
			{
				char *test_key = topology_self_chassis_key(value, type, "server");
				if (NULL != test_key)
				{
				char *entry = zbx_dsprintf(NULL, "%s\037%s", ZBX_NULL2EMPTY_STR(type), value);
				topology_self_add_unique(&chassis_values, entry);
				zbx_free(entry);
				}
				zbx_free(test_key);
			}
			zbx_free(value);
			zbx_free(type);
			value = topology_self_row_string(snapshot->rows.values[j], "loc_sysname");
			topology_self_add_unique(&sysnames, value);
			zbx_free(value);
			value = topology_self_row_string(snapshot->rows.values[j], "loc_sys_cap");
			topology_self_add_unique(&capabilities, value);
			zbx_free(value);
			value = topology_self_row_string(snapshot->rows.values[j], "loc_cdp_device_id");
			if (NULL != value && '\0' != *value)
			{
				char *kind = NULL, *normalized = zbx_topology_normalize_cdp_device_id(value, &kind);
				char *row_chassis = topology_self_row_string(snapshot->rows.values[j], "loc_chassis");
				char *row_type = topology_self_row_string(snapshot->rows.values[j], "loc_chassis_type");
				char *row_key = topology_self_chassis_key(row_chassis, row_type, "server");
				if (NULL != normalized && NULL != kind && 0 == strcmp(kind, "key"))
					topology_self_add_unique(&cdp_keys, normalized);
				/* CDP MAC identity supplies chassis only when this row has no usable loc_chassis. */
				if (NULL != normalized && NULL != kind && 0 == strcmp(kind, "mac") && NULL == row_key)
				{
					char *entry = zbx_dsprintf(NULL, "macAddress\037%s", normalized);
					topology_self_add_unique(&chassis_values, entry);
					zbx_free(entry);
				}
				zbx_free(row_chassis); zbx_free(row_type); zbx_free(row_key);
				zbx_free(normalized);
				zbx_free(kind);
			}
			zbx_free(value);
		}
	}
	if (0 == chassis_values.values_num)
	{
		/* The DEVICE rule wins; other usable snapshots supply chassis only when it gave none. */
		for (int i = 0; i < reporter->snapshots.values_num; i++)
		{
			snapshot = (zbx_topology_model_snapshot_t *)reporter->snapshots.values[i];
			for (int j = 0; j < snapshot->rows.values_num; j++)
			{
				if (SUCCEED != (ret = topology_self_tick(tick, tick_data)))
					goto out;
				char *value = topology_self_row_string(snapshot->rows.values[j], "loc_chassis");
				char *type = topology_self_row_string(snapshot->rows.values[j], "loc_chassis_type");
				char *test_key = topology_self_chassis_key(value, type, "server");
				if (NULL != test_key)
				{
					char *entry = zbx_dsprintf(NULL, "%s\037%s", ZBX_NULL2EMPTY_STR(type), value);
					topology_self_add_unique(&chassis_values, entry);
					zbx_free(entry);
				}
				zbx_free(test_key); zbx_free(value); zbx_free(type);
			}
		}
	}
	if (1 < chassis_values.values_num)
		ambiguous = 1;
	else if (1 == chassis_values.values_num)
	{
		char *sep = strchr(chassis_values.values[0], '\037');
		if (NULL != sep)
		{
			*sep = '\0';
			chassis_type = '\0' == chassis_values.values[0][0] ? NULL : zbx_strdup(NULL, chassis_values.values[0]);
			chassis = zbx_strdup(NULL, sep + 1);
			*sep = '\037';
		}
	}
	if (1 == sysnames.values_num)
		sysname = zbx_strdup(NULL, sysnames.values[0]);
	if (1 == capabilities.values_num)
		sys_cap = zbx_strdup(NULL, capabilities.values[0]);
	if (1 == cdp_keys.values_num)
	{
		cdp = zbx_strdup(NULL, cdp_keys.values[0]);
		cdp_kind = zbx_strdup(NULL, "key");
	}
	if (0 == seen)
		seen = now;

	result = zbx_dbconn_select(db, "select monitored_by,proxyid,proxy_groupid from hosts where hostid=" ZBX_FS_UI64,
			reporter->hostid);
	if (NULL == result || NULL == (row = zbx_db_fetch(result)))
		goto out;
	if (0 == strcmp(row[0], "2") && NULL != row[2])
		segment = zbx_dsprintf(NULL, "pg:%s", row[2]);
	else if (0 == strcmp(row[0], "1") && NULL != row[1])
		segment = zbx_dsprintf(NULL, "proxy:%s", row[1]);
	else
		segment = zbx_strdup(NULL, "server");
	zbx_db_free_result(result);
	result = NULL;
	if (0 != ambiguous)
	{
		zabbix_log(LOG_LEVEL_DEBUG, "topology reporter identity is ambiguous: hostid:" ZBX_FS_UI64, reporter->hostid);
		ret = SUCCEED;
		goto out;
	}
	key = topology_self_chassis_key(chassis, chassis_type, segment);
	if (NULL == key && NULL != cdp && NULL != cdp_kind && 0 == strcmp(cdp_kind, "key"))
	{
		lookup_key = zbx_dsprintf(NULL, "cdp:%s:%s", segment, cdp);
		if (300 < strlen(lookup_key))
			lookup_key[300] = '\0';
		lookup_kind = zbx_strdup(NULL, "cdp");
	}
	else if (NULL != key)
	{
		lookup_key = zbx_strdup(NULL, key);
		lookup_kind = zbx_strdup(NULL, "chassis");
	}

	result = zbx_dbconn_select(db, "select ip from interface where hostid=" ZBX_FS_UI64
			" and type=2 and useip=1 and ip<>'' order by main desc,interfaceid limit 1", reporter->hostid);
	if (NULL != result && NULL != (row = zbx_db_fetch(result)) && NULL != row[0] && '\0' != *row[0])
		mgmt_ip = zbx_strdup(NULL, row[0]);
	zbx_db_free_result(result);
	result = NULL;
	if (NULL == key && NULL == lookup_key && NULL == mgmt_ip)
	{
		/* No usable identity: PHP skips this reporter instead of making an unidentifiable Device. */
		ret = SUCCEED;
		goto out;
	}

	host_nodeid = topology_self_host_node(db, model, reporter->hostid, now);
	if (0 == host_nodeid)
		goto out;
	device_id = topology_self_existing_device(model, host_nodeid, lookup_key);
	if (0 == device_id)
	{
		zbx_json_t json;
		device_id = zbx_dbconn_get_maxid_num(db, "topo_nodes", 1);
		zbx_json_init(&json, ZBX_JSON_STAT_BUF_LEN);
		if (NULL != chassis)
		{
			zbx_json_addstring(&json, "chassis_id", chassis, ZBX_JSON_TYPE_STRING);
			zbx_json_addraw(&json, "mac", "null");
		}
		else
		{
			zbx_json_addraw(&json, "chassis_id", "null");
			zbx_json_addraw(&json, "mac", "null");
		}
		if (NULL != mgmt_ip)
			zbx_json_addstring(&json, "mgmt_ip", mgmt_ip, ZBX_JSON_TYPE_STRING);
		else
			zbx_json_addraw(&json, "mgmt_ip", "null");
		zbx_json_addstring(&json, "sysname", NULL == sysname ? reporter->name : sysname, ZBX_JSON_TYPE_STRING);
		zbx_json_addstring(&json, "vendor", "unknown", ZBX_JSON_TYPE_STRING);
		if (NULL != sys_cap)
			zbx_json_addstring(&json, "sys_cap", sys_cap, ZBX_JSON_TYPE_STRING);
		zbx_json_adduint64(&json, "last_seen", (zbx_uint64_t)seen);
		zbx_json_close(&json);
		attrs = zbx_strdup(NULL, json.buffer);
		zbx_json_free(&json);
		chassis_esc = zbx_dbconn_dyn_escape_string(db, attrs);
		if (ZBX_DB_OK > zbx_dbconn_execute(db, "insert into topo_nodes (id,type,represented_by_node_id,"
				"represented_by_matched_by,represented_by_at,attrs,created_at,updated_at) values (" ZBX_FS_UI64
				",'device'," ZBX_FS_UI64 ",'reporter_self',%d,'%s',%d,%d)", device_id, host_nodeid, now,
				chassis_esc, now, now))
		{
			zbx_free(chassis_esc);
			zbx_free(attrs);
			goto out;
		}
		(void)zbx_topology_model_add_node(model, device_id, "device", attrs, 0, 0, host_nodeid, "reporter_self");
		zbx_free(chassis_esc);
		zbx_free(attrs);
		if (NULL != lookup_key)
		{
			chassis_esc = zbx_dbconn_dyn_escape_string(db, lookup_key);
			if (ZBX_DB_OK > zbx_dbconn_execute(db, "insert into topo_identity_keys (device_id,`key`,kind,first_seen,replaced)"
					" values (" ZBX_FS_UI64 ",'%s','%s',%d,0)", device_id, chassis_esc, lookup_kind, seen))
			{
				zbx_free(chassis_esc);
				goto out;
			}
			zbx_free(chassis_esc);
			zbx_topology_model_add_key(model, device_id, lookup_key, lookup_kind, 0);
		}
	}
	else if (SUCCEED != topology_self_update_node(db, model, device_id, host_nodeid, chassis, mgmt_ip,
			sysname, sys_cap, now))
		goto out;
	if (NULL != lookup_key && 0 == strcmp(lookup_kind, "chassis") &&
			SUCCEED != topology_self_register_key(db, model, device_id, lookup_key, "chassis", seen))
		goto out;
	if (NULL != cdp && NULL != cdp_kind && 0 == strcmp(cdp_kind, "key"))
	{
		char *own_cdp_key = zbx_dsprintf(NULL, "cdp:%s:%s", segment, cdp);
		if (300 < strlen(own_cdp_key))
			own_cdp_key[300] = '\0';
		if (SUCCEED != topology_self_remove_old_cdp_keys(db, model, device_id, own_cdp_key) ||
				SUCCEED != topology_self_register_key(db, model, device_id, own_cdp_key, "cdp", seen))
		{
			zbx_free(own_cdp_key);
			goto out;
		}
		zbx_free(own_cdp_key);
	}
	if (NULL != key && SUCCEED != topology_self_apply_chassis_decisions(db, model, device_id, key, now))
		goto out;

	reporter->device_id = device_id;
	reporter->has_device_id = 1;
	ret = SUCCEED;
out:
	if (NULL != result)
		zbx_db_free_result(result);
	zbx_free(chassis);
	zbx_free(chassis_type);
	zbx_free(sysname);
	zbx_free(sys_cap);
	zbx_free(mgmt_ip);
	zbx_free(segment);
	zbx_free(key);
	zbx_free(cdp);
	zbx_free(cdp_kind);
	zbx_free(lookup_key);
	zbx_free(lookup_kind);
	zbx_vector_str_clear_ext(&chassis_values, zbx_str_free);
	zbx_vector_str_destroy(&chassis_values);
	zbx_vector_str_clear_ext(&sysnames, zbx_str_free);
	zbx_vector_str_destroy(&sysnames);
	zbx_vector_str_clear_ext(&capabilities, zbx_str_free);
	zbx_vector_str_destroy(&capabilities);
	zbx_vector_str_clear_ext(&cdp_keys, zbx_str_free);
	zbx_vector_str_destroy(&cdp_keys);
	return ret;
}
