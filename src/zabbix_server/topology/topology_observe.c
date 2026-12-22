/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software; you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

#include "zbxcommon.h"
#include "zbxjson.h"
#include "zbxstr.h"

#include "topology_normalize.h"
#include "topology_observe.h"

#include <ctype.h>
#include <string.h>

typedef struct
{
	zbx_int64_t	if_index;
	char	*name;
	char	*descr;
	char	*mac;
}
topology_observe_port_t;

static char *topology_observe_value(const zbx_jsonobj_t *object, const char *name)
{
	zbx_jsonobj_t	*value = zbx_jsonobj_get_value(object, name);

	if (NULL == value || ZBX_JSON_TYPE_NULL == value->type)
		return NULL;
	if (ZBX_JSON_TYPE_STRING == value->type)
		return zbx_strdup(NULL, value->data.string);
	if (ZBX_JSON_TYPE_NUMBER == value->type)
		return zbx_dsprintf(NULL, "%.0f", value->data.number);
	return NULL;
}

static int topology_observe_int(const zbx_jsonobj_t *object, const char *name, int *number)
{
	char	*value = topology_observe_value(object, name);
	int	ret = FAIL;

	if (NULL != value)
	{
		ret = zbx_topology_normalize_numeric_id(value, number);
		zbx_free(value);
	}
	return ret;
}

static char *topology_observe_case(const zbx_jsonobj_t *row, const topology_observe_port_t *ports, int ports_num,
		const char *from, const char *to, int key_form, int *hits)
{
	char	*value = topology_observe_value(row, from), *normal = NULL;

	*hits = 0;
	if (NULL == value)
		return NULL;
	normal = 0 != key_form ? zbx_topology_normalize_name_key(value) : zbx_topology_normalize_clean(value);
	zbx_free(value);
	if (NULL == normal)
		return NULL;

	for (int i = 0; i < ports_num; i++)
	{
		const char	*field = 0 == strcmp(to, "name") ? ports[i].name : ports[i].descr;
		char		*port_normal;

		if (NULL == field)
			continue;
		port_normal = 0 != key_form ? zbx_topology_normalize_name_key(field) : zbx_topology_normalize_clean(field);
		if (NULL != port_normal && 0 == strcmp(normal, port_normal))
			(*hits)++;
		zbx_free(port_normal);
	}
	return normal;
}

static char *topology_observe_result(zbx_int64_t if_index, const char *reason)
{
	zbx_json_t json;
	char	*result;

	zbx_json_init(&json, ZBX_JSON_STAT_BUF_LEN);
	if (-1 == if_index)
		zbx_json_addraw(&json, "if_index", "null");
	else
		zbx_json_adduint64(&json, "if_index", (zbx_uint64_t)if_index);
	if (NULL == reason)
		zbx_json_addraw(&json, "reason", "null");
	else
		zbx_json_addstring(&json, "reason", reason, ZBX_JSON_TYPE_STRING);
	result = zbx_strdup(NULL, json.buffer);
	zbx_json_free(&json);
	return result;
}

char *zbx_topology_resolve_local_port_json(const char *input_json)
{
	zbx_jsonobj_t	input;
	zbx_jsonobj_t	*row, *ports_obj;
	topology_observe_port_t	*ports = NULL;
	char	*result = NULL, *value;
	zbx_int64_t	if_index;
	int	several = 0, ports_num, number;

	if (SUCCEED != zbx_jsonobj_open(input_json, &input))
		return NULL;
	row = zbx_jsonobj_get_value(&input, "row");
	ports_obj = zbx_jsonobj_get_value(&input, "ports");
	if (NULL == row || NULL == ports_obj || ZBX_JSON_TYPE_ARRAY != ports_obj->type)
		goto out;
	ports_num = ports_obj->data.array.values_num;
	if (0 < ports_num)
		ports = (topology_observe_port_t *)zbx_calloc(NULL, (size_t)ports_num, sizeof(*ports));
	for (int i = 0; i < ports_num; i++)
	{
		zbx_jsonobj_t	*item = ports_obj->data.array.values[i];
		char	*index = topology_observe_value(item, "if_index");
		ports[i].if_index = NULL != index ? (zbx_int64_t)strtoll(index, NULL, 10) : 0;
		zbx_free(index);
		ports[i].name = topology_observe_value(item, "name");
		ports[i].descr = topology_observe_value(item, "descr");
		ports[i].mac = topology_observe_value(item, "mac");
	}
	value = topology_observe_value(row, "if_index");
	if (NULL != value && '\0' != *value)
	{
		if_index = (zbx_int64_t)strtoll(value, NULL, 10);
		zbx_free(value);
		result = topology_observe_result(if_index, NULL);
		goto out;
	}
	zbx_free(value);
	if (0 == ports_num)
	{
		result = topology_observe_result(-1, "no_ports");
		goto out;
	}
	value = topology_observe_value(row, "loc_port_num");
	if (NULL == value || '\0' == *value)
	{
		zbx_free(value);
		value = topology_observe_value(row, "if_name");
		if (NULL != value && '\0' != *value)
		{
			int ambiguous = 0;
			for (int form = 0; form < 2; form++)
			{
				int hits = 0;
				char *normal = topology_observe_case(row, ports, ports_num, "if_name", "name", form, &hits);
				if (1 == hits)
				{
					for (int i = 0; i < ports_num; i++)
					{
						char *candidate = NULL == ports[i].name ? NULL : (0 != form ? zbx_topology_normalize_name_key(ports[i].name) :
							zbx_topology_normalize_clean(ports[i].name));
						if (NULL != normal && NULL != candidate && 0 == strcmp(normal, candidate))
							result = topology_observe_result(ports[i].if_index, NULL);
						zbx_free(candidate);
						if (NULL != result)
							break;
					}
				}
				else if (1 < hits)
					ambiguous = 1;
				zbx_free(normal);
				if (NULL != result || 0 != ambiguous)
					break;
			}
			if (NULL == result)
				result = topology_observe_result(-1, 0 != ambiguous ? "name_on_several_ports" : "name_not_found");
			zbx_free(value);
			goto out;
		}
		zbx_free(value);
	}
	zbx_free(value);

	value = topology_observe_value(row, "loc_port_id");
	char *type = topology_observe_value(row, "loc_port_id_type");
	if (NULL != value && '\0' != *value)
	{
		if (NULL != type && 0 == strcmp(type, "interfaceName"))
		{
			char *needle = zbx_topology_normalize_clean(value);
			int hits = 0; zbx_int64_t chosen = -1;
			for (int i = 0; i < ports_num; i++)
			{
				char *candidate = NULL == ports[i].name ? NULL : zbx_topology_normalize_clean(ports[i].name);
				if (NULL != needle && NULL != candidate && 0 == strcmp(needle, candidate))
				{
					hits++;
					chosen = ports[i].if_index;
				}
				zbx_free(candidate);
			}
			if (1 == hits) result = topology_observe_result(chosen, NULL);
			zbx_free(needle);
		}
		else if (NULL != type && 0 == strcmp(type, "macAddress"))
		{
			const char **macs = (const char **)zbx_malloc(NULL, (size_t)ports_num * sizeof(char *));
			char **lower = (char **)zbx_calloc(NULL, (size_t)ports_num, sizeof(char *));
			int hit = -1;
			for (int i = 0; i < ports_num; i++)
			{
				if (NULL != ports[i].mac)
				{
					lower[i] = zbx_strdup(NULL, ports[i].mac);
					for (char *p = lower[i]; '\0' != *p; p++) *p = (char)tolower((unsigned char)*p);
				}
				macs[i] = lower[i];
			}
			char *id = zbx_strdup(NULL, value);
			for (char *p = id; '\0' != *p; p++) *p = (char)tolower((unsigned char)*p);
			(void)zbx_topology_normalize_port_mac(id, macs, ports_num, &hit);
			if (-1 != hit) result = topology_observe_result(ports[hit].if_index, NULL);
			zbx_free(id);
			for (int i = 0; i < ports_num; i++) zbx_free(lower[i]);
			zbx_free(lower); zbx_free(macs);
		}
		else if (NULL != type && 0 == strcmp(type, "local") && SUCCEED == zbx_topology_normalize_numeric_id(value, &number))
		{
			if_index = number;
			for (int i = 0; i < ports_num; i++)
				if (if_index == ports[i].if_index) result = topology_observe_result(if_index, NULL);
		}
	}
	zbx_free(type);
	if (NULL != result) { zbx_free(value); goto out; }

	{
		static const char *const pairs[][2] = {{"loc_port_id", "name"}, {"loc_port_id", "descr"},
			{"loc_port_desc", "name"}, {"loc_port_desc", "descr"}};
		for (int form = 0; form < 2; form++)
		{
			for (size_t p = 0; p < ARRSIZE(pairs); p++)
			{
				int hits = 0;
				char *normal = topology_observe_case(row, ports, ports_num, pairs[p][0], pairs[p][1], form, &hits);
				if (1 == hits)
				{
					for (int i = 0; i < ports_num; i++)
					{
						const char *field = 0 == strcmp(pairs[p][1], "name") ? ports[i].name : ports[i].descr;
					char *candidate = NULL == field ? NULL : (0 != form ? zbx_topology_normalize_name_key(field) : zbx_topology_normalize_clean(field));
					if (NULL != candidate && NULL != normal && 0 == strcmp(normal, candidate))
						result = topology_observe_result(ports[i].if_index, NULL);
					zbx_free(candidate);
					if (NULL != result) break;
					}
				}
				else if (1 < hits)
					several = 1;
				zbx_free(normal);
				if (NULL != result) break;
			}
			if (NULL != result) break;
		}
	}
	if (NULL != result) { zbx_free(value); goto out; }
	if (0 != several)
		result = topology_observe_result(-1, "name_on_several_ports");
	else if (SUCCEED == topology_observe_int(row, "loc_port_num", &number))
	{
		if_index = number;
		int found = 0;
		for (int i = 0; i < ports_num; i++) if (if_index == ports[i].if_index) found = 1;
		result = topology_observe_result(0 != found ? if_index : -1, 0 != found ? NULL : "if_index_missing");
	}
	else
		result = topology_observe_result(-1, "if_index_missing");
	zbx_free(value);
out:
	if (NULL != ports)
	{
		for (int i = 0; i < ports_num; i++) { zbx_free(ports[i].name); zbx_free(ports[i].descr); zbx_free(ports[i].mac); }
		zbx_free(ports);
	}
	zbx_jsonobj_clear(&input);
	return result;
}
