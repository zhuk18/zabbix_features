/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software; you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

/*
 * server/011: IngestDecisions (PHP IngestDecisions) and the part of
 * CTopologyDecisionRules (ui/include/classes/topology/CTopologyDecisionRules.php) that it uses: chassisOfKey,
 * isPortKey, recordKeys, mergeClasses, notSamePairs.
 *
 * The state is run->decisions, an object:
 *   records     array of {decisionid, kind, key_a, key_b (null), hostid (null), proxyid (null), keys_b (null)}
 *   class_of    key => class number
 *   class_keys  array, index = class number, the keys of the class (null for a class that was joined into another)
 *   alias       key => [other keys of its class that are not port: keys]
 *   primary     key => the key_a of the first merge of its class
 *   port_class  port: key => [other port: keys of its class]
 *   kept_names  device id (text) => name
 * The reporter ports and the keyless Devices by natural key (large, built when first needed) are file-static and are
 * reset in load().
 */

#include "zbxcommon.h"
#include "topology_dbq.h"
#include "zbxdb.h"
#include "zbxnum.h"
#include "zbxstr.h"

#include "topology_run.h"

#include <ctype.h>
#include <string.h>
#include <stdlib.h>

/* ---------------------------------------------------------------------------------------------------------------- */
/* private state that is not kept in run->decisions                                                                 */

typedef struct
{
	zbx_uint64_t	port_id;
	zbx_uint64_t	hostid;
	char		*key;		/* name key of the port, never empty */
}
rport_t;

typedef struct
{
	char		*key;
	zbx_uint64_t	device_id;
	int		seq;
}
pkey_t;

static zbx_vector_ptr_t	g_rports;		/* sorted by port_id (ORDER BY p.id) */
static int		g_rports_loaded;
static zbx_vector_ptr_t	g_pkeyed;		/* sorted by (key, seq) */
static int		g_pkeyed_loaded;
static int		g_vectors_init;

static void	rport_free(void *p)
{
	rport_t	*r = (rport_t *)p;

	zbx_free(r->key);
	zbx_free(r);
}

static void	pkey_free(void *p)
{
	pkey_t	*r = (pkey_t *)p;

	zbx_free(r->key);
	zbx_free(r);
}

static void	state_reset(void)
{
	if (0 == g_vectors_init)
	{
		zbx_vector_ptr_create(&g_rports);
		zbx_vector_ptr_create(&g_pkeyed);
		g_vectors_init = 1;
	}
	zbx_vector_ptr_clear_ext(&g_rports, rport_free);
	zbx_vector_ptr_clear_ext(&g_pkeyed, pkey_free);
	g_rports_loaded = 0;
	g_pkeyed_loaded = 0;
}

/* ---------------------------------------------------------------------------------------------------------------- */
/* small helpers                                                                                                    */

static zbx_jv_t	*dec_state(zbx_topology_run_t *run)
{
	if (NULL == run->decisions)
		run->decisions = zbx_jv_obj();

	return run->decisions;
}

static zbx_jv_t	*run_summary(zbx_topology_run_t *run)
{
	if (NULL == run->summary)
		run->summary = zbx_topology_summary_new();

	return run->summary;
}

static int	vec_has(const zbx_vector_str_t *v, const char *s)
{
	for (int i = 0; i < v->values_num; i++)
	{
		if (0 == strcmp(v->values[i], s))
			return 1;
	}
	return 0;
}

static void	vec_add_unique(zbx_vector_str_t *v, const char *s)
{
	if (0 == vec_has(v, s))
		zbx_vector_str_append(v, zbx_strdup(NULL, s));
}

static void	vec_remove(zbx_vector_str_t *v, const char *s)
{
	for (int i = 0; i < v->values_num; i++)
	{
		if (0 == strcmp(v->values[i], s))
		{
			zbx_free(v->values[i]);
			zbx_vector_str_remove(v, i);
			i--;
		}
	}
}

static void	vec_clear(zbx_vector_str_t *v)
{
	zbx_vector_str_clear_ext(v, zbx_str_free);
}

static void	jv_to_vec(const zbx_jv_t *arr, zbx_vector_str_t *v)
{
	if (NULL == arr || ZBX_JV_ARR != zbx_jv_type(arr))
		return;

	for (int i = 0; i < zbx_jv_len(arr); i++)
	{
		const char	*s = zbx_jv_as_str(zbx_jv_val_at(arr, i), NULL);

		if (NULL != s)
			zbx_vector_str_append(v, zbx_strdup(NULL, s));
	}
}

static zbx_jv_t	*vec_to_jv(const zbx_vector_str_t *v)
{
	zbx_jv_t	*arr = zbx_jv_arr();

	for (int i = 0; i < v->values_num; i++)
		zbx_jv_push(arr, zbx_jv_str(v->values[i]));

	return arr;
}

static int	vec_uint64_has(const zbx_vector_uint64_t *v, zbx_uint64_t id)
{
	return FAIL != zbx_vector_uint64_search(v, id, ZBX_DEFAULT_UINT64_COMPARE_FUNC);
}

/* isset($attrs[$key]): present and not null */
static const char	*attrs_str(const zbx_jv_t *attrs, const char *key)
{
	return zbx_jv_get_str(attrs, key, NULL);
}

/* CTopologyDecisionRules::chassisOfKey; allocated or NULL */
static char	*chassis_of_key(const char *key)
{
	const char	*p, *q;

	if (0 == strncmp(key, "chassis:mac:", 12))
		return zbx_strdup(NULL, key + 12);

	if (0 != strncmp(key, "chassis:", 8))
		return NULL;

	p = key + 8;
	if (NULL == (q = strchr(p, ':')) || q == p)		/* [^:]+ */
		return NULL;

	p = q + 1;
	if (0 == strncmp(p, "server:", 7))
		return zbx_strdup(NULL, p + 7);

	if (0 == strncmp(p, "pg:", 3))
		q = p + 3;
	else if (0 == strncmp(p, "proxy:", 6))
		q = p + 6;
	else
		return NULL;

	if (0 == isdigit((unsigned char)*q))
		return NULL;

	while (0 != isdigit((unsigned char)*q))
		q++;

	if (':' != *q)
		return NULL;

	return zbx_strdup(NULL, q + 1);
}

static int	is_port_key(const char *key)
{
	return 0 == strncmp(key, "port:", 5);
}

/* ^([0-9a-f]{2}:){5}[0-9a-f]{2}$ case insensitive */
static int	is_mac_text(const char *s)
{
	if (17 != strlen(s))
		return 0;

	for (int i = 0; i < 17; i++)
	{
		if (2 == i % 3)
		{
			if (':' != s[i])
				return 0;
		}
		else if (0 == isxdigit((unsigned char)s[i]))
			return 0;
	}
	return 1;
}

static void	set_chassis_attrs(zbx_jv_t *attrs, const char *value)
{
	zbx_jv_set(attrs, "chassis_id", zbx_jv_str(value));

	if (0 != is_mac_text(value))
	{
		char	*mac = zbx_strdup(NULL, value);

		for (char *p = mac; '\0' != *p; p++)
			*p = (char)tolower((unsigned char)*p);

		zbx_jv_set(attrs, "mac", zbx_jv_str(mac));
		zbx_free(mac);
	}
	else
		zbx_jv_set(attrs, "mac", zbx_jv_null());
}

/* explode(':', $key, 3) of a port: key: the reporter hostid and the rest ("<port name key>:<name key>") */
static void	port_key_parts(const char *key, zbx_uint64_t *hostid, const char **rest)
{
	const char	*p = key + 5, *q;

	*hostid = (zbx_uint64_t)strtoull(p, NULL, 10);
	q = strchr(p, ':');
	*rest = NULL != q ? q + 1 : "";
}

static char	*name_key_of(const char *name)
{
	char	*key = zbx_topology_addr_name_key(NULL != name ? name : "");

	return NULL != key ? key : zbx_strdup(NULL, "");
}

/* ---------------------------------------------------------------------------------------------------------------- */
/* CTopologyDecisionRules::mergeClasses                                                                             */

static int	class_for(zbx_jv_t *class_of, zbx_jv_t *class_keys, const char *key)
{
	zbx_jv_t	*c = zbx_jv_get(class_of, key);
	int		n;

	if (NULL != c)
		return (int)zbx_jv_as_int(c, 0);

	n = zbx_jv_len(class_keys);
	zbx_jv_set(class_of, key, zbx_jv_int(n));
	{
		zbx_jv_t	*list = zbx_jv_push(class_keys, zbx_jv_arr());

		zbx_jv_push(list, zbx_jv_str(key));
	}
	return n;
}

/* CTopologyDecisionRules::recordKeys($record, 'b') */
static void	record_keys_b(const zbx_jv_t *record, zbx_vector_str_t *keys)
{
	const char	*key_b = zbx_jv_get_str(record, "key_b", NULL), *keys_b = zbx_jv_get_str(record, "keys_b", NULL);

	if (NULL != key_b)
		vec_add_unique(keys, key_b);

	if (NULL != keys_b && '\0' != *keys_b)
	{
		zbx_jv_t	*list = zbx_jv_parse(keys_b);

		if (NULL != list && ZBX_JV_ARR == zbx_jv_type(list))
		{
			for (int i = 0; i < zbx_jv_len(list); i++)
			{
				const char	*s = zbx_jv_as_str(zbx_jv_val_at(list, i), NULL);

				if (NULL != s && '\0' != *s)
					vec_add_unique(keys, s);
			}
		}
		zbx_jv_free(list);
	}
}

static void	merge_classes(const zbx_jv_t *records, zbx_jv_t *class_of, zbx_jv_t *class_keys, zbx_jv_t *conflicts)
{
	for (int r = 0; r < zbx_jv_len(records); r++)
	{
		const zbx_jv_t		*record = zbx_jv_val_at(records, r);
		zbx_vector_str_t	b_keys;
		zbx_vector_uint64_t	join;
		int			target;
		zbx_int64_t		refused = -1;

		if (0 != strcmp(zbx_jv_get_str(record, "kind", ""), "merge"))
			continue;

		target = class_for(class_of, class_keys, zbx_jv_get_str(record, "key_a", ""));
		zbx_vector_str_create(&b_keys);
		record_keys_b(record, &b_keys);

		if (0 == b_keys.values_num)
		{
			zbx_vector_str_destroy(&b_keys);
			continue;
		}

		zbx_vector_uint64_create(&join);

		for (int i = 0; i < b_keys.values_num; i++)
		{
			int	c = class_for(class_of, class_keys, b_keys.values[i]);

			if (c != target && 0 == vec_uint64_has(&join, (zbx_uint64_t)c))
				zbx_vector_uint64_append(&join, (zbx_uint64_t)c);
		}

		for (int j = 0; j < join.values_num && -1 == refused; j++)
		{
			int	c = (int)join.values[j];

			for (int p = 0; p < zbx_jv_len(records); p++)
			{
				const zbx_jv_t	*pair = zbx_jv_val_at(records, p);
				const char	*pb;
				zbx_jv_t	*xv, *yv;
				int		x = -1, y = -1;

				if (0 != strcmp(zbx_jv_get_str(pair, "kind", ""), "not_same"))
					continue;

				if (NULL != (xv = zbx_jv_get(class_of, zbx_jv_get_str(pair, "key_a", ""))))
					x = (int)zbx_jv_as_int(xv, -1);

				if (NULL != (pb = zbx_jv_get_str(pair, "key_b", NULL)) &&
						NULL != (yv = zbx_jv_get(class_of, pb)))
					y = (int)zbx_jv_as_int(yv, -1);

				if ((x == target && y == c) || (x == c && y == target))
				{
					refused = zbx_jv_get_int(pair, "decisionid", 0);
					break;
				}
			}
		}

		if (-1 != refused)
		{
			zbx_jv_t	*conflict = zbx_jv_push(conflicts, zbx_jv_obj());

			zbx_jv_set(conflict, "merge", zbx_jv_int(zbx_jv_get_int(record, "decisionid", 0)));
			zbx_jv_set(conflict, "not_same", zbx_jv_int(refused));
		}
		else
		{
			for (int j = 0; j < join.values_num; j++)
			{
				zbx_jv_t	*from = zbx_jv_val_at(class_keys, (int)join.values[j]);
				zbx_jv_t	*to = zbx_jv_val_at(class_keys, target);

				for (int k = 0; k < zbx_jv_len(from); k++)
				{
					const char	*key = zbx_jv_as_str(zbx_jv_val_at(from, k), "");

					zbx_jv_set(class_of, key, zbx_jv_int(target));
					zbx_jv_push(to, zbx_jv_str(key));
				}

				/* unset($keys[$c]): the class is left empty */
				while (0 != zbx_jv_len(from))
					zbx_jv_remove_at(from, zbx_jv_len(from) - 1);
			}
		}

		zbx_vector_uint64_destroy(&join);
		vec_clear(&b_keys);
		zbx_vector_str_destroy(&b_keys);
	}
}

/* ---------------------------------------------------------------------------------------------------------------- */
/* IngestDecisions::load                                                                                            */

int	zbx_topology_decisions_load(zbx_topology_run_t *run)
{
	zbx_jv_t	*summary = run_summary(run), *state, *records, *class_of, *class_keys, *conflicts, *dcount;
	zbx_jv_t	*first_a, *primary, *alias, *port_class;
	zbx_db_result_t	result;
	zbx_db_row_t	row;

	state_reset();

	if (NULL != run->decisions)
		zbx_jv_free(run->decisions);
	run->decisions = state = zbx_jv_obj();

	dcount = zbx_jv_set(summary, "decisions", zbx_jv_obj());
	zbx_jv_set(dcount, "merge", zbx_jv_int(0));
	zbx_jv_set(dcount, "not_same", zbx_jv_int(0));
	zbx_jv_set(dcount, "accept_chassis", zbx_jv_int(0));
	zbx_jv_set(dcount, "associate", zbx_jv_int(0));
	conflicts = zbx_jv_set(summary, "decisions_conflict", zbx_jv_arr());
	zbx_jv_set(summary, "decisions_ambiguous", zbx_jv_arr());
	zbx_jv_set(summary, "decisions_not_applied", zbx_jv_arr());

	records = zbx_jv_set(state, "records", zbx_jv_arr());
	class_of = zbx_jv_set(state, "class_of", zbx_jv_obj());
	class_keys = zbx_jv_set(state, "class_keys", zbx_jv_arr());
	primary = zbx_jv_set(state, "primary", zbx_jv_obj());
	alias = zbx_jv_set(state, "alias", zbx_jv_obj());
	port_class = zbx_jv_set(state, "port_class", zbx_jv_obj());
	zbx_jv_set(state, "kept_names", zbx_jv_obj());

	/* a database without the table has no records (PHP catches the exception) */
	if (NULL != (result = zbx_dbconn_select(run->db, "select decisionid,kind,key_a,key_b,hostid,proxyid,keys_b,"
			"created_at,created_by from topo_decision order by decisionid")))
	{
		while (NULL != (row = zbx_db_fetch(result)))
		{
			zbx_jv_t	*rec = zbx_jv_push(records, zbx_jv_obj());
			zbx_uint64_t	u;

			ZBX_STR2UINT64(u, row[0]);
			zbx_jv_set(rec, "decisionid", zbx_jv_int((zbx_int64_t)u));
			zbx_jv_set(rec, "kind", zbx_jv_str(row[1]));
			zbx_jv_set(rec, "key_a", zbx_jv_str(row[2]));
			zbx_jv_set(rec, "key_b", SUCCEED == zbx_db_is_null(row[3]) ? zbx_jv_null() : zbx_jv_str(row[3]));
			zbx_jv_set(rec, "hostid", SUCCEED == zbx_db_is_null(row[4]) ? zbx_jv_null() :
					zbx_jv_int((zbx_int64_t)strtoull(row[4], NULL, 10)));
			zbx_jv_set(rec, "proxyid", SUCCEED == zbx_db_is_null(row[5]) ? zbx_jv_null() :
					zbx_jv_int((zbx_int64_t)strtoull(row[5], NULL, 10)));
			zbx_jv_set(rec, "keys_b", SUCCEED == zbx_db_is_null(row[6]) ? zbx_jv_null() : zbx_jv_str(row[6]));
			zbx_jv_set(rec, "created_at", zbx_jv_int(SUCCEED == zbx_db_is_null(row[7]) ? 0 :
					(zbx_int64_t)strtoll(row[7], NULL, 10)));
			zbx_jv_set(rec, "created_by", zbx_jv_int(SUCCEED == zbx_db_is_null(row[8]) ? 0 :
					(zbx_int64_t)strtoull(row[8], NULL, 10)));

			zbx_jv_inc(dcount, row[1], 1);
		}
		zbx_db_free_result(result);
	}

	merge_classes(records, class_of, class_keys, conflicts);

	/* the first key_a of the first merge of each class */
	first_a = zbx_jv_obj();

	for (int i = 0; i < zbx_jv_len(records); i++)
	{
		const zbx_jv_t	*record = zbx_jv_val_at(records, i);
		const char	*key_a = zbx_jv_get_str(record, "key_a", "");
		zbx_jv_t	*c;
		char		numtext[32];

		if (0 != strcmp(zbx_jv_get_str(record, "kind", ""), "merge") || NULL == (c = zbx_jv_get(class_of, key_a)))
			continue;

		zbx_snprintf(numtext, sizeof(numtext), ZBX_FS_I64, zbx_jv_as_int(c, 0));

		if (0 == zbx_jv_has(first_a, numtext))
			zbx_jv_set(first_a, numtext, zbx_jv_str(key_a));
	}

	for (int c = 0; c < zbx_jv_len(class_keys); c++)
	{
		const zbx_jv_t		*keys = zbx_jv_val_at(class_keys, c);
		zbx_vector_str_t	uniq, named, ports;
		char			numtext[32];
		const char		*first;

		if (ZBX_JV_ARR != zbx_jv_type(keys))
			continue;

		zbx_vector_str_create(&uniq);
		zbx_vector_str_create(&named);
		zbx_vector_str_create(&ports);
		jv_to_vec(keys, &uniq);

		/* array_unique, first occurrence stays */
		{
			zbx_vector_str_t	u2;

			zbx_vector_str_create(&u2);
			for (int i = 0; i < uniq.values_num; i++)
				vec_add_unique(&u2, uniq.values[i]);
			vec_clear(&uniq);
			zbx_vector_str_destroy(&uniq);
			uniq = u2;
		}

		zbx_snprintf(numtext, sizeof(numtext), "%d", c);
		first = zbx_jv_get_str(first_a, numtext, NULL);

		for (int i = 0; i < uniq.values_num; i++)
		{
			if (NULL != first)
				zbx_jv_set(primary, uniq.values[i], zbx_jv_str(first));

			if (0 != is_port_key(uniq.values[i]))
				zbx_vector_str_append(&ports, zbx_strdup(NULL, uniq.values[i]));
			else
				zbx_vector_str_append(&named, zbx_strdup(NULL, uniq.values[i]));
		}

		if (2 <= named.values_num)
		{
			for (int i = 0; i < named.values_num; i++)
			{
				zbx_jv_t	*list = zbx_jv_set(alias, named.values[i], zbx_jv_arr());

				for (int k = 0; k < named.values_num; k++)
				{
					if (k != i)
						zbx_jv_push(list, zbx_jv_str(named.values[k]));
				}
			}
		}

		if (1 < ports.values_num)
		{
			for (int i = 0; i < ports.values_num; i++)
			{
				zbx_jv_t	*list = zbx_jv_set(port_class, ports.values[i], zbx_jv_arr());

				for (int k = 0; k < ports.values_num; k++)
				{
					if (k != i)
						zbx_jv_push(list, zbx_jv_str(ports.values[k]));
				}
			}
		}

		vec_clear(&uniq);
		zbx_vector_str_destroy(&uniq);
		vec_clear(&named);
		zbx_vector_str_destroy(&named);
		vec_clear(&ports);
		zbx_vector_str_destroy(&ports);
	}

	zbx_jv_free(first_a);

	return zbx_topology_decisions_release_keys(run);
}

int	zbx_topology_decisions_has_port_classes(zbx_topology_run_t *run)
{
	return 0 != zbx_jv_len(zbx_jv_get(dec_state(run), "port_class"));
}

/* ---------------------------------------------------------------------------------------------------------------- */
/* reporter ports                                                                                                   */

/* IngestDecisions::loadReporterPorts; FAIL when the statement failed */
static int	load_reporter_ports(zbx_topology_run_t *run)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;

	if (0 != g_rports_loaded)
		return SUCCEED;

	if (NULL == (result = zbx_dbconn_select(run->db, "select p.id,p.attrs,h.host_ref from topo_nodes p"
			" join topo_nodes d on d.id=p.device_id"
			" join topo_nodes h on h.id=d.represented_by_node_id and h.type='host'"
			" where p.type='port' order by p.id")))
		return FAIL;

	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_jv_t	*attrs = zbx_jv_parse_obj(row[1]);
		char		*key = name_key_of(zbx_jv_get_str(attrs, "name", ""));

		zbx_jv_free(attrs);

		if ('\0' != *key)
		{
			rport_t	*r = (rport_t *)zbx_malloc(NULL, sizeof(rport_t));

			ZBX_STR2UINT64(r->port_id, row[0]);
			ZBX_STR2UINT64(r->hostid, row[2]);
			r->key = key;
			zbx_vector_ptr_append(&g_rports, r);
		}
		else
			zbx_free(key);
	}
	zbx_db_free_result(result);
	g_rports_loaded = 1;

	return SUCCEED;
}

static const rport_t	*rport_find(zbx_uint64_t port_id)
{
	int	lo = 0, hi = g_rports.values_num - 1;

	while (lo <= hi)
	{
		int		mid = (lo + hi) / 2;
		const rport_t	*r = (const rport_t *)g_rports.values[mid];

		if (r->port_id == port_id)
			return r;

		if (r->port_id < port_id)
			lo = mid + 1;
		else
			hi = mid - 1;
	}
	return NULL;
}

/* is `rest` of the form "<port key>:..." */
static int	rest_starts_with_port(const char *rest, const rport_t *r)
{
	size_t	len = strlen(r->key);

	return 0 == strncmp(rest, r->key, len) && ':' == rest[len];
}

/* IngestDecisions::ownPortKey */
char	*zbx_topology_decisions_own_port_key(zbx_topology_run_t *run, zbx_uint64_t hostid, zbx_uint64_t local_port_id,
		const char *claim_name)
{
	char		*name_key = name_key_of(claim_name), *key = NULL;
	const rport_t	*r;

	if (SUCCEED != load_reporter_ports(run))
	{
		zbx_free(name_key);
		return NULL;
	}

	if ('\0' != *name_key && NULL != (r = rport_find(local_port_id)) && r->hostid == hostid)
	{
		key = zbx_dsprintf(NULL, "port:" ZBX_FS_UI64 ":%s:%s", hostid, r->key, name_key);
	}

	zbx_free(name_key);
	return key;
}

/* IngestDecisions::portClassDevices; port_scope = run->port_scope: local port id => { device id => {addrs, name} } */
void	zbx_topology_decisions_port_class_devices(zbx_topology_run_t *run, const char *own_key,
		zbx_vector_uint64_t *out)
{
	const zbx_jv_t	*list = zbx_jv_get(zbx_jv_get(dec_state(run), "port_class"), own_key);

	if (NULL == list || SUCCEED != load_reporter_ports(run))
		return;

	for (int i = 0; i < zbx_jv_len(list); i++)
	{
		const char	*key = zbx_jv_as_str(zbx_jv_val_at(list, i), ""), *rest;
		zbx_uint64_t	hostid;

		port_key_parts(key, &hostid, &rest);

		for (int p = 0; p < g_rports.values_num; p++)
		{
			const rport_t	*r = (const rport_t *)g_rports.values[p];
			const char	*name_key;
			zbx_jv_t	*devices;
			char		idtext[32];

			if (r->hostid != hostid || 0 == rest_starts_with_port(rest, r))
				continue;

			name_key = rest + strlen(r->key) + 1;
			zbx_snprintf(idtext, sizeof(idtext), ZBX_FS_UI64, r->port_id);

			if (NULL == (devices = zbx_jv_get(run->port_scope, idtext)))
				continue;

			for (int d = 0; d < zbx_jv_len(devices); d++)
			{
				char		*dk = name_key_of(zbx_jv_get_str(zbx_jv_val_at(devices, d), "name", ""));
				zbx_uint64_t	device_id = (zbx_uint64_t)strtoull(zbx_jv_key_at(devices, d), NULL, 10);

				if (0 == strcmp(dk, name_key) && 0 == vec_uint64_has(out, device_id))
					zbx_vector_uint64_append(out, device_id);

				zbx_free(dk);
			}
		}
	}
}

/* IngestDecisions::joinScope */
int	zbx_topology_decisions_join_scope(zbx_topology_run_t *run, zbx_uint64_t device_id, zbx_uint64_t local_port_id)
{
	zbx_jv_t		*before = zbx_topology_store_node_attrs(run, device_id), *attrs, *list;
	zbx_vector_uint64_t	ports;
	int			ret = SUCCEED, written;

	zbx_vector_uint64_create(&ports);
	zbx_topology_addr_scope_ports(before, &ports);

	if (0 != vec_uint64_has(&ports, local_port_id))
		goto out;

	attrs = zbx_jv_clone(before);
	zbx_vector_uint64_append(&ports, local_port_id);
	list = zbx_jv_arr();

	for (int i = 0; i < ports.values_num; i++)
		zbx_jv_push(list, zbx_jv_int((zbx_int64_t)ports.values[i]));

	zbx_jv_set(attrs, "scope_ports", list);
	zbx_jv_del(attrs, "scope_port");
	ret = zbx_topology_store_write_attrs(run, device_id, attrs, before, &written);
	zbx_jv_free(attrs);
out:
	zbx_vector_uint64_destroy(&ports);
	zbx_jv_free(before);

	return ret;
}

static const char	*trim_start(const char *s)
{
	while ('\0' != *s && (' ' == *s || '\t' == *s || '\n' == *s || '\r' == *s || '\v' == *s))
		s++;
	return s;
}

/* IngestDecisions::noteKeptName */
void	zbx_topology_decisions_note_kept_name(zbx_topology_run_t *run, zbx_uint64_t device_id, zbx_uint64_t hostid,
		zbx_uint64_t local_port_id, const char *name)
{
	zbx_jv_t	*state = dec_state(run), *kept = zbx_jv_get(state, "kept_names");
	char		idtext[32], *own_key;

	if (0 == zbx_jv_len(zbx_jv_get(state, "port_class")))
		return;

	zbx_snprintf(idtext, sizeof(idtext), ZBX_FS_UI64, device_id);

	if (zbx_jv_has(kept, idtext) || NULL == name || '\0' == *trim_start(name))
		return;

	if (NULL != (own_key = zbx_topology_decisions_own_port_key(run, hostid, local_port_id, name)))
	{
		const char	*primary = zbx_jv_get_str(zbx_jv_get(state, "primary"), own_key, NULL);

		if (zbx_jv_has(zbx_jv_get(state, "port_class"), own_key) && NULL != primary &&
				0 == strcmp(primary, own_key))
			zbx_jv_set(kept, idtext, zbx_jv_str(name));

		zbx_free(own_key);
	}
}

/* IngestDecisions::namesKey: an operator merge record names the key (any key of a merge class) */
int	zbx_topology_decisions_names_key(zbx_topology_run_t *run, const char *key)
{
	return zbx_jv_has(zbx_jv_get(dec_state(run), "class_of"), key);
}

/* IngestDecisions::aliasKeys */
void	zbx_topology_decisions_alias_keys(zbx_topology_run_t *run, const char *key, zbx_vector_str_t *out)
{
	jv_to_vec(zbx_jv_get(zbx_jv_get(dec_state(run), "alias"), key), out);
}

/* IngestDecisions::noteAmbiguous */
void	zbx_topology_decisions_note_ambiguous(zbx_topology_run_t *run, const char *key,
		const zbx_vector_uint64_t *device_ids)
{
	zbx_jv_t		*list = zbx_jv_arr_at(run_summary(run), "decisions_ambiguous"), *entry, *ids;
	zbx_vector_uint64_t	sorted;

	for (int i = 0; i < zbx_jv_len(list); i++)
	{
		if (0 == strcmp(zbx_jv_get_str(zbx_jv_val_at(list, i), "key", ""), key))
			return;
	}

	zbx_vector_uint64_create(&sorted);
	zbx_vector_uint64_append_array(&sorted, device_ids->values, device_ids->values_num);
	zbx_vector_uint64_sort(&sorted, ZBX_DEFAULT_UINT64_COMPARE_FUNC);

	entry = zbx_jv_push(list, zbx_jv_obj());
	zbx_jv_set(entry, "key", zbx_jv_str(key));
	ids = zbx_jv_set(entry, "device_ids", zbx_jv_arr());

	for (int i = 0; i < sorted.values_num; i++)
		zbx_jv_push(ids, zbx_jv_int((zbx_int64_t)sorted.values[i]));

	zbx_vector_uint64_destroy(&sorted);
}

/* ---------------------------------------------------------------------------------------------------------------- */
/* key rows of a Device                                                                                             */

/* the keys of a Device (optionally only chassis keys with a given replaced flag) */
static int	device_keys(zbx_topology_run_t *run, zbx_uint64_t device_id, const char *extra, zbx_vector_str_t *out)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;

	if (NULL == (result = zbx_dbconn_select(run->db, "select key_ from topo_identity_keys where device_id="
			ZBX_FS_UI64 "%s order by key_", device_id, extra)))
		return FAIL;

	while (NULL != (row = zbx_db_fetch(result)))
		zbx_vector_str_append(out, zbx_strdup(NULL, row[0]));

	zbx_db_free_result(result);

	return SUCCEED;
}

static int	set_key_replaced(zbx_topology_run_t *run, zbx_uint64_t device_id, const char *key, int replaced)
{
	char	*esc = zbx_dbconn_dyn_escape_string(run->db, key);
	int	ret;

	ret = zbx_dbconn_execute(run->db, "update topo_identity_keys set replaced=%d where device_id=" ZBX_FS_UI64
			" and key_='%s'", replaced, device_id, esc);
	zbx_topology_store_forget_keys(run);
	zbx_free(esc);

	return ZBX_DB_OK > ret ? FAIL : SUCCEED;
}

static int	delete_key(zbx_topology_run_t *run, zbx_uint64_t device_id, const char *key)
{
	char	*esc = zbx_dbconn_dyn_escape_string(run->db, key);
	int	ret;

	ret = zbx_dbconn_execute(run->db, "delete from topo_identity_keys where device_id=" ZBX_FS_UI64
			" and key_='%s'", device_id, esc);
	zbx_topology_store_forget_keys(run);
	zbx_free(esc);

	return ZBX_DB_OK > ret ? FAIL : SUCCEED;
}

/* a holder of `key` other than device_id */
static int	other_holder(zbx_topology_run_t *run, const char *key, int replaced, zbx_uint64_t device_id, int *ret)
{
	zbx_vector_uint64_t	ids;
	int			other = 0;

	zbx_vector_uint64_create(&ids);

	if (SUCCEED != (*ret = zbx_topology_keys_holders(run, key, replaced, &ids)))
		goto out;

	for (int i = 0; i < ids.values_num; i++)
	{
		if (ids.values[i] != device_id)
			other = 1;
	}
out:
	zbx_vector_uint64_destroy(&ids);

	return other;
}

/* IngestDecisions::giveKeys */
int	zbx_topology_decisions_give_keys(zbx_topology_run_t *run, zbx_uint64_t device_id, int seen_at)
{
	zbx_jv_t		*state = dec_state(run), *alias = zbx_jv_get(state, "alias"), *primary_map;
	zbx_jv_t		*before = NULL, *attrs = NULL;
	zbx_vector_str_t	have, wanted, replaced, merged, chassis_keys, repl_new;
	char			*chassis = NULL, *primary_value = NULL;
	const char		*primary_key = NULL;
	int			ret = FAIL, written;

	if (0 == zbx_jv_len(alias))
		return SUCCEED;

	primary_map = zbx_jv_get(state, "primary");
	zbx_vector_str_create(&have);
	zbx_vector_str_create(&wanted);
	zbx_vector_str_create(&replaced);
	zbx_vector_str_create(&merged);
	zbx_vector_str_create(&chassis_keys);
	zbx_vector_str_create(&repl_new);

	if (SUCCEED != device_keys(run, device_id, "", &have))
		goto out;

	for (int i = 0; i < have.values_num; i++)
	{
		const zbx_jv_t	*others = zbx_jv_get(alias, have.values[i]);

		for (int k = 0; k < zbx_jv_len(others); k++)
		{
			const char	*other = zbx_jv_as_str(zbx_jv_val_at(others, k), "");

			if (0 == vec_has(&have, other))
				vec_add_unique(&wanted, other);
		}
	}

	if (0 == wanted.values_num)
	{
		ret = SUCCEED;
		goto out;
	}

	before = zbx_topology_store_node_attrs(run, device_id);
	attrs = zbx_jv_clone(before);
	chassis = zbx_strdup(NULL, zbx_jv_get_str(attrs, "chassis_id", ""));
	jv_to_vec(zbx_jv_get(attrs, "replaced_chassis"), &replaced);
	jv_to_vec(zbx_jv_get(attrs, "merged_keys"), &merged);

	for (int i = 0; i < wanted.values_num; i++)
	{
		const char	*other = wanted.values[i];
		char		*value;
		int		rc;

		if (0 != other_holder(run, other, 0, device_id, &rc))
			continue;	/* another Device holds it: the key would be shared */

		if (SUCCEED != rc)
			goto out;

		zbx_vector_str_append(&merged, zbx_strdup(NULL, other));	/* released when the record is gone */

		if (NULL == (value = chassis_of_key(other)))
		{
			if (SUCCEED != zbx_topology_keys_insert(run, device_id, other,
					0 == strncmp(other, "cdp:", 4) ? "cdp" : "chassis", seen_at, 0))
				goto out;
			continue;
		}

		{
			int	is_replaced = 0 != strcmp(value, chassis);

			if (SUCCEED != zbx_topology_keys_insert(run, device_id, other, "chassis", seen_at, is_replaced))
			{
				zbx_free(value);
				goto out;
			}

			if (0 != is_replaced && 0 == vec_has(&replaced, value))
				zbx_vector_str_append(&replaced, zbx_strdup(NULL, value));
		}
		zbx_free(value);
	}

	if (0 != replaced.values_num)
	{
		zbx_vector_str_t	uniq;

		zbx_vector_str_create(&uniq);
		for (int i = 0; i < replaced.values_num; i++)
		{
			if (0 != strcmp(replaced.values[i], chassis))
				vec_add_unique(&uniq, replaced.values[i]);
		}
		zbx_jv_set(attrs, "replaced_chassis", vec_to_jv(&uniq));
		vec_clear(&uniq);
		zbx_vector_str_destroy(&uniq);
	}

	{
		const zbx_jv_t	*rc = zbx_jv_get(attrs, "replaced_chassis");

		if (NULL == rc || 0 == zbx_jv_len(rc))
			zbx_jv_del(attrs, "replaced_chassis");
	}

	{
		zbx_vector_str_t	uniq;

		zbx_vector_str_create(&uniq);
		for (int i = 0; i < merged.values_num; i++)
			vec_add_unique(&uniq, merged.values[i]);
		zbx_jv_set(attrs, "merged_keys", vec_to_jv(&uniq));
		vec_clear(&uniq);
		zbx_vector_str_destroy(&uniq);
	}

	/* the Device of a merge keeps the chassis of the kept side, a reporter's Device keeps its reporter's chassis */
	for (int i = 0; i < have.values_num + wanted.values_num && NULL == primary_key; i++)
	{
		const char	*held = i < have.values_num ? have.values[i] : wanted.values[i - have.values_num];

		primary_key = zbx_jv_get_str(primary_map, held, NULL);
	}

	if (NULL != primary_key)
		primary_value = chassis_of_key(primary_key);

	if (NULL != primary_value && 0 != strcmp(primary_value, chassis))
	{
		zbx_db_result_t	result;
		int		is_reporter, holds;

		if (NULL == (result = zbx_dbconn_select(run->db, "select 1 from topo_nodes where id=" ZBX_FS_UI64
				" and represented_by_matched_by='reporter_self' and represented_by_node_id is not null",
				device_id)))
			goto out;

		is_reporter = NULL != zbx_db_fetch(result);
		zbx_db_free_result(result);

		if (0 > (holds = 0 == is_reporter ? zbx_topology_keys_device_holds_key(run, device_id, primary_key) : 0))
			goto out;

		if (0 == is_reporter && 0 != holds)
		{
			set_chassis_attrs(attrs, primary_value);

			if (SUCCEED != device_keys(run, device_id, " and kind='chassis'", &chassis_keys))
				goto out;

			for (int i = 0; i < chassis_keys.values_num; i++)
			{
				char	*value = chassis_of_key(chassis_keys.values[i]);

				if (NULL == value)
					continue;

				if (SUCCEED != set_key_replaced(run, device_id, chassis_keys.values[i],
						0 == strcmp(value, primary_value) ? 0 : 1))
				{
					zbx_free(value);
					goto out;
				}

				if (0 != strcmp(value, primary_value))
					vec_add_unique(&repl_new, value);

				zbx_free(value);
			}

			if (0 != repl_new.values_num)
				zbx_jv_set(attrs, "replaced_chassis", vec_to_jv(&repl_new));
			else
				zbx_jv_del(attrs, "replaced_chassis");
		}
	}

	ret = zbx_topology_store_write_attrs(run, device_id, attrs, before, &written);
out:
	zbx_free(chassis);
	zbx_free(primary_value);
	zbx_jv_free(before);
	zbx_jv_free(attrs);
	vec_clear(&have);
	zbx_vector_str_destroy(&have);
	vec_clear(&wanted);
	zbx_vector_str_destroy(&wanted);
	vec_clear(&replaced);
	zbx_vector_str_destroy(&replaced);
	vec_clear(&merged);
	zbx_vector_str_destroy(&merged);
	vec_clear(&chassis_keys);
	zbx_vector_str_destroy(&chassis_keys);
	vec_clear(&repl_new);
	zbx_vector_str_destroy(&repl_new);

	return ret;
}

/* ---------------------------------------------------------------------------------------------------------------- */
/* IngestDecisions::markPortKeys                                                                                    */

int	zbx_topology_decisions_mark_port_keys(zbx_topology_run_t *run)
{
	zbx_jv_t	*state = dec_state(run), *port_class = zbx_jv_get(state, "port_class"), *primary, *by_port,
			*kept;
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	int		ret = SUCCEED;

	if (0 == zbx_jv_len(port_class))
		return SUCCEED;

	/* the reporter ports exist now (pass A made them): an earlier read may be older */
	zbx_vector_ptr_clear_ext(&g_rports, rport_free);
	g_rports_loaded = 0;

	if (SUCCEED != load_reporter_ports(run))
		return FAIL;

	primary = zbx_jv_get(state, "primary");
	kept = zbx_jv_get(state, "kept_names");
	by_port = zbx_jv_obj();

	for (int i = 0; i < zbx_jv_len(port_class); i++)
	{
		const char	*key = zbx_jv_key_at(port_class, i), *rest, *pk = zbx_jv_get_str(primary, key, NULL);
		zbx_uint64_t	hostid;

		if (NULL != pk && 0 == strcmp(pk, key))
			continue;

		port_key_parts(key, &hostid, &rest);

		for (int p = 0; p < g_rports.values_num; p++)
		{
			const rport_t	*r = (const rport_t *)g_rports.values[p];
			char		idtext[32];

			if (r->hostid != hostid || 0 == rest_starts_with_port(rest, r))
				continue;

			zbx_snprintf(idtext, sizeof(idtext), ZBX_FS_UI64, r->port_id);
			zbx_jv_push(zbx_jv_arr_at(by_port, idtext), zbx_jv_str(key));
		}
	}

	if (0 == zbx_jv_len(by_port))
	{
		zbx_jv_free(by_port);
		return SUCCEED;
	}

	if (NULL == (result = zbx_dbconn_select(run->db, "select id,attrs from topo_nodes where type='device'")))
	{
		zbx_jv_free(by_port);
		return FAIL;
	}

	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_jv_t		*before = zbx_jv_parse_obj(row[1]), *attrs;
		zbx_vector_str_t	marked, add;
		zbx_vector_uint64_t	ports;
		zbx_uint64_t		device_id;
		char			idtext[32];

		ZBX_STR2UINT64(device_id, row[0]);
		zbx_vector_str_create(&marked);
		zbx_vector_str_create(&add);
		zbx_vector_uint64_create(&ports);
		jv_to_vec(zbx_jv_get(before, "merged_keys"), &marked);
		zbx_topology_addr_scope_ports(before, &ports);

		for (int i = 0; i < ports.values_num; i++)
		{
			const zbx_jv_t	*keys;

			zbx_snprintf(idtext, sizeof(idtext), ZBX_FS_UI64, ports.values[i]);

			if (NULL == (keys = zbx_jv_get(by_port, idtext)))
				continue;

			for (int k = 0; k < zbx_jv_len(keys); k++)
			{
				const char	*key = zbx_jv_as_str(zbx_jv_val_at(keys, k), "");

				if (0 == vec_has(&marked, key))
					vec_add_unique(&add, key);
			}
		}

		if (0 != add.values_num)
		{
			zbx_vector_str_t	all;
			int			written;

			attrs = zbx_jv_clone(before);
			zbx_vector_str_create(&all);

			for (int i = 0; i < marked.values_num; i++)
				vec_add_unique(&all, marked.values[i]);

			for (int i = 0; i < add.values_num; i++)
				vec_add_unique(&all, add.values[i]);

			zbx_jv_set(attrs, "merged_keys", vec_to_jv(&all));

			zbx_snprintf(idtext, sizeof(idtext), ZBX_FS_UI64, device_id);

			if (NULL == attrs_str(attrs, "own_name_before_merge") && 0 != zbx_jv_has(kept, idtext) &&
					0 == marked.values_num)
			{
				zbx_jv_set(attrs, "own_name_before_merge", zbx_jv_str(zbx_jv_get_str(kept, idtext, "")));
			}

			if (SUCCEED != zbx_topology_store_write_attrs(run, device_id, attrs, before, &written))
				ret = FAIL;

			zbx_jv_free(attrs);
			vec_clear(&all);
			zbx_vector_str_destroy(&all);
		}

		zbx_jv_free(before);
		vec_clear(&marked);
		zbx_vector_str_destroy(&marked);
		vec_clear(&add);
		zbx_vector_str_destroy(&add);
		zbx_vector_uint64_destroy(&ports);

		if (SUCCEED != ret)
			break;
	}

	zbx_db_free_result(result);
	zbx_jv_free(by_port);

	return ret;
}

/* ---------------------------------------------------------------------------------------------------------------- */
/* IngestDecisions::releaseKeys                                                                                     */

int	zbx_topology_decisions_release_keys(zbx_topology_run_t *run)
{
	zbx_jv_t	*state = dec_state(run), *alias = zbx_jv_get(state, "alias"),
			*port_class = zbx_jv_get(state, "port_class");
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	int		ret = SUCCEED;

	if (NULL == (result = zbx_dbconn_select(run->db, "select id,attrs from topo_nodes where type='device' and"
			" (JSON_EXTRACT(attrs,'$.merged_keys') is not null)")))
		return FAIL;

	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_jv_t		*attrs, *before;
		zbx_vector_str_t	merged, held, keep, release, replaced;
		zbx_vector_uint64_t	scope, scope0;
		zbx_uint64_t		device_id;
		int			written;

		if (1 != zbx_topology_run_tick(run))
			break;

		ZBX_STR2UINT64(device_id, row[0]);
		attrs = zbx_jv_parse_obj(row[1]);
		zbx_vector_str_create(&merged);
		zbx_vector_str_create(&held);
		zbx_vector_str_create(&keep);
		zbx_vector_str_create(&release);
		zbx_vector_str_create(&replaced);
		zbx_vector_uint64_create(&scope);
		zbx_vector_uint64_create(&scope0);
		before = NULL;

		jv_to_vec(zbx_jv_get(attrs, "merged_keys"), &merged);

		if (0 == merged.values_num)
			goto next;

		if (SUCCEED != device_keys(run, device_id, "", &held))
		{
			ret = FAIL;
			goto next;
		}

		for (int i = 0; i < merged.values_num; i++)
		{
			const char	*key = merged.values[i];

			if (0 != is_port_key(key))
			{
				/* a port: key has no key row: it stays while a record names it */
				if (zbx_jv_has(port_class, key))
					zbx_vector_str_append(&keep, zbx_strdup(NULL, key));
				else
					zbx_vector_str_append(&release, zbx_strdup(NULL, key));
				continue;
			}

			{
				const zbx_jv_t	*others = zbx_jv_get(alias, key);
				int		own = 0;

				for (int k = 0; k < zbx_jv_len(others); k++)
				{
					const char	*other = zbx_jv_as_str(zbx_jv_val_at(others, k), "");

					if (0 == vec_has(&merged, other) && 0 != vec_has(&held, other))
						own = 1;
				}

				if (0 != own)
					zbx_vector_str_append(&keep, zbx_strdup(NULL, key));
				else
					zbx_vector_str_append(&release, zbx_strdup(NULL, key));
			}
		}

		if (0 == release.values_num)
			goto next;

		before = zbx_jv_clone(attrs);
		jv_to_vec(zbx_jv_get(attrs, "replaced_chassis"), &replaced);
		zbx_topology_addr_scope_ports(attrs, &scope);
		zbx_topology_addr_scope_ports(attrs, &scope0);

		/* the reporter ports that the released port: keys name leave scope_ports of the Device */
		for (int i = 0; i < release.values_num; i++)
		{
			const char	*rest;
			zbx_uint64_t	hostid;

			if (0 == is_port_key(release.values[i]) || 0 == scope.values_num)
				continue;

			if (SUCCEED != load_reporter_ports(run))
			{
				ret = FAIL;
				goto next;
			}

			port_key_parts(release.values[i], &hostid, &rest);

			for (int p = 0; p < g_rports.values_num; p++)
			{
				const rport_t	*r = (const rport_t *)g_rports.values[p];
				int		at;

				if (r->hostid != hostid || 0 == rest_starts_with_port(rest, r))
					continue;

				if (FAIL != (at = zbx_vector_uint64_search(&scope, r->port_id,
						ZBX_DEFAULT_UINT64_COMPARE_FUNC)))
					zbx_vector_uint64_remove(&scope, at);
			}
		}

		{
			int	same = scope.values_num == scope0.values_num;

			for (int i = 0; 0 != same && i < scope.values_num; i++)
			{
				if (scope.values[i] != scope0.values[i])
					same = 0;
			}

			if (0 == same)
			{
				zbx_jv_del(attrs, "scope_port");

				if (0 != scope.values_num)
				{
					zbx_jv_t	*list = zbx_jv_arr();

					for (int i = 0; i < scope.values_num; i++)
						zbx_jv_push(list, zbx_jv_int((zbx_int64_t)scope.values[i]));

					zbx_jv_set(attrs, "scope_ports", list);
				}
				else
					zbx_jv_del(attrs, "scope_ports");
			}
		}

		for (int i = 0; i < release.values_num; i++)
		{
			char	*value;

			if (SUCCEED != delete_key(run, device_id, release.values[i]))
			{
				ret = FAIL;
				goto next;
			}

			if (NULL != (value = chassis_of_key(release.values[i])))
			{
				vec_remove(&replaced, value);
				zbx_free(value);
			}
		}

		zbx_jv_set(attrs, "replaced_chassis", vec_to_jv(&replaced));

		/* no active chassis key is left: a chassis key held as replaced is the chassis again */
		{
			zbx_db_result_t	active;
			zbx_db_row_t	arow;
			int		count;

			if (NULL == (active = zbx_dbconn_select(run->db, "select count(*) from topo_identity_keys where"
					" device_id=" ZBX_FS_UI64 " and kind='chassis' and replaced=0", device_id)))
			{
				ret = FAIL;
				goto next;
			}

			count = NULL != (arow = zbx_db_fetch(active)) ? atoi(arow[0]) : 0;
			zbx_db_free_result(active);

			if (0 == count)
			{
				zbx_vector_str_t	left;

				zbx_vector_str_create(&left);

				if (SUCCEED != device_keys(run, device_id, " and kind='chassis' and replaced=1", &left))
				{
					zbx_vector_str_destroy(&left);
					ret = FAIL;
					goto next;
				}

				for (int i = 0; i < left.values_num; i++)
				{
					char	*value = chassis_of_key(left.values[i]);

					if (NULL == value)
						continue;

					if (SUCCEED != set_key_replaced(run, device_id, left.values[i], 0))
					{
						zbx_free(value);
						vec_clear(&left);
						zbx_vector_str_destroy(&left);
						ret = FAIL;
						goto next;
					}

					set_chassis_attrs(attrs, value);
					vec_remove(&replaced, value);
					zbx_jv_set(attrs, "replaced_chassis", vec_to_jv(&replaced));
					zbx_free(value);
					break;
				}

				vec_clear(&left);
				zbx_vector_str_destroy(&left);
			}
		}

		if (0 == replaced.values_num)
			zbx_jv_del(attrs, "replaced_chassis");

		if (0 != keep.values_num)
			zbx_jv_set(attrs, "merged_keys", vec_to_jv(&keep));
		else
		{
			const char	*own_name;

			zbx_jv_del(attrs, "merged_keys");

			/* no merged key is left: the Device has the name it had before the merge */
			if (NULL != (own_name = attrs_str(attrs, "own_name_before_merge")))
			{
				char	*copy = zbx_strdup(NULL, own_name);

				zbx_jv_set(attrs, "sysname", zbx_jv_str(copy));
				zbx_jv_del(attrs, "own_name_before_merge");
				zbx_free(copy);
			}
		}

		if (SUCCEED != zbx_topology_store_write_attrs(run, device_id, attrs, before, &written))
			ret = FAIL;
next:
		zbx_jv_free(attrs);
		zbx_jv_free(before);
		vec_clear(&merged);
		zbx_vector_str_destroy(&merged);
		vec_clear(&held);
		zbx_vector_str_destroy(&held);
		vec_clear(&keep);
		zbx_vector_str_destroy(&keep);
		vec_clear(&release);
		zbx_vector_str_destroy(&release);
		vec_clear(&replaced);
		zbx_vector_str_destroy(&replaced);
		zbx_vector_uint64_destroy(&scope);
		zbx_vector_uint64_destroy(&scope0);

		if (SUCCEED != ret)
			break;
	}

	zbx_db_free_result(result);

	return ret;
}

/* ---------------------------------------------------------------------------------------------------------------- */
/* devicesOf, applyOperatorRecords, dismissedPairs                                                                  */

static int	pkey_compare(const void *a, const void *b)
{
	const pkey_t	*x = *(const pkey_t * const *)a, *y = *(const pkey_t * const *)b;
	int		c = strcmp(x->key, y->key);

	if (0 != c)
		return c;

	return x->seq < y->seq ? -1 : (x->seq > y->seq ? 1 : 0);
}

/* IngestDecisions::loadPortKeyed: the keyless Devices by natural key "port:<hostid>:<port name key>:<name key>" */
static int	load_port_keyed(zbx_topology_run_t *run)
{
	zbx_db_result_t		result;
	zbx_db_row_t		row;
	zbx_vector_uint64_t	has_key;
	int			seq = 0, ret = FAIL;

	if (0 != g_pkeyed_loaded)
		return SUCCEED;

	/* the ports of the reporters with a name key: what PHP reads into its own `ports` map */
	if (SUCCEED != load_reporter_ports(run))
		return FAIL;

	zbx_vector_uint64_create(&has_key);
	zbx_dbconn_select_uint64(run->db, "select distinct device_id from topo_identity_keys", &has_key);
	zbx_vector_uint64_sort(&has_key, ZBX_DEFAULT_UINT64_COMPARE_FUNC);

	if (NULL == (result = zbx_dbconn_select(run->db, "select id,attrs from topo_nodes where type='device'"
			" order by id")))
		goto out;

	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_uint64_t		id;
		zbx_jv_t		*attrs;
		char			*name_key;
		zbx_vector_uint64_t	ports;

		ZBX_STR2UINT64(id, row[0]);

		if (FAIL != zbx_vector_uint64_bsearch(&has_key, id, ZBX_DEFAULT_UINT64_COMPARE_FUNC))
			continue;

		attrs = zbx_jv_parse_obj(row[1]);
		name_key = name_key_of(zbx_jv_get_str(attrs, "sysname", ""));

		if ('\0' != *name_key)
		{
			zbx_vector_uint64_create(&ports);
			zbx_topology_addr_scope_ports(attrs, &ports);

			for (int i = 0; i < ports.values_num; i++)
			{
				const rport_t	*r = rport_find(ports.values[i]);
				pkey_t		*e;

				if (NULL == r)
					continue;

				e = (pkey_t *)zbx_malloc(NULL, sizeof(pkey_t));
				e->key = zbx_dsprintf(NULL, "port:" ZBX_FS_UI64 ":%s:%s", r->hostid, r->key, name_key);
				e->device_id = id;
				e->seq = seq++;
				zbx_vector_ptr_append(&g_pkeyed, e);
			}
			zbx_vector_uint64_destroy(&ports);
		}

		zbx_free(name_key);
		zbx_jv_free(attrs);
	}
	zbx_db_free_result(result);

	zbx_vector_ptr_sort(&g_pkeyed, pkey_compare);
	g_pkeyed_loaded = 1;
	ret = SUCCEED;
out:
	zbx_vector_uint64_destroy(&has_key);

	return ret;
}

/* IngestDecisions::devicesOf: unique Device ids in PHP order */
static int	devices_of(zbx_topology_run_t *run, const char *key, zbx_vector_uint64_t *ids)
{
	zbx_vector_uint64_t	found;
	zbx_vector_str_t	alias;
	int			ret = SUCCEED;

	if (0 != is_port_key(key))
	{
		int	lo = 0, hi;

		if (SUCCEED != load_port_keyed(run))
			return FAIL;

		hi = g_pkeyed.values_num;

		while (lo < hi)		/* first entry with a key >= key */
		{
			int	mid = (lo + hi) / 2;

			if (0 > strcmp(((const pkey_t *)g_pkeyed.values[mid])->key, key))
				lo = mid + 1;
			else
				hi = mid;
		}

		for (; lo < g_pkeyed.values_num; lo++)
		{
			const pkey_t	*e = (const pkey_t *)g_pkeyed.values[lo];

			if (0 != strcmp(e->key, key))
				break;

			if (0 == vec_uint64_has(ids, e->device_id))
				zbx_vector_uint64_append(ids, e->device_id);
		}
		return SUCCEED;
	}

	zbx_vector_uint64_create(&found);
	zbx_vector_str_create(&alias);

	if (SUCCEED != zbx_topology_keys_holders(run, key, 0, &found))
	{
		ret = FAIL;
		goto out;
	}

	zbx_topology_decisions_alias_keys(run, key, &alias);

	for (int i = 0; i < alias.values_num; i++)
	{
		if (SUCCEED != zbx_topology_keys_holders(run, alias.values[i], 0, &found))
		{
			ret = FAIL;
			goto out;
		}
	}

	for (int i = 0; i < found.values_num; i++)
	{
		if (0 == vec_uint64_has(ids, found.values[i]))
			zbx_vector_uint64_append(ids, found.values[i]);
	}
out:
	zbx_vector_uint64_destroy(&found);
	vec_clear(&alias);
	zbx_vector_str_destroy(&alias);

	return ret;
}

/* IngestDecisions::findOrCreateProxyNode; 0 on failure */
static zbx_uint64_t	find_or_create_proxy_node(zbx_topology_run_t *run, zbx_uint64_t proxyid)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	zbx_uint64_t	id = 0;

	if (NULL == (result = zbx_dbconn_select(run->db, "select id from topo_nodes where type='proxy' and"
			" proxy_ref=" ZBX_FS_UI64, proxyid)))
		return 0;

	if (NULL != (row = zbx_db_fetch(result)))
		ZBX_STR2UINT64(id, row[0]);

	zbx_db_free_result(result);

	if (0 != id)
		return id;

	{
		zbx_jv_t	*empty = zbx_jv_obj();

		id = zbx_topology_store_insert_node(run, "proxy", 0, 0, empty);
		zbx_jv_free(empty);
	}

	if (0 == id)
		return 0;

	if (ZBX_DB_OK > zbx_dbconn_execute(run->db, "update topo_nodes set proxy_ref=" ZBX_FS_UI64 " where id="
			ZBX_FS_UI64, proxyid, id))
		return 0;

	return id;
}

/* IngestDecisions::applyAcceptChassis */
static int	apply_accept_chassis(zbx_topology_run_t *run, const zbx_jv_t *record)
{
	const char		*old_key = zbx_jv_get_str(record, "key_a", ""), *new_key = zbx_jv_get_str(record, "key_b", "");
	char			*old_chassis = chassis_of_key(old_key), *new_chassis = NULL;
	zbx_vector_uint64_t	ids;
	zbx_uint64_t		device_id;
	zbx_jv_t		*before = NULL, *attrs = NULL;
	zbx_vector_str_t	replaced;
	int			ret = SUCCEED, written, rc, holds;

	if ('\0' == *new_key || NULL == old_chassis || NULL == (new_chassis = chassis_of_key(new_key)))
	{
		zbx_free(old_chassis);
		return SUCCEED;
	}
	zbx_free(new_chassis);

	zbx_vector_uint64_create(&ids);
	zbx_vector_str_create(&replaced);

	if (SUCCEED != (ret = zbx_topology_keys_holders(run, new_key, 0, &ids)))
		goto out;

	if (1 != ids.values_num)
	{
		if (1 < ids.values_num)
			zbx_topology_decisions_note_ambiguous(run, new_key, &ids);
		goto out;
	}

	device_id = ids.values[0];

	/* another Device holds the old chassis: the record finds several Devices, nothing is guessed */
	for (int replaced_flag = 1; replaced_flag >= 0; replaced_flag--)
	{
		int	other = other_holder(run, old_key, replaced_flag, device_id, &rc);

		if (SUCCEED != rc)
		{
			ret = FAIL;
			goto out;
		}

		if (0 != other)
			goto out;
	}

	before = zbx_topology_store_node_attrs(run, device_id);
	attrs = zbx_jv_clone(before);
	jv_to_vec(zbx_jv_get(attrs, "replaced_chassis"), &replaced);

	if (0 == vec_has(&replaced, old_chassis) && 0 != strcmp(old_chassis, zbx_jv_get_str(attrs, "chassis_id", "")))
	{
		zbx_vector_str_append(&replaced, zbx_strdup(NULL, old_chassis));
		zbx_jv_set(attrs, "replaced_chassis", vec_to_jv(&replaced));
	}

	if (SUCCEED != (ret = zbx_topology_store_write_attrs(run, device_id, attrs, before, &written)))
		goto out;

	if (0 > (holds = zbx_topology_keys_device_holds_key(run, device_id, old_key)))
		ret = FAIL;
	else if (0 != holds)
		ret = set_key_replaced(run, device_id, old_key, 1);
	else
		ret = zbx_topology_keys_insert(run, device_id, old_key, "chassis", run->now, 1);
out:
	zbx_free(old_chassis);
	zbx_jv_free(before);
	zbx_jv_free(attrs);
	zbx_vector_uint64_destroy(&ids);
	vec_clear(&replaced);
	zbx_vector_str_destroy(&replaced);

	return ret;
}

/* IngestDecisions::applyOperatorRecords */
int	zbx_topology_decisions_apply_operator_records(zbx_topology_run_t *run)
{
	const zbx_jv_t	*records = zbx_jv_get(dec_state(run), "records");
	int		ret;

	if (SUCCEED != (ret = zbx_topology_decisions_mark_port_keys(run)))
		return ret;

	for (int i = 0; i < zbx_jv_len(records); i++)
	{
		const zbx_jv_t	*record = zbx_jv_val_at(records, i);
		const char	*kind = zbx_jv_get_str(record, "kind", "");

		if (1 != zbx_topology_run_tick(run))
			return SUCCEED;

		if (0 == strcmp(kind, "associate"))
		{
			zbx_vector_uint64_t	ids;
			const char		*key_a = zbx_jv_get_str(record, "key_a", "");
			zbx_uint64_t		target_node = 0;

			zbx_vector_uint64_create(&ids);

			if (SUCCEED != (ret = devices_of(run, key_a, &ids)))
			{
				zbx_vector_uint64_destroy(&ids);
				return ret;
			}

			if (1 < ids.values_num)
			{
				zbx_topology_decisions_note_ambiguous(run, key_a, &ids);
				zbx_vector_uint64_destroy(&ids);
				continue;
			}

			if (0 == ids.values_num)
			{
				zbx_vector_uint64_destroy(&ids);
				continue;
			}

			if (0 == zbx_jv_is_null(zbx_jv_get(record, "hostid")))
			{
				zbx_uint64_t	hostid = (zbx_uint64_t)zbx_jv_get_int(record, "hostid", 0);
				zbx_db_result_t	result;
				int		exists;

				if (NULL == (result = zbx_dbconn_select(run->db, "select 1 from hosts where hostid="
						ZBX_FS_UI64, hostid)))
				{
					zbx_vector_uint64_destroy(&ids);
					return FAIL;
				}

				exists = NULL != zbx_db_fetch(result);
				zbx_db_free_result(result);

				if (0 == exists)
				{
					zbx_vector_uint64_destroy(&ids);
					continue;
				}

				if (0 == (target_node = zbx_topology_store_find_or_create_host_node(run, hostid)))
				{
					zbx_vector_uint64_destroy(&ids);
					return FAIL;
				}
			}
			else if (0 == zbx_jv_is_null(zbx_jv_get(record, "proxyid")))
			{
				if (0 == (target_node = find_or_create_proxy_node(run,
						(zbx_uint64_t)zbx_jv_get_int(record, "proxyid", 0))))
				{
					zbx_vector_uint64_destroy(&ids);
					return FAIL;
				}
			}
			else
			{
				zbx_vector_uint64_destroy(&ids);
				continue;
			}

			/* a refusal (already represented, target taken) is nothing to do: the first association wins */
			int	promoted = zbx_topology_store_promote(run, ids.values[0], target_node, "manual");

			zbx_vector_uint64_destroy(&ids);
			if (-1 == promoted)
				return FAIL;
		}
		else if (0 == strcmp(kind, "accept_chassis"))
		{
			if (SUCCEED != (ret = apply_accept_chassis(run, record)))
				return ret;
		}
	}

	return SUCCEED;
}

/* IngestDecisions::dismissedPairs */
void	zbx_topology_decisions_dismissed_pairs(zbx_topology_run_t *run, zbx_vector_ptr_t *out)
{
	zbx_jv_t	*state = dec_state(run);
	const zbx_jv_t	*records = zbx_jv_get(state, "records"), *class_of = zbx_jv_get(state, "class_of"),
			*class_keys = zbx_jv_get(state, "class_keys");

	for (int r = 0; r < zbx_jv_len(records); r++)
	{
		const zbx_jv_t		*record = zbx_jv_val_at(records, r), *side[2];
		const char		*sides[2];
		zbx_vector_str_t	keys[2];
		zbx_vector_uint64_t	ids[2];
		int			failed = 0;

		if (0 != strcmp(zbx_jv_get_str(record, "kind", ""), "not_same") ||
				NULL == (sides[1] = zbx_jv_get_str(record, "key_b", NULL)))
			continue;

		sides[0] = zbx_jv_get_str(record, "key_a", "");

		if (1 != zbx_topology_run_tick(run))
			return;

		for (int s = 0; s < 2; s++)
		{
			const zbx_jv_t	*c = zbx_jv_get(class_of, sides[s]);

			zbx_vector_str_create(&keys[s]);
			zbx_vector_uint64_create(&ids[s]);

			if (NULL != c && NULL != (side[s] = zbx_jv_val_at(class_keys, (int)zbx_jv_as_int(c, 0))) &&
					ZBX_JV_ARR == zbx_jv_type(side[s]))
				jv_to_vec(side[s], &keys[s]);
			else
				zbx_vector_str_append(&keys[s], zbx_strdup(NULL, sides[s]));

			for (int k = 0; k < keys[s].values_num && 0 == failed; k++)
			{
				if (SUCCEED != devices_of(run, keys[s].values[k], &ids[s]))
					failed = 1;
			}
		}

		if (0 == failed)
		{
			for (int i = 0; i < ids[0].values_num; i++)
			{
				for (int j = 0; j < ids[1].values_num; j++)
				{
					zbx_uint64_t	a = ids[0].values[i], b = ids[1].values[j];
					zbx_topology_dismissed_t	*pair = NULL;

					if (a == b)
						continue;

					if (a > b)
					{
						zbx_uint64_t	t = a;

						a = b;
						b = t;
					}

					for (int p = 0; p < out->values_num && NULL == pair; p++)
					{
						zbx_topology_dismissed_t	*one = (zbx_topology_dismissed_t *)out->values[p];

						if (one->a == a && one->b == b)
							pair = one;
					}

					if (NULL == pair)
					{
						pair = (zbx_topology_dismissed_t *)zbx_malloc(NULL, sizeof(*pair));
						pair->a = a;
						pair->b = b;
						zbx_vector_ptr_append(out, pair);
					}

					pair->created_at = zbx_jv_get_int(record, "created_at", 0);
					pair->created_by = (zbx_uint64_t)zbx_jv_get_int(record, "created_by", 0);
				}
			}
		}

		for (int s = 0; s < 2; s++)
		{
			vec_clear(&keys[s]);
			zbx_vector_str_destroy(&keys[s]);
			zbx_vector_uint64_destroy(&ids[s]);
		}
	}
}
