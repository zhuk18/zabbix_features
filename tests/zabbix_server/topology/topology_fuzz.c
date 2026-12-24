/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software; you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

/*
 * A random-input harness (no libFuzzer in this toolchain) for the C code that reads data it does not control:
 *
 *   norm   the normalization functions of topology_normalize.c on random and mutated text
 *   rows   the snapshot row path: the text of a snapshot value -> zbx_json -> zbx_topology_normalize_row_json ->
 *          zbx_jv_parse / zbx_jv_dump / clone / equal, and the local port resolver of the run (topology_neighbors.c)
 *
 * Build with -fsanitize=address,undefined; the target runs for N seconds from a seed:
 *
 *   topology_fuzz norm|rows SECONDS [SEED] [seed-file ...]
 *
 * Not part of make check: it is built by hand from the topology sources and the built libraries of src/libs:
 *
 *   gcc -g -O1 -fsanitize=address,undefined -fno-sanitize-recover=undefined -DHAVE_CONFIG_H -Iinclude \
 *       -Iinclude/common (and the other include/ subfolders) -Isrc/libs -Isrc/zabbix_server/topology \
 *       tests/zabbix_server/topology/topology_fuzz.c src/zabbix_server/topology/topology_normalize.c \
 *       src/zabbix_server/topology/topology_jv.c \
 *       -Wl,--start-group src/zabbix_server/topology/libzbx_topology.a $(find src/libs -name "*.a") -Wl,--end-group \
 *       -lpcre2-8 -lmysqlclient -lz -lzstd \
 *       -lssl -lcrypto -lresolv -lm -lnetsnmp -lpthread -levent_core -levent_extra -levent_pthreads
 *
 * Any sanitizer report, abort or a result that is not NULL or a NUL-terminated string stops the run.
 * The seed files (a normalization_cases.json, a snapshot value) are cut into pieces and mutated.
 */

#include "zbxcommon.h"
#include "zbxjson.h"
#include "zbxalgo.h"
#include "zbxstr.h"
#include "topology_normalize.h"
#include "topology_jv.h"
#include "topology_run.h"
#include "zbxpreproc/preproc_topology.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define FUZZ_MAX	1500

static unsigned long long	rng_state = 88172645463325252ULL;

static unsigned long long	rnd(void)
{
	rng_state ^= rng_state << 13;
	rng_state ^= rng_state >> 7;
	rng_state ^= rng_state << 17;
	return rng_state;
}

static size_t	pick(size_t n)
{
	return 0 == n ? 0 : (size_t)(rnd() % n);
}

static char	*seeds[4096];
static size_t	seeds_len[4096];
static int	seeds_num;

static const char	*tokens[] = {"\"", "\\", "\\u0000", "\\ud800", "\\udc00", "\\u00e9", "{", "}", "[", "]", ":", ",",
		"null", "true", "false", "0", "-1", "9223372036854775807", "9223372036854775808", "1e999", "-0",
		"1.5e-3", "\xc3\xa9", "\xff", "\xc0\x80", "\xf4\x90\x80\x80", "\xed\xa0\x80", "00:11:22:33:44:55",
		"0011.2233.4455", "001122334455", "00-11-22-33-44-55", "::1", "fe80::1%eth0", "1.2.3.4", "999.1.1.1",
		"0x", "0x4142", "Gi1/0/1", "port-channel1", "ifIndex", "if_index", "chassis", "mac", "name", "descr",
		"sysname", "lldp", "cdp", "  ", "\t", "\r\n", "\x0b", "\x00", "%s", "%n", "'", "`", ";", "ethernet 1/1",
		"Port 1", "TenGigabitEthernet", "\"if_index\":", "\"name\":\"", "\"ports\":[", "\"row\":{",
		"\"chassis_invalid\":true", "\"far_port_reason\":\"", "\"remote\":{", "\"mgmt\":[", "\"addr\":\""};

static size_t	piece(unsigned char *out, size_t max)
{
	size_t	n;

	switch (rnd() % 3)
	{
		case 1:	/* random bytes */
			n = 1 + pick(8);
			if (n > max)
				n = max;
			for (size_t i = 0; i < n; i++)
				out[i] = (unsigned char)rnd();
			return n;
		case 2:	/* a slice of a seed */
			if (0 == seeds_num)
				return 0;
			else
			{
				int	s = (int)pick((size_t)seeds_num);
				size_t	at = pick(seeds_len[s]);

				n = 1 + pick(60);
				if (at + n > seeds_len[s])
					n = seeds_len[s] - at;
				if (n > max)
					n = max;
				memcpy(out, seeds[s] + at, n);
				return n;
			}
		default:	/* printable */
			n = 1 + pick(12);
			if (n > max)
				n = max;
			for (size_t i = 0; i < n; i++)
				out[i] = (unsigned char)(32 + pick(95));
			return n;
	}
}

/* the buffer holds text without a NUL; tokens are copied here with their own bytes */
static size_t	build(char *buf, size_t max)
{
	size_t	len = 0, pieces = 1 + pick(12);

	while (pieces-- > 0 && len < max)
	{
		if (0 == rnd() % 4)
		{
			const char	*t = tokens[pick(sizeof(tokens) / sizeof(*tokens))];
			size_t		n = strlen(t);

			if (len + n > max)
				break;
			memcpy(buf + len, t, n);
			len += n;
		}
		else
			len += piece((unsigned char *)buf + len, max - len);
	}

	for (size_t i = 0; i < len; i++)	/* NUL bytes end the C string: keep them out of the text, not out of the test */
	{
		if ('\0' == buf[i])
			buf[i] = (char)(1 + pick(255));
	}
	buf[len] = '\0';

	return len;
}

/* a valid-looking snapshot value: an array of row objects with the keys the run reads */
static size_t	build_rows(char *buf, size_t max)
{
	static const char	*keys[] = {"if_index", "name", "descr", "mac", "chassis", "sysname", "local_port",
			"remote", "mgmt", "type", "speed", "oper", "admin", "addr", "far_port_reason", "kind", "id",
			"loc_port_num", "loc_port_id", "loc_port_id_type", "loc_port_desc", "if_name"};
	size_t			len = 0, rows = pick(5);

	len += (size_t)zbx_snprintf(buf, max, "[");
	for (size_t r = 0; r < rows && len + 400 < max; r++)
	{
		len += (size_t)zbx_snprintf(buf + len, max - len, "%s{", 0 == r ? "" : ",");
		for (size_t k = 0, n = pick(7); k < n && len + 200 < max; k++)
		{
			char	val[96];

			build(val, sizeof(val) - 1);
			for (char *p = val; '\0' != *p; p++)
				if ('"' == *p || '\\' == *p || (unsigned char)*p < 32)
					*p = 'x';
			len += (size_t)zbx_snprintf(buf + len, max - len, "%s\"%s\":", 0 == k ? "" : ",",
					keys[pick(sizeof(keys) / sizeof(*keys))]);
			switch (rnd() % 4)
			{
				case 0:
					len += (size_t)zbx_snprintf(buf + len, max - len, "\"%s\"", val);
					break;
				case 1:
					len += (size_t)zbx_snprintf(buf + len, max - len, "%lld", (long long)rnd());
					break;
				case 2:
					len += (size_t)zbx_snprintf(buf + len, max - len, "{\"name\":\"%s\",\"if_index\":%d}",
							val, (int)(rnd() % 100000));
					break;
				default:
					len += (size_t)zbx_snprintf(buf + len, max - len, "[\"%s\",null]", val);
			}
		}
		len += (size_t)zbx_snprintf(buf + len, max - len, "}");
	}
	len += (size_t)zbx_snprintf(buf + len, max - len, "]");

	if (0 == rnd() % 3 && 0 < len)	/* cut, flip or repeat to break the syntax */
	{
		size_t	at = pick(len);

		switch (rnd() % 3)
		{
			case 0:
				buf[at] = '\0';
				len = at;
				break;
			case 1:
				buf[at] = (char)(1 + pick(255));
				break;
			default:
				if (len + 1 < max)
				{
					memmove(buf + at + 1, buf + at, len - at + 1);
					len++;
				}
		}
	}

	return len;
}

static void	check_text(const char *what, const char *text)
{
	if (NULL != text)
		(void)strlen(text);	/* ASAN reads it to the NUL */
	ZBX_UNUSED(what);
}

static void	norm_once(const char *text, size_t len)
{
	char		*r, *kind = NULL, *problem = NULL;
	const char	*port_macs[3] = {"001122334455", "0011.2233.4455", text};
	int		number, port_index;

	r = zbx_topology_normalize_clean(text);
	check_text("r", r);
	zbx_free(r);
	r = zbx_topology_normalize_clean_len(text, len);
	check_text("r", r);
	zbx_free(r);
	r = zbx_topology_normalize_name_key(text);
	check_text("r", r);
	zbx_free(r);
	r = zbx_topology_normalize_name_key_len(text, len);
	check_text("r", r);
	zbx_free(r);
	r = zbx_topology_normalize_device_name_key(text);
	check_text("r", r);
	zbx_free(r);
	r = zbx_topology_normalize_mac(text, 0);
	check_text("r", r);
	zbx_free(r);
	r = zbx_topology_normalize_mac(text, 1);
	check_text("r", r);
	zbx_free(r);
	r = zbx_topology_normalize_ip(text);
	check_text("r", r);
	zbx_free(r);
	(void)zbx_topology_normalize_numeric_id(text, &number);
	(void)zbx_topology_normalize_is_placeholder_mac(text);
	r = zbx_topology_normalize_cdp_device_id(text, &kind);
	check_text("cdp", r);
	zbx_free(r);
	zbx_free(kind);
	r = zbx_topology_normalize_management_address(text);
	check_text("r", r);
	zbx_free(r);
	r = zbx_topology_normalize_row_json(text, &problem);
	check_text("row", r);
	check_text("problem", problem);
	zbx_free(r);
	zbx_free(problem);
	r = item_preproc_topology_text_or_hex((const unsigned char *)text, len);
	check_text("r", r);
	zbx_free(r);
	(void)zbx_topology_normalize_port_mac(text, port_macs, 3, &port_index);
}

static void	rows_once(const char *text)
{
	struct zbx_json_parse	jp, row_jp;
	const char		*p = NULL;
	zbx_jv_t		*v, *c;
	char			*dump, *normalized, *problem = NULL;

	/* the snapshot value as the model load reads it: every row object to the normalizer */
	if (SUCCEED == zbx_json_open(text, &jp))
	{
		while (NULL != (p = zbx_json_next(&jp, p)))
		{
			size_t	n;
			char	*raw;

			if (ZBX_JSON_TYPE_OBJECT != zbx_json_valuetype(p) || SUCCEED != zbx_json_brackets_open(p, &row_jp))
				continue;
			n = (size_t)(row_jp.end - row_jp.start + 1);
			raw = (char *)zbx_malloc(NULL, n + 1);
			memcpy(raw, row_jp.start, n);
			raw[n] = '\0';
			normalized = zbx_topology_normalize_row_json(raw, &problem);
			zbx_free(raw);
			zbx_free(problem);

			if (NULL != normalized)
			{
				if (NULL != (v = zbx_jv_parse(normalized)))
				{
					zbx_jv_get_str(v, "name", "");
					zbx_jv_get_int(v, "if_index", 0);
					zbx_jv_free(v);
				}
				zbx_free(normalized);
			}
		}
	}

	/* the tree: parse, dump, parse again, clone, equal */
	if (NULL != (v = zbx_jv_parse(text)))
	{
		dump = zbx_jv_dump(v);
		c = zbx_jv_clone(v);
		if (0 == zbx_jv_equal(v, c))
		{
			fprintf(stderr, "clone differs from its source: %s\n", text);
			abort();
		}
		zbx_jv_free(c);
		if (NULL != (c = zbx_jv_parse(dump)))
		{
			char	*again = zbx_jv_dump(c);

			if (0 != strcmp(dump, again))
			{
				fprintf(stderr, "dump is not stable:\n%s\n%s\n", dump, again);
				abort();
			}
			zbx_free(again);
			zbx_jv_free(c);
		}
		else
		{
			fprintf(stderr, "the dump of a parsed value does not parse: %s\n", dump);
			abort();
		}
		zbx_free(dump);
		zbx_jv_free(v);
	}

	v = zbx_jv_parse_obj(text);
	zbx_jv_free(v);

	/* every element of the array is a PORTS row of the reporter, and then a neighbor row to resolve */
	if (NULL != (v = zbx_jv_parse(text)))
	{
		zbx_vector_ptr_t	ports;

		zbx_vector_ptr_create(&ports);
		for (int i = 0; i < zbx_jv_len(v); i++)
			zbx_topology_neighbors_port_add(&ports, zbx_jv_val_at(v, i));
		for (int i = 0; i < zbx_jv_len(v); i++)
		{
			zbx_int64_t	if_index;

			check_text("resolve", zbx_topology_neighbors_local_port(zbx_jv_val_at(v, i), &ports, &if_index));
		}
		zbx_vector_ptr_clear_ext(&ports, (zbx_clean_func_t)zbx_topology_neighbors_port_free);
		zbx_vector_ptr_destroy(&ports);
		zbx_jv_free(v);
	}
}

int	main(int argc, char **argv)
{
	static char	buf[FUZZ_MAX * 2];
	time_t		end;
	unsigned long long	runs = 0;
	int		rows_target;

	if (argc < 3)
	{
		fprintf(stderr, "usage: %s norm|rows SECONDS [SEED] [seed-file ...]\n", argv[0]);
		return 2;
	}
	rows_target = 0 == strcmp(argv[1], "rows");
	if (4 <= argc)
		rng_state ^= strtoull(argv[3], NULL, 10) * 0x9E3779B97F4A7C15ULL;

	for (int i = 4; i < argc && seeds_num < 4096; i++)
	{
		FILE	*f = fopen(argv[i], "rb");
		char	*data;
		long	n;

		if (NULL == f)
			continue;
		fseek(f, 0, SEEK_END);
		n = ftell(f);
		fseek(f, 0, SEEK_SET);
		data = (char *)malloc((size_t)n + 1);
		if ((size_t)n != fread(data, 1, (size_t)n, f))
			n = 0;
		data[n] = '\0';
		fclose(f);
		seeds[seeds_num] = data;
		seeds_len[seeds_num++] = (size_t)n;
	}

	end = time(NULL) + atoi(argv[2]);

	while (time(NULL) < end)
	{
		for (int k = 0; k < 2000; k++)
		{
			size_t	len;

			if (0 != rows_target)
				len = 0 == rnd() % 5 ? build(buf, FUZZ_MAX) : build_rows(buf, FUZZ_MAX);
			else
				len = build(buf, 0 == rnd() % 8 ? FUZZ_MAX : 80);

			if (0 != rows_target)
				rows_once(buf);
			else
				norm_once(buf, len);

			runs++;
		}
	}

	printf("%s: %llu inputs in %s s, no report\n", argv[1], runs, argv[2]);

	return 0;
}
