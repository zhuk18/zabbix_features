/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software; you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

#include "zbxmocktest.h"
#include "zbxcommon.h"
#include "zbxjson.h"
#include "zbxalgo.h"
#include "../../zbxmockassert.h"
#include "../../../src/zabbix_server/topology/topology_normalize.h"
#include "../../../src/libs/zbxpreproc/preproc_topology.h"
#include "../../../src/zabbix_server/topology/topology_jv.h"
#include "../../../src/zabbix_server/topology/topology_run.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <ctype.h>

FILE	*__real_fopen(const char *path, const char *mode);
int	__real_fclose(FILE *file);

static char	*normalization_cases;

static char *normalization_raw_string(const char *category, int case_index, size_t *value_len)
{
	char		key[128];
	const char	*p, *start, *end;
	int		depth, in_string, escaped;

	zbx_snprintf(key, sizeof(key), "\"%s\"", category);
	p = strstr(normalization_cases, key);
	if (NULL == p || NULL == (p = strchr(p, '[')))
		fail_msg("cannot locate raw normalization cases for %s", category);
	p++;
	for (int i = 0; i <= case_index; i++)
	{
		while ('\0' != *p && (',' == *p || 0 != isspace((unsigned char)*p)))
			p++;
		if ('{' != *p)
			fail_msg("bad raw case array for %s", category);
		start = p++;
		depth = 1;
		in_string = 0;
		escaped = 0;
		while ('\0' != *p && 0 != depth)
		{
			if (0 != in_string)
			{
				if (0 != escaped)
					escaped = 0;
				else if ('\\' == *p)
					escaped = 1;
				else if ('"' == *p)
					in_string = 0;
			}
			else if ('"' == *p)
				in_string = 1;
			else if ('{' == *p)
				depth++;
			else if ('}' == *p)
				depth--;
			p++;
		}
		if (0 != depth)
			fail_msg("unterminated raw case for %s", category);
		end = p;
		if (i != case_index)
			continue;
		p = strstr(start, "\"in\"");
		if (NULL == p || p >= end || NULL == (p = strchr(p, ':')) || p >= end)
			fail_msg("raw case has no input for %s", category);
		while (p < end && 0 != isspace((unsigned char)*++p))
			;
		if ('"' != *p++)
			fail_msg("raw normalization input is not a string for %s", category);
		{
			char	*value = (char *)zbx_malloc(NULL, (size_t)(end - p) + 1);
			size_t	offset = 0;
			while (p < end && '"' != *p)
			{
				unsigned int	ch = (unsigned char)*p++;
				if ('\\' == ch)
				{
					if (p >= end)
						fail_msg("bad escaped input in %s", category);
					switch (*p++)
					{
						case '"': ch = '"'; break;
						case '\\': ch = '\\'; break;
						case '/': ch = '/'; break;
						case 'b': ch = '\b'; break;
						case 'f': ch = '\f'; break;
						case 'n': ch = '\n'; break;
						case 'r': ch = '\r'; break;
						case 't': ch = '\t'; break;
						case 'u':
						{
							unsigned long	code;
							char		*hex_end;
							if (end - p < 4)
								fail_msg("short unicode escape in %s", category);
							code = strtoul(p, &hex_end, 16);
							if (hex_end != p + 4)
								fail_msg("bad unicode escape in %s", category);
							p += 4;
							if (0x80 > code)
								ch = (unsigned int)code;
							else if (0x800 > code)
							{
								value[offset++] = (char)(0xc0 | (code >> 6));
								ch = 0x80 | (code & 0x3f);
							}
							else
							{
								value[offset++] = (char)(0xe0 | (code >> 12));
								value[offset++] = (char)(0x80 | ((code >> 6) & 0x3f));
								ch = 0x80 | (code & 0x3f);
							}
							break;
						}
						default: fail_msg("unsupported escape in %s", category);
					}
				}
				value[offset++] = (char)ch;
			}
			if (p >= end || '"' != *p)
				fail_msg("unterminated input string for %s", category);
			value[offset] = '\0';
			*value_len = offset;
			return value;
		}
	}
	fail_msg("raw case index is out of range for %s", category);
	return NULL;
}

#ifndef TOPOLOGY_NORMALIZATION_CASES
# define TOPOLOGY_NORMALIZATION_CASES "tests/zabbix_server/topology/normalization_cases.json"
#endif

static int json_equal(const zbx_jsonobj_t *a, const zbx_jsonobj_t *b)
{
	if (a->type != b->type)
		return 0;

	switch (a->type)
	{
		case ZBX_JSON_TYPE_STRING:
			return 0 == strcmp(a->data.string, b->data.string);
		case ZBX_JSON_TYPE_NUMBER:
			return a->data.number == b->data.number;
		case ZBX_JSON_TYPE_ARRAY:
			if (a->data.array.values_num != b->data.array.values_num)
				return 0;
			for (int i = 0; i < a->data.array.values_num; i++)
			{
				if (0 == json_equal(a->data.array.values[i], b->data.array.values[i]))
					return 0;
			}
			return 1;
		case ZBX_JSON_TYPE_OBJECT:
		{
			zbx_hashset_const_iter_t	iter;
			const zbx_jsonobj_el_t		*el;
			int				count = 0;

			zbx_hashset_const_iter_reset(&a->data.object, &iter);
			while (NULL != (el = (const zbx_jsonobj_el_t *)zbx_hashset_const_iter_next(&iter)))
			{
				zbx_jsonobj_t	*other = zbx_jsonobj_get_value(b, el->name);
				if (NULL == other || 0 == json_equal(&el->value, other))
					return 0;
				count++;
			}
			return count == b->data.object.num_data;
		}
		default:
			return 1;
	}
}

static char *read_cases(void)
{
	FILE	*file = __real_fopen(TOPOLOGY_NORMALIZATION_CASES, "r");
	long	length;
	char	*data;

	if (NULL == file)
		fail_msg("cannot open normalization case file: %s", TOPOLOGY_NORMALIZATION_CASES);
	fseek(file, 0, SEEK_END);
	length = ftell(file);
	rewind(file);
	data = (char *)zbx_malloc(NULL, (size_t)length + 1);
	if ((size_t)length != fread(data, 1, (size_t)length, file))
		fail_msg("cannot read normalization case file");
	data[length] = '\0';
	__real_fclose(file);
	return data;
}

static void check_string_case(const char *category, int case_index, const zbx_jsonobj_t *input,
		const zbx_jsonobj_t *expected)
{
	char	*actual = NULL;
	const char	*value = input->data.string;
	char	*raw_value = NULL;
	size_t	value_len = 0;

	if (0 == strcmp(category, "clean") || 0 == strcmp(category, "name_key"))
	{
		raw_value = normalization_raw_string(category, case_index, &value_len);
		actual = 0 == strcmp(category, "clean") ? zbx_topology_normalize_clean_len(raw_value, value_len) :
				zbx_topology_normalize_name_key_len(raw_value, value_len);
	}
	else if (0 == strcmp(category, "ip_text"))
		actual = zbx_topology_normalize_ip(value);
	else if (0 == strcmp(category, "man_addrs"))
		actual = zbx_topology_normalize_management_address(value);
	else
		return;

	if (ZBX_JSON_TYPE_NULL == expected->type)
		zbx_mock_assert_ptr_eq(category, NULL, actual);
	else
		zbx_mock_assert_str_eq(category, expected->data.string, actual);
	zbx_free(actual);
	zbx_free(raw_value);
}

static void check_hex_case(const zbx_jsonobj_t *input, const zbx_jsonobj_t *expected)
{
	unsigned char	bytes[4096];
	char		*copy = zbx_strdup(NULL, input->data.string), *p = copy, *end;
	size_t		count = 0;
	char		*actual;

	while ('\0' != *p)
	{
		unsigned long	byte;
		while (' ' == *p)
			p++;
		if ('\0' == *p)
			break;
		byte = strtoul(p, &end, 16);
		if (end == p || count >= ARRSIZE(bytes))
			fail_msg("invalid hex normalization input");
		bytes[count++] = (unsigned char)byte;
		p = end;
	}
	actual = item_preproc_topology_text_or_hex(bytes, count);
	zbx_mock_assert_str_eq("text_or_hex", expected->data.string, actual);
	zbx_free(actual);
	zbx_free(copy);
}

/* the cases `local_port` on the code of the run: the ports are built from PORTS rows as pass B builds them */
static void	check_local_port(const zbx_jsonobj_t *input, const zbx_jsonobj_t *expected)
{
	char			*input_json = NULL, *expected_json = NULL;
	size_t			input_alloc = 0, input_offset = 0, expected_alloc = 0, expected_offset = 0;
	zbx_jv_t		*in, *want;
	const zbx_jv_t		*list, *want_index, *want_reason;
	zbx_vector_ptr_t	ports;
	zbx_int64_t		if_index = -1;
	const char		*reason;

	zbx_jsonobj_to_string(&input_json, &input_alloc, &input_offset, (zbx_jsonobj_t *)input);
	zbx_jsonobj_to_string(&expected_json, &expected_alloc, &expected_offset, (zbx_jsonobj_t *)expected);
	in = zbx_jv_parse(input_json);
	want = zbx_jv_parse(expected_json);
	list = zbx_jv_get(in, "ports");

	zbx_vector_ptr_create(&ports);
	for (int i = 0; i < zbx_jv_len(list); i++)
		zbx_topology_neighbors_port_add(&ports, zbx_jv_val_at(list, i));

	reason = zbx_topology_neighbors_local_port(zbx_jv_get(in, "row"), &ports, &if_index);

	want_index = zbx_jv_get(want, "if_index");
	want_reason = zbx_jv_get(want, "reason");

	if (NULL == reason)
	{
		if (ZBX_JV_INT != zbx_jv_type(want_index) || zbx_jv_as_int(want_index, -1) != if_index)
			fail_msg("local_port differs: expected %s, got if_index " ZBX_FS_I64 " for %s", expected_json,
					if_index, input_json);
	}
	else if (ZBX_JV_STR != zbx_jv_type(want_reason) || 0 != strcmp(zbx_jv_as_str(want_reason, ""), reason))
		fail_msg("local_port differs: expected %s, got reason %s for %s", expected_json, reason, input_json);

	zbx_vector_ptr_clear_ext(&ports, (zbx_clean_func_t)zbx_topology_neighbors_port_free);
	zbx_vector_ptr_destroy(&ports);
	zbx_jv_free(in);
	zbx_jv_free(want);
	zbx_free(input_json);
	zbx_free(expected_json);
}

static void check_case(const char *category, int case_index, const zbx_jsonobj_t *test)
{
	zbx_jsonobj_t	*input = zbx_jsonobj_get_value(test, "in");
	zbx_jsonobj_t	*expected = zbx_jsonobj_get_value(test, "out");

	if (NULL == input || NULL == expected)
		fail_msg("bad %s normalization case", category);
	if (0 == strcmp(category, "text_or_hex"))
		check_hex_case(input, expected);
	else if (0 == strcmp(category, "clean") || 0 == strcmp(category, "name_key") ||
			0 == strcmp(category, "ip_text") || 0 == strcmp(category, "man_addrs"))
		check_string_case(category, case_index, input, expected);
	else if (0 == strcmp(category, "neighbor_name_key"))
	{
		char	*actual = zbx_topology_addr_name_key(input->data.string);

		zbx_mock_assert_str_eq(category, expected->data.string, actual);
		zbx_free(actual);
	}
	else if (0 == strcmp(category, "numeric_id"))
	{
		int	actual = 0;
		int	ret = zbx_topology_normalize_numeric_id(input->data.string, &actual);
		if (ZBX_JSON_TYPE_NULL == expected->type)
			zbx_mock_assert_result_eq(category, FAIL, ret);
		else
		{
			zbx_mock_assert_result_eq(category, SUCCEED, ret);
			if ((int)expected->data.number != actual)
				fail_msg("%s: expected %d, got %d", category, (int)expected->data.number, actual);
		}
	}
	else if (0 == strcmp(category, "placeholder"))
	{
		char	*actual = zbx_topology_normalize_mac(input->data.string, 1);	/* 0.26: the field has the subtype macAddress */
		if (ZBX_JSON_TYPE_NULL == expected->type)
		{
			zbx_mock_assert_ptr_ne(category, NULL, actual);
			zbx_mock_assert_result_eq(category, 0, zbx_topology_normalize_is_placeholder_mac(actual));
		}
		else
		{
			zbx_mock_assert_result_eq(category, 1, zbx_topology_normalize_is_placeholder_mac(actual));
			zbx_mock_assert_str_eq(category, expected->data.string, actual);
		}
		zbx_free(actual);
	}
	else if (0 == strcmp(category, "cdp_id"))
	{
		char	*kind = NULL, *actual = zbx_topology_normalize_cdp_device_id(input->data.string, &kind);
		zbx_jsonobj_t	*expected_kind = expected->data.array.values[0];
		zbx_mock_assert_str_eq(category, expected_kind->data.string, kind);
		if (2 == expected->data.array.values_num)
			zbx_mock_assert_str_eq(category, expected->data.array.values[1]->data.string, actual);
		else
			zbx_mock_assert_ptr_eq(category, NULL, actual);
		zbx_free(kind);
		zbx_free(actual);
	}
	else if (0 == strcmp(category, "row"))
	{
		char	*input_json = NULL, *expected_json = NULL, *actual_json, *problem = NULL;
		size_t	input_alloc = 0, input_offset = 0, expected_alloc = 0, expected_offset = 0;
		zbx_jsonobj_t	input_obj, expected_obj, actual_obj;
		zbx_jsonobj_to_string(&input_json, &input_alloc, &input_offset, input);
		zbx_jsonobj_to_string(&expected_json, &expected_alloc, &expected_offset, expected);
		actual_json = zbx_topology_normalize_row_json(input_json, &problem);
		if (ZBX_JSON_TYPE_NULL == expected->type)
			zbx_mock_assert_ptr_eq(category, NULL, actual_json);
		else
		{
			if (NULL == actual_json)
				fail_msg("%s row normalization failed (%s): %s", category,
						NULL != problem ? problem : "no detail", input_json);
			zbx_mock_assert_ptr_ne(category, NULL, actual_json);
			if (SUCCEED != zbx_jsonobj_open(expected_json, &expected_obj) ||
					SUCCEED != zbx_jsonobj_open(actual_json, &actual_obj) ||
					0 == json_equal(&expected_obj, &actual_obj))
				fail_msg("%s row differs: expected %s, got %s", category, expected_json, actual_json);
			zbx_jsonobj_clear(&expected_obj);
			zbx_jsonobj_clear(&actual_obj);
		}
		zbx_free(input_json); zbx_free(expected_json); zbx_free(actual_json); zbx_free(problem);
	}
	else if (0 == strcmp(category, "local_port"))
		check_local_port(input, expected);
	else if (0 == strcmp(category, "port_mac"))
	{
		zbx_jsonobj_t	*mac = zbx_jsonobj_get_value(input, "mac"), *ports = zbx_jsonobj_get_value(input, "ports");
		const char	*values[128];
		int		index = -1, ret;
		for (int i = 0; i < ports->data.array.values_num; i++)
			values[i] = ports->data.array.values[i]->data.string;
		ret = zbx_topology_normalize_port_mac(mac->data.string, values, ports->data.array.values_num, &index);
		if (ZBX_JSON_TYPE_NULL == expected->type)
			zbx_mock_assert_result_eq(category, FAIL, ret);
		else
		{
			zbx_mock_assert_result_eq(category, SUCCEED, ret);
			if ((int)expected->data.number != index)
				fail_msg("%s: expected index %d, got %d", category, (int)expected->data.number, index);
		}
	}
	else
		fail_msg("C normalization test does not implement category %s", category);
}

void zbx_mock_test_entry(void **state)
{
	char			*data = read_cases();
	zbx_jsonobj_t		cases;
	zbx_hashset_const_iter_t	iter;
	const zbx_jsonobj_el_t	*category;
	int			count = 0;

	ZBX_UNUSED(state);
	normalization_cases = data;
	if (SUCCEED != zbx_jsonobj_open(data, &cases))
		fail_msg("cannot parse normalization case file");
	zbx_hashset_const_iter_reset(&cases.data.object, &iter);
	while (NULL != (category = (const zbx_jsonobj_el_t *)zbx_hashset_const_iter_next(&iter)))
	{
		for (int i = 0; i < category->value.data.array.values_num; i++)
		{
			check_case(category->name, i, category->value.data.array.values[i]);
			count++;
		}
	}
	zbx_jsonobj_clear(&cases);
	zbx_free(data);
	zbx_mock_assert_int_eq("normalization case count", 402, count);
}
