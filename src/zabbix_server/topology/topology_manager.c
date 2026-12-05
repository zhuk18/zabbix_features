/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software: you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**
** This program is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY;
** without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.
** See the GNU Affero General Public License for more details.
**
** You should have received a copy of the GNU Affero General Public License along with this program.
** If not, see <https://www.gnu.org/licenses/>.
**/

#include "zbxcommon.h"
#include "zbxcrypto.h"
#include "zbxdb.h"
#include "zbxdbhigh.h"
#include "zbxhash.h"
#include "zbxjson.h"
#include "zbxnum.h"
#include "zbxstr.h"
#include "zbxself.h"
#include "zbxthreads.h"
#include "zbxnix.h"
#include "zbxtimekeeper.h"
#include "topology_model.h"
#include "topology_self.h"

#include <stdlib.h>
#include <signal.h>

#define ZBX_TOPOLOGY_MANAGER_POLL	10
#define ZBX_TOPOLOGY_MANAGER_LOCK_TIMEOUT	120
#define ZBX_TOPOLOGY_MANAGER_MIN_INTERVAL	300

extern char	*CONFIG_HA_NODE_NAME;

static int	topology_manager_row_owned(zbx_dbconn_t *db, const char *owner)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	char		*owner_esc;
	int		ret = FAIL;

	owner_esc = zbx_dbconn_dyn_escape_string(db, owner);
	result = zbx_dbconn_select(db, "select owner from topo_run where id=1");
	zbx_free(owner_esc);

	if (NULL != result)
	{
		if (NULL != (row = zbx_db_fetch(result)) && 0 == strcmp(owner, row[0]))
			ret = SUCCEED;
		zbx_db_free_result(result);
	}

	return ret;
}

static int	topology_manager_write_owned(zbx_dbconn_t *db, const char *owner, const char *assignments)
{
	char	*owner_esc;
	int	ret;

	owner_esc = zbx_dbconn_dyn_escape_string(db, owner);
	ret = zbx_dbconn_execute(db, "update topo_run set %s where id=1 and owner='%s'", assignments, owner_esc);
	zbx_free(owner_esc);

	if (ZBX_DB_OK > ret || SUCCEED != topology_manager_row_owned(db, owner))
	{
		zabbix_log(LOG_LEVEL_WARNING, "topology manager lost the run lock; stopping without further writes");
		return FAIL;
	}

	return SUCCEED;
}

static int	topology_manager_tick(zbx_dbconn_t *db, const char *owner, int *last_heartbeat)
{
	char	assignments[128];
	int	now = (int)time(NULL);

	if (0 == ZBX_IS_RUNNING())
		return 0;

	if (now - *last_heartbeat >= ZBX_TOPOLOGY_MANAGER_POLL)
	{
		zbx_snprintf(assignments, sizeof(assignments), "heartbeat=%d", now);

		if (SUCCEED != topology_manager_write_owned(db, owner, assignments))
			return -1;

		*last_heartbeat = now;
	}

	return 1;
}

typedef struct
{
	zbx_dbconn_t	*db;
	const char	*owner;
	int		*last_heartbeat;
}	topology_manager_model_tick_t;

static int topology_manager_model_tick(void *data)
{
	topology_manager_model_tick_t	*tick = (topology_manager_model_tick_t *)data;

	return topology_manager_tick(tick->db, tick->owner, tick->last_heartbeat);
}

static char	*topology_manager_reporter_mark(zbx_dbconn_t *coord_db, const char *owner,
		const zbx_topology_model_t *model, zbx_uint64_t hostid, const char *host, const char *stage)
{
	zbx_json_t	json;
	char		*sql_esc, *mark;

	zbx_json_init(&json, ZBX_JSON_STAT_BUF_LEN);
	zbx_json_addstring(&json, "stage", stage, ZBX_JSON_TYPE_STRING);
	zbx_json_adduint64(&json, "hostid", hostid);
	zbx_json_addstring(&json, "host", host, ZBX_JSON_TYPE_STRING);
	zbx_json_addarray(&json, "snapshots");

	for (int i = 0; i < model->reporters.values_num; i++)
	{
		const zbx_topology_model_reporter_t	*reporter =
				(const zbx_topology_model_reporter_t *)model->reporters.values[i];

		if (hostid != reporter->hostid)
			continue;

		for (int j = 0; j < reporter->snapshots.values_num; j++)
		{
			const zbx_topology_model_snapshot_t	*snapshot =
					(const zbx_topology_model_snapshot_t *)reporter->snapshots.values[j];
			char						itemid[ZBX_MAX_UINT64_LEN];

			zbx_snprintf(itemid, sizeof(itemid), ZBX_FS_UI64, snapshot->itemid);
			zbx_json_addobject(&json, NULL);
			zbx_json_adduint64(&json, "itemid", snapshot->itemid);
			zbx_json_addstring(&json, "name", snapshot->item_name, ZBX_JSON_TYPE_STRING);
			zbx_json_addstring(&json, "snapshot_key", itemid, ZBX_JSON_TYPE_STRING);
			zbx_json_addstring(&json, "rows_hash", snapshot->rows_hash, ZBX_JSON_TYPE_STRING);
			zbx_json_close(&json);
		}
	}
	zbx_json_close(&json);
	zbx_json_close(&json);
	mark = zbx_strdup(NULL, json.buffer);
	zbx_json_free(&json);

	sql_esc = zbx_dbconn_dyn_escape_string(coord_db, mark);
	if (ZBX_DB_OK > zbx_dbconn_execute(coord_db, "update topo_run set crash_mark='%s',heartbeat=%d"
			" where id=1 and owner='%s'", sql_esc, (int)time(NULL), owner) ||
			SUCCEED != topology_manager_row_owned(coord_db, owner))
	{
		zbx_free(sql_esc);
		zbx_free(mark);
		zabbix_log(LOG_LEVEL_WARNING, "topology manager lost the run lock; stopping without further writes");
		return NULL;
	}
	zabbix_log(LOG_LEVEL_DEBUG, "topology manager reporter step: hostid:" ZBX_FS_UI64 " host:%s stage:%s mark:%s",
			hostid, host, stage, mark);
	zbx_free(sql_esc);

	return mark;
}

static int	topology_manager_global_mark(zbx_dbconn_t *coord_db, const char *owner, const char *step)
{
	zbx_json_t	json;
	char		*escaped;
	int		ret;

	zbx_json_init(&json, 128);
	zbx_json_addstring(&json, "step", step, ZBX_JSON_TYPE_STRING);
	zbx_json_close(&json);
	escaped = zbx_dbconn_dyn_escape_string(coord_db, json.buffer);
	zbx_json_free(&json);
	ret = zbx_dbconn_execute(coord_db, "update topo_run set crash_mark='%s',heartbeat=%d"
			" where id=1 and owner='%s'", escaped, (int)time(NULL), owner);
	zbx_free(escaped);

	if (ZBX_DB_OK > ret || SUCCEED != topology_manager_row_owned(coord_db, owner))
	{
		zabbix_log(LOG_LEVEL_WARNING, "topology manager lost the run lock; stopping without further writes");
		return FAIL;
	}

	return SUCCEED;
}

static int	topology_manager_detect_crash(zbx_dbconn_t *db, const char *local_node, zbx_uint64_t server_start)
{
	zbx_db_result_t	result, current;
	zbx_db_row_t	row, current_row;
	zbx_jsonobj_t	mark_obj;
	zbx_jsonobj_t	*stage_obj, *host_obj, *step_obj, *snapshots_obj, *snapshot_obj, *id_obj, *hash_obj;
	zbx_json_t	wrapper;
	char		old_node[80], owner_esc[190], error_text[512];
	char		old_token[80];
	char		*escaped_mark, *escaped_error, *old_mark;
	long long	owner_pid = 0, owner_start = 0;
	int		old = 0, remote_old = 0, heartbeat = 0, now = (int)time(NULL), ret;

	result = zbx_dbconn_select(db, "select status,owner,heartbeat,crash_mark from topo_run where id=1");
	if (NULL == result)
		return FAIL;
	if (NULL == (row = zbx_db_fetch(result)))
	{
		zbx_db_free_result(result);
		return FAIL;
	}
	if (0 != strcmp(row[0], "running"))
	{
		zbx_db_free_result(result);
		return SUCCEED;
	}
	zbx_strlcpy(owner_esc, row[1], sizeof(owner_esc));
	heartbeat = atoi(row[2]);
	old_mark = NULL != row[3] ? zbx_strdup(NULL, row[3]) : zbx_strdup(NULL, "");
	zbx_db_free_result(result);
	result = NULL;
	if (4 == sscanf(owner_esc, "%79[^:]:%79[^:]:%lld:%lld", old_token, old_node, &owner_pid, &owner_start))
	{
		if (0 == strcmp(local_node, old_node))
			old = owner_start < (long long)server_start;
		else
			remote_old = 1;
	}
	else
		remote_old = 1;
	if (remote_old && heartbeat < now - ZBX_TOPOLOGY_MANAGER_LOCK_TIMEOUT)
		old = 1;
	if (0 == old)
	{
		zbx_free(old_mark);
		return SUCCEED;
	}

	zbx_json_init(&wrapper, ZBX_JSON_STAT_BUF_LEN);
	if ('\0' != *old_mark && SUCCEED == zbx_jsonobj_open(old_mark, &mark_obj))
	{
		stage_obj = zbx_jsonobj_get_value(&mark_obj, "stage");
		host_obj = zbx_jsonobj_get_value(&mark_obj, "host");
		step_obj = zbx_jsonobj_get_value(&mark_obj, "step");
		snapshots_obj = zbx_jsonobj_get_value(&mark_obj, "snapshots");
		if (NULL != stage_obj && ZBX_JSON_TYPE_STRING == stage_obj->type && NULL != host_obj &&
				ZBX_JSON_TYPE_STRING == host_obj->type)
			zbx_snprintf(error_text, sizeof(error_text), "The run stopped in or after reporter %s, %s",
					host_obj->data.string, stage_obj->data.string);
		else if (NULL != step_obj && ZBX_JSON_TYPE_STRING == step_obj->type)
			zbx_snprintf(error_text, sizeof(error_text), "The run stopped in or after step %s", step_obj->data.string);
		else
			zbx_strlcpy(error_text, "The run stopped before its first step", sizeof(error_text));

		zbx_json_addraw(&wrapper, "mark", old_mark);
		zbx_json_addarray(&wrapper, "snapshot_states");
		if (NULL != snapshots_obj && ZBX_JSON_TYPE_ARRAY == snapshots_obj->type)
		{
			for (int i = 0; i < snapshots_obj->data.array.values_num; i++)
			{
				const char *state = "unavailable";
				snapshot_obj = snapshots_obj->data.array.values[i];
				id_obj = zbx_jsonobj_get_value(snapshot_obj, "itemid");
				hash_obj = zbx_jsonobj_get_value(snapshot_obj, "rows_hash");
				if (NULL != id_obj && ZBX_JSON_TYPE_NUMBER == id_obj->type)
				{
					result = zbx_dbconn_select(db, "select rows_hash from topo_lld_snapshot where itemid=%.0f",
							id_obj->data.number);
					if (NULL != result)
					{
						if (NULL != (current_row = zbx_db_fetch(result)))
							state = NULL != hash_obj && ZBX_JSON_TYPE_STRING == hash_obj->type &&
								0 == strcmp(hash_obj->data.string, current_row[0]) ? "unchanged" : "changed";
						zbx_db_free_result(result);
					}
					zbx_json_addobject(&wrapper, NULL);
					zbx_json_adduint64(&wrapper, "itemid", (zbx_uint64_t)id_obj->data.number);
					zbx_json_addstring(&wrapper, "state", state, ZBX_JSON_TYPE_STRING);
					zbx_json_close(&wrapper);
				}
			}
		}
		zbx_json_close(&wrapper);
		zbx_jsonobj_clear(&mark_obj);
	}
	else
	{
		zbx_json_addraw(&wrapper, "mark", "null");
		zbx_json_addarray(&wrapper, "snapshot_states");
		zbx_json_close(&wrapper);
		zbx_strlcpy(error_text, "The run stopped before its first step", sizeof(error_text));
	}

	/* Keep only the conditional UPDATE's owner as the ownership check; a fresh remote heartbeat wins. */
	if (remote_old)
		current = zbx_dbconn_select(db, "select heartbeat from topo_run where id=1 and status='running' and owner='%s'"
				" and heartbeat<%d", owner_esc, now - ZBX_TOPOLOGY_MANAGER_LOCK_TIMEOUT);
	else
		current = zbx_dbconn_select(db, "select heartbeat from topo_run where id=1 and status='running' and owner='%s'",
				owner_esc);
	if (NULL == current || NULL == (current_row = zbx_db_fetch(current)))
	{
		if (NULL != current)
			zbx_db_free_result(current);
		zbx_json_free(&wrapper);
		zbx_free(old_mark);
		return SUCCEED;
	}
	zbx_db_free_result(current);

	escaped_mark = zbx_dbconn_dyn_escape_string(db, wrapper.buffer);
	escaped_error = zbx_dbconn_dyn_escape_string(db, error_text);
	if (remote_old)
		ret = zbx_dbconn_execute(db,
				"update topo_run set status='error',error='%s',automatic_runs_stopped=1,requested_at=0,"
				"requested_by='',requested_reason='',crash_mark='%s',owner='',heartbeat=0,finished_at=%d"
				" where id=1 and status='running' and owner='%s' and heartbeat<%d",
				escaped_error, escaped_mark, now, owner_esc, now - ZBX_TOPOLOGY_MANAGER_LOCK_TIMEOUT);
	else
		ret = zbx_dbconn_execute(db,
				"update topo_run set status='error',error='%s',automatic_runs_stopped=1,requested_at=0,"
				"requested_by='',requested_reason='',crash_mark='%s',owner='',heartbeat=0,finished_at=%d"
				" where id=1 and status='running' and owner='%s'",
				escaped_error, escaped_mark, now, owner_esc);
	if (ZBX_DB_OK < ret)
	{
		zabbix_log(LOG_LEVEL_WARNING, "topology manager detected a crashed run: %s; mark:%s",
				error_text, wrapper.buffer);
	}
	else
		zabbix_log(LOG_LEVEL_WARNING, "topology manager could not record a crashed run");
	zbx_free(escaped_mark);
	zbx_free(escaped_error);
	zbx_json_free(&wrapper);
	zbx_free(old_mark);
	return SUCCEED;
}

static int	topology_manager_take_request(zbx_dbconn_t *db, const char *owner, int *request_at,
		char **request_reason, char **request_by)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	char		*reason_esc, *by_esc, *owner_esc;
	int		now = (int)time(NULL), ret = FAIL;

	result = zbx_dbconn_select(db, "select requested_at,requested_reason,requested_by,finished_at"
			",automatic_runs_stopped,owner,heartbeat from topo_run where id=1");
	if (NULL == result)
		return FAIL;
	if (NULL == (row = zbx_db_fetch(result)))
	{
		zbx_db_free_result(result);
		return FAIL;
	}
	*request_at = atoi(row[0]);
	zbx_free(*request_reason);
	zbx_free(*request_by);
	*request_reason = zbx_strdup(NULL, row[1]);
	*request_by = zbx_strdup(NULL, row[2]);
	if (0 == *request_at || (0 != atoi(row[4]) && 0 != strcmp(row[1], "user")) ||
			(0 == strcmp(row[1], "data") && 0 < atoi(row[3]) && now - atoi(row[3]) < ZBX_TOPOLOGY_MANAGER_MIN_INTERVAL) ||
			(0 != strcmp(row[5], "") && atoi(row[6]) >= now - ZBX_TOPOLOGY_MANAGER_LOCK_TIMEOUT))
	{
		zbx_db_free_result(result);
		return SUCCEED;
	}
	zbx_db_free_result(result);

	reason_esc = zbx_dbconn_dyn_escape_string(db, *request_reason);
	by_esc = zbx_dbconn_dyn_escape_string(db, *request_by);
	owner_esc = zbx_dbconn_dyn_escape_string(db, owner);
	ret = zbx_dbconn_execute(db,
			"update topo_run set owner='%s',heartbeat=%d,status='running',started_at=%d,finished_at=0,"
			"started_by=if(requested_reason='user',requested_by,'Zabbix server'),started_reason=requested_reason,"
			"run_id=left('%s',32),error=null,summary=null,crash_mark=null,"
			"requested_at=0,requested_by='',requested_reason='' where id=1 and requested_at=%d"
			" and requested_reason='%s' and requested_by='%s' and (owner='' or heartbeat<%d)"
			" and (automatic_runs_stopped=0 or requested_reason='user')"
			" and (requested_reason<>'data' or finished_at=0 or finished_at<=%d)",
			owner_esc, now, now, owner, *request_at, reason_esc, by_esc, now - ZBX_TOPOLOGY_MANAGER_LOCK_TIMEOUT,
			now - ZBX_TOPOLOGY_MANAGER_MIN_INTERVAL);
	zbx_free(reason_esc);
	zbx_free(by_esc);
	zbx_free(owner_esc);

	if (ZBX_DB_OK > ret)
		return FAIL;

	return SUCCEED == topology_manager_row_owned(db, owner) ? 2 : 1;
}

static int	topology_manager_restore_request(zbx_dbconn_t *db, const char *owner, int request_at,
		const char *reason, const char *by)
{
	char	*reason_esc, *by_esc, *owner_esc;
	int	ret;

	reason_esc = zbx_dbconn_dyn_escape_string(db, reason);
	by_esc = zbx_dbconn_dyn_escape_string(db, by);
	owner_esc = zbx_dbconn_dyn_escape_string(db, owner);
	ret = zbx_dbconn_execute(db,
			"update topo_run set requested_at=if(requested_at=0 or"
			" (case '%s' when 'user' then 3 when 'timer' then 2 when 'data' then 1 else 0 end) >"
			" (case requested_reason when 'user' then 3 when 'timer' then 2 when 'data' then 1 else 0 end),"
			" if(requested_at=0,%d,least(requested_at,%d)),requested_at),"
			"requested_by=if(requested_at=0 or (case '%s' when 'user' then 3 when 'timer' then 2 when 'data' then 1 else 0 end) >"
			" (case requested_reason when 'user' then 3 when 'timer' then 2 when 'data' then 1 else 0 end), '%s',requested_by),"
			"requested_reason=if(requested_at=0 or (case '%s' when 'user' then 3 when 'timer' then 2 when 'data' then 1 else 0 end) >"
			" (case requested_reason when 'user' then 3 when 'timer' then 2 when 'data' then 1 else 0 end), '%s',requested_reason),"
			"status='interrupted',finished_at=%d,error='The run was stopped by a stop of the server',"
			"owner='',heartbeat=0,crash_mark=null where id=1 and owner='%s'",
			reason_esc, request_at, request_at, reason_esc, by_esc, reason_esc, reason_esc,
			(int)time(NULL), owner_esc);
	zbx_free(reason_esc);
	zbx_free(by_esc);
	zbx_free(owner_esc);

	if (ZBX_DB_OK >= ret)
	{
		zabbix_log(LOG_LEVEL_WARNING, "topology manager lost the run lock while restoring the interrupted request");
		return FAIL;
	}

	return SUCCEED;
}

static int	topology_manager_finish(zbx_dbconn_t *db, const char *owner, const char *reason, const char *status,
		const zbx_topology_model_t *model)
{
	char	*owner_esc, *status_esc, *error_esc = NULL, *summary_esc;
	int	ret;
	zbx_json_t summary;
	const char	*error = 0 == strcmp(status, "error") ? "The topology manager stub could not read a reporter snapshot" : "";

	owner_esc = zbx_dbconn_dyn_escape_string(db, owner);
	status_esc = zbx_dbconn_dyn_escape_string(db, status);
	error_esc = zbx_dbconn_dyn_escape_string(db, error);
	zbx_json_init(&summary, ZBX_JSON_STAT_BUF_LEN);
	zbx_json_addstring(&summary, "executor", "c-pass-a", ZBX_JSON_TYPE_STRING);
	zbx_json_addobject(&summary, "reporters_failed");
	zbx_json_addarray(&summary, "list");
	int failed_count = 0;
	if (NULL != model)
	{
		for (int i = 0; i < model->reporters.values_num; i++)
		{
			const zbx_topology_model_reporter_t *reporter =
					(const zbx_topology_model_reporter_t *)model->reporters.values[i];
			if (0 == reporter->failed)
				continue;
			failed_count++;
			zbx_json_addobject(&summary, NULL);
			zbx_json_adduint64(&summary, "hostid", reporter->hostid);
			zbx_json_addstring(&summary, "host", reporter->name, ZBX_JSON_TYPE_STRING);
			zbx_json_addstring(&summary, "step", ZBX_NULL2EMPTY_STR(reporter->failed_step), ZBX_JSON_TYPE_STRING);
			zbx_json_close(&summary);
		}
	}
	zbx_json_close(&summary);
	zbx_json_adduint64(&summary, "count", (zbx_uint64_t)failed_count);
	zbx_json_close(&summary);
	zbx_json_close(&summary);
	summary_esc = zbx_dbconn_dyn_escape_string(db, summary.buffer);
	zbx_json_free(&summary);
	ret = zbx_dbconn_execute(db, "update topo_run set status='%s',finished_at=%d,error='%s',summary='%s',"
			"crash_mark=null,heartbeat=0,owner='',automatic_runs_stopped=if('%s'='user',0,automatic_runs_stopped)"
			" where id=1 and owner='%s'", status_esc, (int)time(NULL), error_esc, summary_esc, reason, owner_esc);
	zbx_free(owner_esc);
	zbx_free(status_esc);
	zbx_free(error_esc);
	zbx_free(summary_esc);

	if (ZBX_DB_OK >= ret)
	{
		zabbix_log(LOG_LEVEL_WARNING, "topology manager lost the run lock while finishing");
		return FAIL;
	}

	return SUCCEED;
}

static int	topology_manager_debug_crash(const char *point)
{
#if defined(ZBX_TOPOLOGY_MANAGER_DEBUG)
	const char	*failpoint = getenv("ZBX_TOPOLOGY_FAILPOINT");
	if (NULL != failpoint && 0 == strcmp(failpoint, point))
	{
		zabbix_log(LOG_LEVEL_WARNING, "topology manager debug failpoint reached: %s", point);
		abort();
	}
#else
	ZBX_UNUSED(point);
#endif
	return SUCCEED;
}

static int	topology_manager_step(zbx_dbconn_t *work_db, zbx_dbconn_t *coord_db, const char *owner,
		zbx_topology_model_t *model, zbx_uint64_t hostid, const char *host, const char *stage,
		const char *operation, int *last_heartbeat)
{
	char		*mark, failpoint[128];
	int		tick;
	zbx_topology_model_reporter_t *host_reporter = NULL;
	for (int i = 0; i < model->reporters.values_num; i++)
	{
		zbx_topology_model_reporter_t *reporter =
				(zbx_topology_model_reporter_t *)model->reporters.values[i];
		if (hostid == reporter->hostid)
		{
			host_reporter = reporter;
			break;
		}
	}
	if (NULL == host_reporter || 0 != host_reporter->failed)
		return SUCCEED;

	tick = topology_manager_tick(coord_db, owner, last_heartbeat);
	if (0 == tick)
		return 0;
	if (FAIL == tick)
		return FAIL;
	mark = topology_manager_reporter_mark(coord_db, owner, model, hostid, host, stage);
	if (NULL == mark)
		return FAIL;

#if defined(ZBX_TOPOLOGY_MANAGER_DEBUG)
	{
		const char *failpoint = getenv("ZBX_TOPOLOGY_FAILPOINT");
		int seconds = NULL != failpoint && 0 == strncmp(failpoint, "sleep:", 6) ? atoi(failpoint + 6) : 0;
		while (0 < seconds--)
		{
			if (0 == ZBX_IS_RUNNING())
			{
				zbx_free(mark);
				return 0;
			}
			zbx_sleep(1);
			tick = topology_manager_tick(coord_db, owner, last_heartbeat);
			if (0 == tick || FAIL == tick)
			{
				zbx_free(mark);
				return tick;
			}
		}
	}
#endif
	if (0 == ZBX_IS_RUNNING())
	{
		zbx_free(mark);
		return 0;
	}
	zbx_free(mark);

	if (0 == strcmp(operation, "self") || 0 == strcmp(operation, "ports"))
	{
		int		ret = FAIL;

		if (ZBX_DB_OK != zbx_dbconn_begin(work_db))
			return FAIL;
		for (int i = 0; i < model->reporters.values_num; i++)
		{
			zbx_topology_model_reporter_t	*reporter =
					(zbx_topology_model_reporter_t *)model->reporters.values[i];
			topology_manager_model_tick_t self_tick;

			if (hostid != reporter->hostid)
				continue;
			if (0 == ZBX_IS_RUNNING())
			{
				zbx_dbconn_rollback(work_db);
				return 0;
			}
			tick = topology_manager_tick(coord_db, owner, last_heartbeat);
			if (1 != tick)
			{
				zbx_dbconn_rollback(work_db);
				return tick;
			}
			self_tick.db = coord_db;
			self_tick.owner = owner;
			self_tick.last_heartbeat = last_heartbeat;
			ret = 0 == strcmp(operation, "self") ? zbx_topology_self_identity(work_db, model, reporter,
					topology_manager_model_tick, &self_tick) : zbx_topology_self_ports(work_db, model, reporter,
					topology_manager_model_tick, &self_tick);
			if (SUCCEED != ret)
			{
				topology_manager_model_tick_t reload_tick;
				zbx_dbconn_rollback(work_db);
				if (1 == ret || 0 == ZBX_IS_RUNNING())
					return 0;
				if (SUCCEED != topology_manager_row_owned(coord_db, owner))
					return FAIL;
				zabbix_log(LOG_LEVEL_WARNING, "topology manager reporter step failed: hostid:" ZBX_FS_UI64 " step:%s",
						hostid, operation);
				/* The DB transaction rolled back; reload so no uncommitted nodes or keys remain in the cache. */
				reload_tick.db = coord_db;
				reload_tick.owner = owner;
				reload_tick.last_heartbeat = last_heartbeat;
				zbx_topology_model_clear(model);
				if (SUCCEED != zbx_topology_model_load(work_db, topology_manager_model_tick, &reload_tick, model))
					return FAIL;
				for (int j = 0; j < model->reporters.values_num; j++)
				{
					zbx_topology_model_reporter_t *failed =
							(zbx_topology_model_reporter_t *)model->reporters.values[j];
					if (hostid == failed->hostid)
					{
						failed->failed = 1;
						failed->failed_step = zbx_strdup(NULL, operation);
					}
				}
				return SUCCEED;
			}
		}
		if (0 == ZBX_IS_RUNNING())
		{
			zbx_dbconn_rollback(work_db);
			return 0;
		}
		tick = topology_manager_tick(coord_db, owner, last_heartbeat);
		if (1 != tick)
		{
			zbx_dbconn_rollback(work_db);
			return tick;
		}
		if (0 == strcmp(operation, "ports"))
		{
			zbx_snprintf(failpoint, sizeof(failpoint), "reporter:" ZBX_FS_UI64 ":passA", hostid);
			(void)topology_manager_debug_crash(failpoint);
		}
		while (ZBX_DB_DOWN == (ret = zbx_dbconn_commit(work_db)))
			;
		if (ZBX_DB_OK != ret)
		{
			zbx_dbconn_rollback(work_db);
			return FAIL;
		}
	}

	for (int i = 0; i < model->reporters.values_num; i++)
	{
		const zbx_topology_model_reporter_t	*reporter =
				(const zbx_topology_model_reporter_t *)model->reporters.values[i];

		if (reporter->hostid != hostid)
			continue;
		for (int j = 0; j < reporter->snapshots.values_num; j++)
		{
			if (0 == ZBX_IS_RUNNING())
				return 0;
			tick = topology_manager_tick(coord_db, owner, last_heartbeat);
			if (0 == tick || FAIL == tick)
				return tick;
			/* Pass A consumes snapshots from this model. Pass B remains a read-only stub. */
		}
	}
	if (0 == ZBX_IS_RUNNING())
		return 0;
	(void)topology_manager_debug_crash("between_reporter_steps");

	return SUCCEED;
}

static int	topology_manager_run(zbx_dbconn_t *work_db, zbx_dbconn_t *coord_db, const char *owner,
		int request_at, const char *reason, const char *requested_by)
{
	zbx_db_result_t	result;
	zbx_vector_uint64_t	hostids;
	zbx_vector_str_t	hosts;
	zbx_topology_model_t	model;
	topology_manager_model_tick_t	model_tick;
	int		last_heartbeat = (int)time(NULL), status = SUCCEED;
	int		model_loaded = 0;

	ZBX_UNUSED(request_at);
	ZBX_UNUSED(requested_by);
	zbx_vector_uint64_create(&hostids);
	zbx_vector_str_create(&hosts);
	model_tick.db = coord_db;
	model_tick.owner = owner;
	model_tick.last_heartbeat = &last_heartbeat;
	if (SUCCEED == status)
	{
		int	load_status = zbx_topology_model_load(work_db, topology_manager_model_tick, &model_tick, &model);
		if (SUCCEED != load_status)
			status = FAIL;
		else
			model_loaded = 1;
	}

	if (SUCCEED == status)
	{
		zbx_uint64_t	last_hostid = 0;
		int		first = 1;

		for (int i = 0; i < model.reporters.values_num; i++)
		{
			const zbx_topology_model_reporter_t	*reporter =
					(const zbx_topology_model_reporter_t *)model.reporters.values[i];

			if (0 == first && reporter->hostid == last_hostid)
				continue;
			zbx_vector_uint64_append(&hostids, reporter->hostid);
			zbx_vector_str_append(&hosts, zbx_strdup(NULL, reporter->name));
			last_hostid = reporter->hostid;
			first = 0;
		}
	}

	for (int i = 0; SUCCEED == status && i < hostids.values_num; i++)
	{
		status = topology_manager_step(work_db, coord_db, owner, &model, hostids.values[i], hosts.values[i],
				"passA", "self", &last_heartbeat);
	}
	for (int i = 0; SUCCEED == status && i < hostids.values_num; i++)
	{
		status = topology_manager_step(work_db, coord_db, owner, &model, hostids.values[i], hosts.values[i],
				"passA", "ports", &last_heartbeat);
	}
	for (int i = 0; SUCCEED == status && i < hostids.values_num; i++)
	{
		status = topology_manager_step(work_db, coord_db, owner, &model, hostids.values[i], hosts.values[i],
				"passB", "read", &last_heartbeat);
	}

	if (SUCCEED == status && 1 != topology_manager_tick(coord_db, owner, &last_heartbeat))
		status = FAIL;
	if (SUCCEED == status && SUCCEED != topology_manager_global_mark(coord_db, owner, "resolve"))
		status = FAIL;
	if (SUCCEED == status)
	{
		(void)topology_manager_debug_crash("global:resolve");
		result = zbx_dbconn_select(work_db, "select count(*) from topo_lld_snapshot");
		if (NULL == result)
			status = FAIL;
		else
			zbx_db_free_result(result);
	}
	if (SUCCEED == status && 1 != topology_manager_tick(coord_db, owner, &last_heartbeat))
		status = FAIL;
	if (SUCCEED == status && SUCCEED != topology_manager_global_mark(coord_db, owner, "finish"))
		status = FAIL;
	if (SUCCEED == status)
	{
		(void)topology_manager_debug_crash("global:finish");
		(void)topology_manager_debug_crash("after_last_step");
	}

	zbx_vector_uint64_destroy(&hostids);
	zbx_vector_str_clear_ext(&hosts, zbx_str_free);
	zbx_vector_str_destroy(&hosts);

	if (0 == ZBX_IS_RUNNING())
	{
		int restore_status = topology_manager_restore_request(coord_db, owner, request_at, reason, requested_by);
		if (0 != model_loaded)
			zbx_topology_model_clear(&model);
		if (SUCCEED != restore_status)
			return FAIL;
		return 0;
	}

	if (FAIL == status)
	{
		if (SUCCEED == topology_manager_row_owned(coord_db, owner))
			(void)topology_manager_finish(coord_db, owner, reason, "error", model_loaded ? &model : NULL);
		if (0 != model_loaded)
			zbx_topology_model_clear(&model);
		return FAIL;
	}
	status = topology_manager_finish(coord_db, owner, reason, "done", model_loaded ? &model : NULL);
	if (0 != model_loaded)
		zbx_topology_model_clear(&model);
	return status;
}

ZBX_THREAD_ENTRY(zbx_topology_manager_thread, args)
{
	zbx_thread_args_t	*thread_args = (zbx_thread_args_t *)args;
	zbx_dbconn_t		*work_db, *coord_db;
	char				owner[190];
	zbx_uint64_t		server_start = (zbx_uint64_t)(zbx_time() * 1000);
	int				last_poll = 0;
	int				server_pid;
	char				*node_id = zbx_strdup(NULL, "standalone");
	zbx_db_result_t		result;
	zbx_db_row_t		row;

	zbx_setproctitle("%s #%d starting", get_process_type_string(thread_args->info.process_type),
			thread_args->info.process_num);
	zbx_update_selfmon_counter(&thread_args->info, ZBX_PROCESS_STATE_IDLE);
#if defined(_WINDOWS)
	server_pid = (int)getpid();
#else
	server_pid = (int)getppid();
#endif
	zabbix_log(LOG_LEVEL_INFORMATION, "topology manager started");
	work_db = zbx_dbconn_create();
	coord_db = zbx_dbconn_create();
	if (ZBX_DB_OK != zbx_dbconn_open(work_db) || ZBX_DB_OK != zbx_dbconn_open(coord_db))
	{
		zabbix_log(LOG_LEVEL_WARNING, "cannot open database connections for topology manager");
		goto out;
	}
	zbx_setproctitle("%s #%d [polling]", get_process_type_string(thread_args->info.process_type),
			thread_args->info.process_num);

	if (NULL != CONFIG_HA_NODE_NAME && '\0' != *CONFIG_HA_NODE_NAME)
	{
		char *name_esc = zbx_dbconn_dyn_escape_string(work_db, CONFIG_HA_NODE_NAME);
		result = zbx_dbconn_select(work_db, "select ha_nodeid from ha_node where name='%s'", name_esc);
		zbx_free(name_esc);
		if (NULL != result)
		{
			if (NULL != (row = zbx_db_fetch(result)))
			{
				zbx_free(node_id);
				node_id = zbx_strdup(NULL, row[0]);
			}
			zbx_db_free_result(result);
		}
	}

	/* A stale owner on this node belongs to an earlier server start. */
	(void)topology_manager_detect_crash(coord_db, node_id, server_start);

	while (ZBX_IS_RUNNING())
	{
		int now = (int)time(NULL);

		if (now - last_poll >= ZBX_TOPOLOGY_MANAGER_POLL)
		{
			last_poll = now;
			if (ZBX_DB_OK > zbx_dbconn_execute(coord_db,
					"update topo_run set executor_seen_at=%d where id=1", now))
			{
				zabbix_log(LOG_LEVEL_WARNING, "cannot update topology manager executor_seen_at");
				zbx_sleep(1);
				continue;
			}
			{
				char		cuid[64], reason[24] = "", requested_by[101] = "";
				int		request_at = 0, take;
				char		*reason_ptr = NULL, *by_ptr = NULL;
				zbx_new_cuid(cuid);
				/* Owner: <random-CUID>:<HA-node-id-or-standalone>:<server-PID>:<server-start-ms>. */
				zbx_snprintf(owner, sizeof(owner), "%s:%s:%d:" ZBX_FS_UI64, cuid, node_id, server_pid, server_start);
				take = topology_manager_take_request(coord_db, owner, &request_at, &reason_ptr, &by_ptr);
				if (2 == take)
				{
					zbx_update_selfmon_counter(&thread_args->info, ZBX_PROCESS_STATE_BUSY);
					zbx_setproctitle("%s #%d [running]", get_process_type_string(thread_args->info.process_type),
							thread_args->info.process_num);
					zbx_strlcpy(reason, ZBX_NULL2EMPTY_STR(reason_ptr), sizeof(reason));
					zbx_strlcpy(requested_by, ZBX_NULL2EMPTY_STR(by_ptr), sizeof(requested_by));
					(void)topology_manager_run(work_db, coord_db, owner, request_at, reason, requested_by);
					zbx_update_selfmon_counter(&thread_args->info, ZBX_PROCESS_STATE_IDLE);
					zbx_setproctitle("%s #%d [polling]", get_process_type_string(thread_args->info.process_type),
							thread_args->info.process_num);
				}
				else if (FAIL == take)
					zabbix_log(LOG_LEVEL_WARNING, "cannot inspect topology run request");
				zbx_free(reason_ptr);
				zbx_free(by_ptr);
		}
		}
		zbx_sleep(1);
	}

out:
	zbx_setproctitle("%s #%d [terminated]", get_process_type_string(thread_args->info.process_type),
			thread_args->info.process_num);
	zbx_dbconn_close(work_db);
	zbx_dbconn_close(coord_db);
	zbx_dbconn_free(work_db);
	zbx_dbconn_free(coord_db);
	zbx_free(node_id);

	zbx_exit(EXIT_SUCCESS);
}
