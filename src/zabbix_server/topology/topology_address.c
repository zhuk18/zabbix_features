/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software; you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

#include "topology_run.h"

#include "zbxcomms.h"
#include "zbxstr.h"

#include <ctype.h>
#include <string.h>
#include <strings.h>

/*
 * server/011: C form of ui/include/classes/topology/CTopologyAddress.php. Pure functions, no database.
 */

#ifndef AF_INET
#	include <sys/socket.h>
#endif

#define TOPOLOGY_ADDR_IPV4	4
#define TOPOLOGY_ADDR_IPV6	16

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
	switch (zbx_jv_type(value))
	{
		case ZBX_JV_STR:
			return zbx_strdup(NULL, zbx_jv_as_str(value, ""));
		case ZBX_JV_INT:
			return zbx_dsprintf(NULL, ZBX_FS_I64, zbx_jv_as_int(value, 0));
		case ZBX_JV_BOOL:
			return zbx_strdup(NULL, zbx_jv_as_bool(value, 0) ? "1" : "");
		case ZBX_JV_DBL:
			return zbx_dsprintf(NULL, ZBX_FS_I64, zbx_jv_as_int(value, 0));
		default:
			return zbx_strdup(NULL, "");
	}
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

/* IPv4 as filter_var(FILTER_FLAG_IPV4) accepts it: the C library of the server does not take leading zeros either */
static int	topology_is_ipv4(const char *text)
{
	unsigned char	addr[16];

	return SUCCEED == zbx_inet_pton(AF_INET, text, addr);
}

/* ipText: CTopologyAddress::ipText */
char	*zbx_topology_addr_ip_text(const char *text)
{
	unsigned char	packed[16];
	unsigned int	groups[8];
	int		best = -1, best_len = 0, run = -1, run_len = 0;
	char		*out = NULL;
	size_t		out_alloc = 0, out_offset = 0;

	if (NULL == text)
		return NULL;

	if (0 != topology_is_ipv4(text))
		return zbx_strdup(NULL, text);

	if (NULL == strchr(text, ':') || SUCCEED != zbx_inet_pton(AF_INET6, text, packed))
		return NULL;

	for (int i = 0; i < 8; i++)
		groups[i] = (unsigned int)packed[2 * i] * 256 + packed[2 * i + 1];

	for (int i = 0; i < 8; i++)
	{
		if (0 == groups[i])
		{
			if (-1 == run)
			{
				run = i;
				run_len = 0;
			}
			if (++run_len > best_len)
			{
				best = run;
				best_len = run_len;
			}
		}
		else
			run = -1;
	}

	if (2 > best_len)
	{
		for (int i = 0; i < 8; i++)
			zbx_snprintf_alloc(&out, &out_alloc, &out_offset, 0 == i ? "%x" : ":%x", groups[i]);
		return out;
	}

	for (int i = 0; i < best; i++)
		zbx_snprintf_alloc(&out, &out_alloc, &out_offset, 0 == i ? "%x" : ":%x", groups[i]);
	zbx_strcpy_alloc(&out, &out_alloc, &out_offset, "::");
	for (int i = best + best_len; i < 8; i++)
		zbx_snprintf_alloc(&out, &out_alloc, &out_offset, i == best + best_len ? "%x" : ":%x", groups[i]);

	return out;
}

/* one decoded entry of rem_man_addrs: the address text */
static void	topology_addr_decode_entries(const char *entries, zbx_vector_str_t *out)
{
	char	*copy, *p, *entry;

	copy = zbx_strdup(NULL, entries);
	p = copy;

	while (1)
	{
		unsigned int	numbers[64];
		int		count, family;
		unsigned char	octets[16];

		while ('\0' != *p && 0 != isspace((unsigned char)*p))
			p++;
		if ('\0' == *p)
			break;
		entry = p;
		while ('\0' != *p && 0 == isspace((unsigned char)*p))
			p++;
		if ('\0' != *p)
			*p++ = '\0';

		if (0 == strncmp(entry, "lldp:", 5))
		{
			const char	*s = entry + 5;
			int		ok = 1, length;

			count = 0;
			while (1)
			{
				int		digits = 0;
				unsigned int	n = 0;

				while ('0' <= *s && '9' >= *s)
				{
					if (3 < ++digits)
						break;
					n = n * 10 + (unsigned int)(*s - '0');
					s++;
				}
				if (0 == digits || 3 < digits || 255 < n)
				{
					ok = 0;
					break;
				}
				if (64 <= count)
				{
					ok = 0;
					break;
				}
				numbers[count++] = n;
				if ('.' == *s)
				{
					s++;
					continue;
				}
				if ('\0' != *s)
					ok = 0;
				break;
			}
			if (0 == ok)
				continue;

			family = (int)numbers[0];
			length = 1 == family ? 4 : (2 == family ? 16 : 0);
			if (0 == length)
				continue;

			/* numbers[0] is the family; the rest is `count - 1` values */
			if (count - 1 == length)
			{
				for (int i = 0; i < length; i++)
					octets[i] = (unsigned char)numbers[1 + i];
			}
			else if (count - 1 > length && numbers[1] == (unsigned int)(count - 2))
			{
				for (int i = 0; i < length; i++)
					octets[i] = (unsigned char)numbers[2 + i];
				if (!(1 == family && 5 == numbers[1]) && numbers[1] != (unsigned int)length)
					continue;
			}
			else
				continue;
		}
		else if (0 == strncmp(entry, "cdp:", 4))
		{
			const char	*s = entry + 4;

			if ('1' != s[0] || ':' != s[1])
				continue;
			s += 2;
			/* exactly four groups of two hex digits */
			count = 0;
			while (1)
			{
				if (!topology_hex_digit((unsigned char)s[0]) || !topology_hex_digit((unsigned char)s[1]))
				{
					if (0 < count && ':' == s[-1])
						count = 98;	/* an empty or short last group */
					break;
				}
				if (4 <= count)
				{
					count = 99;
					break;
				}
				octets[count++] = (unsigned char)(topology_hex_value((unsigned char)s[0]) * 16 +
						topology_hex_value((unsigned char)s[1]));
				s += 2;
				if (':' == *s)
				{
					s++;
					continue;
				}
				break;
			}
			if (4 != count || '\0' != *s)
				continue;
			family = 1;
		}
		else
			continue;

		if (1 == family)
		{
			zbx_vector_str_append(out, zbx_dsprintf(NULL, "%u.%u.%u.%u", octets[0], octets[1], octets[2],
					octets[3]));
		}
		else
		{
			char	*text = NULL, *ip;
			size_t	alloc = 0, offset = 0;

			for (int i = 0; i < 8; i++)
				zbx_snprintf_alloc(&text, &alloc, &offset, 0 == i ? "%x" : ":%x",
						(unsigned int)octets[2 * i] * 256 + octets[2 * i + 1]);
			ip = zbx_topology_addr_ip_text(text);
			zbx_free(text);
			if (NULL != ip)
				zbx_vector_str_append(out, ip);
		}
	}

	zbx_free(copy);
}

/* packed(): 4 bytes for IPv4 and IPv4-mapped IPv6, 16 bytes for IPv6; returns the length, 0 when not an address */
static int	topology_addr_packed(const char *address, unsigned char *out)
{
	unsigned char	raw[16];

	if (NULL == address)
		return 0;

	if (SUCCEED == zbx_inet_pton(AF_INET, address, raw))
	{
		memcpy(out, raw, 4);
		return 4;
	}
	if (NULL == strchr(address, ':') || SUCCEED != zbx_inet_pton(AF_INET6, address, raw))
		return 0;

	for (int i = 0; i < 10; i++)
	{
		if (0 != raw[i])
		{
			memcpy(out, raw, 16);
			return 16;
		}
	}
	if (0xff == raw[10] && 0xff == raw[11])
	{
		memcpy(out, raw + 12, 4);
		return 4;
	}
	memcpy(out, raw, 16);
	return 16;
}

int	zbx_topology_addr_is_hidden(const char *address)
{
	unsigned char	p[16];
	int		len = topology_addr_packed(address, p), zero = 1;

	if (0 == len)
		return 1;

	if (4 == len)
		return (0 == p[0] && 0 == p[1] && 0 == p[2] && 0 == p[3]) || 0x7f == p[0] || 0xe0 == (p[0] & 0xf0);

	for (int i = 0; i < 16; i++)
	{
		if (0 != p[i])
			zero = 0;
	}
	if (0 != zero)
		return 1;

	zero = 1;
	for (int i = 0; i < 15; i++)
	{
		if (0 != p[i])
			zero = 0;
	}
	return (0 != zero && 1 == p[15]) || 0xff == p[0];
}

int	zbx_topology_addr_is_link_local(const char *address)
{
	unsigned char	p[16];
	int		len = topology_addr_packed(address, p);

	if (0 == len)
		return 0;

	if (4 == len)
		return 0xa9 == p[0] && 0xfe == p[1];

	return 0xfe == p[0] && 0x80 == (p[1] & 0xc0);
}

int	zbx_topology_addr_counts_as_identity(const char *address)
{
	return 0 == zbx_topology_addr_is_hidden(address) && 0 == zbx_topology_addr_is_link_local(address);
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
		topology_addr_decode_entries(s, &entries);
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
		char	*text = zbx_topology_addr_ip_text(s);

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

char	*zbx_topology_addr_sort_key(const char *address)
{
	unsigned char	raw[16], p[16];
	int		len = 0;
	char		*out = NULL;
	size_t		alloc = 0, offset = 0;

	if (SUCCEED == zbx_inet_pton(AF_INET, address, raw))
	{
		len = 4;
		memcpy(p, raw, 4);
	}
	else if (NULL != strchr(address, ':') && SUCCEED == zbx_inet_pton(AF_INET6, address, raw))
	{
		len = 16;
		memcpy(p, raw, 16);
	}

	zbx_snprintf_alloc(&out, &alloc, &offset, "%c%c", 0 != zbx_topology_addr_is_link_local(address) ? '1' : '0',
			4 == len ? '4' : '6');

	if (0 == len)
		zbx_strcpy_alloc(&out, &alloc, &offset, address);
	else
	{
		for (int i = 0; i < len; i++)
			zbx_snprintf_alloc(&out, &alloc, &offset, "%02x", p[i]);
	}

	return out;
}
