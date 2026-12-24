/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

#include "zbxcommon.h"
#include "zbxcomms.h"
#include "zbxregexp.h"
#include "zbxstr.h"

#include "topology_normalize.h"
#include "topology_normalize_tables.h"

#include <ctype.h>
#include <limits.h>
#include <string.h>

static int	topology_is_hex(char c)
{
	return (('0' <= c && '9' >= c) || ('a' <= c && 'f' >= c) || ('A' <= c && 'F' >= c));
}

static int	topology_hex_value(char c)
{
	if ('0' <= c && '9' >= c)
		return c - '0';
	if ('a' <= c && 'f' >= c)
		return c - 'a' + 10;
	return c - 'A' + 10;
}

static int	topology_is_space(char c)
{
	return ' ' == c || '\t' == c || '\n' == c || '\v' == c || '\f' == c || '\r' == c;
}

static int	topology_ascii_equal(const char *a, const char *b)
{
	while ('\0' != *a && '\0' != *b)
	{
		if (tolower((unsigned char)*a) != tolower((unsigned char)*b))
			return 0;
		a++;
		b++;
	}
	return '\0' == *a && '\0' == *b;
}

char	*zbx_topology_normalize_clean_len(const char *value, size_t value_len)
{
	char	*clean;
	size_t	len = value_len;
	int	changed;

	if (NULL == value || 0 == value_len)
		return NULL;

	clean = (char *)zbx_malloc(NULL, value_len + 1);
	memcpy(clean, value, value_len);
	clean[value_len] = '\0';
	do
	{
		size_t	before_len = len;
		char	*before = (char *)zbx_malloc(NULL, len + 1);

		memcpy(before, clean, len);
		before[len] = '\0';
		while (0 < len && ('\0' == clean[len - 1] || topology_is_space(clean[len - 1])))
			clean[--len] = '\0';
		if (0 < len && topology_is_space(clean[0]))
		{
			size_t	start = 0;
			while (start < len && topology_is_space(clean[start]))
				start++;
			memmove(clean, clean + start, len - start);
			len -= start;
		}

		if (2 <= len && '"' == clean[0] && '"' == clean[len - 1])
		{
			clean[len - 1] = '\0';
			memmove(clean, clean + 1, len - 2);
			len -= 2;
		}
		else if (2 <= len && '\'' == clean[0] && '\'' == clean[len - 1])
		{
			clean[len - 1] = '\0';
			memmove(clean, clean + 1, len - 2);
			len -= 2;
		}
		else if (6 <= len && 0 == strncmp(clean, "\xe2\x80\x9c", 3) && 0 == strncmp(clean + len - 3, "\xe2\x80\x9d", 3))
		{
			clean[len - 3] = '\0';
			memmove(clean, clean + 3, len - 6);
			len -= 6;
		}

		while (0 < len && topology_is_space(clean[len - 1]))
			clean[--len] = '\0';

		if (0 < len && topology_is_space(clean[0]))
		{
			size_t	start = 0;
			while (start < len && topology_is_space(clean[start]))
				start++;
			memmove(clean, clean + start, len - start);
			len -= start;
		}
		changed = before_len != len || 0 != memcmp(before, clean, len);
		zbx_free(before);
	}
	while (0 != changed);

	if (0 == len)
	{
		zbx_free(clean);
		return NULL;
	}
	clean[len] = '\0';

	return clean;
}

char	*zbx_topology_normalize_clean(const char *value)
{
	return NULL == value ? NULL : zbx_topology_normalize_clean_len(value, strlen(value));
}

char	*zbx_topology_normalize_name_key_len(const char *value, size_t value_len)
{
	char	*key, *p, *q;
	size_t	len;

	if (NULL == (key = zbx_topology_normalize_clean_len(value, value_len)))
		return NULL;

	for (p = key; '\0' != *p; p++)
	{
		if ('A' <= *p && 'Z' >= *p)
			*p = (char)(*p - 'A' + 'a');
	}

	p = key;
	while (('a' <= *p && 'z' >= *p) || '-' == *p)
		p++;
	q = p;
	while (topology_is_space(*q))
		q++;
	if (p != key && q != p && '0' <= *q && '9' >= *q)
		memmove(p, q, strlen(q) + 1);

	len = strlen(key);
	for (size_t i = 0; NULL != topo_port_forms[i].long_form; i++)
	{
		size_t	prefix_len = strlen(topo_port_forms[i].long_form);

		if (prefix_len < len && 0 == strncmp(key, topo_port_forms[i].long_form, prefix_len) &&
				'0' <= key[prefix_len] && '9' >= key[prefix_len])
		{
			char	*short_key = zbx_dsprintf(NULL, "%s%s", topo_port_forms[i].short_form, key + prefix_len);
			zbx_free(key);
			return short_key;
		}
	}

	return key;
}

char	*zbx_topology_normalize_name_key(const char *value)
{
	return NULL == value ? NULL : zbx_topology_normalize_name_key_len(value, strlen(value));
}

char	*zbx_topology_normalize_device_name_key(const char *value)
{
	char	*key, *group, *dot;
	size_t	len;
	int	all_numeric = 1;

	if (NULL == (key = zbx_topology_normalize_clean(value)))
		return NULL;

	for (char *p = key; '\0' != *p; p++)
	{
		if ('A' <= *p && 'Z' >= *p)
			*p = (char)(*p - 'A' + 'a');
	}

	len = strlen(key);
	if (0 < len && ')' == key[len - 1] && NULL != (group = strrchr(key, '(')) && group > key)
	{
		*group = '\0';
		len = strlen(key);
		while (0 < len && topology_is_space(key[len - 1]))
			key[--len] = '\0';
	}

	/* Preserve the Cisco dotted MAC in names such as APa0b1.c2d3.e4f5.domain. */
	for (char *p = key; '\0' != *p; p++)
	{
		if (4 <= strlen(p) && 0 != strspn(p, "0123456789abcdef") &&
				4 == strspn(p, "0123456789abcdef") && '.' == p[4] &&
				4 == strspn(p + 5, "0123456789abcdef") && '.' == p[9] &&
				4 == strspn(p + 10, "0123456789abcdef"))
		{
			char	*end = p + 14;
			if ('\0' == *end || '.' == *end)
			{
				if ('.' == *end)
					*end = '\0';
				return key;
			}
		}
	}

	for (char *p = key; '\0' != *p; p++)
	{
		if (('.' != *p) && ('0' > *p || '9' < *p))
			all_numeric = 0;
	}
	if (0 == all_numeric && NULL != (dot = strchr(key, '.')) && dot != key)
		*dot = '\0';

	return key;
}

static int	topology_mac_octets(const char *value, unsigned char octets[16], int *octets_num, int allow_bare)
{
	const char	*p = value;
	char		separator = '\0';
	int		count = 0;

	if (NULL == value || '\0' == *value)
		return FAIL;

	/* Cisco xxxx.xxxx.xxxx form; count any whole number of groups for validity checks. */
	if (NULL != strchr(value, '.'))
	{
		size_t	len = strlen(value);
		if (len < 9 || 0 != (len + 1) % 5 || 16 < (len + 1) / 5 * 2)
			return FAIL;
		for (size_t i = 0; i < len; i++)
		{
			if (0 == (i + 1) % 5)
			{
				if ('.' != value[i])
					return FAIL;
			}
			else if (0 == topology_is_hex(value[i]))
				return FAIL;
		}
		count = (int)((len + 1) / 5 * 2);
		for (int i = 0; i < count; i++)
		{
			int	pos = (i / 2) * 5 + (i % 2) * 2;
			octets[i] = (unsigned char)(topology_hex_value(value[pos]) * 16 + topology_hex_value(value[pos + 1]));
		}
		*octets_num = count;
		return 2 <= count ? SUCCEED : FAIL;
	}

	if (0 != allow_bare && 12 == strlen(value) && 12 == strspn(value, "0123456789abcdefABCDEF"))
	{
		for (int i = 0; i < 6; i++)
			octets[i] = (unsigned char)(topology_hex_value(value[i * 2]) * 16 + topology_hex_value(value[i * 2 + 1]));
		*octets_num = 6;
		return SUCCEED;
	}

	while ('\0' != *p)
	{
		int	digits = 0, number = 0;

		while (topology_is_hex(*p) && digits < 3)
		{
			number = number * 16 + topology_hex_value(*p++);
			digits++;
		}
		if (0 == digits || 2 < digits || 255 < number || count >= 16)
			return FAIL;
		octets[count++] = (unsigned char)number;
		if ('\0' == *p)
			break;
		if (':' != *p && '-' != *p)
			return FAIL;
		if ('\0' == separator)
			separator = *p;
		else if (separator != *p)
			return FAIL;
		if ('-' == separator && 2 != digits)
			return FAIL;
		p++;
		if ('\0' == *p)
			return FAIL;
		if ('-' == *p && 2 != digits)
			return FAIL;
	}
	if (count < 2)
		return FAIL;
	*octets_num = count;
	return SUCCEED;
}

char	*zbx_topology_normalize_mac(const char *value, int allow_bare)
{
	unsigned char	octets[16];
	int		octets_num;
	char		*result;

	if (SUCCEED != topology_mac_octets(value, octets, &octets_num, allow_bare) || 6 != octets_num)
		return NULL;

	result = zbx_dsprintf(NULL, "%02x:%02x:%02x:%02x:%02x:%02x", octets[0], octets[1], octets[2], octets[3],
			octets[4], octets[5]);
	return result;
}

int	zbx_topology_normalize_is_placeholder_mac(const char *value)
{
	return (NULL != value && (0 != topology_ascii_equal(value, "00:00:00:00:00:00") ||
			0 != topology_ascii_equal(value, "ff:ff:ff:ff:ff:ff")));
}

char	*zbx_topology_normalize_ip(const char *value)
{
	unsigned char	addr4[16], addr6[16];
	char		text[INET6_ADDRSTRLEN], *result;

	if (NULL == value || '\0' == *value)
		return NULL;

	if (SUCCEED == zbx_inet_pton(AF_INET, value, addr4))
		return zbx_dsprintf(NULL, "%u.%u.%u.%u", addr4[0], addr4[1], addr4[2], addr4[3]);

	/* IPv6 text is read in every build (no HAVE_IPV6 here: the result of a run must not depend on a build option, task 195, D103 item 18) */
	if (SUCCEED != zbx_inet_pton(AF_INET6, value, addr6))
		return NULL;

	/* RFC 5952: compress the longest run of at least two zero groups, leftmost on a tie. */
	unsigned short	groups[8];
	int		best = -1, best_len = 0, run = -1, run_len = 0;
	char		*write;

	for (int i = 0; i < 8; i++)
	{
		groups[i] = (unsigned short)(((unsigned int)addr6[i * 2] << 8) | addr6[i * 2 + 1]);
		if (0 == groups[i])
		{
			if (-1 == run)
				run = i;
			if (++run_len > best_len)
			{
				best = run;
				best_len = run_len;
			}
		}
		else
		{
			run = -1;
			run_len = 0;
		}
	}
	if (best_len < 2)
		best = -1;

	write = text;
	for (int i = 0; i < 8; )
	{
		if (i == best)
		{
			*write++ = ':';
			*write++ = ':';
			i += best_len;
			if (8 == i)
				break;
		}
	else
	{
		if (write != text && ':' != write[-1])
			*write++ = ':';
		char	group[5];
		zbx_snprintf(group, sizeof(group), "%x", groups[i]);
		memcpy(write, group, strlen(group));
		write += strlen(group);
		i++;
	}
	}
	*write = '\0';
	result = zbx_strdup(NULL, text);
	return result;
}

int	zbx_topology_normalize_numeric_id(const char *value, int *number)
{
	char	*clean;
	int	result = 0;
	size_t	len;

	if (NULL == (clean = zbx_topology_normalize_clean(value)))
		return FAIL;
	len = strlen(clean);
	if (1 > len || 10 < len)
		goto out;
	for (size_t i = 0; i < len; i++)
	{
		if ('0' > clean[i] || '9' < clean[i])
			goto out;
		if (INT_MAX / 10 < result || (INT_MAX / 10 == result && INT_MAX % 10 < clean[i] - '0'))
			goto out;
		result = result * 10 + clean[i] - '0';
	}
	if (0 == result)
		goto out;
	*number = result;
	zbx_free(clean);
	return SUCCEED;
out:
	zbx_free(clean);
	return FAIL;
}

char	*zbx_topology_normalize_text_or_hex(const unsigned char *value, size_t value_len)
{
	size_t	text_len = value_len;
	int	valid = 1;
	char	*result;

	while (0 < text_len && 0 == value[text_len - 1])
		text_len--;
	for (size_t i = 0; i < text_len; )
	{
		unsigned char	c = value[i];
		unsigned int	cp;
		size_t		width;

		if (c < 0x80)
		{
			cp = c;
			width = 1;
		}
		else if (0xc2 <= c && 0xdf >= c && i + 1 < text_len && 0x80 <= value[i + 1] && 0xbf >= value[i + 1])
		{
			cp = ((unsigned int)(c & 0x1f) << 6) | (value[i + 1] & 0x3f);
			width = 2;
		}
		else if (0xe0 <= c && 0xef >= c && i + 2 < text_len && 0x80 <= value[i + 1] && 0xbf >= value[i + 1] &&
				0x80 <= value[i + 2] && 0xbf >= value[i + 2] && !(0xe0 == c && 0x80 > value[i + 1]) &&
				!(0xed == c && 0xa0 <= value[i + 1]))
		{
			cp = ((unsigned int)(c & 0x0f) << 12) | ((unsigned int)(value[i + 1] & 0x3f) << 6) | (value[i + 2] & 0x3f);
			width = 3;
		}
		else if (0xf0 <= c && 0xf4 >= c && i + 3 < text_len && 0x80 <= value[i + 1] && 0xbf >= value[i + 1] &&
				0x80 <= value[i + 2] && 0xbf >= value[i + 2] && 0x80 <= value[i + 3] && 0xbf >= value[i + 3] &&
				!(0xf0 == c && 0x90 > value[i + 1]) && !(0xf4 == c && 0x90 <= value[i + 1]))
		{
			cp = ((unsigned int)(c & 0x07) << 18) | ((unsigned int)(value[i + 1] & 0x3f) << 12) |
					((unsigned int)(value[i + 2] & 0x3f) << 6) | (value[i + 3] & 0x3f);
			width = 4;
		}
		else
		{
			valid = 0;
			break;
		}

		if ((0 <= cp && 0x08 >= cp) || (0x0a <= cp && 0x1f >= cp) || (0x7f <= cp && 0x9f >= cp))
		{
			valid = 0;
			break;
		}
		i += width;
	}

	if (0 == valid)
	{
		result = (char *)zbx_malloc(NULL, value_len * 3 + 1);
		char	*write = result;
		for (size_t i = 0; i < value_len; i++)
		{
			if (0 != i)
				*write++ = ':';
			zbx_snprintf(write, 3, "%02x", value[i]);
			write += 2;
		}
		*write = '\0';
		return result;
	}
	result = (char *)zbx_malloc(NULL, text_len + 1);
	memcpy(result, value, text_len);
	result[text_len] = '\0';
	return result;
}

int	zbx_topology_normalize_port_mac(const char *mac, const char *const *port_macs, int port_macs_num, int *port_index)
{
	char	*normal;
	if (NULL == mac || 0 != zbx_topology_normalize_is_placeholder_mac(mac) ||
			NULL == (normal = zbx_topology_normalize_mac(mac, 0)))
		return FAIL;
	if (0 != strcmp(mac, normal))
	{
		zbx_free(normal);
		return FAIL;
	}
	zbx_free(normal);

	int	found = -1;
	for (int i = 0; i < port_macs_num; i++)
	{
		if (NULL != port_macs[i] && 0 == strcmp(mac, port_macs[i]))
		{
			if (-1 != found)
				return FAIL;
			found = i;
		}
	}
	if (-1 == found)
		return FAIL;
	*port_index = found;
	return SUCCEED;
}

char	*zbx_topology_normalize_cdp_device_id(const char *value, char **kind)
{
	char	*clean, *mac, *name_key;
	*kind = NULL;
	if (NULL == (clean = zbx_topology_normalize_clean(value)))
	{
		*kind = zbx_strdup(NULL, "none");
		return NULL;
	}
	if (3 <= strlen(clean) && 's' == tolower((unsigned char)clean[0]) && 'e' == tolower((unsigned char)clean[1]) &&
			'p' == tolower((unsigned char)clean[2]) && 15 == strlen(clean))
		mac = zbx_topology_normalize_mac(clean + 3, 1);
	else
		mac = zbx_topology_normalize_mac(clean, 1);
	if (NULL != mac)
	{
		zbx_free(clean);
		if (zbx_topology_normalize_is_placeholder_mac(mac))
		{
			zbx_free(mac);
			*kind = zbx_strdup(NULL, "none");
			return NULL;
		}
		*kind = zbx_strdup(NULL, "mac");
		return mac;
	}

	name_key = zbx_topology_normalize_device_name_key(clean);
	for (size_t i = 0; NULL != topo_default_names[i].kind; i++)
	{
		if (0 == strcmp(topo_default_names[i].kind, "exact") && 0 == strcmp(name_key, topo_default_names[i].value))
		{
			zbx_free(name_key);
			*kind = zbx_strdup(NULL, "name");
			return clean;
		}
		if (0 == strcmp(topo_default_names[i].kind, "regex") && NULL != zbx_regexp_match_full(name_key,
				topo_default_names[i].value, NULL))
		{
			zbx_free(name_key);
			*kind = zbx_strdup(NULL, "name");
			return clean;
		}
	}
	*kind = zbx_strdup(NULL, "key");
	zbx_free(clean);
	return name_key;
}

/* SUCCEED when the text is an IPv4 or IPv6 address; an IPv4-mapped one counts as IPv4 */
int	zbx_topology_normalize_address_flags(const char *address, int *family, int *hidden, int *link_local)
{
	unsigned char	addr4[16], addr6[16];

	if (SUCCEED == zbx_inet_pton(AF_INET, address, addr4))
	{
		*family = 4;
		*hidden = (0 == memcmp(addr4, "\0\0\0\0", 4) || 127 == addr4[0] || 224 <= addr4[0] && 239 >= addr4[0]);
		*link_local = 169 == addr4[0] && 254 == addr4[1];
		return SUCCEED;
	}
	if (SUCCEED != zbx_inet_pton(AF_INET6, address, addr6))
		return FAIL;
	if (0 == memcmp(addr6, "\0\0\0\0\0\0\0\0\0\0\xff\xff", 12))
	{
		*family = 4;
		*hidden = (0 == memcmp(addr6 + 12, "\0\0\0\0", 4) || 127 == addr6[12] ||
				224 <= addr6[12] && 239 >= addr6[12]);
		*link_local = 169 == addr6[12] && 254 == addr6[13];
		return SUCCEED;
	}
	*family = 6;
	*hidden = (0 == memcmp(addr6, "\0\0\0\0\0\0\0\0\0\0\0\0\0\0\0\0", 16) ||
			0 == memcmp(addr6, "\0\0\0\0\0\0\0\0\0\0\0\0\0\0\0\1", 16) || 0xff == addr6[0]);
	*link_local = 0xfe == addr6[0] && 0x80 == (addr6[1] & 0xc0);
	return SUCCEED;
}

static char	*topology_decode_address_entry(const char *entry, int *family)
{
	unsigned char	octets[16];
	int		values[18], count = 0;
	const char	*p;

	if (0 == strncmp(entry, "cdp:", 4))
	{
		p = entry + 4;
		if ('1' != *p++ || ':' != *p++)
			return NULL;
		for (int i = 0; i < 4; i++)
		{
			if (0 == topology_is_hex(p[0]) || 0 == topology_is_hex(p[1]) || (i < 3 && ':' != p[2]) ||
					(3 == i && '\0' != p[2]))
				return NULL;
			octets[i] = (unsigned char)(topology_hex_value(p[0]) * 16 + topology_hex_value(p[1]));
			p += 2;
			if (i < 3)
				p++;
		}
		*family = 4;
		return zbx_dsprintf(NULL, "%u.%u.%u.%u", octets[0], octets[1], octets[2], octets[3]);
	}
	if (0 != strncmp(entry, "lldp:", 5))
		return NULL;

	p = entry + 5;
	while ('\0' != *p)
	{
		int	n = 0, digits = 0;
		while ('0' <= *p && '9' >= *p && digits < 4)
		{
			n = n * 10 + *p++ - '0';
			digits++;
		}
		if (0 == digits || 3 < digits || 255 < n || count >= (int)ARRSIZE(values))
			return NULL;
		values[count++] = n;
		if ('\0' == *p)
			break;
		if ('.' != *p++)
			return NULL;
		if ('\0' == *p)
			return NULL;
	}
	if (0 == count || (1 != values[0] && 2 != values[0]))
		return NULL;
	*family = 1 == values[0] ? 4 : 6;
	int	length = 4 == *family ? 4 : 16;
	int	offset = 1;
	if (count != length + 1)
	{
		if (count <= length + 1 || values[1] != count - 2 ||
				!((4 == *family && 5 == values[1]) || length == values[1]))
			return NULL;
		offset = 2;
	}
	if (count - offset != (4 == *family && 2 == offset && 5 == values[1] ? 5 : length))
		return NULL;
	for (int i = 0; i < length; i++)
		octets[i] = (unsigned char)values[offset + i];
	if (4 == *family)
		return zbx_dsprintf(NULL, "%u.%u.%u.%u", octets[0], octets[1], octets[2], octets[3]);
	char	address[40];
	char	*write = address;
	for (int i = 0; i < 8; i++)
	{
		if (0 != i)
			*write++ = ':';
		zbx_snprintf(write, sizeof(address) - (size_t)(write - address), "%x",
				(unsigned int)(((unsigned int)octets[i * 2] << 8) | octets[i * 2 + 1]));
		write += strlen(write);
	}
	return zbx_topology_normalize_ip(address);
}

/* the addresses of the entries of rem_man_addrs that can be decoded, in their order, repeats kept */
void	zbx_topology_normalize_address_entries(const char *entries, zbx_vector_str_t *out)
{
	char	*copy, *p, *entry, *address;
	int	family;

	copy = zbx_strdup(NULL, entries);
	p = copy;
	while ('\0' != *p)
	{
		while (topology_is_space(*p))
			p++;
		if ('\0' == *p)
			break;
		entry = p;
		while ('\0' != *p && 0 == topology_is_space(*p))
			p++;
		if ('\0' != *p)
			*p++ = '\0';
		if (NULL != (address = topology_decode_address_entry(entry, &family)))
			zbx_vector_str_append(out, address);
	}
	zbx_free(copy);
}

char	*zbx_topology_normalize_management_address(const char *entries)
{
	char			*first_v4 = NULL, *first_v6 = NULL, *first_link_local = NULL, *chosen = NULL;
	zbx_vector_str_t	addresses;

	if (NULL == entries || '\0' == *entries)
		return NULL;
	zbx_vector_str_create(&addresses);
	zbx_topology_normalize_address_entries(entries, &addresses);
	for (int i = 0; i < addresses.values_num; i++)
	{
		int	family, hidden, link_local;
		char	*address = addresses.values[i];

		if (SUCCEED == zbx_topology_normalize_address_flags(address, &family, &hidden, &link_local) && 0 == hidden)
		{
			if (0 != link_local)
			{
				if (NULL == first_link_local)
					first_link_local = address;
				else
					zbx_free(address);
			}
			else if (4 == family)
			{
				if (NULL == first_v4)
					first_v4 = address;
				else
					zbx_free(address);
			}
			else
			{
				if (NULL == first_v6)
					first_v6 = address;
				else
					zbx_free(address);
			}
		}
		else
			zbx_free(address);
	}
	zbx_vector_str_destroy(&addresses);
	chosen = NULL != first_v4 ? first_v4 : NULL != first_v6 ? first_v6 : first_link_local;
	if (first_v4 != chosen)
		zbx_free(first_v4);
	if (first_v6 != chosen)
		zbx_free(first_v6);
	if (first_link_local != chosen)
		zbx_free(first_link_local);
	return chosen;
}

typedef struct
{
	char		*name;
	char		*raw;
	char		*value;
	zbx_json_type_t	type;
	int		active;
	int		changed;
}
topology_json_pair_t;

static int	topology_json_pair_find(topology_json_pair_t *pairs, int pairs_num, const char *name)
{
	for (int i = 0; i < pairs_num; i++)
	{
		if (0 == strcmp(pairs[i].name, name))
			return i;
	}
	return -1;
}

static const char	*topology_json_pair_value(topology_json_pair_t *pairs, int pairs_num, const char *name)
{
	int	index = topology_json_pair_find(pairs, pairs_num, name);
	return (-1 == index || ZBX_JSON_TYPE_STRING != pairs[index].type || 0 == pairs[index].active) ? NULL : pairs[index].value;
}

static void	topology_json_pair_set(topology_json_pair_t *pairs, int *pairs_num, const char *name, const char *value,
		zbx_json_type_t type)
{
	int	index = topology_json_pair_find(pairs, *pairs_num, name);

	if (-1 == index)
	{
		index = (*pairs_num)++;
		memset(&pairs[index], 0, sizeof(pairs[index]));
		pairs[index].name = zbx_strdup(NULL, name);
		pairs[index].active = 1;
	}
	zbx_free(pairs[index].value);
	pairs[index].value = ZBX_JSON_TYPE_STRING == type ? zbx_strdup(NULL, value) : NULL;
	pairs[index].type = type;
	pairs[index].changed = 1;
	pairs[index].active = 1;
}

static void	topology_json_pair_remove(topology_json_pair_t *pairs, int pairs_num, const char *name)
{
	int	index = topology_json_pair_find(pairs, pairs_num, name);
	if (-1 != index)
		pairs[index].active = 0;
}

static void	topology_trim_end(char *value, const char *chars)
{
	size_t	len = strlen(value);
	while (0 < len && NULL != strchr(chars, value[len - 1]))
		value[--len] = '\0';
}

static int	topology_row_normalize_mac_field(topology_json_pair_t *pairs, int pairs_num, const char *field,
		int strict, int invalid_chassis, int bare, int *chassis_invalid, char **problem)
{
	int	index = topology_json_pair_find(pairs, pairs_num, field), octets_num = 0;
	unsigned char	octets[16];
	char	*normal;

	if (-1 == index || 0 == pairs[index].active || ZBX_JSON_TYPE_STRING != pairs[index].type || '\0' == *pairs[index].value)
		return SUCCEED;
	if (SUCCEED != topology_mac_octets(pairs[index].value, octets, &octets_num, bare))
		return SUCCEED;
	if (6 != octets_num)
	{
		if (0 != invalid_chassis)
		{
			*chassis_invalid = 1;
			return SUCCEED;
		}
		if (0 != strict)
		{
			*problem = zbx_dsprintf(NULL, "%s: a MAC of the wrong length", field);
			return FAIL;
		}
		return SUCCEED;
	}
	normal = zbx_topology_normalize_mac(pairs[index].value, bare);
	if (NULL != normal)
	{
		topology_json_pair_set(pairs, &pairs_num, field, normal, ZBX_JSON_TYPE_STRING);
		zbx_free(normal);
	}
	return SUCCEED;
}

char	*zbx_topology_normalize_row_json(const char *row, char **problem)
{
	struct zbx_json_parse	jp;
	const char		*p = NULL;
	char			*name = NULL, *decoded = NULL;
	size_t			name_alloc = 0, decoded_alloc = 0;
	topology_json_pair_t	pairs[128];
	int			pairs_num = 0, ret = FAIL, chassis_invalid = 0;
	char			*result = NULL;
	zbx_json_type_t		type;

	*problem = NULL;
	memset(pairs, 0, sizeof(pairs));
	if (SUCCEED != zbx_json_open(row, &jp))
	{
		*problem = zbx_strdup(NULL, "not an object");
		return NULL;
	}
	while (NULL != (p = zbx_json_pair_next_dyn(&jp, p, &name, &name_alloc)))
	{
		const char	*next;
		if (128 <= pairs_num || NULL == (next = zbx_json_decodevalue_dyn(p, &decoded, &decoded_alloc, &type)))
			goto out;
		pairs[pairs_num].name = zbx_strdup(NULL, name);
		size_t	raw_len = (size_t)(next - p);
		pairs[pairs_num].raw = (char *)zbx_malloc(NULL, raw_len + 1);
		memcpy(pairs[pairs_num].raw, p, raw_len);
		pairs[pairs_num].raw[raw_len] = '\0';
		pairs[pairs_num].value = ZBX_JSON_TYPE_STRING == type ? zbx_strdup(NULL, decoded) : NULL;
		pairs[pairs_num].type = type;
		pairs[pairs_num].active = 1;
		pairs_num++;
		p = next;
	}
	if (ZBX_JSON_TYPE_OBJECT != zbx_json_valuetype(jp.start))
	{
		*problem = zbx_strdup(NULL, "not an object");
		goto out;
	}
	ret = SUCCEED;

	for (int i = 0; i < pairs_num; i++)
	{
		if (ZBX_JSON_TYPE_STRING == pairs[i].type &&
				(0 == strcmp(pairs[i].name, "loc_chassis") || 0 == strcmp(pairs[i].name, "mac") ||
				 0 == strcmp(pairs[i].name, "rem_chassis") || 0 == strcmp(pairs[i].name, "rem_port") ||
				 0 == strcmp(pairs[i].name, "rem_mgmt_ip") || 0 == strcmp(pairs[i].name, "rem_chassis_type") ||
				 0 == strcmp(pairs[i].name, "rem_port_type")))
		{
			topology_trim_end(pairs[i].value, " ");
			pairs[i].changed = 1;
		}
		if (ZBX_JSON_TYPE_STRING == pairs[i].type &&
				(0 == strcmp(pairs[i].name, "name") || 0 == strcmp(pairs[i].name, "descr") ||
				 0 == strcmp(pairs[i].name, "if_name") || 0 == strcmp(pairs[i].name, "rem_sysname") ||
				 0 == strcmp(pairs[i].name, "rem_port_desc") || 0 == strcmp(pairs[i].name, "loc_port_desc") ||
				 0 == strcmp(pairs[i].name, "rem_sys_desc") ||
				 0 == strcmp(pairs[i].name, "loc_sysname")))
		{
			char	*clean = zbx_topology_normalize_clean(pairs[i].value);
			if (NULL == clean)
				pairs[i].active = 0;
			else
			{
				zbx_free(pairs[i].value);
				pairs[i].value = clean;
				pairs[i].changed = 1;
			}
		}
	}

	/* D84 (normalization 0.26 §4.1): 12 hex digits without separators are a MAC where the field is known to be one:
	   `mac` by its kind, loc_chassis only with the subtype macAddress; else they are text */
	{
		const char	*loc_chassis_type = topology_json_pair_value(pairs, pairs_num, "loc_chassis_type");
		int		loc_bare = NULL != loc_chassis_type && 0 == strcmp(loc_chassis_type, "macAddress");

		if (FAIL == topology_row_normalize_mac_field(pairs, pairs_num, "loc_chassis", 0, 0, loc_bare,
				&chassis_invalid, problem) ||
				FAIL == topology_row_normalize_mac_field(pairs, pairs_num, "mac", 1, 0, 1,
				&chassis_invalid, problem))
			goto out;
	}
	{
		const char	*loc_chassis = topology_json_pair_value(pairs, pairs_num, "loc_chassis");
		char		*normal = zbx_topology_normalize_mac(loc_chassis, 0);
		if (NULL != normal && 0 != zbx_topology_normalize_is_placeholder_mac(normal))
			topology_json_pair_remove(pairs, pairs_num, "loc_chassis");
		zbx_free(normal);
	}

	for (int i = 0; i < 2; i++)
	{
		const char	*field = 0 == i ? "rem_chassis" : "rem_port";
		const char	*type_field = 0 == i ? "rem_chassis_type" : "rem_port_type";
		const char	*value = topology_json_pair_value(pairs, pairs_num, field);
		const char	*type_value = topology_json_pair_value(pairs, pairs_num, type_field);
		if (NULL == value || '\0' == *value)
			continue;
		if (0 == i && NULL != type_value && 0 == strcmp(type_value, "macAddress"))
		{
			if (FAIL == topology_row_normalize_mac_field(pairs, pairs_num, field, 0, 1, 1, &chassis_invalid, problem))
				goto out;
		}
		else if (NULL != type_value && 0 == strcmp(type_value, "macAddress"))
		{
			if (FAIL == topology_row_normalize_mac_field(pairs, pairs_num, field, 1, 0, 1, &chassis_invalid, problem))
				goto out;
		}
		else if (NULL != type_value && 0 == strcmp(type_value, "networkAddress") && 0 == i)
		{
			char	*ip = zbx_topology_normalize_ip(value);
			if (NULL != ip)
			{
				topology_json_pair_set(pairs, &pairs_num, field, ip, ZBX_JSON_TYPE_STRING);
				zbx_free(ip);
			}
		}
		else
		{
			char	*clean = zbx_topology_normalize_clean(value);
			if (NULL == clean)
				topology_json_pair_remove(pairs, pairs_num, field);
			else
			{
				topology_json_pair_set(pairs, &pairs_num, field, clean, ZBX_JSON_TYPE_STRING);
				zbx_free(clean);
			}
		}
	}

	{
		const char	*source = topology_json_pair_value(pairs, pairs_num, "source");
		const char	*sysname = topology_json_pair_value(pairs, pairs_num, "rem_sysname");
		const char	*chassis = topology_json_pair_value(pairs, pairs_num, "rem_chassis");
		if ((NULL == source || 0 == strcmp(source, "cdp")) && (NULL == chassis || '\0' == *chassis) && NULL != sysname)
		{
			char	*kind, *id = zbx_topology_normalize_cdp_device_id(sysname, &kind);
			if (0 == strcmp(kind, "mac"))
			{
				topology_json_pair_set(pairs, &pairs_num, "rem_chassis", id, ZBX_JSON_TYPE_STRING);
				topology_json_pair_set(pairs, &pairs_num, "rem_chassis_type", "macAddress", ZBX_JSON_TYPE_STRING);
				topology_json_pair_remove(pairs, pairs_num, "rem_sysname");
			}
			else if (0 == strcmp(kind, "none"))
				topology_json_pair_remove(pairs, pairs_num, "rem_sysname");
			zbx_free(kind);
			zbx_free(id);
		}
	}

	{
		const char	*loc_port_id = topology_json_pair_value(pairs, pairs_num, "loc_port_id");
		const char	*loc_port_id_type = topology_json_pair_value(pairs, pairs_num, "loc_port_id_type");
		if (NULL != loc_port_id)
		{
			if (NULL != loc_port_id_type && 0 == strcmp(loc_port_id_type, "macAddress"))
			{
				char	*mac = zbx_topology_normalize_mac(loc_port_id, 1);
				if (NULL != mac)
				{
					topology_json_pair_set(pairs, &pairs_num, "loc_port_id", mac, ZBX_JSON_TYPE_STRING);
					zbx_free(mac);
				}
			}
			else
			{
				char	*clean = zbx_topology_normalize_clean(loc_port_id);
				if (NULL == clean)
					topology_json_pair_remove(pairs, pairs_num, "loc_port_id");
				else
				{
					topology_json_pair_set(pairs, &pairs_num, "loc_port_id", clean, ZBX_JSON_TYPE_STRING);
					zbx_free(clean);
				}
			}
		}
	}

	{
		const char	*mgmt = topology_json_pair_value(pairs, pairs_num, "rem_mgmt_ip");
		if (NULL != mgmt && '\0' != *mgmt)
		{
			char	*ip = zbx_topology_normalize_ip(mgmt);
			if (NULL == ip)
			{
				*problem = zbx_strdup(NULL, "rem_mgmt_ip: not an IP address");
				ret = FAIL;
				goto out;
			}
			topology_json_pair_set(pairs, &pairs_num, "rem_mgmt_ip", ip, ZBX_JSON_TYPE_STRING);
			zbx_free(ip);
		}
		else if (NULL == mgmt || '\0' == *mgmt)
		{
			const char	*entries = topology_json_pair_value(pairs, pairs_num, "rem_man_addrs");
			char		*ip = zbx_topology_normalize_management_address(entries);
			if (NULL != ip)
			{
				topology_json_pair_set(pairs, &pairs_num, "rem_mgmt_ip", ip, ZBX_JSON_TYPE_STRING);
				zbx_free(ip);
			}
		}
	}

	{
		int	index = topology_json_pair_find(pairs, pairs_num, "rem_man_addrs");
		if (-1 != index && ZBX_JSON_TYPE_STRING != pairs[index].type)
			topology_json_pair_remove(pairs, pairs_num, "rem_man_addrs");
	}

	/* normalization 4.12 (D200): a neighbor with no chassis, name and address that can match is known by the MAC
	   address of its port; rem_port and its type stay */
	{
		const char	*chassis = topology_json_pair_value(pairs, pairs_num, "rem_chassis");
		const char	*sysname = topology_json_pair_value(pairs, pairs_num, "rem_sysname");
		const char	*mgmt = topology_json_pair_value(pairs, pairs_num, "rem_mgmt_ip");
		const char	*port = topology_json_pair_value(pairs, pairs_num, "rem_port");
		const char	*port_type = topology_json_pair_value(pairs, pairs_num, "rem_port_type");
		int		family, hidden, link_local;

		if ((NULL == chassis || '\0' == *chassis || 0 != zbx_topology_normalize_is_placeholder_mac(chassis)) &&
				(NULL == sysname || '\0' == *sysname) &&
				(NULL == mgmt || '\0' == *mgmt ||
				(SUCCEED == zbx_topology_normalize_address_flags(mgmt, &family, &hidden, &link_local) &&
				(0 != hidden || 0 != link_local))) &&
				NULL != port && NULL != port_type && 0 == strcmp(port_type, "macAddress"))
		{
			char		*mac = zbx_topology_normalize_mac(port, 1);
			unsigned int	first;

			/* the lowest bit of the first octet marks a multicast address */
			if (NULL != mac && 0 == zbx_topology_normalize_is_placeholder_mac(mac) &&
					1 == sscanf(mac, "%2x", &first) && 0 == (first & 1))
			{
				topology_json_pair_set(pairs, &pairs_num, "rem_chassis", mac, ZBX_JSON_TYPE_STRING);
				topology_json_pair_set(pairs, &pairs_num, "rem_chassis_type", "macAddress",
						ZBX_JSON_TYPE_STRING);
			}

			zbx_free(mac);
		}
	}
	if (0 != chassis_invalid)
		topology_json_pair_set(pairs, &pairs_num, "chassis_invalid", "true", ZBX_JSON_TYPE_TRUE);

	{
		zbx_json_t	json;
		zbx_json_init(&json, ZBX_JSON_STAT_BUF_LEN);
		for (int i = 0; i < pairs_num; i++)
		{
			if (0 == pairs[i].active)
				continue;
			if (0 == pairs[i].changed && NULL != pairs[i].raw)
				zbx_json_addraw(&json, pairs[i].name, pairs[i].raw);
			else if (ZBX_JSON_TYPE_STRING == pairs[i].type)
				zbx_json_addstring(&json, pairs[i].name, pairs[i].value, ZBX_JSON_TYPE_STRING);
			else
			{
				zbx_json_addraw(&json, pairs[i].name, "true");
			}
		}
		result = zbx_strdup(NULL, json.buffer);
		zbx_json_free(&json);
	}
out:
	zbx_free(name);
	zbx_free(decoded);
	for (int i = 0; i < pairs_num; i++)
	{
		zbx_free(pairs[i].name);
		zbx_free(pairs[i].raw);
		zbx_free(pairs[i].value);
	}
	if (FAIL == ret)
	{
		zbx_free(result);
		result = NULL;
	}
	return result;
}
