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

static int topology_self_row_int(const char *row, const char *name, int *value)
{
	char	*text = topology_self_row_string(row, name);

	if (NULL == text || '\0' == *text)
	{
		zbx_free(text);
		return FAIL;
	}
	*value = atoi(text);
	zbx_free(text);
	return SUCCEED;
}

static int topology_ports_has_string(const zbx_vector_str_t *values, const char *value)
{
	for (int i = 0; i < values->values_num; i++)
	{
		if (0 == strcmp(values->values[i], value))
			return SUCCEED;
	}
	return FAIL;
}

static int topology_ports_has_uint64(const zbx_vector_uint64_t *values, zbx_uint64_t value)
{
	for (int i = 0; i < values->values_num; i++)
	{
		if (values->values[i] == value)
			return SUCCEED;
	}
	return FAIL;
}

static int topology_ports_tick(zbx_topology_self_tick_f tick, void *data)
{
	int state = NULL == tick ? 1 : tick(data);
	return 1 == state ? SUCCEED : (0 == state ? 1 : FAIL);
}

static const char *topology_self_if_type(const char *value, const char *name)
{
	int	if_type;
	char	*key;
	static const char *const virtual_types[] = {"24", "53", "131", "135", "136", "150", "166", NULL};

	if (NULL != value && (0 == strcmp(value, "physical") || 0 == strcmp(value, "lag") ||
			0 == strcmp(value, "mgmt") || 0 == strcmp(value, "virtual")))
		return value;
	if (NULL != value && SUCCEED == zbx_is_uint32(value, &if_type))
	{
		if (161 == if_type)
			return "lag";
		for (int i = 0; NULL != virtual_types[i]; i++)
		{
			if (0 == strcmp(value, virtual_types[i]))
				return "virtual";
		}
	}
	if (NULL != (key = zbx_topology_normalize_name_key(name)))
	{
		const char *const prefixes[] = {"mgmt", "management", "fxp0", "me0", "oob", NULL};
		for (int i = 0; NULL != prefixes[i]; i++)
		{
			if (0 == strncmp(key, prefixes[i], strlen(prefixes[i])))
			{
				zbx_free(key);
				return "mgmt";
			}
		}
		zbx_free(key);
	}
	return "physical";
}

static zbx_uint64_t topology_self_find_port(zbx_topology_model_t *model, zbx_uint64_t device_id, int if_index)
{
	const zbx_vector_uint64_t	*ports = zbx_topology_model_device_ports(model, device_id);

	if (NULL == ports)
		return 0;
	for (int i = 0; i < ports->values_num; i++)
	{
		const zbx_topology_model_node_t	*node = zbx_topology_model_node(model, ports->values[i]);
		struct zbx_json_parse		jp;
		char				value[32];
		int				stored_index;

		if (NULL == node || SUCCEED != zbx_json_open(node->attrs, &jp) || SUCCEED != zbx_json_value_by_name(&jp,
				"if_index", value, sizeof(value), NULL))
			continue;
		if (SUCCEED == zbx_is_uint32(value, &stored_index) && stored_index == if_index)
			return node->id;
	}
	return 0;
}

static int topology_self_port_snapshots_agree(zbx_topology_model_reporter_t *reporter)
{
	for (int a = 0; a < reporter->snapshots.values_num; a++)
	{
		zbx_topology_model_snapshot_t *one = (zbx_topology_model_snapshot_t *)reporter->snapshots.values[a];
		if (1 != one->topology_type)
			continue;
		for (int b = a + 1; b < reporter->snapshots.values_num; b++)
		{
			zbx_topology_model_snapshot_t *two = (zbx_topology_model_snapshot_t *)reporter->snapshots.values[b];
			if (1 != two->topology_type)
				continue;
			for (int i = 0; i < one->rows.values_num; i++)
			{
				int index_a;
				char *name_a = topology_self_row_string(one->rows.values[i], "name");
				char *descr_a = NULL;
				if (NULL == name_a || '\0' == *name_a)
				{
					zbx_free(name_a);
					descr_a = topology_self_row_string(one->rows.values[i], "descr");
					name_a = descr_a;
				}
				if (SUCCEED != topology_self_row_int(one->rows.values[i], "if_index", &index_a))
				{
					zbx_free(name_a);
					continue;
				}
				for (int j = 0; j < two->rows.values_num; j++)
				{
					int index_b;
					char *name_b = topology_self_row_string(two->rows.values[j], "name");
					if (NULL == name_b || '\0' == *name_b)
					{
						zbx_free(name_b);
						name_b = topology_self_row_string(two->rows.values[j], "descr");
					}
					if (SUCCEED == topology_self_row_int(two->rows.values[j], "if_index", &index_b) &&
							NULL != name_a && '\0' != *name_a && NULL != name_b && '\0' != *name_b &&
							((index_a == index_b && 0 != strcmp(name_a, name_b)) ||
								(index_a != index_b && 0 == strcmp(name_a, name_b))))
					{
						zbx_free(name_a);
						zbx_free(name_b);
						return FAIL;
					}
					zbx_free(name_b);
				}
				zbx_free(name_a);
			}
		}
	}
	return SUCCEED;
}

static int topology_self_port_write(zbx_dbconn_t *db, zbx_topology_model_t *model, zbx_uint64_t device_id,
		int if_index, const char *row, int apply_port_fields)
{
	zbx_uint64_t		port_id;
	zbx_topology_model_node_t	*node;
	char				*name = topology_self_row_string(row, "name");
	char				*descr = topology_self_row_string(row, "descr");
	char				*mac = topology_self_row_string(row, "mac");
	char				*speed = topology_self_row_string(row, "speed");
	char				*alias = topology_self_row_string(row, "alias");
	char				*type_value = topology_self_row_string(row, "if_type");
	char				*admin = topology_self_row_string(row, "admin_status");
	char				*oper = topology_self_row_string(row, "oper_status");
	char				*json, *sql = NULL, *expr, *escaped;
	size_t				sql_alloc = 0, sql_offset = 0;
	const char			*port_name;
	const char			*if_type;
	int				ret = FAIL, now = (int)time(NULL);
	zbx_json_t			attrs;

	port_name = NULL != name && '\0' != *name ? name : ZBX_NULL2EMPTY_STR(descr);
	if_type = topology_self_if_type(type_value, port_name);
	port_id = topology_self_find_port(model, device_id, if_index);
	if (0 == port_id)
	{
		port_id = zbx_dbconn_get_maxid_num(db, "topo_nodes", 1);
		zbx_json_init(&attrs, ZBX_JSON_STAT_BUF_LEN);
		zbx_json_adduint64(&attrs, "if_index", (zbx_uint64_t)if_index);
		zbx_json_addstring(&attrs, "name", port_name, ZBX_JSON_TYPE_STRING);
		zbx_json_addstring(&attrs, "if_type", if_type, ZBX_JSON_TYPE_STRING);
		if (NULL != mac && '\0' != *mac)
			zbx_json_addstring(&attrs, "mac", mac, ZBX_JSON_TYPE_STRING);
		else
			zbx_json_addraw(&attrs, "mac", "null");
		if (NULL != speed && '\0' != *speed)
			zbx_json_addstring(&attrs, "speed", speed, ZBX_JSON_TYPE_STRING);
		else
			zbx_json_addraw(&attrs, "speed", "null");
		zbx_json_addstring(&attrs, "admin_status", NULL == admin || 0 == strcmp(admin, "1") || 0 == strcmp(admin, "up") ? "up" : "down", ZBX_JSON_TYPE_STRING);
		zbx_json_addstring(&attrs, "oper_status", NULL == oper || 0 == strcmp(oper, "1") || 0 == strcmp(oper, "up") ? "up" : "down", ZBX_JSON_TYPE_STRING);
		if (0 != apply_port_fields && NULL != alias && '\0' != *alias)
			zbx_json_addstring(&attrs, "alias", alias, ZBX_JSON_TYPE_STRING);
		zbx_json_addarray(&attrs, "learned_macs");
		zbx_json_close(&attrs);
		zbx_json_addraw(&attrs, "pseudo", "false");
		zbx_json_close(&attrs);
		json = zbx_strdup(NULL, attrs.buffer);
		zbx_json_free(&attrs);
		escaped = zbx_dbconn_dyn_escape_string(db, json);
		ret = zbx_dbconn_execute(db, "insert into topo_nodes (id,type,device_id,attrs,created_at,updated_at) values ("
				ZBX_FS_UI64 ",'port'," ZBX_FS_UI64 ",'%s',%d,%d)", port_id, device_id, escaped, now, now);
		zbx_free(escaped);
		if (ZBX_DB_OK > ret)
		{
			zbx_free(json);
			goto out;
		}
		(void)zbx_topology_model_add_node(model, port_id, "port", json, 0, device_id, 0, NULL);
		zbx_free(json);
		ret = SUCCEED;
		goto out;
	}

	/* Overlay only values present in this PORTS row; learned-MAC and other attributes survive. */
	zbx_strcpy_alloc(&sql, &sql_alloc, &sql_offset, "JSON_SET(attrs");
#define TOPOLOGY_PORT_SET(path, value) \
	do { \
		if (NULL != (value) && '\0' != *(value)) \
		{ \
			escaped = zbx_dbconn_dyn_escape_string(db, (value)); \
			expr = zbx_dsprintf(NULL, ", '$.%s', '%s'", (path), escaped); \
			zbx_strcpy_alloc(&sql, &sql_alloc, &sql_offset, expr); \
			zbx_free(expr); \
			zbx_free(escaped); \
		} \
	} while (0)
	TOPOLOGY_PORT_SET("name", port_name);
	TOPOLOGY_PORT_SET("if_type", if_type);
	TOPOLOGY_PORT_SET("mac", mac);
	TOPOLOGY_PORT_SET("speed", speed);
	if (0 != apply_port_fields)
		TOPOLOGY_PORT_SET("alias", alias);
#undef TOPOLOGY_PORT_SET
	if (NULL != admin)
	{
		const char *status = 0 == strcmp(admin, "1") || 0 == strcmp(admin, "up") ? "up" : "down";
		escaped = zbx_dbconn_dyn_escape_string(db, status);
		expr = zbx_dsprintf(NULL, ", '$.admin_status', '%s'", escaped);
		zbx_strcpy_alloc(&sql, &sql_alloc, &sql_offset, expr);
		zbx_free(expr); zbx_free(escaped);
	}
	if (NULL != oper)
	{
		const char *status = 0 == strcmp(oper, "1") || 0 == strcmp(oper, "up") ? "up" : "down";
		escaped = zbx_dbconn_dyn_escape_string(db, status);
		expr = zbx_dsprintf(NULL, ", '$.oper_status', '%s'", escaped);
		zbx_strcpy_alloc(&sql, &sql_alloc, &sql_offset, expr);
		zbx_free(expr); zbx_free(escaped);
	}
	expr = zbx_dsprintf(NULL, ", '$.if_index', %d, '$.pseudo', false)", if_index);
	zbx_strcpy_alloc(&sql, &sql_alloc, &sql_offset, expr);
	zbx_free(expr);
	/* updated_at moves only when attrs change (assignments run left to right, so it sees the old attrs) */
	ret = zbx_dbconn_execute(db, "update topo_nodes set updated_at=IF(%s=attrs,updated_at,%d),attrs=%s where id="
			ZBX_FS_UI64, sql, now, sql, port_id);
	zbx_free(sql);
	if (ZBX_DB_OK > ret)
	{
		ret = FAIL;
		goto out;
	}
	if (0 != apply_port_fields && (NULL == alias || '\0' == *alias))
	{
		if (ZBX_DB_OK > zbx_dbconn_execute(db, "update topo_nodes set attrs=JSON_REMOVE(attrs,'$.alias') where id=" ZBX_FS_UI64,
				port_id))
		{
			ret = FAIL;
			goto out;
		}
	}
	if (NULL != (node = (zbx_topology_model_node_t *)zbx_topology_model_node(model, port_id)))
	{
		zbx_db_result_t	result = zbx_dbconn_select(db, "select attrs from topo_nodes where id=" ZBX_FS_UI64, port_id);
		zbx_db_row_t	row;
		if (NULL == result || NULL == (row = zbx_db_fetch(result)))
		{
			if (NULL != result)
				zbx_db_free_result(result);
			ret = FAIL;
			goto out;
		}
		zbx_free(node->attrs);
		node->attrs = zbx_strdup(NULL, row[0]);
		zbx_db_free_result(result);
	}
	ret = SUCCEED;
out:
	zbx_free(name);
	zbx_free(descr);
	zbx_free(mac);
	zbx_free(speed);
	zbx_free(alias);
	zbx_free(type_value);
	zbx_free(admin);
	zbx_free(oper);
	return ret;
}

int zbx_topology_self_ports(zbx_dbconn_t *db, zbx_topology_model_t *model,
		zbx_topology_model_reporter_t *reporter, zbx_topology_self_tick_f tick, void *tick_data)
{
	if (0 == reporter->has_device_id)
		return SUCCEED;

	if (SUCCEED == topology_self_port_snapshots_agree(reporter))
	for (int i = 0; i < reporter->snapshots.values_num; i++)
	{
		zbx_topology_model_snapshot_t	*snapshot =
				(zbx_topology_model_snapshot_t *)reporter->snapshots.values[i];

		if (1 != snapshot->topology_type)
			continue;
		for (int j = 0; j < snapshot->rows.values_num; j++)
		{
			int	if_index;
			int tick_state = topology_ports_tick(tick, tick_data);
			if (SUCCEED != tick_state)
				return tick_state;

			if (SUCCEED != topology_self_row_int(snapshot->rows.values[j], "if_index", &if_index) || 0 >= if_index)
				continue;
			if (SUCCEED != topology_self_port_write(db, model, reporter->device_id, if_index,
					snapshot->rows.values[j], 1))
				return FAIL;
		}
	}
	/* LAG first creates the aggregate Port, then assigns each member by if_index. */
	{
		zbx_vector_uint64_t members;
	int have_lag = 0;
	zbx_vector_uint64_create(&members);
	for (int i = 0; i < reporter->snapshots.values_num; i++)
	{
		zbx_topology_model_snapshot_t *snapshot = (zbx_topology_model_snapshot_t *)reporter->snapshots.values[i];
		if (4 != snapshot->topology_type)
			continue;
		have_lag = 1;
		for (int j = 0; j < snapshot->rows.values_num; j++)
		{
			int tick_state = topology_ports_tick(tick, tick_data);
			int member_index, lag_index;
			char *fake;
			zbx_uint64_t member_id, lag_id;
			zbx_topology_model_node_t *node;
			if (SUCCEED != tick_state)
			{
				zbx_vector_uint64_destroy(&members);
				return tick_state;
			}
			if (SUCCEED != topology_self_row_int(snapshot->rows.values[j], "if_index", &member_index) ||
					SUCCEED != topology_self_row_int(snapshot->rows.values[j], "lag_if_index", &lag_index) ||
					member_index <= 0 || lag_index <= 0 || member_index == lag_index)
				continue;
			fake = zbx_dsprintf(NULL, "{\"if_index\":%d,\"name\":\"\",\"if_type\":\"lag\"}", lag_index);
			if (SUCCEED != topology_self_port_write(db, model, reporter->device_id, lag_index, fake, 0))
			{
				zbx_free(fake);
				zbx_vector_uint64_destroy(&members);
				return FAIL;
			}
			zbx_free(fake);
			fake = zbx_dsprintf(NULL, "{\"if_index\":%d,\"name\":\"\"}", member_index);
			if (SUCCEED != topology_self_port_write(db, model, reporter->device_id, member_index, fake, 0))
			{
				zbx_free(fake);
				zbx_vector_uint64_destroy(&members);
				return FAIL;
			}
			zbx_free(fake);
			member_id = topology_self_find_port(model, reporter->device_id, member_index);
			lag_id = topology_self_find_port(model, reporter->device_id, lag_index);
			if (ZBX_DB_OK > zbx_dbconn_execute(db, "update topo_nodes set lag_id=" ZBX_FS_UI64
					" where id=" ZBX_FS_UI64, lag_id, member_id))
			{
				zbx_vector_uint64_destroy(&members);
				return FAIL;
			}
			zbx_vector_uint64_append(&members, member_id);
			if (NULL != (node = (zbx_topology_model_node_t *)zbx_topology_model_node(model, member_id)))
			{
				node->lag_id = lag_id;
				node->has_lag_id = 1;
			}
		}
	}
	if (have_lag)
	{
		const zbx_vector_uint64_t *device_ports = zbx_topology_model_device_ports(model, reporter->device_id);
		for (int pi = 0; NULL != device_ports && pi < device_ports->values_num; pi++)
		{
			zbx_topology_model_node_t *node =
					(zbx_topology_model_node_t *)zbx_topology_model_node(model, device_ports->values[pi]);
			int tick_state = topology_ports_tick(tick, tick_data);
			if (SUCCEED != tick_state)
			{
				zbx_vector_uint64_destroy(&members);
				return tick_state;
			}
			if (NULL == node || 0 == node->has_lag_id || SUCCEED == topology_ports_has_uint64(&members, node->id))
				continue;
			if (ZBX_DB_OK > zbx_dbconn_execute(db, "update topo_nodes set lag_id=null where id=" ZBX_FS_UI64, node->id))
			{
				zbx_vector_uint64_destroy(&members);
				return FAIL;
			}
			node->lag_id = 0;
			node->has_lag_id = 0;
		}
	}
	zbx_vector_uint64_destroy(&members);
	}
	/* LEARNED_MACS replaces each reporter port's list when present; absent rows clear it. */
	{
		int have_macs = 0;
		for (int i = 0; i < reporter->snapshots.values_num; i++)
		{
			zbx_topology_model_snapshot_t *snapshot = (zbx_topology_model_snapshot_t *)reporter->snapshots.values[i];
			if (3 == snapshot->topology_type)
				have_macs = 1;
		}
		if (have_macs)
		{
			const zbx_vector_uint64_t *device_ports = zbx_topology_model_device_ports(model, reporter->device_id);
			for (int pi = 0; NULL != device_ports && pi < device_ports->values_num; pi++)
			{
				zbx_topology_model_node_t *node =
						(zbx_topology_model_node_t *)zbx_topology_model_node(model, device_ports->values[pi]);
				int tick_state = topology_ports_tick(tick, tick_data);
				struct zbx_json_parse jp;
				char index_buf[32];
				int if_index, count = -1;
				zbx_vector_str_t macs;
				zbx_json_t json;
				char *escaped, *sql;
				if (SUCCEED != tick_state)
					return tick_state;
				if (NULL == node || SUCCEED != zbx_json_open(node->attrs, &jp) || SUCCEED != zbx_json_value_by_name(&jp, "if_index", index_buf,
								 sizeof(index_buf), NULL) || SUCCEED != zbx_is_uint32(index_buf, &if_index))
					continue;
				zbx_vector_str_create(&macs);
				for (int i = 0; i < reporter->snapshots.values_num; i++)
				{
					int tick_state = topology_ports_tick(tick, tick_data);
					zbx_topology_model_snapshot_t *snapshot = (zbx_topology_model_snapshot_t *)reporter->snapshots.values[i];
					if (SUCCEED != tick_state)
					{
						zbx_vector_str_clear_ext(&macs, zbx_str_free);
						zbx_vector_str_destroy(&macs);
						return tick_state;
					}
					if (3 != snapshot->topology_type)
						continue;
					for (int j = 0; j < snapshot->rows.values_num; j++)
					{
						int tick_state = topology_ports_tick(tick, tick_data);
						int row_index;
						char *mac;
						if (SUCCEED != tick_state)
						{
							zbx_vector_str_clear_ext(&macs, zbx_str_free);
							zbx_vector_str_destroy(&macs);
							return tick_state;
						}
						if (SUCCEED != topology_self_row_int(snapshot->rows.values[j], "if_index", &row_index) || row_index != if_index)
							continue;
						mac = topology_self_row_string(snapshot->rows.values[j], "mac");
						if (NULL != mac && '\0' != *mac)
						{
							char *normalized = zbx_topology_normalize_mac(mac, 0);
						if (NULL != normalized && FAIL == topology_ports_has_string(&macs, normalized))
							zbx_vector_str_append(&macs, normalized);
						else
							zbx_free(normalized);
						}
					else
					{
						int row_count;
						if (SUCCEED == topology_self_row_int(snapshot->rows.values[j], "port_mac_count", &row_count) && row_count > count)
							count = row_count;
					}
					zbx_free(mac);
					}
				}
			zbx_vector_str_sort(&macs, ZBX_DEFAULT_STR_COMPARE_FUNC);
			zbx_json_init(&json, ZBX_JSON_STAT_BUF_LEN);
			zbx_json_addarray(&json, "learned_macs");
			for (int i = 0; i < macs.values_num; i++)
				zbx_json_addstring(&json, NULL, macs.values[i], ZBX_JSON_TYPE_STRING);
			zbx_json_close(&json);
			zbx_json_close(&json);
			escaped = zbx_dbconn_dyn_escape_string(db, json.buffer);
			if (0 <= count && 0 == macs.values_num)
				sql = zbx_dsprintf(NULL, "update topo_nodes set attrs=JSON_SET(JSON_REMOVE(attrs,'$.learned_mac_count'), '$.learned_macs', JSON_EXTRACT('%s','$.learned_macs'), '$.learned_mac_count', %d) where id=" ZBX_FS_UI64, escaped, count, node->id);
			else
				sql = zbx_dsprintf(NULL, "update topo_nodes set attrs=JSON_SET(JSON_REMOVE(attrs,'$.learned_mac_count'), '$.learned_macs', JSON_EXTRACT('%s','$.learned_macs')) where id=" ZBX_FS_UI64, escaped, node->id);
			if (ZBX_DB_OK > zbx_dbconn_execute(db, "%s", sql))
			{
				zbx_free(sql); zbx_free(escaped); zbx_json_free(&json); zbx_vector_str_clear_ext(&macs, zbx_str_free); zbx_vector_str_destroy(&macs);
				return FAIL;
			}
			zbx_free(sql); zbx_free(escaped); zbx_json_free(&json); zbx_vector_str_clear_ext(&macs, zbx_str_free); zbx_vector_str_destroy(&macs);
			{
				zbx_db_result_t result = zbx_dbconn_select(db, "select attrs from topo_nodes where id=" ZBX_FS_UI64, node->id);
				zbx_db_row_t row;
				if (NULL == result || NULL == (row = zbx_db_fetch(result))) { if (NULL != result) zbx_db_free_result(result); return FAIL; }
				zbx_free(node->attrs); node->attrs = zbx_strdup(NULL, row[0]); zbx_db_free_result(result);
			}
			ZBX_UNUSED(count);
			}
		}
	}
	return SUCCEED;
}

