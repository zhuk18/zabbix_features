/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software; you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

/*
 * server/011: pass A, step 1 (the own identity of the reporters) and the load counters of the run summary.
 * PHP: database/topology/discovery/ingest.php (the claims loop, pass A step 1, the notes after it) and
 * ingest/IngestSelf.php (loadReporters counters, reporterOwn, reporterIdentity, ownDeviceData, noteFailedReporter).
 * The database work goes through the helpers of topology_store.c / topology_identify.c (SQL on run->db): the model of
 * 009 is used only for the snapshots of the reporters.
 */

#include "zbxcommon.h"
#include "topology_dbq.h"
#include "zbxdb.h"
#include "zbxnum.h"
#include "zbxstr.h"

#include "topology_normalize.h"
#include "topology_self.h"

#include <string.h>

#define TOPOLOGY_SECTION_PORT		1
#define TOPOLOGY_SECTION_NEIGHBOR		2
#define TOPOLOGY_SECTION_DEVICE		5

#define SELF_SKIP_NONE		0
#define SELF_SKIP_AMBIGUOUS	1
#define SELF_SKIP_MISSING	2

/* what PHP keeps in $reporter_own_of[hostid] and in the claims of the run, plus $identified */
typedef struct
{
	zbx_uint64_t		hostid;
	int			skip;
	char			*ambiguous_text;
	int			seen;
	char			*loc_chassis;
	char			*mgmt_ip;
	char			*segment;
	char			*loc_key;
	char			*cdp_key;
	char			*cdp_name;
	char			*sysname;
	char			*sys_cap;
	char			*lookup_key;
	char			*lookup_raw;
	const char		*lookup_kind;	/* 'chassis_id' or 'cdp_key' */
	int			key_shared;	/* $key_shared_hosts[hostid] */
	const char		*shared_kind;
	char			*shared_raw;
	zbx_vector_uint64_t	shared_ids;
	int			identified;
	zbx_uint64_t		device_id;
}
self_own_t;

typedef struct
{
	char			*key;
	zbx_vector_uint64_t	hosts;
}
self_claim_t;

static zbx_vector_ptr_t	self_owns;	/* sorted by hostid */
static zbx_vector_ptr_t	self_claims;	/* $claimed_keys: key => hosts (more than one) */
static int		self_inited;

static void	self_own_free(void *data)
{
	self_own_t	*own = (self_own_t *)data;

	zbx_free(own->ambiguous_text);
	zbx_free(own->loc_chassis);
	zbx_free(own->mgmt_ip);
	zbx_free(own->segment);
	zbx_free(own->loc_key);
	zbx_free(own->cdp_key);
	zbx_free(own->cdp_name);
	zbx_free(own->sysname);
	zbx_free(own->sys_cap);
	zbx_free(own->lookup_key);
	zbx_free(own->lookup_raw);
	zbx_free(own->shared_raw);
	zbx_vector_uint64_destroy(&own->shared_ids);
	zbx_free(own);
}

static void	self_claim_free(void *data)
{
	self_claim_t	*claim = (self_claim_t *)data;

	zbx_free(claim->key);
	zbx_vector_uint64_destroy(&claim->hosts);
	zbx_free(claim);
}

void	zbx_topology_self_clear(void)
{
	if (0 == self_inited)
		return;

	zbx_vector_ptr_clear_ext(&self_owns, self_own_free);
	zbx_vector_ptr_destroy(&self_owns);
	zbx_vector_ptr_clear_ext(&self_claims, self_claim_free);
	zbx_vector_ptr_destroy(&self_claims);
	self_inited = 0;
}

static int	self_own_compare(const void *d1, const void *d2)
{
	const self_own_t	*a = *(const self_own_t * const *)d1;
	const self_own_t	*b = *(const self_own_t * const *)d2;

	ZBX_RETURN_IF_NOT_EQUAL(a->hostid, b->hostid);
	return 0;
}

static self_own_t	*self_own_find(zbx_uint64_t hostid)
{
	self_own_t	key;
	int		i;

	if (0 == self_inited)
		return NULL;

	key.hostid = hostid;
	if (FAIL == (i = zbx_vector_ptr_bsearch(&self_owns, &key, self_own_compare)))
		return NULL;

	return (self_own_t *)self_owns.values[i];
}

static const self_claim_t	*self_claim_find(const char *key)
{
	if (NULL == key)
		return NULL;

	for (int i = 0; i < self_claims.values_num; i++)
	{
		const self_claim_t	*claim = (const self_claim_t *)self_claims.values[i];

		if (0 == strcmp(claim->key, key))
			return claim;
	}

	return NULL;
}

/* SUCCEED: go on, 1: the run was stopped, FAIL: lock lost (as the codes of the 009 self step) */
static int	self_tick(zbx_topology_self_tick_f tick, void *data)
{
	int	state = NULL == tick ? 1 : tick(data);

	return 1 == state ? SUCCEED : (0 == state ? 1 : FAIL);
}

/* ---------------------------------------------------------------------------------------------------------- */
/* small helpers                                                                                                */

static void	self_add_unique(zbx_vector_str_t *values, const char *value)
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

typedef struct
{
	char	*value;
	char	*type;	/* NULL = PHP null */
}
self_chassis_t;

/* $chassis[$value] = $type: an existing value keeps its place, the type is replaced */
static void	self_chassis_set(zbx_vector_ptr_t *list, const char *value, const char *type)
{
	self_chassis_t	*one;

	for (int i = 0; i < list->values_num; i++)
	{
		one = (self_chassis_t *)list->values[i];

		if (0 == strcmp(one->value, value))
		{
			zbx_free(one->type);
			one->type = NULL != type ? zbx_strdup(NULL, type) : NULL;
			return;
		}
	}
	one = (self_chassis_t *)zbx_malloc(NULL, sizeof(*one));
	one->value = zbx_strdup(NULL, value);
	one->type = NULL != type ? zbx_strdup(NULL, type) : NULL;
	zbx_vector_ptr_append(list, one);
}

static void	self_chassis_free(void *data)
{
	self_chassis_t	*one = (self_chassis_t *)data;

	zbx_free(one->value);
	zbx_free(one->type);
	zbx_free(one);
}

static const char	*self_row_str(const zbx_jv_t *row, const char *key)
{
	return zbx_jv_get_str(row, key, "");
}

/* ---------------------------------------------------------------------------------------------------------- */
/* IngestSelf::reporterOwn                                                                                      */

static int	self_own_build(zbx_topology_run_t *run, const zbx_topology_model_reporter_t *reporter, self_own_t *own)
{
	zbx_vector_ptr_t	device_chassis, chassis_values;
	zbx_vector_str_t	cdp_keys, cdp_names, sysnames, sys_caps;
	const char		*segment;
	zbx_db_result_t		result;
	zbx_db_row_t		row;
	int			seen = 0, ret = FAIL;

	zbx_vector_ptr_create(&device_chassis);
	zbx_vector_ptr_create(&chassis_values);
	zbx_vector_str_create(&cdp_keys);
	zbx_vector_str_create(&cdp_names);
	zbx_vector_str_create(&sysnames);
	zbx_vector_str_create(&sys_caps);

	own->hostid = reporter->hostid;
	zbx_vector_uint64_create(&own->shared_ids);
	own->lookup_kind = "chassis_id";
	segment = zbx_topology_keys_segment_of(run, reporter->hostid);
	own->segment = zbx_strdup(NULL, segment);

	/* 2.96, 6.4 step 8: the own identity of the DEVICE rows of the host */
	for (int i = 0; i < reporter->snapshots.values_num; i++)
	{
		const zbx_topology_model_snapshot_t	*snapshot =
				(const zbx_topology_model_snapshot_t *)reporter->snapshots.values[i];

		if (snapshot->clock > seen)
			seen = snapshot->clock;

		if (!ZBX_TOPOLOGY_HAS_SECTION(snapshot, TOPOLOGY_SECTION_DEVICE))
			continue;

		for (int j = 0; j < snapshot->rows.values_num; j++)
		{
			zbx_jv_t	*jrow;

			if (TOPOLOGY_SECTION_DEVICE != snapshot->row_sections.values[j])
				continue;

			jrow = zbx_jv_parse(snapshot->rows.values[j]);
			const char	*loc, *loc_type, *cdp_id;
			char		*row_chassis = NULL, *row_type = NULL, *key;

			if (NULL == jrow)
				continue;

			loc = self_row_str(jrow, "loc_chassis");
			loc_type = zbx_jv_get_str(jrow, "loc_chassis_type", NULL);

			if ('\0' != *loc && NULL != (key = zbx_topology_keys_chassis_key(loc, loc_type, segment)))
			{
				zbx_free(key);
				row_chassis = zbx_strdup(NULL, loc);
				row_type = NULL != loc_type ? zbx_strdup(NULL, loc_type) : NULL;
			}

			cdp_id = self_row_str(jrow, "loc_cdp_device_id");
			if ('\0' != *cdp_id)
			{
				char	*kind = NULL, *normalized = zbx_topology_normalize_cdp_device_id(cdp_id, &kind);

				if (NULL != normalized && NULL != kind)
				{
					if (0 == strcmp(kind, "mac") && NULL == row_chassis)
					{
						/* a CDP device ID in MAC form is a MAC hardware ID; a loc_chassis of the row wins */
						row_chassis = zbx_strdup(NULL, normalized);
						row_type = zbx_strdup(NULL, "macAddress");
					}
					else if (0 == strcmp(kind, "key"))
					{
						char	*cdp = zbx_dsprintf(NULL, "cdp:%s:%s", segment, normalized), *clean;

						if (300 < strlen(cdp))
							cdp[300] = '\0';
						self_add_unique(&cdp_keys, cdp);
						zbx_free(cdp);

						clean = zbx_topology_normalize_clean(cdp_id);
						/* (string) null is '' and '' is a name too in the PHP array */
						{
							const char	*name = NULL != clean ? clean : "";
							int		known = 0;

							for (int k = 0; k < cdp_names.values_num; k++)
							{
								if (0 == strcmp(cdp_names.values[k], name))
									known = 1;
							}
							if (0 == known)
								zbx_vector_str_append(&cdp_names, zbx_strdup(NULL, name));
						}
						zbx_free(clean);
					}
				}
				zbx_free(normalized);
				zbx_free(kind);
			}

			if (NULL != row_chassis)
				self_chassis_set(&device_chassis, row_chassis, row_type);

			self_add_unique(&sysnames, self_row_str(jrow, "loc_sysname"));
			self_add_unique(&sys_caps, self_row_str(jrow, "loc_sys_cap"));

			zbx_free(row_chassis);
			zbx_free(row_type);
			zbx_jv_free(jrow);
		}
	}

	if (0 != device_chassis.values_num)
	{
		/* step 2: the DEVICE snapshot first, the other snapshots only when it gives no loc_chassis */
		for (int i = 0; i < device_chassis.values_num; i++)
		{
			const self_chassis_t	*one = (const self_chassis_t *)device_chassis.values[i];

			self_chassis_set(&chassis_values, one->value, one->type);
		}
	}
	else
	{
		for (int i = 0; i < reporter->snapshots.values_num; i++)
		{
			const zbx_topology_model_snapshot_t	*snapshot =
					(const zbx_topology_model_snapshot_t *)reporter->snapshots.values[i];

			for (int j = 0; j < snapshot->rows.values_num; j++)
			{
				zbx_jv_t	*jrow = zbx_jv_parse(snapshot->rows.values[j]);
				const char	*loc;
				char		*key;

				if (NULL == jrow)
					continue;

				loc = self_row_str(jrow, "loc_chassis");
				/* 2.60, 2.62: a chassis id that is no hardware ID is no loc_chassis */
				if ('\0' != *loc && NULL != (key = zbx_topology_keys_chassis_key(loc,
						zbx_jv_get_str(jrow, "loc_chassis_type", NULL), segment)))
				{
					zbx_free(key);
					self_chassis_set(&chassis_values, loc, zbx_jv_get_str(jrow, "loc_chassis_type", NULL));
				}
				zbx_jv_free(jrow);
			}
		}
	}

	own->seen = seen;
	own->cdp_key = 1 == cdp_keys.values_num ? zbx_strdup(NULL, cdp_keys.values[0]) : NULL;
	own->cdp_name = 1 == cdp_names.values_num ? zbx_strdup(NULL, cdp_names.values[0]) : NULL;
	own->sysname = 1 == sysnames.values_num ? zbx_strdup(NULL, sysnames.values[0]) : NULL;
	own->sys_cap = 1 == sys_caps.values_num ? zbx_strdup(NULL, sys_caps.values[0]) : NULL;

	if (1 < chassis_values.values_num)
	{
		own->skip = SELF_SKIP_AMBIGUOUS;
		own->ambiguous_text = zbx_strdup(NULL, "");
		ret = SUCCEED;
		goto out;
	}

	if (0 != chassis_values.values_num)
		own->loc_chassis = zbx_strdup(NULL, ((const self_chassis_t *)chassis_values.values[0])->value);

	if (NULL == (result = zbx_dbconn_select(run->db, "select ip from interface where hostid=" ZBX_FS_UI64
			" and type=2 and useip=1 and ip<>'' order by main desc,interfaceid limit 1", reporter->hostid)))
		goto out;

	if (NULL != (row = zbx_db_fetch(result)) && NULL != row[0] && '\0' != *row[0])
		own->mgmt_ip = zbx_strdup(NULL, row[0]);
	zbx_db_free_result(result);

	if (NULL != own->loc_chassis)
	{
		own->loc_key = zbx_topology_keys_chassis_key(own->loc_chassis,
				((const self_chassis_t *)chassis_values.values[0])->type, own->segment);
	}

	/* the key that finds the reporter's Device in step 2: its chassis; without one its own CDP device ID key */
	if (NULL != own->loc_key)
	{
		own->lookup_key = zbx_strdup(NULL, own->loc_key);
		own->lookup_raw = zbx_strdup(NULL, own->loc_chassis);
	}
	else if (NULL != own->cdp_key)
	{
		own->lookup_key = zbx_strdup(NULL, own->cdp_key);
		own->lookup_kind = "cdp_key";
		own->lookup_raw = zbx_strdup(NULL, ZBX_NULL2EMPTY_STR(own->cdp_name));
	}

	if (NULL == own->loc_chassis && NULL == own->cdp_key && NULL == own->mgmt_ip)
		own->skip = SELF_SKIP_MISSING;

	ret = SUCCEED;
out:
	zbx_vector_ptr_clear_ext(&device_chassis, self_chassis_free);
	zbx_vector_ptr_destroy(&device_chassis);
	zbx_vector_ptr_clear_ext(&chassis_values, self_chassis_free);
	zbx_vector_ptr_destroy(&chassis_values);
	zbx_vector_str_clear_ext(&cdp_keys, zbx_str_free);
	zbx_vector_str_destroy(&cdp_keys);
	zbx_vector_str_clear_ext(&cdp_names, zbx_str_free);
	zbx_vector_str_destroy(&cdp_names);
	zbx_vector_str_clear_ext(&sysnames, zbx_str_free);
	zbx_vector_str_destroy(&sysnames);
	zbx_vector_str_clear_ext(&sys_caps, zbx_str_free);
	zbx_vector_str_destroy(&sys_caps);

	return ret;
}

/* ---------------------------------------------------------------------------------------------------------- */
/* IngestSelf::loadReporters: the counters of the load                                                          */

typedef struct
{
	zbx_uint64_t	itemid;
	int		topology_type;
	char		*source;
	int		trapper;
}
self_transport_t;

static void	self_transport_free(void *data)
{
	self_transport_t	*t = (self_transport_t *)data;

	zbx_free(t->source);
	zbx_free(t);
}

static void	self_load_counters(zbx_topology_run_t *run, zbx_topology_model_t *model)
{
	zbx_jv_t	*summary = run->summary, *total, *dup;

	zbx_jv_set(summary, "snapshots_ignored_type_mismatch", zbx_jv_int((zbx_int64_t)model->load_type_mismatch));

	total = zbx_jv_obj_at(summary, "snapshots_total");
	zbx_jv_set(total, "snapshots", zbx_jv_int((zbx_int64_t)model->load_snapshots));
	zbx_jv_set(total, "snapshot_rows", zbx_jv_int((zbx_int64_t)model->load_snapshot_rows));
	zbx_jv_set(total, "snapshot_bytes", zbx_jv_int((zbx_int64_t)model->load_snapshot_bytes));

	dup = zbx_jv_arr_at(summary, "hosts_duplicate_transport");

	for (int i = 0; i < model->reporters.values_num; i++)
	{
		const zbx_topology_model_reporter_t	*reporter =
				(const zbx_topology_model_reporter_t *)model->reporters.values[i];
		zbx_vector_ptr_t			transports;

		zbx_vector_ptr_create(&transports);

		for (int j = 0; j < reporter->snapshots.values_num; j++)
		{
			const zbx_topology_model_snapshot_t	*snapshot =
					(const zbx_topology_model_snapshot_t *)reporter->snapshots.values[j];
			zbx_vector_str_t			sources;
			char					key[32];

			if (0 != snapshot->rows_identity_invalid)
			{
				zbx_snprintf(key, sizeof(key), ZBX_FS_UI64, snapshot->itemid);
				zbx_jv_inc(zbx_jv_obj_at(summary, "rows_identity_invalid"), key,
						(zbx_int64_t)snapshot->rows_identity_invalid);
			}
			if (0 != snapshot->rows_chassis_invalid)
			{
				zbx_snprintf(key, sizeof(key), ZBX_FS_UI64, snapshot->itemid);
				zbx_jv_inc(zbx_jv_obj_at(summary, "rows_chassis_invalid"), key,
						(zbx_int64_t)snapshot->rows_chassis_invalid);
			}

			/* 2.59, 2.96: a snapshot with neighbor rows older than the age its rule allows */
			if (ZBX_TOPOLOGY_HAS_SECTION(snapshot, TOPOLOGY_SECTION_NEIGHBOR))
			{
				int	allowed = zbx_topology_neighbors_allowed_age(run, snapshot->itemid);

				if (snapshot->clock < run->now - allowed)
				{
					zbx_jv_t	*entry = zbx_jv_push(zbx_jv_arr_at(summary, "snapshots_old"),
							zbx_jv_obj());

					zbx_jv_set(entry, "hostid", zbx_jv_int((zbx_int64_t)reporter->hostid));
					zbx_jv_set(entry, "itemid", zbx_jv_int((zbx_int64_t)snapshot->itemid));
					zbx_jv_set(entry, "clock", zbx_jv_int(snapshot->clock));
					zbx_jv_set(entry, "allowed_age", zbx_jv_int(allowed));
				}
			}

			/* the transports of one section (and protocol): the same data from two transports */
			for (int section = TOPOLOGY_SECTION_PORT; section <= TOPOLOGY_SECTION_DEVICE; section++)
			{
				if (!ZBX_TOPOLOGY_HAS_SECTION(snapshot, section))
					continue;

				zbx_vector_str_create(&sources);

				if (TOPOLOGY_SECTION_NEIGHBOR == section)
				{
					for (int r = 0; r < snapshot->rows.values_num; r++)
					{
						zbx_jv_t	*jrow;
						const zbx_jv_t	*src;
						const char	*text = "lldp";
						int		known = 0;

						if ((zbx_uint64_t)section != snapshot->row_sections.values[r] ||
								NULL == (jrow = zbx_jv_parse(snapshot->rows.values[r])))
						{
							continue;
						}

						src = zbx_jv_get(jrow, "source");
						if (NULL != src && ZBX_JV_NULL != zbx_jv_type(src))
							text = zbx_jv_as_str(src, "");

						for (int k = 0; k < sources.values_num; k++)
						{
							if (0 == strcmp(sources.values[k], text))
								known = 1;
						}

						if (0 == known)
							zbx_vector_str_append(&sources, zbx_strdup(NULL, text));

						zbx_jv_free(jrow);
					}
				}
				else
					zbx_vector_str_append(&sources, zbx_strdup(NULL, ""));

				for (int src_index = 0; src_index < sources.values_num; src_index++)
				{
					self_transport_t	*t = (self_transport_t *)zbx_malloc(NULL, sizeof(*t));

					t->itemid = snapshot->itemid;
					t->topology_type = section;
					t->source = zbx_strdup(NULL, sources.values[src_index]);
					t->trapper = 2 == snapshot->rule_type;
					zbx_vector_ptr_append(&transports, t);
				}

				zbx_vector_str_clear_ext(&sources, zbx_str_free);
				zbx_vector_str_destroy(&sources);
			}
		}

		/* the entries (type, source) in the order of the first snapshot that has them */
		for (int a = 0; a < transports.values_num; a++)
		{
			const self_transport_t	*first = (const self_transport_t *)transports.values[a];
			int			seen_before = 0, snmp = 0, trapper = 0;

			for (int b = 0; b < a; b++)
			{
				const self_transport_t	*t = (const self_transport_t *)transports.values[b];

				if (t->topology_type == first->topology_type && 0 == strcmp(t->source, first->source))
					seen_before = 1;
			}
			if (0 != seen_before)
				continue;

			for (int b = 0; b < transports.values_num; b++)
			{
				const self_transport_t	*t = (const self_transport_t *)transports.values[b];

				if (t->topology_type == first->topology_type && 0 == strcmp(t->source, first->source))
				{
					if (0 != t->trapper)
						trapper = 1;
					else
						snmp = 1;
				}
			}

			if (0 != snmp && 0 != trapper)
			{
				zbx_jv_t	*entry = zbx_jv_push(dup, zbx_jv_obj()), *ids, *by_transport;

				zbx_jv_set(entry, "hostid", zbx_jv_int((zbx_int64_t)reporter->hostid));
				zbx_jv_set(entry, "host", zbx_jv_str(reporter->host));
				zbx_jv_set(entry, "topology_type", zbx_jv_int(first->topology_type));
				zbx_jv_set(entry, "source", zbx_jv_str(first->source));
				by_transport = zbx_jv_set(entry, "itemids", zbx_jv_obj());

				/* the transport that came first comes first */
				for (int t_index = 0; t_index < transports.values_num; t_index++)
				{
					const self_transport_t	*t = (const self_transport_t *)transports.values[t_index];
					const char		*name = 0 != t->trapper ? "trapper" : "snmp";

					if (t->topology_type != first->topology_type || 0 != strcmp(t->source, first->source))
						continue;

					ids = zbx_jv_arr_at(by_transport, name);
					zbx_jv_push(ids, zbx_jv_int((zbx_int64_t)t->itemid));
				}
			}
		}

		zbx_vector_ptr_clear_ext(&transports, self_transport_free);
		zbx_vector_ptr_destroy(&transports);
	}
}

/* ---------------------------------------------------------------------------------------------------------- */
/* prepare: the claims loop and the key_shared_hosts loop of ingest.php                                         */

int	zbx_topology_self_prepare(zbx_topology_run_t *run, zbx_dbconn_t *db, zbx_topology_model_t *model,
		zbx_topology_self_tick_f tick, void *tick_data)
{
	int	ret;

	ZBX_UNUSED(db);

	zbx_topology_self_clear();
	zbx_vector_ptr_create(&self_owns);
	zbx_vector_ptr_create(&self_claims);
	self_inited = 1;

	/* the counters of the load: in this function, from what zbx_topology_model_load counted */
	self_load_counters(run, model);

	/* $reporter_own_of and the claimants: a chassis that two reporters claim by their own data identifies neither */
	{
		zbx_vector_ptr_t	claimants;

		zbx_vector_ptr_create(&claimants);

		for (int i = 0; i < model->reporters.values_num; i++)
		{
			const zbx_topology_model_reporter_t	*reporter =
					(const zbx_topology_model_reporter_t *)model->reporters.values[i];
			self_own_t				*own;
			self_claim_t				*claim = NULL;

			if (SUCCEED != (ret = self_tick(tick, tick_data)))
				goto out;

			if (NULL != self_own_find(reporter->hostid))
				continue;	/* a second unit of the same host: the host keeps its first identity */

			own = (self_own_t *)zbx_calloc(NULL, 1, sizeof(*own));
			if (SUCCEED != self_own_build(run, reporter, own))
			{
				self_own_free(own);
				ret = FAIL;
				goto out;
			}
			zbx_vector_ptr_append(&self_owns, own);	/* the reporters come in hostid order */

			if (SELF_SKIP_NONE != own->skip || NULL == own->lookup_key)
				continue;

			for (int c = 0; c < claimants.values_num; c++)
			{
				self_claim_t	*one = (self_claim_t *)claimants.values[c];

				if (0 == strcmp(one->key, own->lookup_key))
					claim = one;
			}
			if (NULL == claim)
			{
				claim = (self_claim_t *)zbx_malloc(NULL, sizeof(*claim));
				claim->key = zbx_strdup(NULL, own->lookup_key);
				zbx_vector_uint64_create(&claim->hosts);
				zbx_vector_ptr_append(&claimants, claim);
			}
			zbx_vector_uint64_append(&claim->hosts, own->hostid);
		}

		for (int c = 0; c < claimants.values_num; c++)
		{
			self_claim_t	*one = (self_claim_t *)claimants.values[c];

			if (1 < one->hosts.values_num)
				zbx_vector_ptr_append(&self_claims, one);
			else
				self_claim_free(one);
		}
		zbx_vector_ptr_destroy(&claimants);
	}

	/* a reporter whose own chassis finds several stored Devices gets a Device of its own (6.4 step 2), decided here,
	   before pass A, from the stored state */
	for (int i = 0; i < model->reporters.values_num; i++)
	{
		const zbx_topology_model_reporter_t	*reporter =
				(const zbx_topology_model_reporter_t *)model->reporters.values[i];
		self_own_t				*own = self_own_find(reporter->hostid);
		zbx_vector_uint64_t			ids, kept;
		int					has_device = 0;

		if (SUCCEED != (ret = self_tick(tick, tick_data)))
			goto out;

		if (NULL == own || SELF_SKIP_NONE != own->skip || NULL == own->lookup_key ||
				NULL != self_claim_find(own->lookup_key) || 0 != own->key_shared)
			continue;

		if (SUCCEED != zbx_topology_exists(run, &has_device, "select 1 from topo_nodes h join topo_nodes d on"
				" d.represented_by_node_id=h.id where h.type='host' and h.host_ref=" ZBX_FS_UI64,
				reporter->hostid))
		{
			ret = FAIL;
			goto out;
		}
		if (0 != has_device)
			continue;

		/* resolveDevice(chassis, for_reporter = true): the Devices of the key class that have no representation */
		zbx_vector_uint64_create(&ids);
		zbx_vector_uint64_create(&kept);
		if (SUCCEED != zbx_topology_keys_class_holders(run, own->lookup_key, 0, &ids))
		{
			zbx_vector_uint64_destroy(&ids);
			zbx_vector_uint64_destroy(&kept);
			ret = FAIL;
			goto out;
		}
		for (int k = 0; k < ids.values_num; k++)
		{
			zbx_db_result_t	result;
			zbx_db_row_t	row;
			int		represented;

			if (NULL == (result = zbx_dbconn_select(run->db, "select represented_by_node_id from topo_nodes"
					" where id=" ZBX_FS_UI64, ids.values[k])))
			{
				zbx_vector_uint64_destroy(&ids);
				zbx_vector_uint64_destroy(&kept);
				ret = FAIL;
				goto out;
			}
			represented = NULL != (row = zbx_db_fetch(result)) && SUCCEED != zbx_db_is_null(row[0]);
			zbx_db_free_result(result);

			if (0 == represented)
				zbx_vector_uint64_append(&kept, ids.values[k]);
		}
		if (1 < kept.values_num)
		{
			own->key_shared = 1;	/* the reporter's own chassis finds several Devices */
			own->shared_kind = own->lookup_kind;
			own->shared_raw = zbx_strdup(NULL, own->lookup_raw);
			zbx_vector_uint64_append_array(&own->shared_ids, kept.values, kept.values_num);
		}
		zbx_vector_uint64_destroy(&ids);
		zbx_vector_uint64_destroy(&kept);
	}

	ret = SUCCEED;
out:
	return ret;
}

/* ---------------------------------------------------------------------------------------------------------- */
/* IngestSelf::reporterIdentity, ownDeviceData                                                                  */

static void	self_count_skipped(zbx_topology_run_t *run, const zbx_topology_model_reporter_t *reporter,
		const char *reason)
{
	zbx_jv_t	*entry;

	zbx_jv_inc(zbx_jv_obj_at(run->summary, "reporters_skipped"), reason, 1);
	entry = zbx_jv_push(zbx_jv_arr_at(run->summary, "reporters_skipped_list"), zbx_jv_obj());
	zbx_jv_set(entry, "hostid", zbx_jv_int((zbx_int64_t)reporter->hostid));
	zbx_jv_set(entry, "host", zbx_jv_str(reporter->host));
	zbx_jv_set(entry, "reason", zbx_jv_str(reason));
}

/* IngestSelf::hasHost: 1 / 0, -1 on a failed statement */
static int	self_has_host(zbx_topology_run_t *run, zbx_uint64_t device_id)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	int		has;

	if (NULL == (result = zbx_dbconn_select(run->db, "select represented_by_node_id from topo_nodes where id="
			ZBX_FS_UI64, device_id)))
		return -1;

	has = NULL != (row = zbx_db_fetch(result)) && SUCCEED != zbx_db_is_null(row[0]);
	zbx_db_free_result(result);

	return has;
}

static int	self_delete_keys(zbx_topology_run_t *run, zbx_uint64_t device_id, const char *kind, const char *keep)
{
	char	*escaped = NULL != keep ? zbx_topology_esc(run->db, keep) : NULL;
	int	ret;

	if (NULL != escaped)
		ret = zbx_dbconn_execute(run->db, "delete from topo_identity_keys where device_id=" ZBX_FS_UI64
				" and kind='%s' and replaced=0 and `key`<>'%s'", device_id, kind, escaped);
	else
		ret = zbx_dbconn_execute(run->db, "delete from topo_identity_keys where device_id=" ZBX_FS_UI64
				" and kind='%s' and replaced=0", device_id, kind);
	zbx_topology_store_forget_keys(run);
	zbx_free(escaped);

	return ZBX_DB_OK > ret ? FAIL : SUCCEED;
}

/* IngestSelf::ownDeviceData: sysname, sys_cap and the own CDP device ID key of the DEVICE row */
static int	self_own_device_data(zbx_topology_run_t *run, zbx_uint64_t device_id, const self_own_t *own, int seen_at)
{
	zbx_jv_t		*before = zbx_topology_store_node_attrs(run, device_id), *attrs = zbx_jv_clone(before);
	zbx_vector_uint64_t	holders, others;
	int			ret = FAIL, has;

	if (NULL != own->sysname)
		zbx_jv_set(attrs, "sysname", zbx_jv_str(own->sysname));
	if (NULL != own->sys_cap)
		zbx_jv_set(attrs, "sys_cap", zbx_jv_str(own->sys_cap));

	if (SUCCEED != zbx_topology_store_write_attrs(run, device_id, attrs, before, NULL))
		goto out_attrs;

	if (NULL == own->cdp_key)
	{
		ret = SUCCEED;
		goto out_attrs;
	}
	if (0 > (has = zbx_topology_keys_device_holds_key(run, device_id, own->cdp_key)))
		goto out_attrs;
	if (0 != has)
	{
		ret = SUCCEED;
		goto out_attrs;
	}

	zbx_vector_uint64_create(&holders);
	zbx_vector_uint64_create(&others);

	if (SUCCEED != zbx_topology_keys_holders(run, own->cdp_key, 0, &holders))
		goto out;
	for (int i = 0; i < holders.values_num; i++)
	{
		if (holders.values[i] != device_id)
			zbx_vector_uint64_append(&others, holders.values[i]);
	}

	/* the old own key goes: the key of a renamed device */
	if (SUCCEED != self_delete_keys(run, device_id, "cdp", own->cdp_key))
		goto out;

	if (1 == others.values_num)
	{
		if (0 > (has = self_has_host(run, others.values[0])))
			goto out;
		if (0 == has)
		{
			ret = SUCCEED;	/* two own keys, two Devices (step 8): the candidate is noted after pass A */
			goto out;
		}
	}

	if (SUCCEED != zbx_topology_keys_insert(run, device_id, own->cdp_key, "cdp", seen_at, 0))
		goto out;

	if (0 != others.values_num)
	{
		zbx_vector_uint64_t	all;

		zbx_vector_uint64_create(&all);
		zbx_vector_uint64_append(&all, device_id);
		zbx_vector_uint64_append_array(&all, others.values, others.values_num);
		zbx_topology_identify_note_shared(run, "cdp_key", ZBX_NULL2EMPTY_STR(own->cdp_name), &all);
		zbx_vector_uint64_destroy(&all);
	}
	ret = SUCCEED;
out:
	zbx_vector_uint64_destroy(&holders);
	zbx_vector_uint64_destroy(&others);
out_attrs:
	zbx_jv_free(attrs);
	zbx_jv_free(before);

	return ret;
}

int	zbx_topology_self_identity(zbx_topology_run_t *run, zbx_dbconn_t *db, zbx_topology_model_t *model,
		zbx_topology_model_reporter_t *reporter, zbx_topology_self_tick_f tick, void *tick_data)
{
	self_own_t		*own = self_own_find(reporter->hostid);
	zbx_uint64_t		device_id = 0;
	zbx_db_result_t		result;
	zbx_db_row_t		row;
	const char		*look_chassis, *look_cdp;
	int			ret;

	ZBX_UNUSED(db);
	ZBX_UNUSED(model);

	if (SUCCEED != (ret = self_tick(tick, tick_data)))
		return ret;

	if (NULL == own)
		return FAIL;

	reporter->has_device_id = 0;
	own->identified = 0;

	if (SELF_SKIP_AMBIGUOUS == own->skip)
	{
		zabbix_log(LOG_LEVEL_DEBUG, "topology reporter identity is ambiguous: hostid:" ZBX_FS_UI64,
				reporter->hostid);
		self_count_skipped(run, reporter, "identity_ambiguous");
		return SUCCEED;
	}

	/* the key this reporter looks its Device up by: its own chassis, unless another reporter claims it too */
	look_chassis = NULL != own->loc_key && NULL == self_claim_find(own->loc_key) ? own->loc_key : NULL;
	/* 2.96: a reporter without a chassis finds its Device by its own CDP device ID key, in the same way */
	look_cdp = NULL == own->loc_key && NULL != own->lookup_key && NULL == self_claim_find(own->lookup_key) ?
			own->lookup_key : NULL;

	if (NULL == (result = zbx_dbconn_select(run->db, "select d.id from topo_nodes d join topo_nodes h on"
			" h.id=d.represented_by_node_id where d.type='device' and h.host_ref=" ZBX_FS_UI64
			" and d.represented_by_matched_by='reporter_self' order by d.id limit 1", reporter->hostid)))
		return FAIL;
	if (NULL != (row = zbx_db_fetch(result)))
		ZBX_STR2UINT64(device_id, row[0]);
	zbx_db_free_result(result);

	if (0 == device_id)
	{
		/* the host is already the representation of a Device that an operator or a MAC match chose */
		if (NULL == (result = zbx_dbconn_select(run->db, "select d.id from topo_nodes h join topo_nodes d on"
				" d.represented_by_node_id=h.id where h.type='host' and h.host_ref=" ZBX_FS_UI64
				" order by d.id limit 1", reporter->hostid)))
			return FAIL;
		if (NULL != (row = zbx_db_fetch(result)))
			ZBX_STR2UINT64(device_id, row[0]);
		zbx_db_free_result(result);
	}

	if (0 == device_id)
	{
		zbx_jv_t		*incoming, *keys;
		zbx_vector_uint64_t	exclude;
		int			failed = 0;

		if (SELF_SKIP_MISSING == own->skip)
		{
			self_count_skipped(run, reporter, "identity_missing");
			return SUCCEED;
		}

		/* 6.4 steps 2 and 5: found by its own unclaimed chassis among Devices that have no representation, else
		   created; the Device carries the reporter's chassis, a claimed one too */
		incoming = zbx_jv_obj();
		zbx_jv_set(incoming, "chassis_id", NULL != own->loc_chassis ? zbx_jv_str(own->loc_chassis) : zbx_jv_null());
		zbx_jv_set(incoming, "mgmt_ip", NULL != own->mgmt_ip ? zbx_jv_str(own->mgmt_ip) : zbx_jv_null());
		zbx_jv_set(incoming, "mgmt_ip_scope", zbx_jv_str(own->segment));	/* 2.187: the scope of its host */
		zbx_jv_set(incoming, "chassis_key", NULL != look_chassis ? zbx_jv_str(look_chassis) : zbx_jv_null());
		zbx_jv_set(incoming, "chassis_raw", NULL != own->loc_chassis ? zbx_jv_str(own->loc_chassis) : zbx_jv_null());
		zbx_jv_set(incoming, "own_cdp_key", NULL != look_cdp ? zbx_jv_str(look_cdp) : zbx_jv_null());
		zbx_jv_set(incoming, "own_cdp_raw", NULL != own->lookup_raw ? zbx_jv_str(own->lookup_raw) : zbx_jv_null());
		zbx_jv_set(incoming, "sysname", zbx_jv_str(NULL != own->sysname ? own->sysname : reporter->name));
		zbx_jv_set(incoming, "vendor", zbx_jv_str("unknown"));

		zbx_vector_uint64_create(&exclude);
		device_id = zbx_topology_identify_device(run, incoming, 0, own->seen, 1, &exclude, own->key_shared, NULL,
				&failed);
		zbx_vector_uint64_destroy(&exclude);
		zbx_jv_free(incoming);

		if (0 != failed || 0 == device_id)
			return FAIL;	/* PHP throws: "no Device for its own identity" */

		keys = zbx_jv_obj();
		zbx_jv_set(keys, "chassis_key", NULL != own->loc_key ? zbx_jv_str(own->loc_key) : zbx_jv_null());
		ret = zbx_topology_keys_register(run, device_id, keys, own->seen, 1);
		zbx_jv_free(keys);
		if (SUCCEED != ret)
			return FAIL;

		/* the Device becomes this reporter's Device (6.7.0 "Keys of a reporter's Device"): the chassis keys that
		   neighbor rows gave it go, except the reporter's own and the replaced ones */
		if (SUCCEED != self_delete_keys(run, device_id, "chassis", own->loc_key))
			return FAIL;
	}
	else
	{
		zbx_jv_t	*before = zbx_topology_store_node_attrs(run, device_id), *attrs = zbx_jv_clone(before), *keys;
		int		has;

		/* a stored chassis id is never replaced by a different value */
		if (NULL != own->loc_chassis && '\0' == *zbx_jv_get_str(before, "chassis_id", ""))
			zbx_jv_set(attrs, "chassis_id", zbx_jv_str(own->loc_chassis));

		/* chassis change (RMA, 6.4 step 1): the host reports chassis Y, S keeps X */
		if (NULL != own->loc_key)
		{
			int	kind = zbx_topology_keys_device_has_kind(run, device_id, "chassis");

			if (0 > kind)
				goto existing_failed;
			if (0 != kind)
			{
				if (0 > (has = zbx_topology_keys_device_holds_key(run, device_id, own->loc_key)))
					goto existing_failed;
				if (0 == has)
					zbx_topology_identify_note_chassis_change(run, device_id, own->loc_chassis,
							own->loc_key);
			}
		}

		keys = zbx_jv_obj();
		zbx_jv_set(keys, "chassis_key", NULL != own->loc_key ? zbx_jv_str(own->loc_key) : zbx_jv_null());
		ret = zbx_topology_keys_register(run, device_id, keys, own->seen, 1);
		zbx_jv_free(keys);
		if (SUCCEED != ret)
			goto existing_failed;

		if (NULL != own->mgmt_ip)
		{
			zbx_jv_set(attrs, "mgmt_ip", zbx_jv_str(own->mgmt_ip));
			zbx_jv_set(attrs, "mgmt_ip_scope", zbx_jv_str(own->segment));	/* 2.187 */
		}
		if (SUCCEED != zbx_topology_store_write_attrs(run, device_id, attrs, before, NULL))
			goto existing_failed;

		zbx_jv_free(attrs);
		zbx_jv_free(before);
		goto existing_done;
existing_failed:
		zbx_jv_free(attrs);
		zbx_jv_free(before);
		return FAIL;
existing_done:
		;
	}

	if (SUCCEED != self_own_device_data(run, device_id, own, own->seen))
		return FAIL;

	if (SUCCEED != zbx_topology_links_link_reporter_self(run, device_id, reporter->hostid, reporter->host))
		return FAIL;

	reporter->device_id = device_id;
	reporter->has_device_id = 1;
	own->identified = 1;
	own->device_id = device_id;

	if (0 != own->key_shared)
		zbx_topology_identify_note_shared(run, own->shared_kind, ZBX_NULL2EMPTY_STR(own->shared_raw),
				&own->shared_ids);

	return SUCCEED;
}

/* ---------------------------------------------------------------------------------------------------------- */
/* the notes after the last identity step (ingest.php 842-900)                                                  */

int	zbx_topology_self_after_identity(zbx_topology_run_t *run, zbx_dbconn_t *db, zbx_topology_model_t *model,
		zbx_topology_self_tick_f tick, void *tick_data)
{
	int	ret;

	ZBX_UNUSED(db);

	/* the SNMP interface addresses of the reporters: a claim without a chassis finds the Device of the one reporter
	   that has its address in the segment */
	for (int i = 0; i < model->reporters.values_num; i++)
	{
		const zbx_topology_model_reporter_t	*reporter =
				(const zbx_topology_model_reporter_t *)model->reporters.values[i];
		const self_own_t			*own = self_own_find(reporter->hostid);
		char					*text, key[32];
		zbx_jv_t				*by_segment, *by_address;

		if (SUCCEED != (ret = self_tick(tick, tick_data)))
			return ret;

		if (NULL == own || 0 == own->identified)
			continue;

		zbx_snprintf(key, sizeof(key), ZBX_FS_UI64, own->hostid);
		zbx_jv_set(run->reporter_device_of, key, zbx_jv_int((zbx_int64_t)own->device_id));

		if (NULL == own->mgmt_ip || NULL == (text = zbx_topology_addr_ip_text(own->mgmt_ip)))
			continue;

		if (0 != zbx_topology_addr_counts_as_identity(text))
		{
			by_segment = zbx_jv_obj_at(run->reporter_by_address, own->segment);
			by_address = zbx_jv_obj_at(by_segment, text);
			zbx_jv_set(by_address, key, zbx_jv_bool(1));
		}
		zbx_free(text);
	}

	/* `reporters_share_key` (6.7.5): the reporters that claim one key get the candidate on their Devices */
	for (int c = 0; c < self_claims.values_num; c++)
	{
		const self_claim_t	*claim = (const self_claim_t *)self_claims.values[c];
		zbx_vector_uint64_t	device_ids;
		const self_own_t	*first_own = NULL, *any_own = NULL;

		if (SUCCEED != (ret = self_tick(tick, tick_data)))
			return ret;

		zbx_vector_uint64_create(&device_ids);

		for (int h = 0; h < claim->hosts.values_num; h++)
		{
			const self_own_t	*own = self_own_find(claim->hosts.values[h]);

			if (NULL == any_own)
				any_own = own;
			if (NULL == own || 0 == own->identified)
				continue;
			if (NULL == first_own)
				first_own = own;
			if (FAIL == zbx_vector_uint64_search(&device_ids, own->device_id, ZBX_DEFAULT_UINT64_COMPARE_FUNC))
				zbx_vector_uint64_append(&device_ids, own->device_id);
		}
		if (NULL == first_own)
			first_own = any_own;

		if (NULL != first_own)
		{
			const char	*raw = ZBX_NULL2EMPTY_STR(first_own->lookup_raw);

			for (int a = 0; a < device_ids.values_num; a++)
			{
				for (int b = 0; b < device_ids.values_num; b++)
				{
					if (device_ids.values[a] != device_ids.values[b])
						zbx_topology_identify_note_duplicate(run, device_ids.values[a],
								device_ids.values[b], "reporters_share_key",
								first_own->lookup_kind, raw);
				}
			}
			if (1 < device_ids.values_num)
				zbx_topology_identify_note_shared(run, first_own->lookup_kind, raw, &device_ids);
		}
		zbx_vector_uint64_destroy(&device_ids);
	}

	/* `reporter_key_shared` (6.4 step 2, 6.7.5): a reporter's chassis is on two or more Devices besides its own */
	for (int i = 0; i < model->reporters.values_num; i++)
	{
		const zbx_topology_model_reporter_t	*reporter =
				(const zbx_topology_model_reporter_t *)model->reporters.values[i];
		const self_own_t			*own = self_own_find(reporter->hostid);
		zbx_vector_uint64_t			holders, others;

		if (SUCCEED != (ret = self_tick(tick, tick_data)))
			return ret;

		if (NULL == own || 0 == own->identified || NULL == own->lookup_key ||
				NULL != self_claim_find(own->lookup_key))
			continue;

		zbx_vector_uint64_create(&holders);
		zbx_vector_uint64_create(&others);

		if (SUCCEED != zbx_topology_keys_holders(run, own->lookup_key, 0, &holders))
		{
			zbx_vector_uint64_destroy(&holders);
			zbx_vector_uint64_destroy(&others);
			return FAIL;
		}
		for (int k = 0; k < holders.values_num; k++)
		{
			if (holders.values[k] != own->device_id)
				zbx_vector_uint64_append(&others, holders.values[k]);
		}
		if (1 < others.values_num)
		{
			for (int k = 0; k < others.values_num; k++)
			{
				zbx_topology_identify_note_duplicate(run, own->device_id, others.values[k],
						"reporter_key_shared", own->lookup_kind, ZBX_NULL2EMPTY_STR(own->lookup_raw));
				zbx_topology_identify_note_duplicate(run, others.values[k], own->device_id,
						"reporter_key_shared", own->lookup_kind, ZBX_NULL2EMPTY_STR(own->lookup_raw));
			}
		}
		zbx_vector_uint64_destroy(&holders);
		zbx_vector_uint64_destroy(&others);
	}

	/* `reporter_cdp_key` (6.4 step 8, 2.96): the reporter's own CDP key is on another Device without a host */
	for (int i = 0; i < model->reporters.values_num; i++)
	{
		const zbx_topology_model_reporter_t	*reporter =
				(const zbx_topology_model_reporter_t *)model->reporters.values[i];
		const self_own_t			*own = self_own_find(reporter->hostid);
		zbx_vector_uint64_t			holders, others;
		int					has;

		if (SUCCEED != (ret = self_tick(tick, tick_data)))
			return ret;

		if (NULL == own || 0 == own->identified || NULL == own->cdp_key)
			continue;

		if (0 > (has = zbx_topology_keys_device_holds_key(run, own->device_id, own->cdp_key)))
			return FAIL;
		if (0 != has)
			continue;

		zbx_vector_uint64_create(&holders);
		zbx_vector_uint64_create(&others);

		if (SUCCEED != zbx_topology_keys_holders(run, own->cdp_key, 0, &holders))
		{
			zbx_vector_uint64_destroy(&holders);
			zbx_vector_uint64_destroy(&others);
			return FAIL;
		}
		for (int k = 0; k < holders.values_num; k++)
		{
			if (holders.values[k] != own->device_id)
				zbx_vector_uint64_append(&others, holders.values[k]);
		}
		if (1 == others.values_num)
		{
			zbx_topology_identify_note_duplicate(run, own->device_id, others.values[0], "reporter_cdp_key",
					"cdp_key", ZBX_NULL2EMPTY_STR(own->cdp_name));
			zbx_topology_identify_note_duplicate(run, others.values[0], own->device_id, "reporter_cdp_key",
					"cdp_key", ZBX_NULL2EMPTY_STR(own->cdp_name));
		}
		zbx_vector_uint64_destroy(&holders);
		zbx_vector_uint64_destroy(&others);
	}

	return SUCCEED;
}

/* ---------------------------------------------------------------------------------------------------------- */
/* IngestSelf::noteFailedReporter and the accessors                                                             */

void	zbx_topology_self_note_failed(zbx_topology_run_t *run, zbx_topology_model_t *model,
		zbx_topology_model_reporter_t *reporter, const char *step, const char *message)
{
	zbx_jv_t	*failed = zbx_jv_obj_at(run->summary, "reporters_failed"), *list;
	char		key[32];

	ZBX_UNUSED(model);

	zbx_snprintf(key, sizeof(key), ZBX_FS_UI64, reporter->hostid);
	zbx_jv_set(run->failed_hosts, key, zbx_jv_bool(1));

	for (int i = 0; i < reporter->snapshots.values_num; i++)
	{
		const zbx_topology_model_snapshot_t	*snapshot =
				(const zbx_topology_model_snapshot_t *)reporter->snapshots.values[i];

		if (!ZBX_TOPOLOGY_HAS_SECTION(snapshot, TOPOLOGY_SECTION_NEIGHBOR))
			continue;

		zbx_snprintf(key, sizeof(key), ZBX_FS_UI64, snapshot->itemid);
		zbx_jv_set(run->frozen_itemids, key, zbx_jv_bool(1));
	}

	zbx_jv_inc(failed, "count", 1);
	list = zbx_jv_arr_at(failed, "list");

	if (200 > zbx_jv_len(list))
	{
		zbx_jv_t	*entry = zbx_jv_push(list, zbx_jv_obj());
		char		text[301];

		zbx_strlcpy(text, ZBX_NULL2EMPTY_STR(message), sizeof(text));
		zbx_jv_set(entry, "hostid", zbx_jv_int((zbx_int64_t)reporter->hostid));
		zbx_jv_set(entry, "host", zbx_jv_str(reporter->host));
		zbx_jv_set(entry, "step", zbx_jv_str(step));
		zbx_jv_set(entry, "error", zbx_jv_str(text));
	}
}

const char	*zbx_topology_self_segment(zbx_topology_run_t *run, const zbx_topology_model_reporter_t *reporter)
{
	const self_own_t	*own = self_own_find(reporter->hostid);

	ZBX_UNUSED(run);

	return NULL != own && 0 != own->identified ? own->segment : NULL;
}

int	zbx_topology_self_device_of(const zbx_topology_model_reporter_t *reporter, zbx_uint64_t *device_id)
{
	const self_own_t	*own = self_own_find(reporter->hostid);

	if (NULL == own || 0 == own->identified)
		return FAIL;

	*device_id = own->device_id;

	return SUCCEED;
}
