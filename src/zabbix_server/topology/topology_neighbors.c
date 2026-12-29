/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software; you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

/*
 * server/011: IngestObserve.php in C: pass B of one reporter (resolveLocalPort, remoteKey, neighborIdentity,
 * limitedPorts, reporterNeighbors). The PHP reporter array is built here from the model reporter: the rows of a
 * snapshot are parsed into zbx_jv_t objects, the flag "old" of a NEIGHBORS snapshot is decided as the PHP run
 * (IngestSelf::loadReporters, model 6.2) does.
 */

#include "zbxcommon.h"
#include "topology_dbq.h"
#include "zbxdb.h"
#include "zbxlog.h"
#include "zbxnum.h"
#include "zbxstr.h"

#include "topology_normalize.h"
#include "topology_run.h"
#include "topology_self.h"

#include <ctype.h>
#include <string.h>

#define NB_TYPE_PORTS		1
#define NB_TYPE_NEIGHBORS	2

#define NB_AGE_INTERVALS	3
#define NB_AGE_MIN		ZBX_TOPO_SNAPSHOT_AGE_MIN

/* ------------------------------------------------------------------------------------------------------------ */
/* row access: PHP `$row[key] ?? ''` and `?? null`                                                              */
/* ------------------------------------------------------------------------------------------------------------ */

/* text of a scalar member: NULL for absent, null, array, object; numbers are formatted (a row may hold a number).
 * The result of a number lives in one of 8 rotating buffers. */
static const char	*nb_sn(const zbx_jv_t *row, const char *key)
{
	static char	buffers[8][64];
	static int	next;
	const zbx_jv_t	*value = zbx_jv_get(row, key);

	switch (zbx_jv_type(value))
	{
		case ZBX_JV_STR:
			return zbx_jv_as_str(value, "");
		case ZBX_JV_INT:
			next = (next + 1) % 8;
			zbx_snprintf(buffers[next], sizeof(buffers[next]), ZBX_FS_I64, zbx_jv_as_int(value, 0));
			return buffers[next];
		case ZBX_JV_BOOL:
			return 0 != zbx_jv_as_bool(value, 0) ? "1" : "";
		case ZBX_JV_DBL:
			next = (next + 1) % 8;
			zbx_snprintf(buffers[next], sizeof(buffers[next]), ZBX_FS_I64, zbx_jv_as_int(value, 0));
			return buffers[next];
		default:
			return NULL;
	}
}

/* `(string)($row[key] ?? '')` */
static const char	*nb_s(const zbx_jv_t *row, const char *key)
{
	const char	*value = nb_sn(row, key);

	return NULL != value ? value : "";
}

static int	nb_empty(const zbx_jv_t *row, const char *key)
{
	return '\0' == *nb_s(row, key);
}

static void	nb_lower(char *text)
{
	for (; '\0' != *text; text++)
		*text = (char)tolower((unsigned char)*text);
}

static char	*nb_substr(char *text, size_t max)
{
	if (strlen(text) > max)
		text[max] = '\0';
	return text;
}

/* array_filter(array_intersect_key($row, array_flip($keys)), non-empty and non-null): row order is kept */
static zbx_jv_t	*nb_pick(const zbx_jv_t *row, const char *const *keys)
{
	zbx_jv_t	*out = zbx_jv_obj();

	for (int i = 0; i < zbx_jv_len(row); i++)
	{
		const char	*name = zbx_jv_key_at(row, i);
		const zbx_jv_t	*value = zbx_jv_val_at(row, i);
		int		found = 0;

		for (int k = 0; NULL != keys[k]; k++)
		{
			if (0 == strcmp(keys[k], name))
				found = 1;
		}
		if (0 == found || zbx_jv_is_null(value) ||
				(ZBX_JV_STR == zbx_jv_type(value) && '\0' == *zbx_jv_as_str(value, "")))
		{
			continue;
		}
		zbx_jv_set(out, name, zbx_jv_clone(value));
	}
	return out;
}

static const char *const	nb_claim_keys[] = {"rem_chassis", "rem_chassis_type", "rem_mgmt_ip", "rem_man_addrs",
		"rem_sysname", "rem_port", "rem_port_type", "rem_port_desc", "rem_sys_cap",
		"rem_sys_desc", "source", NULL};
static const char *const	nb_addr_keys[] = {"rem_mgmt_ip", "rem_man_addrs", NULL};
static const char *const	nb_hint_keys[] = {"rem_port", "rem_port_desc", "rem_port_type", NULL};

static zbx_jv_t	*nb_jstr_or_null(const char *value)
{
	return NULL != value ? zbx_jv_str(value) : zbx_jv_null();
}

static zbx_jv_t	*nb_ensure(zbx_jv_t **slot, int array)
{
	if (NULL == *slot)
		*slot = 0 != array ? zbx_jv_arr() : zbx_jv_obj();
	return *slot;
}

/* `$summary[name]['count']++; $summary[name]['by_rule'][itemid]++` */
static void	nb_summary_rule(zbx_topology_run_t *run, const char *name, zbx_uint64_t itemid)
{
	zbx_jv_t	*section = zbx_jv_obj_at(run->summary, name);
	char		key[32];

	zbx_jv_inc(section, "count", 1);
	zbx_snprintf(key, sizeof(key), ZBX_FS_UI64, itemid);
	zbx_jv_inc(zbx_jv_obj_at(section, "by_rule"), key, 1);
}

/* ------------------------------------------------------------------------------------------------------------ */
/* the allowed age of a snapshot (IngestSelf::allowedAge, CTopologyFreshness)                           */
/* ------------------------------------------------------------------------------------------------------------ */

/* topology_interval_seconds: 0 = no base */
static zbx_int64_t	nb_interval_seconds(const char *text)
{
	char		*simple = zbx_strdup(NULL, text), *semicolon;
	const char	*p;
	zbx_int64_t	seconds = 0, multiplier = 1;
	int		digits = 0;

	if (NULL != (semicolon = strchr(simple, ';')))
		*semicolon = '\0';
	zbx_lrtrim(simple, " \t\n\r\v");
	for (p = simple; '\0' != *p && 0 != isdigit((unsigned char)*p); p++)
	{
		seconds = seconds * 10 + (*p - '0');
		digits++;
	}
	if (1 > digits || 9 < digits)
		goto fail;
	switch (*p)
	{
		case '\0':
		case 's':
			multiplier = 1;
			break;
		case 'm':
			multiplier = 60;
			break;
		case 'h':
			multiplier = 3600;
			break;
		case 'd':
			multiplier = 86400;
			break;
		case 'w':
			multiplier = 604800;
			break;
		default:
			goto fail;
	}
	if ('\0' != *p && '\0' != p[1])
		goto fail;
	zbx_free(simple);
	return seconds * multiplier;
fail:
	zbx_free(simple);
	return 0;
}

static int	nb_load_macros(zbx_topology_run_t *run, zbx_uint64_t hostid, zbx_jv_t *macros)
{
	zbx_vector_uint64_t	level, next, seen;
	zbx_db_result_t		result;
	zbx_db_row_t		row;
	int			ret = FAIL;

	zbx_vector_uint64_create(&level);
	zbx_vector_uint64_create(&next);
	zbx_vector_uint64_create(&seen);
	zbx_vector_uint64_append(&level, hostid);
	zbx_vector_uint64_append(&seen, hostid);

	for (int depth = 0; 0 < level.values_num && 20 > depth; depth++)
	{
		zbx_vector_uint64_clear(&next);
		for (int i = 0; i < level.values_num; i++)
		{
			if (NULL == (result = zbx_dbconn_select(run->db, "select macro,value from hostmacro where hostid="
					ZBX_FS_UI64 " and type=0", level.values[i])))
			{
				goto out;
			}
			while (NULL != (row = zbx_db_fetch(result)))
			{
				if (!zbx_jv_has(macros, row[0]))
					zbx_jv_set(macros, row[0], zbx_jv_str(NULL != row[1] ? row[1] : ""));
			}
			zbx_db_free_result(result);

			if (NULL == (result = zbx_dbconn_select(run->db, "select templateid from hosts_templates"
					" where hostid=" ZBX_FS_UI64, level.values[i])))
			{
				goto out;
			}
			while (NULL != (row = zbx_db_fetch(result)))
			{
				zbx_uint64_t	id;

				ZBX_STR2UINT64(id, row[0]);
				if (FAIL == zbx_vector_uint64_search(&seen, id, ZBX_DEFAULT_UINT64_COMPARE_FUNC))
				{
					zbx_vector_uint64_append(&seen, id);
					zbx_vector_uint64_append(&next, id);
				}
			}
			zbx_db_free_result(result);
		}
		zbx_vector_uint64_clear(&level);
		for (int i = 0; i < next.values_num; i++)
			zbx_vector_uint64_append(&level, next.values[i]);
	}
	if (NULL == (result = zbx_dbconn_select(run->db, "select macro,value from globalmacro where type=0")))
		goto out;
	while (NULL != (row = zbx_db_fetch(result)))
	{
		if (!zbx_jv_has(macros, row[0]))
			zbx_jv_set(macros, row[0], zbx_jv_str(NULL != row[1] ? row[1] : ""));
	}
	zbx_db_free_result(result);
	ret = SUCCEED;
out:
	zbx_vector_uint64_destroy(&level);
	zbx_vector_uint64_destroy(&next);
	zbx_vector_uint64_destroy(&seen);
	return ret;
}

/* the resolve() closure of topology_rule_base: allocated, or NULL when a statement failed */
static char	*nb_resolve_macros(zbx_topology_run_t *run, const char *text, zbx_uint64_t hostid)
{
	zbx_jv_t	*macros;
	char		*out = NULL;
	size_t		out_alloc = 0, out_offset = 0;
	const char	*p = text;

	if (NULL == strstr(text, "{$"))
		return zbx_strdup(NULL, text);

	macros = zbx_jv_obj();
	if (SUCCEED != nb_load_macros(run, hostid, macros))
	{
		zbx_jv_free(macros);
		return NULL;
	}
	while ('\0' != *p)
	{
		if ('{' == p[0] && '$' == p[1])
		{
			const char	*q = p + 2;

			while (0 != isupper((unsigned char)*q) || 0 != isdigit((unsigned char)*q) || '_' == *q ||
					'.' == *q)
			{
				q++;
			}
			if (q > p + 2 && '}' == *q)
			{
				char		*name = zbx_strdup(NULL, p);
				const char	*value;

				name[q + 1 - p] = '\0';
				value = zbx_jv_get_str(macros, name, NULL);
				zbx_strcpy_alloc(&out, &out_alloc, &out_offset, NULL != value ? value : name);
				zbx_free(name);
				p = q + 1;
				continue;
			}
		}
		zbx_chrcpy_alloc(&out, &out_alloc, &out_offset, *p++);
	}
	zbx_jv_free(macros);
	if (NULL == out)
		out = zbx_strdup(NULL, "");
	return out;
}

/* topology_rule_base: 0 = no base (null); FAIL only through *failed */
static zbx_int64_t	nb_rule_base(zbx_topology_run_t *run, zbx_uint64_t itemid, int *failed)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	zbx_uint64_t	hostid, master_itemid;
	int		type, has_master;
	char		*delay = NULL, *text;
	zbx_int64_t	base = 0;
	zbx_uint64_t	ids[2];

	*failed = 0;
	if (NULL == (result = zbx_dbconn_select(run->db, "select hostid,type,delay,master_itemid from items"
			" where itemid=" ZBX_FS_UI64, itemid)))
	{
		*failed = 1;
		return 0;
	}
	if (NULL == (row = zbx_db_fetch(result)))
	{
		zbx_db_free_result(result);
		return 0;
	}
	ZBX_STR2UINT64(hostid, row[0]);
	type = atoi(row[1]);
	delay = zbx_strdup(NULL, NULL != row[2] ? row[2] : "");
	has_master = NULL != row[3];
	master_itemid = 0;
	if (0 != has_master)
		ZBX_STR2UINT64(master_itemid, row[3]);
	zbx_db_free_result(result);

	ids[0] = itemid;
	ids[1] = itemid;
	for (int depth = 0; 18 == type && 0 != has_master && 20 > depth; depth++)
	{
		ids[1] = master_itemid;
		if (NULL == (result = zbx_dbconn_select(run->db, "select type,delay,master_itemid from items"
				" where itemid=" ZBX_FS_UI64, master_itemid)))
		{
			*failed = 1;
			goto out;
		}
		if (NULL == (row = zbx_db_fetch(result)))
		{
			zbx_db_free_result(result);
			goto out;
		}
		type = atoi(row[0]);
		zbx_free(delay);
		delay = zbx_strdup(NULL, NULL != row[1] ? row[1] : "");
		has_master = NULL != row[2];
		master_itemid = 0;
		if (0 != has_master)
			ZBX_STR2UINT64(master_itemid, row[2]);
		zbx_db_free_result(result);
	}
	if (18 == type)
		goto out;	/* a chain that never ends in an item with its own interval */

	for (int i = 0; i < 2; i++)
	{
		if (NULL == (result = zbx_dbconn_select(run->db, "select params from item_preproc where itemid="
				ZBX_FS_UI64 " and type=20 order by step limit 1", ids[i])))
		{
			*failed = 1;
			goto out;
		}
		if (NULL != (row = zbx_db_fetch(result)))
		{
			char	*params = zbx_strdup(NULL, NULL != row[0] ? row[0] : "");

			zbx_db_free_result(result);
			if (NULL != (text = nb_resolve_macros(run, params, hostid)))
			{
				base = nb_interval_seconds(text);
				zbx_free(text);
			}
			else
				*failed = 1;
			zbx_free(params);
			goto out;
		}
		zbx_db_free_result(result);
	}
	if (2 == type)
		goto out;	/* a Zabbix trapper: no interval */

	if (NULL != (text = nb_resolve_macros(run, delay, hostid)))
	{
		base = nb_interval_seconds(text);
		zbx_free(text);
	}
	else
		*failed = 1;
out:
	zbx_free(delay);
	return base;
}

/*
 * IngestSelf::allowedAge: the age a NEIGHBORS snapshot of the rule may have: min(threshold, max(3 * base, 600)); no
 * base: the freshness threshold. Read once per run per rule (the cache is keyed by the run and its clock).
 * Not static: the normalize stage that fills summary.snapshots_old needs the same value.
 */
int	zbx_topology_neighbors_allowed_age(zbx_topology_run_t *run, zbx_uint64_t itemid)
{
	static zbx_jv_t		*ages;
	static zbx_topology_run_t	*ages_run;
	static int		ages_now;
	char			key[32];
	zbx_int64_t		base, age;
	int			failed;

	if (NULL == ages || ages_run != run || ages_now != run->now)
	{
		zbx_jv_free(ages);
		ages = zbx_jv_obj();
		ages_run = run;
		ages_now = run->now;
	}
	zbx_snprintf(key, sizeof(key), ZBX_FS_UI64, itemid);
	if (zbx_jv_has(ages, key))
		return (int)zbx_jv_get_int(ages, key, run->max_age_seconds);

	/* a failed statement is the same as "a database that is only a stand-in": no base (PHP catches Throwable) */
	base = nb_rule_base(run, itemid, &failed);
	if (0 != failed || 0 >= base)
	{
		age = run->max_age_seconds;
	}
	else
	{
		age = NB_AGE_INTERVALS * base;
		if (NB_AGE_MIN > age)
			age = NB_AGE_MIN;
		if (age > run->max_age_seconds)
			age = run->max_age_seconds;
	}
	zbx_jv_set(ages, key, zbx_jv_int(age));
	return (int)age;
}

/* ------------------------------------------------------------------------------------------------------------ */
/* the reporter as IngestSelf::loadReporters builds it                                                          */
/* ------------------------------------------------------------------------------------------------------------ */

typedef struct
{
	zbx_uint64_t		itemid;
	int			clock;
	int			old;
	zbx_vector_ptr_t	rows;	/* zbx_jv_t objects of the model, read only */
}
nb_snapshot_t;

static void	nb_snapshot_free(nb_snapshot_t *snapshot)
{
	zbx_vector_ptr_destroy(&snapshot->rows);
	zbx_free(snapshot);
}

/* the snapshots of one topology type of the C reporter, in the model order (hostid, unit, type, itemid) */
static void	nb_snapshots_of(zbx_topology_run_t *run, const zbx_topology_model_reporter_t *reporter, int type,
		zbx_vector_ptr_t *out)
{
	zbx_vector_ptr_create(out);
	for (int i = 0; i < reporter->snapshots.values_num; i++)
	{
		const zbx_topology_model_snapshot_t	*source = (const zbx_topology_model_snapshot_t *)
								reporter->snapshots.values[i];
		nb_snapshot_t				*snapshot;

		if (!ZBX_TOPOLOGY_HAS_SECTION(source, type))
			continue;
		snapshot = (nb_snapshot_t *)zbx_calloc(NULL, 1, sizeof(*snapshot));
		snapshot->itemid = source->itemid;
		snapshot->clock = source->clock;
		zbx_vector_ptr_create(&snapshot->rows);
		/* 2.59, 2.96 (model 6.2): old = the clock is older than the run time minus the allowed age */
		if (NB_TYPE_NEIGHBORS == type)
		{
			snapshot->old = snapshot->clock < run->now -
					zbx_topology_neighbors_allowed_age(run, snapshot->itemid);
		}
		for (int r = 0; r < source->rows.values_num; r++)
		{
			if ((zbx_uint64_t)type == source->row_sections.values[r])
				zbx_vector_ptr_append(&snapshot->rows, source->rows.values[r]);
		}
		zbx_vector_ptr_append(out, snapshot);
	}
}

/* ------------------------------------------------------------------------------------------------------------ */
/* resolveLocalPort                                                                                             */
/* ------------------------------------------------------------------------------------------------------------ */

typedef zbx_topology_port_t	nb_port_t;

void	zbx_topology_neighbors_port_free(zbx_topology_port_t *port)
{
	zbx_free(port->name);
	zbx_free(port->descr);
	zbx_free(port->mac);
	zbx_free(port);
}

static const char	*nb_port_field(const nb_port_t *port, const char *field)
{
	return 0 == strcmp(field, "name") ? port->name : (0 == strcmp(field, "descr") ? port->descr : port->mac);
}

/* `$compare((string) $x)`: clean (form 0) or name key (form 1); allocated or NULL */
static char	*nb_compare(int form, const char *value)
{
	return 0 == form ? zbx_topology_normalize_clean(value) : zbx_topology_normalize_name_key(value);
}

/* the ports whose field is set and whose compared value equals `value`; returns the number of hits, *first = index */
static int	nb_hits(const zbx_vector_ptr_t *ports, int form, const char *field, const char *value, int *first)
{
	int	hits = 0;

	for (int i = 0; i < ports->values_num; i++)
	{
		const char	*own = nb_port_field((const nb_port_t *)ports->values[i], field);
		char		*normal;

		if (NULL == own)
			continue;
		normal = nb_compare(form, own);
		if (NULL != normal && 0 == strcmp(normal, value))
		{
			if (0 == hits)
				*first = i;
			hits++;
		}
		zbx_free(normal);
	}
	return hits;
}

static int	nb_by_index(const zbx_vector_ptr_t *ports, zbx_int64_t if_index)
{
	for (int i = 0; i < ports->values_num; i++)
	{
		if (((const nb_port_t *)ports->values[i])->if_index == if_index)
			return i;
	}
	return -1;
}

/* a PORTS row of the reporter into its list of ports: one port per if_index, the first non-empty name, descr, mac */
void	zbx_topology_neighbors_port_add(zbx_vector_ptr_t *ports, const zbx_jv_t *row)
{
	zbx_int64_t	if_index = nb_empty(row, "if_index") ? 0 : (zbx_int64_t)strtoll(nb_s(row, "if_index"), NULL, 10);
	int		p;
	nb_port_t	*port;

	if (-1 == (p = nb_by_index(ports, if_index)))
	{
		port = (nb_port_t *)zbx_calloc(NULL, 1, sizeof(*port));
		port->if_index = if_index;
		zbx_vector_ptr_append(ports, port);
	}
	else
		port = (nb_port_t *)ports->values[p];

	if (!nb_empty(row, "name") && NULL == port->name)
		port->name = zbx_strdup(NULL, nb_s(row, "name"));
	if (!nb_empty(row, "descr") && NULL == port->descr)
		port->descr = zbx_strdup(NULL, nb_s(row, "descr"));
	if (!nb_empty(row, "mac") && NULL == port->mac)
		port->mac = zbx_strdup(NULL, nb_s(row, "mac"));
}

/*
 * IngestObserve::resolveLocalPort (model 6.7.6): returns NULL and *if_index when the local port is resolved, else the
 * reason text.
 */
const char	*zbx_topology_neighbors_local_port(const zbx_jv_t *row, const zbx_vector_ptr_t *ports, zbx_int64_t *if_index)
{
	static const char *const	pairs[][2] = {{"loc_port_id", "name"}, {"loc_port_id", "descr"},
			{"loc_port_desc", "name"}, {"loc_port_desc", "descr"}};
	const char			*id, *type, *num;
	int				several = 0, first, number;

	if (NULL != nb_sn(row, "if_index") && !nb_empty(row, "if_index"))
	{
		*if_index = (zbx_int64_t)strtoll(nb_s(row, "if_index"), NULL, 10);
		return NULL;
	}
	if (0 == ports->values_num)
		return "no_ports";

	/* 2.104: a row with only the name of its local port */
	if (nb_empty(row, "loc_port_num") && !nb_empty(row, "if_name"))
	{
		for (int form = 0; form < 2; form++)
		{
			char	*value = nb_compare(form, nb_s(row, "if_name"));
			int	hits;

			if (NULL == value)
				continue;
			hits = nb_hits(ports, form, "name", value, &first);
			zbx_free(value);
			if (1 == hits)
			{
				*if_index = ((const nb_port_t *)ports->values[first])->if_index;
				return NULL;
			}
			if (1 < hits)
				return "name_on_several_ports";
		}
		return "name_not_found";
	}

	id = nb_sn(row, "loc_port_id");
	type = nb_s(row, "loc_port_id_type");
	/* step 1: by the subtype of the port id */
	if (NULL != id && '\0' != *id)
	{
		if (0 == strcmp(type, "interfaceName"))
		{
			char	*needle = zbx_topology_normalize_clean(id);
			int	hits = 0;

			first = -1;
			for (int i = 0; i < ports->values_num; i++)
			{
				const nb_port_t	*port = (const nb_port_t *)ports->values[i];
				char		*own;

				if (NULL == port->name)
					continue;
				own = zbx_topology_normalize_clean(port->name);
				/* PHP compares two nullable strings with ===: null equals null */
				if ((NULL == own && NULL == needle) || (NULL != own && NULL != needle &&
						0 == strcmp(own, needle)))
				{
					if (0 == hits)
						first = i;
					hits++;
				}
				zbx_free(own);
			}
			zbx_free(needle);
			if (1 == hits)
			{
				*if_index = ((const nb_port_t *)ports->values[first])->if_index;
				return NULL;
			}
		}
		else if (0 == strcmp(type, "macAddress"))
		{
			char		**macs = (char **)zbx_malloc(NULL, sizeof(char *) *
							(size_t)(ports->values_num + 1));
			char		*lower_id = zbx_strdup(NULL, id);
			int		hit = -1, ret;

			nb_lower(lower_id);
			for (int i = 0; i < ports->values_num; i++)
			{
				char	*mac = zbx_strdup(NULL, NULL != ((const nb_port_t *)ports->values[i])->mac ?
						((const nb_port_t *)ports->values[i])->mac : "");

				nb_lower(mac);
				macs[i] = mac;
			}
			ret = zbx_topology_normalize_port_mac(lower_id, (const char *const *)macs, ports->values_num, &hit);
			for (int i = 0; i < ports->values_num; i++)
				zbx_free(macs[i]);
			zbx_free(macs);
			zbx_free(lower_id);
			if (SUCCEED == ret && -1 != hit)
			{
				*if_index = ((const nb_port_t *)ports->values[hit])->if_index;
				return NULL;
			}
		}
		else if (0 == strcmp(type, "local"))
		{
			if (SUCCEED == zbx_topology_normalize_numeric_id(id, &number) &&
					-1 != nb_by_index(ports, number))
			{
				*if_index = number;
				return NULL;
			}
		}
	}

	/* step 2: id, then description, against name, then descr; the cleaned names first, then the name key */
	for (int form = 0; form < 2; form++)
	{
		for (size_t p = 0; p < ARRSIZE(pairs); p++)
		{
			char	*value;
			int	hits;

			if (NULL == nb_sn(row, pairs[p][0]))
				continue;
			if (NULL == (value = nb_compare(form, nb_s(row, pairs[p][0]))))
				continue;
			hits = nb_hits(ports, form, pairs[p][1], value, &first);
			zbx_free(value);
			if (1 == hits)
			{
				*if_index = ((const nb_port_t *)ports->values[first])->if_index;
				return NULL;
			}
			several = several || 1 < hits;
		}
	}
	if (0 != several)
		return "name_on_several_ports";

	/* step 3: the port number as an ifIndex */
	num = nb_sn(row, "loc_port_num");
	if (NULL != num && SUCCEED == zbx_topology_normalize_numeric_id(num, &number) &&
			-1 != nb_by_index(ports, number))
	{
		*if_index = number;
		return NULL;
	}
	return "if_index_missing";
}

/* TopologyNormalize::localPortRef: allocated */
static char	*nb_local_port_ref(const zbx_jv_t *row)
{
	const char	*num;
	char		*clean, *ref;
	int		number;

	if (NULL != nb_sn(row, "if_index") && !nb_empty(row, "if_index"))
	{
		const char	*index = nb_s(row, "if_index");

		if (SUCCEED == zbx_topology_normalize_numeric_id(index, &number))
			return zbx_dsprintf(NULL, "ifindex:%d", number);
		clean = zbx_topology_normalize_clean(index);
		ref = zbx_dsprintf(NULL, "ifindex:%s", NULL != clean ? clean : "");
		zbx_free(clean);
		return ref;
	}
	num = nb_s(row, "loc_port_num");
	if ('\0' == *num && NULL != (clean = zbx_topology_normalize_clean(nb_s(row, "if_name"))))
	{
		ref = zbx_dsprintf(NULL, "name:%s", clean);
		zbx_free(clean);
		return nb_substr(ref, 64);
	}
	if (SUCCEED == zbx_topology_normalize_numeric_id(num, &number))
		return nb_substr(zbx_dsprintf(NULL, "num:%d", number), 64);
	clean = zbx_topology_normalize_clean(num);
	ref = zbx_dsprintf(NULL, "num:%s", NULL != clean ? clean : "");
	zbx_free(clean);
	return nb_substr(ref, 64);
}

/* IngestObserve::remoteKey: allocated */
static char	*nb_remote_key(const zbx_jv_t *row, const char *segment)
{
	char	*key = zbx_topology_keys_chassis_key(nb_sn(row, "rem_chassis"), nb_sn(row, "rem_chassis_type"), segment);

	if (NULL != key)
		return key;
	if (NULL != (key = zbx_topology_keys_ip_key(nb_sn(row, "rem_mgmt_ip"), segment)))
		return key;
	return nb_substr(zbx_dsprintf(NULL, "sysname:%s", nb_s(row, "rem_sysname")), 300);
}

/* `in_array($row['rem_chassis_type'] ?? null, [null, '', 'macAddress'], true)` */
static int	nb_type_is_mac_or_none(const zbx_jv_t *row)
{
	const char	*type = nb_sn(row, "rem_chassis_type");

	return NULL == type || '\0' == *type || 0 == strcmp(type, "macAddress");
}

/* IngestObserve::neighborIdentity: allocated or NULL (no identity at all) */
static char	*nb_neighbor_identity(const zbx_jv_t *row, const char *segment)
{
	const char		*chassis = nb_empty(row, "rem_chassis") ? NULL : nb_s(row, "rem_chassis"), *name;
	char			*key, *kind = NULL, *cdp, *joined;
	zbx_jv_t		*attrs;
	zbx_vector_str_t	addrs;

	if (NULL != chassis && 0 != nb_type_is_mac_or_none(row) && 0 != zbx_topology_normalize_is_placeholder_mac(chassis))
		chassis = NULL;
	if (NULL != (key = zbx_topology_keys_chassis_key(chassis, nb_sn(row, "rem_chassis_type"), segment)))
		return key;

	name = nb_s(row, "rem_sysname");
	if (0 == strcmp(nb_sn(row, "source") != NULL ? nb_sn(row, "source") : "lldp", "cdp") && '\0' != *name)
	{
		cdp = zbx_topology_normalize_cdp_device_id(name, &kind);
		if (NULL != kind && 0 == strcmp(kind, "key") && NULL != cdp)
		{
			zbx_free(kind);
			key = zbx_dsprintf(NULL, "cdp:%s:%s", segment, cdp);
			zbx_free(cdp);
			return key;
		}
		zbx_free(kind);
		zbx_free(cdp);
	}

	attrs = nb_pick(row, nb_addr_keys);
	zbx_vector_str_create(&addrs);
	zbx_topology_addr_claim_addresses(attrs, &addrs);
	zbx_jv_free(attrs);
	if (0 == addrs.values_num && '\0' == *name)
	{
		zbx_vector_str_clear_ext(&addrs, zbx_str_free);
		zbx_vector_str_destroy(&addrs);
		return NULL;
	}
	zbx_vector_str_sort(&addrs, ZBX_DEFAULT_STR_COMPARE_FUNC);
	joined = zbx_strdup(NULL, "");
	for (int i = 0; i < addrs.values_num; i++)
		joined = zbx_strdcatf(joined, "%s%s", 0 < i ? "," : "", addrs.values[i]);
	key = zbx_dsprintf(NULL, "addr:%s|name:%s", joined, name);
	zbx_free(joined);
	zbx_vector_str_clear_ext(&addrs, zbx_str_free);
	zbx_vector_str_destroy(&addrs);
	return key;
}

/* ------------------------------------------------------------------------------------------------------------ */
/* limitedPorts                                                                                                 */
/* ------------------------------------------------------------------------------------------------------------ */

typedef struct
{
	zbx_int64_t	if_index;
	zbx_jv_t	*identities;	/* set: identity => true */
	char		*ref;
}
nb_limit_t;

static int	nb_limit_cmp(const void *a, const void *b)
{
	const nb_limit_t	*one = *(const nb_limit_t * const *)a, *two = *(const nb_limit_t * const *)b;

	return one->if_index < two->if_index ? -1 : (one->if_index > two->if_index ? 1 : 0);
}

/* IngestObserve::limitedPorts: local if_index => number of neighbors, for the ports over the limit; cached in the run */
static const zbx_jv_t	*nb_limited_ports(zbx_topology_run_t *run, const zbx_topology_model_reporter_t *reporter,
		const zbx_vector_ptr_t *neighbors, const zbx_vector_ptr_t *ports, const char *segment)
{
	char			key[32];
	zbx_jv_t		*cache, *limited, *index_of;
	zbx_vector_ptr_t	list;

	zbx_snprintf(key, sizeof(key), ZBX_FS_UI64, reporter->hostid);
	cache = nb_ensure(&run->limited_ports, 0);
	if (zbx_jv_has(cache, key))
		return zbx_jv_get(cache, key);

	zbx_vector_ptr_create(&list);
	index_of = zbx_jv_obj();
	for (int s = 0; s < neighbors->values_num; s++)
	{
		const nb_snapshot_t	*snapshot = (const nb_snapshot_t *)neighbors->values[s];

		if (0 != snapshot->old)
			continue;
		for (int r = 0; r < snapshot->rows.values_num; r++)
		{
			const zbx_jv_t	*row = (const zbx_jv_t *)snapshot->rows.values[r];
			zbx_int64_t	if_index;
			char		*identity;

			if (NULL != zbx_topology_neighbors_local_port(row, ports, &if_index))
				continue;
			if (NULL == (identity = nb_neighbor_identity(row, segment)))
				continue;
			{
				char		pk[32];
				nb_limit_t	*entry;

				zbx_snprintf(pk, sizeof(pk), ZBX_FS_I64, if_index);
				if (!zbx_jv_has(index_of, pk))
				{
					entry = (nb_limit_t *)zbx_calloc(NULL, 1, sizeof(*entry));
					entry->if_index = if_index;
					entry->identities = zbx_jv_obj();
					entry->ref = nb_local_port_ref(row);	/* $refs[$if_index] ??= ... */
					zbx_jv_set(index_of, pk, zbx_jv_int(list.values_num));
					zbx_vector_ptr_append(&list, entry);
				}
				entry = (nb_limit_t *)list.values[zbx_jv_get_int(index_of, pk, 0)];
				zbx_jv_set(entry->identities, identity, zbx_jv_bool(1));
			}
			zbx_free(identity);
		}
	}
	zbx_jv_free(index_of);

	limited = zbx_jv_obj();
	zbx_vector_ptr_sort(&list, nb_limit_cmp);	/* ksort of the integer keys */
	for (int i = 0; i < list.values_num; i++)
	{
		nb_limit_t	*entry = (nb_limit_t *)list.values[i];
		int		count = zbx_jv_len(entry->identities);

		if (count > run->port_neighbors_max)
		{
			char		pk[32];
			zbx_jv_t	*item;

			zbx_snprintf(pk, sizeof(pk), ZBX_FS_I64, entry->if_index);
			zbx_jv_set(limited, pk, zbx_jv_int(count));
			item = zbx_jv_push(zbx_jv_arr_at(run->summary, "ports_neighbor_limit"), zbx_jv_obj());
			zbx_jv_set(item, "hostid", zbx_jv_int((zbx_int64_t)reporter->hostid));
			zbx_jv_set(item, "host", zbx_jv_str(NULL != reporter->host ? reporter->host : ""));
			zbx_jv_set(item, "local_port_ref", zbx_jv_str(entry->ref));
			zbx_jv_set(item, "neighbors", zbx_jv_int(count));
		}
		zbx_jv_free(entry->identities);
		zbx_free(entry->ref);
		zbx_free(entry);
	}
	zbx_vector_ptr_destroy(&list);

	return zbx_jv_set(cache, key, limited);
}

/* ------------------------------------------------------------------------------------------------------------ */
/* reporterNeighbors                                                                                            */
/* ------------------------------------------------------------------------------------------------------------ */

typedef struct
{
	zbx_int64_t	if_index;
	char		*remote_key;
	zbx_uint64_t	itemid;
	int		clock;
	zbx_jv_t	*row;
	char		*port_ref;
	int		is_limited;
	int		rank;
	int		seq;
}
nb_sorted_t;

static void	nb_sorted_free(nb_sorted_t *item)
{
	zbx_jv_free(item->row);
	zbx_free(item->remote_key);
	zbx_free(item->port_ref);
	zbx_free(item);
}

/* sorted by [if_index, rank, remote_key, itemid, source]; ties keep the order of insertion */
static const char	*nb_source(const zbx_jv_t *row);

static int	nb_sorted_cmp(const void *a, const void *b)
{
	const nb_sorted_t	*one = *(const nb_sorted_t * const *)a, *two = *(const nb_sorted_t * const *)b;
	int			c;

	if (one->if_index != two->if_index)
		return one->if_index < two->if_index ? -1 : 1;
	if (one->rank != two->rank)
		return one->rank < two->rank ? -1 : 1;
	if (0 != (c = strcmp(one->remote_key, two->remote_key)))
		return c < 0 ? -1 : 1;
	if (one->itemid != two->itemid)
		return one->itemid < two->itemid ? -1 : 1;
	if (0 != (c = strcmp(nb_source(one->row), nb_source(two->row))))
		return c < 0 ? -1 : 1;
	return one->seq < two->seq ? -1 : (one->seq > two->seq ? 1 : 0);
}

static int	nb_looks_like_mac(const char *text)
{
	if (NULL == text || 17 != strlen(text))
		return 0;
	for (int i = 0; i < 17; i++)
	{
		if (2 == i % 3)
		{
			if (':' != text[i])
				return 0;
		}
		else if (0 == isxdigit((unsigned char)text[i]))
			return 0;
	}
	return 1;
}

static const char	*nb_source(const zbx_jv_t *row)
{
	const char	*source = nb_sn(row, "source");

	return NULL == source || '\0' == *source ? "lldp" : source;
}

/* the candidate that every pass B outcome pushes: fields in the order of PHP */
static zbx_jv_t	*nb_candidate_head(zbx_uint64_t hostid, zbx_uint64_t itemid, int clock, const char *source,
		const char *port_ref, zbx_uint64_t local_port_id, zbx_uint64_t remote_device_id, const char *remote_key,
		zbx_jv_t *remote_attrs)
{
	zbx_jv_t	*c = zbx_jv_obj();

	zbx_jv_set(c, "hostid", zbx_jv_int((zbx_int64_t)hostid));
	zbx_jv_set(c, "itemid", zbx_jv_int((zbx_int64_t)itemid));
	zbx_jv_set(c, "clock", zbx_jv_int(clock));
	zbx_jv_set(c, "source", zbx_jv_str(source));
	zbx_jv_set(c, "local_port_ref", zbx_jv_str(port_ref));
	zbx_jv_set(c, "local_port_id", 0 != local_port_id ? zbx_jv_int((zbx_int64_t)local_port_id) : zbx_jv_null());
	zbx_jv_set(c, "remote_device_id", 0 != remote_device_id ? zbx_jv_int((zbx_int64_t)remote_device_id) :
			zbx_jv_null());
	zbx_jv_set(c, "remote_key", zbx_jv_str(remote_key));
	zbx_jv_set(c, "remote_attrs", remote_attrs);
	return c;
}

/* task 213: the observation row of the row (LLD's topo_lld_row, carried in the row as "_row"): the result of the run is stored next to it */
static void	nb_candidate_row(zbx_jv_t *c, const zbx_jv_t *row)
{
	zbx_jv_set(c, "row_id", zbx_jv_has(row, "_row") ? zbx_jv_int(zbx_jv_get_int(row, "_row", 0)) : zbx_jv_null());
}

/* the tail of a candidate that has no far port work: level port, no reason, no remote port, empty hint */
/* task 214: a row with the claim of an earlier row of the rule (the same local port and remote key) has a result of its own: `duplicate_claim`, with the row that holds the claim */
static void	nb_candidate_duplicate(zbx_jv_t *c, zbx_int64_t claim_row_id)
{
	zbx_jv_set(c, "claim_row_id", 0 != claim_row_id ? zbx_jv_int(claim_row_id) : zbx_jv_null());
}

static void	nb_candidate_tail_plain(zbx_jv_t *c, const char *pre_outcome, const char *unresolved_reason)
{
	zbx_jv_set(c, "pre_outcome", zbx_jv_str(pre_outcome));
	zbx_jv_set(c, "level", zbx_jv_str("port"));
	zbx_jv_set(c, "far_port_reason", zbx_jv_null());
	if (NULL != unresolved_reason)
		zbx_jv_set(c, "unresolved_reason", zbx_jv_str(unresolved_reason));
	zbx_jv_set(c, "remote_port_id", zbx_jv_null());
	zbx_jv_set(c, "port_label", zbx_jv_null());
	zbx_jv_set(c, "rem_port_desc", zbx_jv_str(""));
	zbx_jv_set(c, "pseudo_index", zbx_jv_null());
	zbx_jv_set(c, "pseudo_key", zbx_jv_null());
	zbx_jv_set(c, "rem_port", zbx_jv_str(""));
	zbx_jv_set(c, "rem_port_type", zbx_jv_str(""));
	zbx_jv_set(c, "far_port_hint", zbx_jv_arr());
	zbx_jv_set(c, "pseudo_mac", zbx_jv_null());
}

static void	nb_free_ports(zbx_vector_ptr_t *ports)
{
	zbx_vector_ptr_clear_ext(ports, (zbx_clean_func_t)zbx_topology_neighbors_port_free);
	zbx_vector_ptr_destroy(ports);
}

static void	nb_free_snapshots(zbx_vector_ptr_t *snapshots)
{
	zbx_vector_ptr_clear_ext(snapshots, (zbx_clean_func_t)nb_snapshot_free);
	zbx_vector_ptr_destroy(snapshots);
}

/* IngestIdentify::buildPortMacs (6.7.1 row 1, 2.169): the map MAC => reporters, built once per run, before the first
 * reporter of pass B, from the `mac` of the rows of the PORTS snapshots of the reporters that pass A kept (identified,
 * the tables step did not fail), old snapshots included. A placeholder MAC is left out. Cost: one pass over the PORTS rows. */
static void	nb_build_port_macs(zbx_topology_run_t *run, const zbx_topology_model_t *model)
{
	zbx_jv_t	*map = zbx_jv_obj(), *bridges = zbx_jv_obj();

	for (int i = 0; i < model->reporters.values_num; i++)
	{
		const zbx_topology_model_reporter_t	*reporter = (const zbx_topology_model_reporter_t *)model->reporters.values[i];
		zbx_vector_ptr_t			snapshots;
		char					hostid[32], device[32];

		if (0 == reporter->has_device_id || (0 != reporter->failed && NULL != reporter->failed_step &&
				(0 == strcmp(reporter->failed_step, "tables") || 0 == strcmp(reporter->failed_step, "ports"))))
			continue;

		zbx_snprintf(hostid, sizeof(hostid), ZBX_FS_UI64, reporter->hostid);
		zbx_snprintf(device, sizeof(device), ZBX_FS_UI64, reporter->device_id);
		nb_snapshots_of(run, reporter, NB_TYPE_PORTS, &snapshots);

		for (int s = 0; s < snapshots.values_num; s++)
		{
			const nb_snapshot_t	*snapshot = (const nb_snapshot_t *)snapshots.values[s];

			for (int r = 0; r < snapshot->rows.values_num; r++)
			{
				const zbx_jv_t	*row = (const zbx_jv_t *)snapshot->rows.values[r];
				char		*mac;

				/* model 2.192 (6.7.2 "Bridge path"): the Ports of ifType 209 of the Device, by name (the name keys are made where they are used) */
				if (209 == zbx_jv_as_int(zbx_jv_get(row, "if_type"), 0) || 0 == strcmp("209", nb_s(row, "if_type")))
				{
					const char	*bridge = nb_empty(row, "name") ? nb_s(row, "descr") : nb_s(row, "name");

					if ('\0' != *bridge)
						zbx_jv_push(zbx_jv_arr_at(bridges, device), zbx_jv_str(bridge));
				}

				if (nb_empty(row, "mac"))
					continue;

				mac = zbx_strdup(NULL, nb_s(row, "mac"));
				zbx_strlower(mac);

				if (0 != nb_looks_like_mac(mac) && 0 == zbx_topology_normalize_is_placeholder_mac(mac))
					zbx_jv_set(zbx_jv_obj_at(map, mac), hostid, zbx_jv_bool(1));

				zbx_free(mac);
			}
		}
		nb_free_snapshots(&snapshots);
	}

	zbx_jv_free(run->port_macs);
	run->port_macs = map;
	zbx_jv_free(run->bridge_ports);
	run->bridge_ports = bridges;
}


/*
 * IngestObserve::reporterNeighbors: pass B for one reporter and one group.
 * group (2.56): 0 = the claims with a chassis; 1 = the claims without a chassis that join a Device by the reporter's
 * address or by the claim with a chassis on the same port (no Device is made); 2 = the other claims without a chassis;
 * 3 = the rows of the limited ports (2.65); -1 = all in one walk.
 * The signature is the one of topology_run.h; `model` is not used (the reporter is the C model reporter).
 */
int	zbx_topology_pass_b_reporter(zbx_topology_run_t *run, zbx_topology_model_t *model,
		zbx_topology_model_reporter_t *reporter, zbx_uint64_t device_id, const char *segment, int group)
{
	zbx_vector_ptr_t	port_snapshots, neighbors, ports, sorted;
	zbx_jv_t		*unresolved_seen, *claims_seen, *candidates, *done;
	const zbx_jv_t		*limited;
	int			ret = FAIL, seq = 0;
	zbx_uint64_t		hostid = reporter->hostid;

	if (NULL == run->port_macs)
		nb_build_port_macs(run, model);

	zbx_vector_ptr_create(&sorted);
	unresolved_seen = zbx_jv_obj();
	claims_seen = zbx_jv_obj();
	candidates = nb_ensure(&run->link_candidates, 1);
	done = nb_ensure(&run->pass_b_done, 0);
	nb_ensure(&run->neighbor_snapshots, 0);
	nb_ensure(&run->port_chassis_claims, 0);

	nb_snapshots_of(run, reporter, NB_TYPE_PORTS, &port_snapshots);
	nb_snapshots_of(run, reporter, NB_TYPE_NEIGHBORS, &neighbors);

	/* the reporter's ports from its PORTS snapshots (pass A): rows of several rules join by if_index, the first
	 * value of a field wins. portSnapshots() gives the same list of snapshots whether they agree or not. */
	zbx_vector_ptr_create(&ports);
	for (int s = 0; s < port_snapshots.values_num; s++)
	{
		const nb_snapshot_t	*snapshot = (const nb_snapshot_t *)port_snapshots.values[s];

		for (int r = 0; r < snapshot->rows.values_num; r++)
		{
			zbx_topology_neighbors_port_add(&ports, (const zbx_jv_t *)snapshot->rows.values[r]);
		}
	}
	limited = nb_limited_ports(run, reporter, &neighbors, &ports, segment);	/* 6.7.7 */

	/* ---- collect and sort the rows (6.5, 6.8 "Collect") ---- */
	for (int s = 0; s < neighbors.values_num; s++)
	{
		nb_snapshot_t	*snapshot = (nb_snapshot_t *)neighbors.values[s];

		if (0 >= group)
		{
			char		key[32];
			zbx_jv_t	*entry;

			zbx_snprintf(key, sizeof(key), ZBX_FS_UI64, snapshot->itemid);
			entry = zbx_jv_set(run->neighbor_snapshots, key, zbx_jv_obj());
			zbx_jv_set(entry, "itemid", zbx_jv_int((zbx_int64_t)snapshot->itemid));
			zbx_jv_set(entry, "clock", zbx_jv_int(snapshot->clock));
			zbx_jv_set(entry, "hostid", zbx_jv_int((zbx_int64_t)hostid));
		}
		for (int r = 0; r < snapshot->rows.values_num; r++)
		{
			const zbx_jv_t	*row = (const zbx_jv_t *)snapshot->rows.values[r];
			char		*port_ref = nb_local_port_ref(row);
			const char	*reason;
			zbx_int64_t	resolved = 0;
			int		is_limited;
			char		pk[32];
			nb_sorted_t	*item;

			if (1 != zbx_topology_run_tick(run))
			{
				zbx_free(port_ref);
				ret = SUCCEED;
				goto out;
			}
			if (0 != snapshot->old)	/* model 8.4: a gone row: zbx_topology_pass_gone() */
			{
				zbx_free(port_ref);
				continue;
			}
			reason = zbx_topology_neighbors_local_port(row, &ports, &resolved);

			if (NULL != reason)
			{
				if (0 >= group)
				{
					zbx_jv_t	*section = zbx_jv_obj_at(run->summary, "rows_local_port_unresolved"), *by_rule;
					char		*remote_key, rule[32];

					zbx_jv_inc(section, "count", 1);
					zbx_jv_inc(zbx_jv_obj_at(section, "by_reason"), reason, 1);
					zbx_snprintf(rule, sizeof(rule), ZBX_FS_UI64, snapshot->itemid);
					by_rule = zbx_jv_obj_at(zbx_jv_obj_at(section, "by_rule"), rule);
					zbx_jv_inc(by_rule, reason, 1);
					zabbix_log(LOG_LEVEL_DEBUG, "topology: a row of rule #" ZBX_FS_UI64 " has no local port"
							" (%s): observation local_port_unresolved", snapshot->itemid, reason);

					/* 2.107: the row is an observation `local_port_unresolved` with its claim; it makes no
					 * Device, no port and no link. A row with no identity at all is no claim (6.7.1) */
					remote_key = nb_remote_key(row, segment);
					if (!nb_empty(row, "rem_chassis") || !nb_empty(row, "rem_mgmt_ip") ||
							!nb_empty(row, "rem_man_addrs") || !nb_empty(row, "rem_sysname"))
					{
						char		*unresolved_key = zbx_dsprintf(NULL, ZBX_FS_UI64 "|%s|%s|%s",
								snapshot->itemid, nb_source(row), port_ref, remote_key);
						zbx_jv_t	*c;

						if (zbx_jv_has(unresolved_seen, unresolved_key))
						{
							nb_summary_rule(run, "rows_duplicate_claim", snapshot->itemid);
							c = nb_candidate_head(hostid, snapshot->itemid, snapshot->clock,
									nb_source(row), port_ref, 0, 0, remote_key,
									nb_pick(row, nb_claim_keys));
							nb_candidate_row(c, row);
							nb_candidate_tail_plain(c, "duplicate_claim", NULL);
							nb_candidate_duplicate(c, zbx_jv_get_int(unresolved_seen, unresolved_key, 0));
							zbx_jv_push(candidates, c);
						}
						else
						{
							zbx_jv_set(unresolved_seen, unresolved_key, zbx_jv_int(zbx_jv_get_int(row, "_row", 0)));
							c = nb_candidate_head(hostid, snapshot->itemid, snapshot->clock,
									nb_source(row), port_ref, 0, 0, remote_key,
									nb_pick(row, nb_claim_keys));
							nb_candidate_row(c, row);
							/* hostid, itemid, clock: PHP (int) casts; source: (string) ?: 'lldp' */
							nb_candidate_tail_plain(c, "local_port_unresolved", reason);
							zbx_jv_push(candidates, c);
						}
						zbx_free(unresolved_key);
					}
					zbx_free(remote_key);
				}
				zbx_free(port_ref);
				continue;
			}

			/* 2.56: part 0 = the claims with a chassis; parts 1 and 2 = the others */
			zbx_snprintf(pk, sizeof(pk), ZBX_FS_I64, resolved);
			/* 2.65 (6.7.7): a row of a limited port creates no Device; it looks for one in part 3 */
			is_limited = zbx_jv_has(limited, pk);

			item = (nb_sorted_t *)zbx_calloc(NULL, 1, sizeof(*item));
			item->remote_key = nb_remote_key(row, segment);
			if (0 <= group)
			{
				int	chassis = 0 == strncmp(item->remote_key, "chassis:", 8);
				int	skip;

				if (0 != is_limited)
					skip = 3 != group;
				else if (3 == group)
					skip = 1;
				else
					skip = chassis != (0 == group);
				if (0 != skip)
				{
					zbx_free(item->remote_key);
					zbx_free(item);
					zbx_free(port_ref);
					continue;
				}
			}
			item->if_index = resolved;
			item->itemid = snapshot->itemid;
			item->clock = snapshot->clock;
			item->row = zbx_jv_clone(row);	/* the group writes into its own copy */
			zbx_jv_set(item->row, "if_index", zbx_jv_int(resolved));
			item->port_ref = port_ref;
			item->is_limited = is_limited;
			item->rank = 0 == strncmp(item->remote_key, "chassis:", 8) ? 0 : 1;
			item->seq = seq++;
			zbx_vector_ptr_append(&sorted, item);
		}
	}

	/* within one local port the claims with a chassis come before the claims without (rank 0, 1, 6.5) */
	zbx_vector_ptr_sort(&sorted, nb_sorted_cmp);

	for (int i = 0; i < sorted.values_num; i++)
	{
		const nb_sorted_t	*item = (const nb_sorted_t *)sorted.values[i];
		zbx_jv_t		*row = item->row, *remote_attrs, *incoming, *candidate;
		zbx_uint64_t		local_port_id = 0, remote_device_id = 0;
		const char		*source, *sysname;
		char			*claim_key, *chassis_id = NULL, *chassis_text = NULL, *row_chassis_key,
					*cdp_key = NULL, *mac = NULL;
		zbx_vector_str_t	claim_addrs;
		int			looks_like_mac, port_limit_row = 0, has_remote_port, failed = 0;

		if (1 != zbx_topology_run_tick(run))
		{
			ret = SUCCEED;
			goto out;
		}

		{
			zbx_jv_t	*overlay = zbx_jv_obj(), *soft = zbx_jv_obj();

			zbx_jv_set(overlay, "if_index", zbx_jv_int(item->if_index));
			zbx_jv_set(overlay, "pseudo", zbx_jv_bool(0));
			zbx_jv_set(soft, "name", NULL != nb_sn(row, "if_name") ? zbx_jv_str(nb_sn(row, "if_name")) :
					zbx_jv_null());
			local_port_id = zbx_topology_store_port(run, device_id, item->if_index, overlay, soft);
			zbx_jv_free(overlay);
			zbx_jv_free(soft);
			if (0 == local_port_id)
				goto out;
		}

		/* rows of one snapshot with the same claim key (rule, source, local port, remote key): the first row makes the
		 * observation, the others are counted per rule (7.1) */
		claim_key = zbx_dsprintf(NULL, ZBX_FS_UI64 "|%s|%s|%s", item->itemid, nb_source(row), item->port_ref,
				item->remote_key);
		if (zbx_jv_has(done, claim_key) && zbx_jv_get_int(done, claim_key, 0) != group)
		{
			zbx_free(claim_key);
			continue;	/* decided in an earlier part */
		}
		if (zbx_jv_has(claims_seen, claim_key))
		{
			zbx_jv_t	*c;

			nb_summary_rule(run, "rows_duplicate_claim", item->itemid);
			c = nb_candidate_head(hostid, item->itemid, item->clock, nb_source(row), item->port_ref, local_port_id, 0,
					item->remote_key, nb_pick(row, nb_claim_keys));
			nb_candidate_row(c, row);
			nb_candidate_tail_plain(c, "duplicate_claim", NULL);
			nb_candidate_duplicate(c, zbx_jv_get_int(claims_seen, claim_key, 0));
			zbx_jv_push(candidates, c);
			zbx_free(claim_key);
			continue;
		}
		zbx_jv_set(claims_seen, claim_key, zbx_jv_int(zbx_jv_get_int(row, "_row", 0)));

		source = nb_source(row);

		if (!nb_empty(row, "rem_chassis"))
			chassis_id = zbx_strdup(NULL, nb_s(row, "rem_chassis"));
		if (NULL != chassis_id && 0 != nb_type_is_mac_or_none(row) &&
				0 != zbx_topology_normalize_is_placeholder_mac(chassis_id))
		{
			zbx_free(chassis_id);	/* a placeholder MAC is no identity (4.1) */
		}
		/* 2.60, 2.62 (6.7.0, 4.2): a chassis id that is no hardware ID has no key: the claim goes by the rows of
		 * a claim without a chassis, the value stays as `chassis_text` */
		if (NULL != chassis_id)
		{
			char	*k = zbx_topology_keys_chassis_key(chassis_id, nb_sn(row, "rem_chassis_type"), segment);

			if (NULL == k)
			{
				chassis_text = chassis_id;
				chassis_id = NULL;
			}
			zbx_free(k);
		}
		looks_like_mac = nb_looks_like_mac(chassis_id);
		if (0 != looks_like_mac)
		{
			mac = zbx_strdup(NULL, chassis_id);
			nb_lower(mac);
		}
		remote_attrs = nb_pick(row, nb_claim_keys);
		sysname = nb_s(row, "rem_sysname");

		zbx_vector_str_create(&claim_addrs);
		zbx_topology_addr_claim_addresses(remote_attrs, &claim_addrs);

		/* 6.7.1: a claim with no chassis, no address and no name makes no Device, no observation and no link */
		row_chassis_key = zbx_topology_keys_chassis_key(chassis_id, nb_sn(row, "rem_chassis_type"), segment);
		if (NULL == row_chassis_key && 0 == claim_addrs.values_num && '\0' == *sysname)
		{
			nb_summary_rule(run, "rows_no_identity", item->itemid);
			zbx_jv_set(done, claim_key, zbx_jv_int(group));
			goto row_next;
		}

		incoming = zbx_jv_obj();
		zbx_jv_set(incoming, "mac", nb_jstr_or_null(mac));
		zbx_jv_set(incoming, "chassis_id", nb_jstr_or_null(chassis_id));
		zbx_jv_set(incoming, "mgmt_ip", nb_empty(row, "rem_mgmt_ip") ? zbx_jv_null() :
				zbx_jv_str(nb_s(row, "rem_mgmt_ip")));
		zbx_jv_set(incoming, "mgmt_ip_scope", zbx_jv_str(segment));	/* 2.187: the scope of the reporter whose row gave the address */
		zbx_jv_set(incoming, "chassis_key", nb_jstr_or_null(row_chassis_key));
		zbx_jv_set(incoming, "chassis_raw", nb_jstr_or_null(chassis_id));
		zbx_jv_set(incoming, "chassis_text", nb_jstr_or_null(chassis_text));
		zbx_jv_set(incoming, "sysname", nb_jstr_or_null(nb_sn(row, "rem_sysname")));
		zbx_jv_set(incoming, "vendor", zbx_jv_str("unknown"));
		zbx_jv_set(incoming, "source", zbx_jv_str(source));

		if (!nb_empty(row, "rem_sys_desc"))	/* model 3.2 (D189): shown only, cut at 512 characters */
		{
			char	*desc = zbx_strdup(NULL, nb_s(row, "rem_sys_desc"));

			desc[zbx_strlen_utf8_nchars(desc, 512)] = '\0';
			zbx_jv_set(incoming, "sys_desc", zbx_jv_str(desc));
			zbx_free(desc);
		}

		/* 2.55, 4.9: a CDP device id that is no MAC and no default name is an identity key of the claim */
		if (NULL == row_chassis_key && 0 == strcmp(source, "cdp") && '\0' != *sysname)
		{
			char	*kind = NULL, *cdp = zbx_topology_normalize_cdp_device_id(sysname, &kind);

			if (NULL != kind && 0 == strcmp(kind, "key") && NULL != cdp)
			{
				cdp_key = nb_substr(zbx_dsprintf(NULL, "cdp:%s:%s", segment, cdp), 300);
				zbx_jv_set(incoming, "cdp_key", zbx_jv_str(cdp_key));
			}
			zbx_free(kind);
			zbx_free(cdp);
		}

		if (NULL == row_chassis_key)
		{
			/* a claim without a chassis: the match of 6.7.1 */
			zbx_jv_t			*claim = zbx_jv_obj(), *addrs = zbx_jv_arr();
			zbx_topology_chassisless_t	found;
			zbx_uint64_t			found_id = 0;
			int				by_class = 0;

			for (int a = 0; a < claim_addrs.values_num; a++)
				zbx_jv_push(addrs, zbx_jv_str(claim_addrs.values[a]));
			zbx_jv_set(claim, "addrs", addrs);
			zbx_jv_set(claim, "name", zbx_jv_str(sysname));
			zbx_jv_set(claim, "cdp_key", nb_jstr_or_null(cdp_key));
			found = zbx_topology_identify_find_chassisless(run, hostid, segment, local_port_id, claim,
					1 == group, &found_id, &by_class, &failed);
			zbx_jv_free(claim);
			if (0 != failed)
			{
				zbx_jv_free(incoming);
				goto row_fail;
			}
			if (ZBX_TOPOLOGY_SKIP == found)
			{
				zbx_jv_del(claims_seen, claim_key);	/* part 2 decides it */
				zbx_jv_free(incoming);
				goto row_next;
			}
			zbx_jv_set(done, claim_key, zbx_jv_int(group));
			if (ZBX_TOPOLOGY_AMBIGUOUS == found)
			{
				remote_device_id = 0;	/* several Devices of the port match: `ambiguous` */
			}
			else if (0 != item->is_limited && ZBX_TOPOLOGY_FOUND != found)
			{
				remote_device_id = 0;	/* 2.65: a limited port makes no Device: `port_limit` */
				port_limit_row = 1;
			}
			else
			{
				if (ZBX_TOPOLOGY_FOUND == found)
				{
					zbx_jv_set(incoming, "found_device_id", zbx_jv_int((zbx_int64_t)found_id));
					if (0 != by_class)	/* 2.126: found through a `port:` merge of the operator */
						zbx_topology_decisions_join_scope(run, found_id, local_port_id);
				}
				else if (ZBX_TOPOLOGY_NEW_KEY == found)
				{
					/* a new Device with the device id key: it has no scope port */
				}
				else
					zbx_jv_set(incoming, "scope_port", zbx_jv_int((zbx_int64_t)local_port_id));

				remote_device_id = zbx_topology_identify_device(run, incoming, local_port_id, item->clock,
						0, NULL, 0, NULL, &failed);
				if (0 != failed)
				{
					zbx_jv_free(incoming);
					goto row_fail;
				}
				if (0 != remote_device_id)
				{
					zbx_jv_t	*attrs;
					const char	*node_sysname;

					zbx_topology_decisions_note_kept_name(run, remote_device_id, hostid, local_port_id,
							sysname);	/* task 147 */
					attrs = zbx_topology_store_node_attrs(run, remote_device_id);
					node_sysname = zbx_jv_get_str(attrs, "sysname", "");
					if (SUCCEED != zbx_topology_identify_register_port_device(run, local_port_id,
							remote_device_id, &claim_addrs, node_sysname))
					{
						zbx_jv_free(attrs);
						zbx_jv_free(incoming);
						goto row_fail;
					}
					zbx_jv_free(attrs);
				}
			}
		}
		else
		{
			int	no_create_hit = 0;

			zbx_jv_set(done, claim_key, zbx_jv_int(group));
			/* 2.65 (6.7.7): on a limited port the call only looks for a Device */
			if (0 != item->is_limited)
				zbx_jv_set(incoming, "no_create", zbx_jv_bool(1));
			if (NULL != row_chassis_key)
			{
				zbx_uint64_t	port_mac_device = zbx_topology_identify_port_mac_device(run, row_chassis_key,
							hostid, &failed);

				if (0 != failed)
				{
					zbx_jv_free(incoming);
					goto row_fail;
				}
				if (0 != port_mac_device)
				{
					/* 6.7.1 row 1 (2.169, D99): the chassis is a port MAC of one other reporter; the claim finds
					   that reporter's Device, the MAC is neither a key nor an attribute of it (R-26) */
					zbx_jv_del(incoming, "chassis_key");
					zbx_jv_del(incoming, "chassis_raw");
					zbx_jv_del(incoming, "chassis_id");
					zbx_jv_del(incoming, "chassis_text");
					zbx_jv_del(incoming, "mac");
					zbx_jv_set(incoming, "found_device_id", zbx_jv_int((zbx_int64_t)port_mac_device));
				}
			}
			remote_device_id = zbx_topology_identify_device(run, incoming, local_port_id, item->clock, 0,
					NULL, 0, &no_create_hit, &failed);
			if (0 != failed)
			{
				zbx_jv_free(incoming);
				goto row_fail;
			}
			if (0 == remote_device_id && 0 != no_create_hit)
			{
				port_limit_row = 1;
			}
			else
			{
				/* a claim with a chassis: the claims without one on this port may join it */
				char		pk[96];
				zbx_jv_t	*list, *claim = zbx_jv_obj(), *addrs = zbx_jv_arr();

				for (int a = 0; a < claim_addrs.values_num; a++)
					zbx_jv_push(addrs, zbx_jv_str(claim_addrs.values[a]));
				zbx_jv_set(claim, "device_id", 0 != remote_device_id ?
						zbx_jv_int((zbx_int64_t)remote_device_id) : zbx_jv_null());
				zbx_jv_set(claim, "addrs", addrs);
				zbx_jv_set(claim, "name", zbx_jv_str(sysname));
				zbx_jv_set(claim, "chassis", zbx_jv_str(NULL != chassis_id ? chassis_id : ""));
				zbx_snprintf(pk, sizeof(pk), ZBX_FS_UI64 "|" ZBX_FS_UI64, hostid, local_port_id);
				list = zbx_jv_arr_at(run->port_chassis_claims, pk);
				zbx_jv_push(list, claim);
			}
		}
		zbx_jv_free(incoming);
		/* a shared identifier (null): the observation is `ambiguous`, no Device, no link, nothing else touched */

		has_remote_port = !nb_empty(row, "rem_port_desc") || !nb_empty(row, "rem_port");
		/* the far port is decided in phase 2 (classify): a real port, a pseudo one, or none */
		candidate = nb_candidate_head(hostid, item->itemid, item->clock, source, item->port_ref, local_port_id,
				remote_device_id, item->remote_key, remote_attrs);
		nb_candidate_row(candidate, row);
		remote_attrs = NULL;
		/* model 2.181 (D129, 8.1): a row with no far port is not a pre outcome any more: it is a device-level candidate (far_port_reason port_not_advertised, set in classify) */
		zbx_jv_set(candidate, "pre_outcome", 0 != port_limit_row ? zbx_jv_str("port_limit") :
				(0 == remote_device_id ? zbx_jv_str("ambiguous") : zbx_jv_null()));
		zbx_jv_set(candidate, "level", zbx_jv_str("port"));
		zbx_jv_set(candidate, "far_port_reason", zbx_jv_null());
		zbx_jv_set(candidate, "remote_port_id", zbx_jv_null());
		if (0 != has_remote_port)
		{
			char	*label = zbx_topology_farport_far_pseudo_name(row), *key = NULL;
			int	pseudo_index;

			zbx_jv_set(candidate, "port_label", zbx_jv_str(label));
			zbx_jv_set(candidate, "rem_port_desc", zbx_jv_str(nb_s(row, "rem_port_desc")));
			if (SUCCEED == zbx_topology_farport_pseudo_local_if_index(nb_sn(row, "rem_port"),
					nb_sn(row, "rem_port_type"), &pseudo_index))
			{
				zbx_jv_set(candidate, "pseudo_index", zbx_jv_int(pseudo_index));
			}
			else
				zbx_jv_set(candidate, "pseudo_index", zbx_jv_null());
			{
				char	buffer[1024];

				zbx_topology_farport_normalize_port_name(label, buffer, sizeof(buffer));
				key = zbx_strdup(NULL, buffer);
			}
			zbx_jv_set(candidate, "pseudo_key", zbx_jv_str(key));
			zbx_free(key);
			zbx_free(label);
		}
		else
		{
			zbx_jv_set(candidate, "port_label", zbx_jv_null());
			zbx_jv_set(candidate, "rem_port_desc", zbx_jv_str(nb_s(row, "rem_port_desc")));
			zbx_jv_set(candidate, "pseudo_index", zbx_jv_null());
			zbx_jv_set(candidate, "pseudo_key", zbx_jv_null());
		}
		zbx_jv_set(candidate, "rem_port", zbx_jv_str(nb_s(row, "rem_port")));
		zbx_jv_set(candidate, "rem_port_type", zbx_jv_str(nb_s(row, "rem_port_type")));
		zbx_jv_set(candidate, "far_port_hint", nb_pick(row, nb_hint_keys));
		zbx_jv_set(candidate, "pseudo_mac", nb_jstr_or_null(mac));
		zbx_jv_push(candidates, candidate);
row_next:
		zbx_jv_free(remote_attrs);
		zbx_vector_str_clear_ext(&claim_addrs, zbx_str_free);
		zbx_vector_str_destroy(&claim_addrs);
		zbx_free(row_chassis_key);
		zbx_free(chassis_id);
		zbx_free(chassis_text);
		zbx_free(cdp_key);
		zbx_free(mac);
		zbx_free(claim_key);
		continue;
row_fail:
		zbx_jv_free(remote_attrs);
		zbx_vector_str_clear_ext(&claim_addrs, zbx_str_free);
		zbx_vector_str_destroy(&claim_addrs);
		zbx_free(row_chassis_key);
		zbx_free(chassis_id);
		zbx_free(chassis_text);
		zbx_free(cdp_key);
		zbx_free(mac);
		zbx_free(claim_key);
		goto out;
	}
	ret = SUCCEED;
out:
	zbx_vector_ptr_clear_ext(&sorted, (zbx_clean_func_t)nb_sorted_free);
	zbx_vector_ptr_destroy(&sorted);
	nb_free_ports(&ports);
	nb_free_snapshots(&port_snapshots);
	nb_free_snapshots(&neighbors);
	zbx_jv_free(unresolved_seen);
	zbx_jv_free(claims_seen);
	return ret;
}

/* ------------------------------------------------------------------------------------------------------------ */
/* the gone rows (model 8.4): lost, of an old snapshot, or of a disabled host or rule                           */
/* ------------------------------------------------------------------------------------------------------------ */

/* the Device of a gone row of a reporter; it makes nothing */
static zbx_uint64_t	nb_gone_device(zbx_topology_run_t *run, const zbx_jv_t *row, zbx_uint64_t hostid,
		const char *segment, zbx_uint64_t local_port_id, const char *source, int *shared, int *failed)
{
	char			*chassis_id = NULL, *key, *cdp_key = NULL;
	const char		*sysname = nb_s(row, "rem_sysname");
	zbx_uint64_t		device_id = 0;
	zbx_jv_t		*remote_attrs;
	zbx_vector_str_t	addrs;

	*failed = 0;
	if (!nb_empty(row, "rem_chassis"))
		chassis_id = zbx_strdup(NULL, nb_s(row, "rem_chassis"));
	if (NULL != chassis_id && 0 != nb_type_is_mac_or_none(row) &&
			0 != zbx_topology_normalize_is_placeholder_mac(chassis_id))
	{
		zbx_free(chassis_id);
	}
	if (NULL != (key = zbx_topology_keys_chassis_key(chassis_id, nb_sn(row, "rem_chassis_type"), segment)))
	{
		if (0 == (device_id = zbx_topology_identify_port_mac_device(run, key, hostid, failed)) && 0 == *failed)
			device_id = zbx_topology_identify_lookup(run, key, chassis_id, shared, failed);
		zbx_free(key);
		zbx_free(chassis_id);
		return device_id;
	}
	zbx_free(chassis_id);

	remote_attrs = nb_pick(row, nb_claim_keys);
	zbx_vector_str_create(&addrs);
	zbx_topology_addr_claim_addresses(remote_attrs, &addrs);
	if (0 == strcmp(source, "cdp") && '\0' != *sysname)
	{
		char	*kind = NULL, *cdp = zbx_topology_normalize_cdp_device_id(sysname, &kind);

		if (NULL != kind && 0 == strcmp(kind, "key") && NULL != cdp)
			cdp_key = nb_substr(zbx_dsprintf(NULL, "cdp:%s:%s", segment, cdp), 300);
		zbx_free(kind);
		zbx_free(cdp);
	}
	if (0 != addrs.values_num || '\0' != *sysname)
	{
		zbx_jv_t		*claim = zbx_jv_obj(), *list = zbx_jv_arr();
		zbx_uint64_t		found = 0;
		int			by_class = 0;

		for (int a = 0; a < addrs.values_num; a++)
			zbx_jv_push(list, zbx_jv_str(addrs.values[a]));
		zbx_jv_set(claim, "addrs", list);
		zbx_jv_set(claim, "name", zbx_jv_str(sysname));
		zbx_jv_set(claim, "cdp_key", nb_jstr_or_null(cdp_key));
		if (ZBX_TOPOLOGY_FOUND == zbx_topology_identify_find_chassisless(run, hostid, segment, local_port_id,
				claim, 1, &found, &by_class, failed))
		{
			device_id = found;
		}
		zbx_jv_free(claim);
	}
	zbx_vector_str_clear_ext(&addrs, zbx_str_free);
	zbx_vector_str_destroy(&addrs);
	zbx_jv_free(remote_attrs);
	zbx_free(cdp_key);
	return device_id;
}

/* one gone row: its candidate. `stored_port` and `stored_device` come from its result; they stand for a reporter that */
/* the run does not read (a disabled host or rule), and for a local port that the Ports of now do not give            */
static int	nb_gone_row(zbx_topology_run_t *run, const zbx_jv_t *row, zbx_uint64_t hostid, zbx_uint64_t itemid,
		int clock, const zbx_vector_ptr_t *ports, const char *segment, zbx_uint64_t device_id,
		zbx_uint64_t stored_port, zbx_uint64_t stored_device)
{
	char		*port_ref = nb_local_port_ref(row), *remote_key = nb_remote_key(row, segment);
	const char	*source = nb_source(row);
	zbx_uint64_t	local_port_id = 0, remote_device_id = 0;
	zbx_int64_t	if_index = 0;
	zbx_jv_t	*c;
	int		failed = 0, shared = 0, ret = FAIL;

	if (NULL != ports)
	{
		if (NULL == zbx_topology_neighbors_local_port(row, ports, &if_index))
			local_port_id = zbx_topology_store_find_port(run, device_id, if_index);
		if (0 == local_port_id)
			local_port_id = stored_port;
		if (0 != local_port_id)
		{
			remote_device_id = nb_gone_device(run, row, hostid, segment, local_port_id, source, &shared, &failed);
			if (0 != failed)
				goto out;
			/* a claim that the keys of now do not find (a claim without a chassis ID) keeps its Device */
			if (0 == remote_device_id && 0 == shared)
				remote_device_id = stored_device;
		}
	}
	else
	{
		local_port_id = stored_port;
		remote_device_id = stored_device;
	}

	c = nb_candidate_head(hostid, itemid, clock, source, port_ref, local_port_id, remote_device_id, remote_key,
			nb_pick(row, nb_claim_keys));
	nb_candidate_row(c, row);
	nb_candidate_tail_plain(c, "old_snapshot", NULL);
	zbx_jv_set(c, "gone", zbx_jv_bool(1));
	if (0 != shared)	/* model 8 "Terms": a Device that is not known */
		zbx_jv_set(c, "unknown", zbx_jv_bool(1));
	zbx_jv_set(c, "rem_port", zbx_jv_str(nb_s(row, "rem_port")));
	zbx_jv_set(c, "rem_port_desc", zbx_jv_str(nb_s(row, "rem_port_desc")));
	zbx_jv_set(c, "far_port_hint", nb_pick(row, nb_hint_keys));
	ret = 0 == remote_device_id ? SUCCEED : zbx_topology_farport_find(run, c, row);
	zbx_jv_push(nb_ensure(&run->link_candidates, 1), c);
out:
	zbx_free(port_ref);
	zbx_free(remote_key);
	return ret;
}

/* "port" or "device" of the result of the row; 0 = none */
static zbx_uint64_t	nb_stored(const zbx_jv_t *stored, const zbx_jv_t *row, const char *what)
{
	char		key[32];
	const zbx_jv_t	*e;

	zbx_snprintf(key, sizeof(key), ZBX_FS_I64, zbx_jv_get_int(row, "_row", 0));
	e = zbx_jv_get(stored, key);
	return NULL == e ? 0 : strtoull(zbx_jv_get_str(e, what, "0"), NULL, 10);
}

int	zbx_topology_pass_gone(zbx_topology_run_t *run, zbx_topology_model_t *model)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	zbx_jv_t	*lost = zbx_jv_obj();	/* itemid => rows that are not in the value of a rule that the run reads */
	zbx_jv_t	*stored = zbx_jv_obj();	/* row => the Port and the Device of its result */
	int		ret = FAIL;

	/* the lost rows of every rule, and the current rows of a disabled host or rule */
	if (NULL == (result = zbx_dbconn_select(run->db, "select r.topo_lld_rowid,r.itemid,r.row_json,r.status,r.last_seen,"
			"s.clock,i.hostid,i.status,h.status from topo_lld_row r"
			" join items i on i.itemid=r.itemid join hosts h on h.hostid=i.hostid"
			" left join topo_lld_snapshot s on s.itemid=r.itemid"
			" where r.section=2 and r.disabled=0 and (r.status<>0 or i.status<>0 or h.status<>0)"
			" and exists (select null from topology_prototype tp where tp.itemid=r.itemid)"
			" order by r.itemid,r.topo_lld_rowid")))
		goto out;

	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_jv_t	*e = zbx_jv_obj();

		zbx_jv_set(e, "row_id", zbx_jv_str(row[0]));
		zbx_jv_set(e, "json", zbx_jv_str(row[2]));
		/* a lost row has the clock of the value that had it last; a row of a disabled host or rule that of its value */
		zbx_jv_set(e, "clock", zbx_jv_int(atoi(0 != atoi(row[3]) || SUCCEED == zbx_db_is_null(row[5]) ? row[4] :
				row[5])));
		zbx_jv_set(e, "hostid", zbx_jv_str(row[6]));
		zbx_jv_set(e, "enabled", zbx_jv_bool(0 == atoi(row[7]) && 0 == atoi(row[8])));
		zbx_jv_push(zbx_jv_arr_at(lost, row[1]), e);
	}
	zbx_db_free_result(result);

	if (NULL == (result = zbx_dbconn_select(run->db, "select o.row_id,o.local_port_id,o.device_id from topo_link_state o"
			" join topo_lld_row r on r.topo_lld_rowid=o.row_id where r.section=2")))
		goto out;
	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_jv_t	*e = zbx_jv_obj_at(stored, row[0]);

		zbx_jv_set(e, "port", zbx_jv_str(SUCCEED == zbx_db_is_null(row[1]) ? "0" : row[1]));
		zbx_jv_set(e, "device", zbx_jv_str(SUCCEED == zbx_db_is_null(row[2]) ? "0" : row[2]));
	}
	zbx_db_free_result(result);

	for (int i = 0; i < model->reporters.values_num; i++)
	{
		zbx_topology_model_reporter_t	*reporter = (zbx_topology_model_reporter_t *)model->reporters.values[i];
		zbx_vector_ptr_t		port_snapshots, neighbors, ports;
		zbx_uint64_t			device_id = 0;
		const char			*segment;
		int				ok = SUCCEED;

		if (0 != reporter->failed || SUCCEED != zbx_topology_self_device_of(reporter, &device_id))
			continue;	/* a failed reporter keeps what it has; a skipped one has no results */
		segment = ZBX_NULL2EMPTY_STR(zbx_topology_self_segment(run, reporter));

		nb_snapshots_of(run, reporter, NB_TYPE_PORTS, &port_snapshots);
		nb_snapshots_of(run, reporter, NB_TYPE_NEIGHBORS, &neighbors);
		zbx_vector_ptr_create(&ports);
		for (int s = 0; s < port_snapshots.values_num; s++)
		{
			const nb_snapshot_t	*snapshot = (const nb_snapshot_t *)port_snapshots.values[s];

			for (int r = 0; r < snapshot->rows.values_num; r++)
				zbx_topology_neighbors_port_add(&ports, (const zbx_jv_t *)snapshot->rows.values[r]);
		}

		for (int s = 0; SUCCEED == ok && s < neighbors.values_num; s++)
		{
			const nb_snapshot_t	*snapshot = (const nb_snapshot_t *)neighbors.values[s];
			char			key[32];
			zbx_jv_t		*list;

			zbx_snprintf(key, sizeof(key), ZBX_FS_UI64, snapshot->itemid);
			list = zbx_jv_get(lost, key);

			for (int r = 0; SUCCEED == ok && 0 != snapshot->old && r < snapshot->rows.values_num; r++)
			{
				const zbx_jv_t	*json = (const zbx_jv_t *)snapshot->rows.values[r];

				if (1 != zbx_topology_run_tick(run))
					goto next;
				ok = nb_gone_row(run, json, reporter->hostid, snapshot->itemid, snapshot->clock, &ports,
						segment, device_id, nb_stored(stored, json, "port"),
						nb_stored(stored, json, "device"));
			}
			for (int k = 0; SUCCEED == ok && NULL != list && k < zbx_jv_len(list); k++)
			{
				const zbx_jv_t	*e = zbx_jv_val_at(list, k);
				char		*problem = NULL, *normalized;
				zbx_jv_t	*json;

				if (1 != zbx_topology_run_tick(run))
					goto next;
				normalized = zbx_topology_normalize_row_json(zbx_jv_get_str(e, "json", ""), &problem);
				zbx_free(problem);
				if (NULL == normalized)
					continue;
				json = zbx_jv_parse(normalized);
				zbx_free(normalized);
				if (NULL != json && ZBX_JV_OBJ == zbx_jv_type(json))
				{
					zbx_jv_set(json, "_row", zbx_jv_int((zbx_int64_t)strtoull(
							zbx_jv_get_str(e, "row_id", "0"), NULL, 10)));
					ok = nb_gone_row(run, json, reporter->hostid, snapshot->itemid,
							(int)zbx_jv_get_int(e, "clock", 0), &ports, segment, device_id,
							nb_stored(stored, json, "port"), nb_stored(stored, json, "device"));
				}
				zbx_jv_free(json);
			}
		}
next:
		nb_free_ports(&ports);
		nb_free_snapshots(&port_snapshots);
		nb_free_snapshots(&neighbors);
		if (SUCCEED != ok)
			goto out;
	}

	/* the rows of the hosts and rules that are disabled: their results say what they are */
	for (int g = 0; g < zbx_jv_len(lost); g++)
	{
		const zbx_jv_t	*list = zbx_jv_val_at(lost, g);

		for (int k = 0; k < zbx_jv_len(list); k++)
		{
			const zbx_jv_t	*e = zbx_jv_val_at(list, k);
			zbx_uint64_t	port;
			zbx_jv_t	*json;

			if (0 != zbx_jv_as_bool(zbx_jv_get(e, "enabled"), 0))
				continue;
			json = zbx_jv_parse(zbx_jv_get_str(e, "json", ""));
			if (NULL != json && ZBX_JV_OBJ == zbx_jv_type(json))
			{
				zbx_jv_set(json, "_row", zbx_jv_int((zbx_int64_t)strtoull(zbx_jv_get_str(e, "row_id",
						"0"), NULL, 10)));
				if (0 != (port = nb_stored(stored, json, "port")) && SUCCEED != nb_gone_row(run, json,
						strtoull(zbx_jv_get_str(e, "hostid", "0"), NULL, 10),
						strtoull(zbx_jv_key_at(lost, g), NULL, 10),
						(int)zbx_jv_get_int(e, "clock", 0), NULL, "", 0, port,
						nb_stored(stored, json, "device")))
				{
					zbx_jv_free(json);
					goto out;
				}
			}
			zbx_jv_free(json);
		}
	}
	ret = SUCCEED;
out:
	zbx_jv_free(lost);
	zbx_jv_free(stored);
	return ret;
}
