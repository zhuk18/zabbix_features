/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software; you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

#include "topology_run.h"
#include "topology_normalize.h"

#include "zbxstr.h"

#include <ctype.h>
#include <string.h>
#include <strings.h>

/*
 * server/011: C form of ui/include/classes/topology/CTopologyAddress.php. Pure functions, no database.
 */

static int	topology_hex_digit(int c)
{
	return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F');
}

static int	topology_hex_value(int c)
{
	if (c >= '0' && c <= '9')
		return c - '0';
	if (c >= 'a' && c <= 'f')
		return c - 'a' + 10;
	return c - 'A' + 10;
}

/* PHP trim() default characters */
static int	topology_php_space(int c)
{
	return ' ' == c || '\t' == c || '\n' == c || '\r' == c || '\0' == c || '\x0b' == c;
}

/* PHP string cast of a scalar value; the result is allocated */
static char	*topology_jv_text(const zbx_jv_t *value)
{
	char	*text = zbx_jv_text(value);

	if (NULL != text)
		return text;

	return ZBX_JV_DBL == zbx_jv_type(value) ? zbx_dsprintf(NULL, ZBX_FS_I64, zbx_jv_as_int(value, 0)) :
			zbx_strdup(NULL, "");
}

/* trim() in place: returns pointer into the same buffer */
static char	*topology_php_trim(char *text)
{
	char	*start = text;
	size_t	len;

	while ('\0' != *start && topology_php_space((unsigned char)*start))
		start++;
	len = strlen(start);
	while (0 < len && topology_php_space((unsigned char)start[len - 1]))
		start[--len] = '\0';
	if (start != text)
		memmove(text, start, len + 1);
	return text;
}

int	zbx_topology_addr_counts_as_identity(const char *address)
{
	int	family, hidden, link_local;

	return NULL != address &&
			SUCCEED == zbx_topology_normalize_address_flags(address, &family, &hidden, &link_local) &&
			0 == hidden && 0 == link_local;
}

void	zbx_topology_addr_claim_addresses(const zbx_jv_t *attrs, zbx_vector_str_t *out)
{
	zbx_vector_str_t	found;
	const char		*s;

	zbx_vector_str_create(&found);

	if (NULL != (s = zbx_jv_get_str(attrs, "rem_man_addrs", NULL)))
	{
		zbx_vector_str_t	entries;

		zbx_vector_str_create(&entries);
		zbx_topology_normalize_address_entries(s, &entries);
		for (int i = 0; i < entries.values_num; i++)
		{
			if (FAIL == zbx_vector_str_search(&found, entries.values[i], ZBX_DEFAULT_STR_COMPARE_FUNC))
				zbx_vector_str_append(&found, zbx_strdup(NULL, entries.values[i]));
		}
		zbx_vector_str_clear_ext(&entries, zbx_str_free);
		zbx_vector_str_destroy(&entries);
	}

	if (NULL != (s = zbx_jv_get_str(attrs, "rem_mgmt_ip", NULL)))
	{
		char	*text = zbx_topology_normalize_ip(s);

		if (NULL != text)
		{
			if (FAIL == zbx_vector_str_search(&found, text, ZBX_DEFAULT_STR_COMPARE_FUNC))
				zbx_vector_str_append(&found, text);
			else
				zbx_free(text);
		}
	}

	for (int i = 0; i < found.values_num; i++)
	{
		if (0 != zbx_topology_addr_counts_as_identity(found.values[i]))
			zbx_vector_str_append(out, found.values[i]);
		else
			zbx_free(found.values[i]);
	}
	zbx_vector_str_destroy(&found);
}

static int	topology_is_hex4(const char *s)
{
	for (int i = 0; i < 4; i++)
	{
		if (!topology_hex_digit((unsigned char)s[i]))
			return 0;
	}
	return 1;
}

char	*zbx_topology_addr_name_key(const char *name)
{
	char	*key = zbx_strdup(NULL, NULL != name ? name : ""), *dot;
	size_t	len;
	int	all_digits_dots = 1;

	/* strtolower(trim()) */
	topology_php_trim(key);
	for (char *c = key; '\0' != *c; c++)
	{
		if ('A' <= *c && 'Z' >= *c)
			*c = (char)(*c - 'A' + 'a');
	}

	/* rtrim(preg_replace('/\([^()]*\)$/D', '', $key)); kept when empty */
	len = strlen(key);
	if (0 < len && ')' == key[len - 1])
	{
		size_t	i = len - 1;

		while (0 < i && '(' != key[i - 1] && ')' != key[i - 1])
			i--;
		if (0 < i && '(' == key[i - 1])
		{
			size_t	cut = i - 1;

			while (0 < cut && topology_php_space((unsigned char)key[cut - 1]))
				cut--;
			if (0 < cut)
			{
				key[cut] = '\0';
				len = cut;
			}
		}
	}

	/* a Cisco dotted MAC in the name keeps its dots, a domain after it is cut (2.56) */
	for (size_t i = 0; i + 14 <= len; i++)
	{
		if (topology_is_hex4(key + i) && '.' == key[i + 4] && topology_is_hex4(key + i + 5) &&
				'.' == key[i + 9] && topology_is_hex4(key + i + 10) &&
				(i + 14 == len || '.' == key[i + 14]))
		{
			key[i + 14] = '\0';
			return key;
		}
	}

	for (const char *c = key; '\0' != *c; c++)
	{
		if (0 == isdigit((unsigned char)*c) && '.' != *c)
		{
			all_digits_dots = 0;
			break;
		}
	}

	if ('\0' != *key && 0 == all_digits_dots && NULL != (dot = strchr(key, '.')) && dot > key)
		*dot = '\0';

	return key;
}

static int	topology_cmp_u64(const void *a, const void *b)
{
	zbx_uint64_t	x = *(const zbx_uint64_t *)a, y = *(const zbx_uint64_t *)b;

	return x < y ? -1 : (x > y ? 1 : 0);
}

void	zbx_topology_addr_scope_ports(const zbx_jv_t *attrs, zbx_vector_uint64_t *out)
{
	const zbx_jv_t	*ports = zbx_jv_get(attrs, "scope_ports"), *one = zbx_jv_get(attrs, "scope_port");
	zbx_vector_uint64_t	list;

	zbx_vector_uint64_create(&list);

	if (ZBX_JV_ARR == zbx_jv_type(ports) || ZBX_JV_OBJ == zbx_jv_type(ports))
	{
		for (int i = 0; i < zbx_jv_len(ports); i++)
			zbx_vector_uint64_append(&list, (zbx_uint64_t)zbx_jv_as_int(zbx_jv_val_at(ports, i), 0));
	}
	if (0 == zbx_jv_is_null(one))
		zbx_vector_uint64_append(&list, (zbx_uint64_t)zbx_jv_as_int(one, 0));

	zbx_vector_uint64_sort(&list, topology_cmp_u64);
	zbx_vector_uint64_uniq(&list, topology_cmp_u64);
	for (int i = 0; i < list.values_num; i++)
		zbx_vector_uint64_append(out, list.values[i]);
	zbx_vector_uint64_destroy(&list);
}

int	zbx_topology_addr_mac_octets(const char *value)
{
	size_t	len;
	int	groups, sep;

	if (NULL == value)
		return 0;

	len = strlen(value);
	/* the PHP patterns have no /D: `$` also matches before one final newline */
	if (0 < len && '\n' == value[len - 1])
		len--;
	if (0 == len)
		return 0;

	/* form 1: groups of 1-2 hex digits with ':' only (at least two groups) */
	/* form 2: pairs with '-' only */
	/* form 3: Cisco dotted, groups of 4 */
	sep = 0;
	for (size_t i = 0; i < len; i++)
	{
		if (':' == value[i] || '-' == value[i] || '.' == value[i])
		{
			sep = value[i];
			break;
		}
	}
	if (0 == sep)
		return 0;

	groups = 0;
	for (size_t i = 0; i <= len;)
	{
		size_t	start = i, digits;

		while (i < len && topology_hex_digit((unsigned char)value[i]))
			i++;
		digits = i - start;

		if (':' == sep && (1 > digits || 2 < digits))
			return 0;
		if ('-' == sep && 2 != digits)
			return 0;
		if ('.' == sep && 4 != digits)
			return 0;

		groups++;
		if (i == len)
			break;
		if (value[i] != sep)
			return 0;
		i++;
		if (i == len)
			return 0;	/* a separator at the end: an empty group */
	}

	if (2 > groups)
		return 0;

	return '.' == sep ? groups * 2 : groups;
}

int	zbx_topology_addr_claims_match(const zbx_jv_t *a, const zbx_jv_t *b)
{
	const zbx_jv_t	*pair[2][2] = {{a, b}, {b, a}};
	char		*key_a, *key_b, *name;
	int		differ, equal, intersect = 0, ret;
	const zbx_jv_t	*addrs_a = zbx_jv_get(a, "addrs"), *addrs_b = zbx_jv_get(b, "addrs");

	for (int p = 0; p < 2; p++)
	{
		char	*text = topology_jv_text(zbx_jv_get(pair[p][0], "name")),
			*chassis = topology_jv_text(zbx_jv_get(pair[p][1], "chassis"));
		int	hit;

		topology_php_trim(text);
		topology_php_trim(chassis);
		hit = '\0' != *text && '\0' != *chassis && 0 == strcasecmp(text, chassis);
		zbx_free(text);
		zbx_free(chassis);
		if (0 != hit)
			return 1;
	}

	name = topology_jv_text(zbx_jv_get(a, "name"));
	key_a = zbx_topology_addr_name_key(name);
	zbx_free(name);
	name = topology_jv_text(zbx_jv_get(b, "name"));
	key_b = zbx_topology_addr_name_key(name);
	zbx_free(name);

	differ = '\0' != *key_a && '\0' != *key_b && 0 != strcmp(key_a, key_b);
	equal = '\0' != *key_a && 0 == strcmp(key_a, key_b);
	zbx_free(key_a);
	zbx_free(key_b);

	for (int i = 0; 0 == intersect && i < zbx_jv_len(addrs_a); i++)
	{
		char	*x = topology_jv_text(zbx_jv_val_at(addrs_a, i));

		for (int j = 0; j < zbx_jv_len(addrs_b); j++)
		{
			char	*y = topology_jv_text(zbx_jv_val_at(addrs_b, j));

			if (0 == strcmp(x, y))
				intersect = 1;
			zbx_free(y);
			if (0 != intersect)
				break;
		}
		zbx_free(x);
	}

	ret = (0 != equal || 0 != intersect) && 0 == differ;

	return ret;
}
