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

static void topology_model_snapshot_free(void *data)
{
	zbx_topology_model_snapshot_t	*snapshot = (zbx_topology_model_snapshot_t *)data;

	zbx_free(snapshot->rows_hash);
	zbx_free(snapshot->rows_json);
	zbx_vector_str_clear_ext(&snapshot->rows, zbx_str_free);
	zbx_vector_str_destroy(&snapshot->rows);
	zbx_free(snapshot->item_name);
	zbx_free(snapshot);
}

/* The rows of a snapshot as PHP loadReporters reads them: *valid = 0 when the JSON text is no array (PHP skips such a
 * snapshot: it still counts in snapshots_total, but it is no snapshot of a reporter). A row that is no object or has an
 * identity that cannot be normalized is skipped and counted (rows_identity_invalid); the flag chassis_invalid of a row is
 * counted (rows_chassis_invalid) and removed from the row. */
static int topology_model_snapshot_parse_rows(zbx_topology_model_snapshot_t *snapshot,
		zbx_topology_model_tick_f tick, void *tick_data, int *valid)
{
	struct zbx_json_parse	rows_jp;
	const char		*p = NULL;

	*valid = 1;
	zbx_vector_str_create(&snapshot->rows);
	if (SUCCEED != zbx_json_open(snapshot->rows_json, &rows_jp) ||
			(ZBX_JSON_TYPE_ARRAY != zbx_json_valuetype(rows_jp.start) &&
			ZBX_JSON_TYPE_OBJECT != zbx_json_valuetype(rows_jp.start)))
	{
		*valid = 0;
		return SUCCEED;
	}
	if (ZBX_JSON_TYPE_ARRAY != zbx_json_valuetype(rows_jp.start))
		return SUCCEED;

	while (NULL != (p = zbx_json_next(&rows_jp, p)))
	{
		struct zbx_json_parse	row_jp;
		char			*raw, *normalized, *problem = NULL;
		size_t			len;

		if (1 != topology_model_tick(tick, tick_data))
			return FAIL;
		snapshot->rows_total++;
		if (ZBX_JSON_TYPE_OBJECT != zbx_json_valuetype(p) || SUCCEED != zbx_json_brackets_open(p, &row_jp))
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
		if (NULL != strstr(normalized, "\"chassis_invalid\""))
		{
			zbx_jv_t	*row = zbx_jv_parse(normalized);

			if (NULL != row && zbx_jv_has(row, "chassis_invalid"))
			{
				zbx_jv_del(row, "chassis_invalid");
				zbx_free(normalized);
				normalized = zbx_jv_dump(row);
				snapshot->rows_chassis_invalid++;
			}
			zbx_jv_free(row);
		}
		zbx_vector_str_append(&snapshot->rows, normalized);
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

	if (1 != topology_model_tick(tick, tick_data))
		goto out;
	result = zbx_dbconn_select(db, "select count(*) from topo_lld_snapshot s join items i on i.itemid=s.itemid"
			" join hosts h on h.hostid=s.hostid where i.status=0 and h.status=0"
			" and "
			"coalesce(nullif(i.topology_type,0),(select tp.kind from topology_prototype tp where tp.itemid=i.itemid and tp.discover=0))<>s.topology_type");
	if (NULL == result)
		goto out;
	if (NULL != (row = zbx_db_fetch(result)))
		ZBX_STR2UINT64(model->load_type_mismatch, row[0]);
	zbx_db_free_result(result);

	if (1 != topology_model_tick(tick, tick_data))
		goto out;
	result = zbx_dbconn_select(db, "select s.itemid,s.hostid,s.unit,s.topology_type,s.clock,s.rows_hash,s.rows_json,i.name,i.type,"
			"h.host,h.name from topo_lld_snapshot s join items i on i.itemid=s.itemid"
			" join hosts h on h.hostid=s.hostid where i.status=0 and h.status=0"
			" and coalesce(nullif(i.topology_type,0),(select tp.kind from topology_prototype tp where tp.itemid=i.itemid and tp.discover=0))=s.topology_type order by s.hostid,s.unit,s.topology_type,s.itemid");
	if (NULL == result)
		goto out;
	{
		zbx_topology_model_reporter_t	*reporter = NULL;
		zbx_uint64_t			last_hostid = 0;
		const char				*last_unit = NULL;

		while (NULL != (row = zbx_db_fetch(result)))
		{
			zbx_uint64_t			hostid;
			const char			*unit = NULL != row[2] ? row[2] : "";
			zbx_topology_model_snapshot_t	*snapshot;
			int					state;

			if (1 != (state = topology_model_tick(tick, tick_data)))
			{
				zbx_db_free_result(result);
				ret = FAIL;
				goto out;
			}
			int					valid;

			ZBX_STR2UINT64(hostid, row[1]);
			snapshot = (zbx_topology_model_snapshot_t *)zbx_malloc(NULL, sizeof(*snapshot));
			memset(snapshot, 0, sizeof(*snapshot));
			ZBX_STR2UINT64(snapshot->itemid, row[0]);
			snapshot->topology_type = atoi(row[3]);
			snapshot->clock = atoi(row[4]);
			snapshot->rows_hash = zbx_strdup(NULL, row[5]);
			snapshot->rows_json = zbx_strdup(NULL, row[6]);
			snapshot->item_name = zbx_strdup(NULL, row[7]);
			snapshot->rule_type = atoi(row[8]);
			if (SUCCEED != topology_model_snapshot_parse_rows(snapshot, tick, tick_data, &valid))
			{
				topology_model_snapshot_free(snapshot);
				zbx_db_free_result(result);
				goto out;
			}
			model->load_snapshots++;
			model->load_snapshot_bytes += strlen(snapshot->rows_json);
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
	}
	zbx_db_free_result(result);
	ret = SUCCEED;
out:
	if (SUCCEED != ret)
		zbx_topology_model_clear(model);
	return ret;
}
