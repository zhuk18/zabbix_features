/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software; you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

#include "zbxcommon.h"
#include "topology_dbq.h"
#include "zbxdb.h"
#include "zbxhash.h"
#include "zbxstr.h"

#include "topology_jv.h"
#include "topology_model.h"
#include "topology_normalize.h"

#include <string.h>
static int topology_model_tick(zbx_topology_model_tick_f tick, void *tick_data)
{
	return NULL == tick ? 1 : tick(tick_data);
}

/* task 213: the joined rows of the input grouped by rule */
typedef struct
{
	zbx_uint64_t	id, if_index;
	int		section;
	char		*json;
}
topology_prow_t;

typedef struct
{
	char		*cols[11];	/* itemid, hostid, unit, sections, clock, rows_hash, (the rows as one JSON array), name, type, host, host name */
	zbx_vector_ptr_t	rows;	/* topology_prow_t */
}
topology_pending_t;

static void	topology_pending_free(void *data)
{
	topology_pending_t	*pe = (topology_pending_t *)data;

	for (int c = 0; c < 11; c++)
		zbx_free(pe->cols[c]);

	for (int k = 0; k < pe->rows.values_num; k++)
	{
		topology_prow_t	*r = (topology_prow_t *)pe->rows.values[k];

		zbx_free(r->json);
		zbx_free(r);
	}

	zbx_vector_ptr_destroy(&pe->rows);
	zbx_free(pe);
}

/* the source of a row as the text of the row names it: the rows of a neighbor section are taken source by source (cdp, lldp, then mndp: by name), as the rules of one source each were; D136: `mndp` is */
/* a source of its own, not LLDP */
static const char	*topology_prow_source(const char *json)
{
	if (NULL != strstr(json, "\"source\":\"cdp\""))
		return "cdp";

	return NULL != strstr(json, "\"source\":\"mndp\"") ? "mndp" : "lldp";
}

/* the order of the rows of a rule: section (ports, neighbors, device: the order the snapshots of one host had by type), source, if_index, then the text of the row (byte order) */
static int	topology_prow_compare(const void *d1, const void *d2)
{
	const topology_prow_t	*r1 = *(const topology_prow_t * const *)d1, *r2 = *(const topology_prow_t * const *)d2;

	int			c;

	ZBX_RETURN_IF_NOT_EQUAL(r1->section, r2->section);

	if (0 != (c = strcmp(topology_prow_source(r1->json), topology_prow_source(r2->json))))
		return c;

	ZBX_RETURN_IF_NOT_EQUAL(r1->if_index, r2->if_index);

	return strcmp(r1->json, r2->json);
}

static void topology_model_snapshot_free(void *data)
{
	zbx_topology_model_snapshot_t	*snapshot = (zbx_topology_model_snapshot_t *)data;

	zbx_free(snapshot->rows_hash);
	zbx_vector_ptr_clear_ext(&snapshot->rows, (zbx_clean_func_t)zbx_jv_free);
	zbx_vector_ptr_destroy(&snapshot->rows);
	zbx_vector_uint64_destroy(&snapshot->row_sections);
	zbx_free(snapshot->item_name);
	zbx_free(snapshot);
}

/* 1 when the text is one JSON value. A row that is not makes the whole snapshot invalid, as it did when the rows were
 * read as one array. *object is 1 when the value is an object, then *jp spans it. */
static int	topology_model_row_is_json(const char *text, struct zbx_json_parse *jp, int *object)
{
	char	*array;
	int	ret;

	*object = 0;
	while (' ' == *text || '\t' == *text || '\r' == *text || '\n' == *text)
		text++;
	if ('{' == *text)
	{
		*object = SUCCEED == zbx_json_open(text, jp);
		return *object;
	}
	array = zbx_dsprintf(NULL, "[%s]", text);
	{
		struct zbx_json_parse	array_jp;

		ret = SUCCEED == zbx_json_open(array, &array_jp);
	}
	zbx_free(array);
	return ret;
}

/* The rows of a snapshot as PHP loadReporters reads them, each row by itself and into one tree that all stages read:
 * *valid = 0 when a row is no JSON (PHP skips such a snapshot: it still counts in snapshots_total, but it is no snapshot
 * of a reporter). A row that is no object or has an identity that cannot be normalized is skipped and counted
 * (rows_identity_invalid); the flag chassis_invalid of a row is counted (rows_chassis_invalid) and removed from the row. */
static int	topology_model_snapshot_parse_rows(zbx_topology_model_snapshot_t *snapshot,
		const zbx_vector_ptr_t *prows, zbx_topology_model_tick_f tick, void *tick_data, int *valid)
{
	*valid = 1;
	for (int k = 0; k < prows->values_num; k++)
	{
		const topology_prow_t	*prow = (const topology_prow_t *)prows->values[k];
		struct zbx_json_parse	row_jp;
		char			*raw, *normalized, *problem = NULL;
		zbx_jv_t		*row;
		size_t			len;
		int			object;

		if (1 != topology_model_tick(tick, tick_data))
			return FAIL;
		if (0 == topology_model_row_is_json(prow->json, &row_jp, &object))
		{
			*valid = 0;
			snapshot->rows_total = 0;
			return SUCCEED;
		}
		snapshot->rows_total++;
		if (0 == object)
		{
			snapshot->rows_identity_invalid++;
			continue;
		}
		len = (size_t)(row_jp.end - row_jp.start + 1);
		raw = (char *)zbx_malloc(NULL, len + 1);
		memcpy(raw, row_jp.start, len);
		raw[len] = '\0';
		normalized = zbx_topology_normalize_row_json(raw, &problem);
		zbx_free(raw);
		zbx_free(problem);
		if (NULL == normalized)
		{
			snapshot->rows_identity_invalid++;
			continue;
		}
		row = zbx_jv_parse(normalized);
		zbx_free(normalized);
		if (NULL == row || ZBX_JV_OBJ != zbx_jv_type(row))
		{
			zbx_jv_free(row);
			continue;
		}
		if (zbx_jv_has(row, "chassis_invalid"))
		{
			zbx_jv_del(row, "chassis_invalid");
			snapshot->rows_chassis_invalid++;
		}
		/* task 213: the observation row of the row travels in the row as "_row" (PHP IngestSelf::loadReporters does
		 * the same); the result of the run is stored next to it */
		zbx_jv_set(row, "_row", zbx_jv_int((zbx_int64_t)prow->id));
		zbx_vector_ptr_append(&snapshot->rows, row);
		zbx_vector_uint64_append(&snapshot->row_sections, (zbx_uint64_t)prow->section);
	}
	return SUCCEED;
}

static void topology_model_reporter_free(void *data)
{
	zbx_topology_model_reporter_t	*reporter = (zbx_topology_model_reporter_t *)data;

	zbx_free(reporter->unit);
	zbx_free(reporter->host);
	zbx_free(reporter->name);
	zbx_free(reporter->failed_step);
	zbx_vector_ptr_clear_ext(&reporter->snapshots, topology_model_snapshot_free);
	zbx_vector_ptr_destroy(&reporter->snapshots);
	zbx_free(reporter);
}

void zbx_topology_model_clear(zbx_topology_model_t *model)
{
	if (0 == model->initialized)
		return;

	zbx_vector_ptr_clear_ext(&model->reporters, topology_model_reporter_free);
	zbx_vector_ptr_destroy(&model->reporters);
	memset(model, 0, sizeof(*model));
}

/* the snapshots of the enabled items of the enabled hosts, grouped into reporters (PHP loadReporters) */
int zbx_topology_model_load(zbx_dbconn_t *db, zbx_topology_model_tick_f tick, void *tick_data,
		zbx_topology_model_t *model)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	int		ret = FAIL;

	memset(model, 0, sizeof(*model));
	zbx_vector_ptr_create(&model->reporters);
	model->initialized = 1;

	/* task 213 (variant H): the input is the header of every rule joined to its current rows that are not disabled, in ONE statement (one consistent read: a rule is never seen with a header and */
	/* without the rows of its value). The row types that the rule is known to give (model 6.2: from its stored rows, current or lost, and from the sources of the step) are read with the header, bit (1 << type) each. With "Links to neighbors" off a current neighbor row was taken by an override (D216), so the rule gives neighbors then too. The rows of a rule are     */
	/* sorted here (section, source, if_index, then the row text, byte order), whatever the collation of the database is.                                                                  */
	if (1 != topology_model_tick(tick, tick_data))
		goto out;
	result = zbx_dbconn_select(db, "select s.itemid,s.hostid,s.unit,"
			"((case when exists (select null from topology_prototype tp where tp.itemid=s.itemid and tp.discover=0)"
			" and (exists (select null from topo_lld_row x where x.itemid=s.itemid and x.section=1)"
			" or exists (select null from topo_lld_source q where q.itemid=s.itemid and q.source in ('ports')))"
			" then 2 else 0 end)"
			"+(case when exists (select null from topology_prototype tp where tp.itemid=s.itemid and tp.discover=0"
			" and (exists (select null from topo_lld_row x where x.itemid=s.itemid and x.section=2 and x.status=0)"
			" or (tp.neighbors<>0 and (exists (select null from topo_lld_row x where x.itemid=s.itemid and x.section=2)"
			" or exists (select null from topo_lld_source q where q.itemid=s.itemid and q.source in ('lldp','cdp','mndp'))))))"
			" then 4 else 0 end)"
			"+(case when exists (select null from topo_lld_row x where x.itemid=s.itemid and x.section=3)"
			" or exists (select null from topo_lld_source q where q.itemid=s.itemid and q.source in ('fdb'))"
			" then 8 else 0 end)"
			"+(case when exists (select null from topo_lld_row x where x.itemid=s.itemid and x.section=4)"
			" or exists (select null from topo_lld_source q where q.itemid=s.itemid and q.source in ('lag'))"
			" then 16 else 0 end)"
			"+(case when exists (select null from topology_prototype tp where tp.itemid=s.itemid and tp.discover=0)"
			" and (exists (select null from topo_lld_row x where x.itemid=s.itemid and x.section=5)"
			" or exists (select null from topo_lld_source q where q.itemid=s.itemid and q.source in ('device')))"
			" then 32 else 0 end)),"
			"s.clock,s.rows_hash,r.row_json,i.name,i.type,h.host,h.name,r.topo_lld_rowid,r.if_index,r.section"
			" from topo_lld_snapshot s join items i on i.itemid=s.itemid join hosts h on h.hostid=s.hostid"
			" left join topo_lld_row r on r.itemid=s.itemid and r.status=0 and r.disabled=0 and r.section<>6"
			" where i.status=0 and h.status=0 and exists (select null from topology_prototype tp"
			" where tp.itemid=i.itemid) order by s.hostid,s.unit,s.itemid,r.topo_lld_rowid");
	if (NULL == result)
		goto out;
	{
		zbx_topology_model_reporter_t	*reporter = NULL;
		zbx_uint64_t			last_hostid = 0;
		const char				*last_unit = NULL;
		zbx_vector_ptr_t		pending;	/* the joined rows grouped by rule: [header columns (11 strings), vector of row_t] */

		zbx_vector_ptr_create(&pending);

		while (NULL != (row = zbx_db_fetch(result)))
		{
			topology_pending_t	*cur = 0 < pending.values_num ? (topology_pending_t *)pending.values[pending.values_num - 1] : NULL;

			if (1 != topology_model_tick(tick, tick_data))
			{
				zbx_db_free_result(result);
				zbx_vector_ptr_clear_ext(&pending, topology_pending_free);
				zbx_vector_ptr_destroy(&pending);
				goto out;
			}

			if (NULL == cur || 0 != strcmp(cur->cols[0], row[0]))
			{
				cur = (topology_pending_t *)zbx_malloc(NULL, sizeof(*cur));
				memset(cur, 0, sizeof(*cur));
				for (int c = 0; c < 11; c++)
					cur->cols[c] = zbx_strdup(NULL, 6 == c ? "" : ZBX_NULL2EMPTY_STR(row[c]));
				zbx_vector_ptr_create(&cur->rows);
				zbx_vector_ptr_append(&pending, cur);
			}

			if (NULL != row[6] && SUCCEED != zbx_db_is_null(row[11]))
			{
				topology_prow_t	*r = (topology_prow_t *)zbx_malloc(NULL, sizeof(*r));

				r->json = zbx_strdup(NULL, row[6]);
				ZBX_STR2UINT64(r->id, row[11]);
				ZBX_STR2UINT64(r->if_index, row[12]);
				r->section = atoi(row[13]);
				zbx_vector_ptr_append(&cur->rows, r);
			}
		}
		zbx_db_free_result(result);
		result = NULL;

		for (int pi = 0; pi < pending.values_num; pi++)
		{
			topology_pending_t		*pe = (topology_pending_t *)pending.values[pi];
			char				**cols = pe->cols;
			zbx_uint64_t			hostid;
			const char			*unit = cols[2];
			zbx_topology_model_snapshot_t	*snapshot;
			int				state;
			size_t				rows_bytes;

			if (1 != (state = topology_model_tick(tick, tick_data)))
			{
				zbx_vector_ptr_clear_ext(&pending, topology_pending_free);
				zbx_vector_ptr_destroy(&pending);
				ret = FAIL;
				goto out;
			}
			int					valid;

			/* the rows of the rule in LLD's order; the bytes of the load are those of the rows as one JSON array */
			zbx_vector_ptr_sort(&pe->rows, topology_prow_compare);
			rows_bytes = 0 == pe->rows.values_num ? 2 : (size_t)pe->rows.values_num + 1;
			for (int k = 0; k < pe->rows.values_num; k++)
				rows_bytes += strlen(((const topology_prow_t *)pe->rows.values[k])->json);
			row = cols;

			ZBX_STR2UINT64(hostid, row[1]);
			snapshot = (zbx_topology_model_snapshot_t *)zbx_malloc(NULL, sizeof(*snapshot));
			memset(snapshot, 0, sizeof(*snapshot));
			ZBX_STR2UINT64(snapshot->itemid, row[0]);
			snapshot->sections = (unsigned int)atoi(row[3]);
			snapshot->clock = atoi(row[4]);
			snapshot->rows_hash = zbx_strdup(NULL, row[5]);
			snapshot->item_name = zbx_strdup(NULL, row[7]);
			snapshot->rule_type = atoi(row[8]);
			zbx_vector_ptr_create(&snapshot->rows);
			zbx_vector_uint64_create(&snapshot->row_sections);
			if (SUCCEED != topology_model_snapshot_parse_rows(snapshot, &pe->rows, tick, tick_data, &valid))
			{
				topology_model_snapshot_free(snapshot);
				zbx_vector_ptr_clear_ext(&pending, topology_pending_free);
				zbx_vector_ptr_destroy(&pending);
				goto out;
			}
			/* the texts of the rows are not needed any more: the snapshot holds the trees */
			for (int k = 0; k < pe->rows.values_num; k++)
				zbx_free(((topology_prow_t *)pe->rows.values[k])->json);
			model->load_snapshots++;
			model->load_snapshot_bytes += rows_bytes;
			model->load_snapshot_rows += snapshot->rows_total;
			if (0 == valid)
			{
				/* PHP: "SKIP: snapshot ... holds invalid JSON": counted, no snapshot of a reporter */
				topology_model_snapshot_free(snapshot);
				continue;
			}
			if (NULL == reporter || hostid != last_hostid || 0 != strcmp(unit, last_unit))
			{
				reporter = (zbx_topology_model_reporter_t *)zbx_malloc(NULL, sizeof(*reporter));
				memset(reporter, 0, sizeof(*reporter));
				reporter->hostid = hostid;
				reporter->unit = zbx_strdup(NULL, unit);
				reporter->host = zbx_strdup(NULL, row[9]);
				reporter->name = zbx_strdup(NULL, row[10]);
				zbx_vector_ptr_create(&reporter->snapshots);
				zbx_vector_ptr_append(&model->reporters, reporter);
				last_hostid = hostid;
				last_unit = reporter->unit;
			}
			zbx_vector_ptr_append(&reporter->snapshots, snapshot);
		}

		zbx_vector_ptr_clear_ext(&pending, topology_pending_free);
		zbx_vector_ptr_destroy(&pending);
	}
	ret = SUCCEED;
out:
	if (SUCCEED != ret)
		zbx_topology_model_clear(model);
	return ret;
}
