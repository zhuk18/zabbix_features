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
#include "topology_dbq.h"
#include "zbxcrypto.h"
#include "zbxdb.h"
#include "zbxdbhigh.h"
#include "zbxhash.h"
#include "zbxjson.h"
#include "zbxnum.h"
#include "zbxstr.h"
#include "zbxself.h"
#include "../lld/lld_settle.h"
#include "zbxthreads.h"
#include "zbxnix.h"
#include "zbxtimekeeper.h"
#include "topology_model.h"
#include "topology_self.h"
#include "topology_run.h"

#include "zbxtime.h"
#include <math.h>
#include <stdlib.h>
#include <signal.h>

#define ZBX_TOPOLOGY_PROCESSOR_POLL	10
#define ZBX_TOPOLOGY_PROCESSOR_LOCK_TIMEOUT	120

extern char	*CONFIG_HA_NODE_NAME;

static int	topology_processor_row_owned(zbx_dbconn_t *db, const char *owner)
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

static int	topology_processor_write_owned(zbx_dbconn_t *db, const char *owner, const char *assignments)
{
	char	*owner_esc;
	int	ret;

	owner_esc = zbx_dbconn_dyn_escape_string(db, owner);
	ret = zbx_dbconn_execute(db, "update topo_run set %s where id=1 and owner='%s'", assignments, owner_esc);
	zbx_free(owner_esc);

	if (ZBX_DB_OK > ret || SUCCEED != topology_processor_row_owned(db, owner))
	{
		zabbix_log(LOG_LEVEL_WARNING, "topology processor lost the run lock; stopping without further writes");
		return FAIL;
	}

	return SUCCEED;
}

/* `stats.stages` and the longest heartbeat gap of the run (model 6.0, 6.11, 6.1 "Heartbeat gap"), as the PHP run keeps them:
 * the clock is always in one stage, and a heartbeat update closes the gap since the one before it */
enum {TM_NORMALIZE, TM_SELF, TM_OBSERVE, TM_RECONCILE, TM_CLOSING, TM_STAGES};

static const char *const	tm_stage_names[TM_STAGES] = {"normalize", "self", "observe", "reconcile", "closing"};

static struct
{
	double	at, seconds[TM_STAGES];
	zbx_uint64_t	queries_at, queries[TM_STAGES];
	int	stage, gap_max;
	char	where[64], gap_step[64];
}
tm_clock;

static void	topology_processor_clock_start(void)
{
	memset(&tm_clock, 0, sizeof(tm_clock));
	tm_clock.at = zbx_time();
	tm_clock.queries_at = zbx_db_statements();
}

/* the clock moves to the stage `to`; the time since the last move goes to the stage it was in */
static void	topology_processor_stage(int to)
{
	double	now = zbx_time();

	tm_clock.seconds[tm_clock.stage] += now - tm_clock.at;
	tm_clock.queries[tm_clock.stage] += zbx_db_statements() - tm_clock.queries_at;
	tm_clock.queries_at = zbx_db_statements();
	tm_clock.stage = to;
	tm_clock.at = now;
}

static void	topology_processor_where(const char *step)
{
	zbx_strlcpy(tm_clock.where, step, sizeof(tm_clock.where));
}

static void	topology_processor_gap(int now, int last_heartbeat, const char *step)
{
	if (now - last_heartbeat > tm_clock.gap_max)
	{
		tm_clock.gap_max = now - last_heartbeat;
		zbx_strlcpy(tm_clock.gap_step, step, sizeof(tm_clock.gap_step));
	}
}

static void	topology_processor_stats(zbx_topology_run_t *run, int last_heartbeat)
{
	zbx_jv_t	*stats = zbx_jv_obj_at(run->summary, "stats"), *stages = zbx_jv_obj();

	/* the final status is the last heartbeat update */
	topology_processor_gap((int)time(NULL), last_heartbeat, "final");
	topology_processor_stage(TM_CLOSING);

	for (int i = 0; i < TM_STAGES; i++)
		zbx_jv_set(stages, tm_stage_names[i], zbx_jv_dbl(floor(tm_clock.seconds[i] * 100 + 0.5) / 100));

	zbx_jv_set(stats, "stages", stages);
	{
		zbx_jv_t	*queries = zbx_jv_obj();
		zbx_uint64_t	total = 0;

		for (int i = 0; i < TM_STAGES; i++)
		{
			zbx_jv_set(queries, tm_stage_names[i], zbx_jv_int((zbx_int64_t)tm_clock.queries[i]));
			total += tm_clock.queries[i];
		}
		zbx_jv_set(stats, "stage_queries", queries);
		zbx_jv_set(stats, "sql_queries", zbx_jv_int((zbx_int64_t)total));
	}
	zbx_jv_set(stats, "heartbeat_gap_max_seconds", zbx_jv_int(tm_clock.gap_max));
	zbx_jv_set(stats, "heartbeat_gap_step", zbx_jv_str(tm_clock.gap_step));
}

static int	topology_processor_tick(zbx_dbconn_t *db, const char *owner, int *last_heartbeat)
{
	char	assignments[128];
	int	now = (int)time(NULL);

	if (0 == ZBX_IS_RUNNING())
		return 0;

	if (now - *last_heartbeat >= ZBX_TOPOLOGY_PROCESSOR_POLL)
	{
		zbx_snprintf(assignments, sizeof(assignments), "heartbeat=%d", now);

		if (SUCCEED != topology_processor_write_owned(db, owner, assignments))
			return -1;

		topology_processor_gap(now, *last_heartbeat, tm_clock.where);
		*last_heartbeat = now;
	}

	return 1;
}

typedef struct
{
	zbx_dbconn_t	*db;
	const char	*owner;
	int		*last_heartbeat;
}	topology_processor_model_tick_t;

static int topology_processor_model_tick(void *data)
{
	topology_processor_model_tick_t	*tick = (topology_processor_model_tick_t *)data;

	return topology_processor_tick(tick->db, tick->owner, tick->last_heartbeat);
}

/* The crash mark lives in its own table, topo_run_mark (create/src/schema.tmpl), so that the work transaction, which writes the mark of
   the next step as its last statement, never locks the run row of topo_run the heartbeat is written to. */
static int	topology_processor_mark_put(zbx_dbconn_t *db, const char *mark)
{
	char	*escaped = zbx_dbconn_dyn_escape_string(db, mark);
	int	ret = zbx_dbconn_execute(db, "insert into topo_run_mark (id,crash_mark) values (1,'%s')"
			" on duplicate key update crash_mark=values(crash_mark)", escaped);

	zbx_free(escaped);

	return ZBX_DB_OK > ret ? FAIL : SUCCEED;
}

/* The mark from the coordination connection, outside the fence: not over the mark of a run that has the fence now (D227) */
static int	topology_processor_mark_put_owned(zbx_dbconn_t *db, const char *owner, const char *mark)
{
	char	*mark_esc = zbx_dbconn_dyn_escape_string(db, mark), *owner_esc = zbx_dbconn_dyn_escape_string(db, owner);
	int	ret = zbx_dbconn_execute(db, "update topo_run_mark set crash_mark='%s' where id=1 and owner='%s'",
			mark_esc, owner_esc);

	zbx_free(mark_esc);
	zbx_free(owner_esc);

	return ZBX_DB_OK > ret ? FAIL : SUCCEED;
}

static char	*topology_processor_reporter_mark(const zbx_topology_model_t *model, zbx_uint64_t hostid,
		const char *host, const char *stage)
{
	zbx_json_t	json;
	char		*mark;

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

	return mark;
}

static char	*topology_processor_global_mark_json(const char *step)
{
	zbx_json_t	json;
	char		*mark;

	zbx_json_init(&json, 128);
	zbx_json_addstring(&json, "step", step, ZBX_JSON_TYPE_STRING);
	zbx_json_close(&json);
	mark = zbx_strdup(NULL, json.buffer);
	zbx_json_free(&json);

	return mark;
}

/* The steps of a run in order; the mark of step N+1 is committed with step N. */
typedef struct
{
	zbx_uint64_t	hostid;
	const char	*host;
	const char	*stage;
	char		operation[32];
}
topology_processor_plan_t;

typedef struct
{
	const topology_processor_plan_t	*plan;
	int				plan_num;
	char				*committed;	/* mark text already committed for the step that comes next */
}
topology_processor_marks_t;

static int	topology_processor_mark_via_coord(zbx_dbconn_t *coord_db, const char *owner, topology_processor_marks_t *marks,
		const char *mark)
{
	if (NULL != marks->committed && 0 == strcmp(marks->committed, mark))
		return SUCCEED;		/* the previous step committed it */

	if (SUCCEED != topology_processor_mark_put_owned(coord_db, owner, mark) || SUCCEED != topology_processor_row_owned(coord_db, owner))
	{
		zabbix_log(LOG_LEVEL_WARNING, "topology processor lost the run lock; stopping without further writes");
		return FAIL;
	}

	return SUCCEED;
}

static int	topology_processor_global_mark(zbx_dbconn_t *coord_db, const char *owner,
		topology_processor_marks_t *marks, const char *step)
{
	char	*mark = topology_processor_global_mark_json(step);
	int	ret = topology_processor_mark_via_coord(coord_db, owner, marks, mark);

	zbx_free(mark);
	zbx_free(marks->committed);

	return ret;
}

/* the step of a crash mark in words for a user (UI spec 12.7). The page and the API read the beginning of the texts of a crash
 * (CTopologyGets::hideCrashReporter): change them together */
static const char	*topology_processor_step_words(const char *step)
{
	if (0 == strcmp(step, "passA"))
		return "reading the Devices and ports";
	if (0 == strcmp(step, "passB"))
		return "reading the neighbors";
	if (0 == strcmp(step, "resolve"))
		return "resolving the links";
	if (0 == strcmp(step, "finish"))
		return "closing the run";

	return step;
}

/* A row `running` is a crash (topology-10 section 7.1 item 3) when its owner is an earlier start of this server, or another HA node that sends
 * no heartbeat any more, or when the lock of the dead run was taken over: the owner is empty, an operator action or the housekeeper. Such an
 * owner can still work: its `owner` and `heartbeat` stay. A working run and a run stopped with the server (`interrupted`) are not a crash. */
static int	topology_processor_detect_crash(zbx_dbconn_t *db, const char *local_node, zbx_uint64_t server_start)
{
	zbx_db_result_t	result, current;
	zbx_db_row_t	row, current_row;
	zbx_jsonobj_t	mark_obj;
	zbx_jsonobj_t	*stage_obj, *host_obj, *step_obj, *snapshots_obj, *snapshot_obj, *id_obj, *hash_obj;
	zbx_json_t	wrapper;
	char		old_node[80], old_owner[190], error_text[512];
	char		old_token[80];
	char		*escaped_mark, *escaped_error, *old_mark, *owner_esc;
	long long	owner_pid = 0, owner_start = 0;
	int		old = 0, remote_old = 0, taken_over = 0, heartbeat = 0, now = (int)time(NULL), ret;

	result = zbx_dbconn_select(db, "select r.status,r.owner,r.heartbeat,m.crash_mark from topo_run r"
			" left join topo_run_mark m on m.id=1 where r.id=1");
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
	zbx_strlcpy(old_owner, row[1], sizeof(old_owner));
	heartbeat = atoi(row[2]);
	old_mark = NULL != row[3] ? zbx_strdup(NULL, row[3]) : zbx_strdup(NULL, "");
	zbx_db_free_result(result);
	result = NULL;
	/* the owners that are not a run: "action:..." of the frontend, "hk-..." of the housekeeper */
	if ('\0' == *old_owner || 0 == strncmp(old_owner, "action:", ZBX_CONST_STRLEN("action:")) ||
			0 == strncmp(old_owner, "hk-", ZBX_CONST_STRLEN("hk-")))
	{
		taken_over = 1;
		old = 1;
	}
	else if (4 == sscanf(old_owner, "%79[^:]:%79[^:]:%lld:%lld", old_token, old_node, &owner_pid, &owner_start) &&
			0 == strcmp(local_node, old_node))
	{
		old = owner_start < (long long)server_start;
	}
	else
	{
		remote_old = 1;
		old = heartbeat < now - ZBX_TOPOLOGY_PROCESSOR_LOCK_TIMEOUT;
	}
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
			zbx_snprintf(error_text, sizeof(error_text), "The run stopped at reporter %s while %s, or right after it",
					host_obj->data.string, topology_processor_step_words(stage_obj->data.string));
		else if (NULL != step_obj && ZBX_JSON_TYPE_STRING == step_obj->type)
			zbx_snprintf(error_text, sizeof(error_text), "The run stopped while %s, or right after it",
					topology_processor_step_words(step_obj->data.string));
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
	owner_esc = zbx_dbconn_dyn_escape_string(db, old_owner);
	if (remote_old)
		current = zbx_dbconn_select(db, "select heartbeat from topo_run where id=1 and status='running' and owner='%s'"
				" and heartbeat<%d", owner_esc, now - ZBX_TOPOLOGY_PROCESSOR_LOCK_TIMEOUT);
	else
		current = zbx_dbconn_select(db, "select heartbeat from topo_run where id=1 and status='running' and owner='%s'",
				owner_esc);
	if (NULL == current || NULL == (current_row = zbx_db_fetch(current)))
	{
		if (NULL != current)
			zbx_db_free_result(current);
		zbx_free(owner_esc);
		zbx_json_free(&wrapper);
		zbx_free(old_mark);
		return SUCCEED;
	}
	zbx_db_free_result(current);

	escaped_mark = zbx_dbconn_dyn_escape_string(db, wrapper.buffer);
	escaped_error = zbx_dbconn_dyn_escape_string(db, error_text);
	if (taken_over)
		ret = zbx_dbconn_execute(db,
				"update topo_run set status='error',error='%s',automatic_runs_stopped=1,requested_at=0,"
				"requested_by='',requested_reason='',crash_mark='%s',finished_at=%d"
				" where id=1 and status='running' and owner='%s'",
				escaped_error, escaped_mark, now, owner_esc);
	else if (remote_old)
		ret = zbx_dbconn_execute(db,
				"update topo_run set status='error',error='%s',automatic_runs_stopped=1,requested_at=0,"
				"requested_by='',requested_reason='',crash_mark='%s',owner='',heartbeat=0,finished_at=%d"
				" where id=1 and status='running' and owner='%s' and heartbeat<%d",
				escaped_error, escaped_mark, now, owner_esc, now - ZBX_TOPOLOGY_PROCESSOR_LOCK_TIMEOUT);
	else
		ret = zbx_dbconn_execute(db,
				"update topo_run set status='error',error='%s',automatic_runs_stopped=1,requested_at=0,"
				"requested_by='',requested_reason='',crash_mark='%s',owner='',heartbeat=0,finished_at=%d"
				" where id=1 and status='running' and owner='%s'",
				escaped_error, escaped_mark, now, owner_esc);
	zbx_free(owner_esc);
	if (ZBX_DB_OK < ret)
	{
		zabbix_log(LOG_LEVEL_WARNING, "topology processor detected a crashed run: %s; mark:%s",
				error_text, wrapper.buffer);
	}
	else
		zabbix_log(LOG_LEVEL_WARNING, "topology processor could not record a crashed run");
	zbx_free(escaped_mark);
	zbx_free(escaped_error);
	zbx_json_free(&wrapper);
	zbx_free(old_mark);
	return SUCCEED;
}

/* D101: the fence. The token of the run goes into topo_run_mark.owner, one statement of the coordination connection (a transaction of its own), right after the lease is taken and before the first write
   to the model. It waits for a step of the old owner that holds the row; ZBX_TOPOLOGY_PROCESSOR_FENCE_WAIT seconds at most (the lock wait of this connection for this statement). FAIL: it timed out or failed. The
   same statement clears the crash mark of the run before (topology_processor_take_request did that in a statement of its own). */
#define ZBX_TOPOLOGY_PROCESSOR_FENCE_WAIT	20

/* the `set` fragment that puts the columns of the run row that the take wrote back as they were (D103 item 7); NULL values stay NULL */
static char	*topology_processor_sql_text(zbx_dbconn_t *db, const char *name, const char *value)
{
	char	*esc, *out;

	if (NULL == value)
		return zbx_dsprintf(NULL, "%s=null", name);
	esc = zbx_dbconn_dyn_escape_string(db, value);
	out = zbx_dsprintf(NULL, "%s='%s'", name, esc);
	zbx_free(esc);
	return out;
}

static int	topology_processor_restore_request(zbx_dbconn_t *db, const char *owner, int request_at,
		const char *reason, const char *by, const char *error, int clear_mark, const char *row_sql);

static int	topology_processor_fence_take(zbx_dbconn_t *db, const char *owner)
{
	char		*owner_esc = zbx_dbconn_dyn_escape_string(db, owner);
	int		ret = FAIL, wait = ZBX_TOPOLOGY_PROCESSOR_FENCE_WAIT;

#if defined(ZBX_TOPOLOGY_PROCESSOR_DEBUG)
	{
		/* the tests (lab/c_fence_check.py): a shorter wait; read only in a debug build, as ZBX_TOPOLOGY_FAILPOINT (D103 item 9) */
		const char	*wait_env = getenv("ZBX_TOPOLOGY_FENCE_WAIT");

		if (NULL != wait_env && 0 < atoi(wait_env))
			wait = atoi(wait_env);
	}
#endif

	/* a lock wait timeout is a recoverable error of the layer: with the normal options it reconnects and repeats the statement until it succeeds (with the default lock wait again). This write
	   has to fail once, so the options are ONCE for it */
	int		old_options = zbx_dbconn_set_connect_options(db, ZBX_DB_CONNECT_ONCE);

	if (ZBX_DB_OK <= zbx_dbconn_execute(db, "set session innodb_lock_wait_timeout=%d", wait) &&
			ZBX_DB_OK <= zbx_dbconn_execute(db, "insert into topo_run_mark (id,owner) values (1,'%s')"
			" on duplicate key update crash_mark=null,owner=values(owner)", owner_esc))
	{
		ret = SUCCEED;
	}

	(void)zbx_dbconn_execute(db, "set session innodb_lock_wait_timeout=default");
	(void)zbx_dbconn_set_connect_options(db, old_options);

	zbx_free(owner_esc);

	return ret;
}

/* the time when the floor of a waiting `data` request ends (set by the take that found the floor holding, server/036): the loop looks at the run row then, not at its next poll */
static int	topology_processor_floor_end = 0;

static int	topology_processor_take_request(zbx_dbconn_t *db, const char *owner, int *request_at,
		char **request_reason, char **request_by)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	char		*reason_esc, *by_esc, *owner_esc, *row_sql = NULL, *part[9];
	int		now = (int)time(NULL), ret = FAIL, wait = 0;

	topology_processor_floor_end = 0;
	result = zbx_dbconn_select(db, "select requested_at,requested_reason,requested_by,finished_at"
			",automatic_runs_stopped,owner,heartbeat,status,started_at,started_by,started_reason,run_id,error"
			",summary,crash_mark from topo_run where id=1");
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
			(0 != strcmp(row[5], "") && atoi(row[6]) >= now - ZBX_TOPOLOGY_PROCESSOR_LOCK_TIMEOUT) ||
			0 != (wait = zbx_topology_data_run_wait(row[1], atoi(row[3]), now)))
	{
		if (0 != *request_at && 0 != wait && 0 == atoi(row[4]))
			topology_processor_floor_end = now + wait;
		zbx_db_free_result(result);
		return SUCCEED;
	}
	/* the run row as it is before the take: a take that cannot write the fence puts it back (D103 item 7) */
	part[0] = topology_processor_sql_text(db, "status", row[7]);
	part[1] = zbx_dsprintf(NULL, "started_at=%d", atoi(row[8]));
	part[2] = zbx_dsprintf(NULL, "finished_at=%d", atoi(row[3]));
	part[3] = topology_processor_sql_text(db, "started_by", row[9]);
	part[4] = topology_processor_sql_text(db, "started_reason", row[10]);
	part[5] = topology_processor_sql_text(db, "run_id", row[11]);
	part[6] = topology_processor_sql_text(db, "error", row[12]);
	part[7] = topology_processor_sql_text(db, "summary", row[13]);
	part[8] = topology_processor_sql_text(db, "crash_mark", row[14]);
	row_sql = zbx_dsprintf(NULL, "%s,%s,%s,%s,%s,%s,%s,%s,%s", part[0], part[1], part[2], part[3], part[4],
			part[5], part[6], part[7], part[8]);
	for (int i = 0; i < 9; i++)
		zbx_free(part[i]);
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
			" and (automatic_runs_stopped=0 or requested_reason='user')",
			owner_esc, now, now, owner, *request_at, reason_esc, by_esc, now - ZBX_TOPOLOGY_PROCESSOR_LOCK_TIMEOUT);
	zbx_free(reason_esc);
	zbx_free(by_esc);
	zbx_free(owner_esc);

	if (ZBX_DB_OK > ret)
	{
		zbx_free(row_sql);
		return FAIL;
	}

	if (SUCCEED != topology_processor_row_owned(db, owner))
	{
		zbx_free(row_sql);
		return 1;
	}
	if (SUCCEED != topology_processor_fence_take(db, owner))
	{
		/* a step of the old owner is still open: free the lease, put the request and the run row back as they were, the next poll tries again (D103 item 7: no `interrupted`, no text in `error`) */
		zabbix_log(LOG_LEVEL_WARNING, "topology processor could not write the fence (a step of the previous run is still open);"
				" the run did not start");
		(void)topology_processor_restore_request(db, owner, *request_at, *request_reason, *request_by, NULL, 0,
				row_sql);
		zbx_free(row_sql);

		return 1;
	}
	zbx_free(row_sql);

	return 2;
}

static int	topology_processor_restore_request(zbx_dbconn_t *db, const char *owner, int request_at,
		const char *reason, const char *by, const char *error, int clear_mark, const char *row_sql)
{
	char	*reason_esc, *by_esc, *owner_esc, *error_esc, *mid;
	int	ret;

	reason_esc = zbx_dbconn_dyn_escape_string(db, reason);
	by_esc = zbx_dbconn_dyn_escape_string(db, by);
	owner_esc = zbx_dbconn_dyn_escape_string(db, owner);
	error_esc = zbx_dbconn_dyn_escape_string(db, NULL != error ? error : "");
	/* a stop of the server: `interrupted` with its text. A take that could not write the fence: the row as it was (row_sql) */
	mid = NULL != row_sql ? zbx_strdup(NULL, row_sql) : zbx_dsprintf(NULL, "status='interrupted',finished_at=%d,error='%s',crash_mark=null",
			(int)time(NULL), error_esc);
	ret = zbx_dbconn_execute(db,
			"update topo_run set requested_at=if(requested_at=0 or"
			" (case '%s' when 'user' then 3 when 'timer' then 2 when 'data' then 1 else 0 end) >"
			" (case requested_reason when 'user' then 3 when 'timer' then 2 when 'data' then 1 else 0 end),"
			" if(requested_at=0,%d,least(requested_at,%d)),requested_at),"
			"requested_by=if(requested_at=0 or (case '%s' when 'user' then 3 when 'timer' then 2 when 'data' then 1 else 0 end) >"
			" (case requested_reason when 'user' then 3 when 'timer' then 2 when 'data' then 1 else 0 end), '%s',requested_by),"
			"requested_reason=if(requested_at=0 or (case '%s' when 'user' then 3 when 'timer' then 2 when 'data' then 1 else 0 end) >"
			" (case requested_reason when 'user' then 3 when 'timer' then 2 when 'data' then 1 else 0 end), '%s',requested_reason),"
			"%s,owner='',heartbeat=0 where id=1 and owner='%s'",
			reason_esc, request_at, request_at, reason_esc, by_esc, reason_esc, reason_esc,
			mid, owner_esc);
	zbx_free(mid);
	/* the mark of the fence row is cleared only while the fence is this run's (D101); when the fence write failed the row is the old owner's and is not touched */
	if (0 != clear_mark)
	{
		(void)zbx_dbconn_execute(db, "update topo_run_mark set crash_mark=null where id=1 and owner='%s'",
				owner_esc);
	}
	zbx_free(error_esc);
	zbx_free(reason_esc);
	zbx_free(by_esc);
	zbx_free(owner_esc);

	if (ZBX_DB_OK >= ret)
	{
		zabbix_log(LOG_LEVEL_WARNING, "topology processor lost the run lock while restoring the interrupted request");
		return FAIL;
	}

	return SUCCEED;
}

/* a setting of Administration -> General -> Topology; NULL when the row is not there */
static char	*topology_processor_read_setting(zbx_dbconn_t *db, const char *column, const char *name)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	char		*value = NULL;

	if (NULL == (result = zbx_dbconn_select(db, "select %s from settings where name='%s'", column, name)))
		return NULL;

	if (NULL != (row = zbx_db_fetch(result)) && NULL != row[0])
		value = zbx_strdup(NULL, row[0]);

	zbx_db_free_result(result);

	return value;
}

static void	topology_processor_audit_field(zbx_jv_t *details, const char *name, const char *value)
{
	char	key[64];
	zbx_jv_t	*field;

	zbx_snprintf(key, sizeof(key), "topologyrun.%s", name);
	field = zbx_jv_set(details, key, zbx_jv_arr());
	(void)zbx_jv_push(field, zbx_jv_str("add"));
	(void)zbx_jv_push(field, zbx_jv_str(value));
}

/******************************************************************************
 *                                                                            *
 * Purpose: audit record "Topology run" of a run that has ended (D164, API     *
 *          §9, FR-C V-20): a user requested it, or it failed or ended with   *
 *          warnings, or it created a Device, or a link was created,          *
 *          replaced or became active again                                   *
 *                                                                            *
 * Comments: nothing is written when the audit log is off; a run that no user  *
 *           requested is a system action and needs "Log system actions" too  *
 *           (D180). A failure to write does not fail the run                 *
 *                                                                            *
 ******************************************************************************/
static void	topology_processor_audit(zbx_dbconn_t *db, const char *status, const zbx_jv_t *summary)
{
	static const char *const	counts[] = {"devices_created", "links_created", "links_removed",
			"links_faded"};
	const char	*result_name;
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	zbx_jv_t	*details;
	char		auditid[CUID_LEN], recordsetid[CUID_LEN], number[MAX_ID_LEN + 1], *value, *text, *text_esc,
			*name_esc;
	int		changed = 0, system_actions = 1;

	if (NULL != (value = topology_processor_read_setting(db, "value_int", "auditlog_enabled")))
	{
		int	enabled = atoi(value);

		zbx_free(value);

		if (0 == enabled)
			return;
	}

	if (NULL != (value = topology_processor_read_setting(db, "value_int", "auditlog_mode")))
	{
		system_actions = atoi(value);
		zbx_free(value);
	}

	if (NULL == (result = zbx_dbconn_select(db, "select run_id,started_at,finished_at,started_by,started_reason"
			" from topo_run where id=1")))
	{
		return;
	}

	if (NULL == (row = zbx_db_fetch(result)))
		goto out;

	if (0 == strcmp(status, "error"))
		result_name = "failed";
	else
		result_name = 0 < zbx_jv_len(zbx_jv_get(summary, "attention")) ? "done with warnings" : "done";

	for (size_t i = 0; i < ARRSIZE(counts); i++)
		changed |= 0 != zbx_jv_get_int(summary, counts[i], 0);

	if (0 != strcmp(row[4], "user") && (0 == system_actions || (0 == strcmp(result_name, "done") && 0 == changed)))
		goto out;

	details = zbx_jv_obj();
	topology_processor_audit_field(details, "id", "1");
	topology_processor_audit_field(details, "name", row[0]);
	topology_processor_audit_field(details, "status", result_name);
	topology_processor_audit_field(details, "requested_by", '\0' != *row[3] ? row[3] : "Zabbix server");
	topology_processor_audit_field(details, "requested_reason", row[4]);
	topology_processor_audit_field(details, "started_at", row[1]);
	topology_processor_audit_field(details, "finished_at", row[2]);

	for (size_t i = 0; i < ARRSIZE(counts); i++)
	{
		zbx_snprintf(number, sizeof(number), ZBX_FS_I64, zbx_jv_get_int(summary, counts[i], 0));
		topology_processor_audit_field(details, counts[i], number);
	}

	zbx_snprintf(number, sizeof(number), ZBX_FS_I64,
			zbx_jv_get_int(zbx_jv_get(summary, "duplicate_candidates"), "new", 0));
	topology_processor_audit_field(details, "duplicate_candidates_new", number);

	zbx_new_cuid(auditid);
	zbx_new_cuid(recordsetid);
	text = zbx_jv_dump(details);
	text_esc = zbx_dbconn_dyn_escape_string(db, text);
	name_esc = zbx_dbconn_dyn_escape_string(db, row[0]);

	/* resource 62 "Topology run", action 0 "add", no user: the author is the system */
	if (ZBX_DB_OK > zbx_dbconn_execute(db, "insert into auditlog (auditid,userid,username,clock,action,ip,"
			"resourceid,resourcename,resourcetype,recordsetid,details)"
			" values ('%s',null,'Zabbix server',%d,0,'',1,'%s',62,'%s','%s')",
			auditid, (int)time(NULL), name_esc, recordsetid, text_esc))
	{
		zabbix_log(LOG_LEVEL_WARNING, "topology processor could not write the audit record of the run");
	}

	zbx_free(name_esc);
	zbx_free(text_esc);
	zbx_free(text);
	zbx_jv_free(details);
out:
	zbx_db_free_result(result);
}

static int	topology_processor_finish(zbx_dbconn_t *db, const char *owner, const char *reason, const char *status,
		const char *error, const zbx_jv_t *summary_jv)
{
	char	*owner_esc, *status_esc, *error_esc = NULL, *summary_esc, *summary;
	int	ret;

	if (NULL != summary_jv)
		summary = zbx_jv_dump(summary_jv);
	else
		summary = zbx_strdup(NULL, "{\"executor\":\"c-full\"}");
	owner_esc = zbx_dbconn_dyn_escape_string(db, owner);
	status_esc = zbx_dbconn_dyn_escape_string(db, status);
	error_esc = zbx_dbconn_dyn_escape_string(db, error);
	summary_esc = zbx_dbconn_dyn_escape_string(db, summary);
	zbx_free(summary);
	ret = zbx_dbconn_execute(db, "update topo_run set status='%s',finished_at=%d,error='%s',summary='%s',"
			"crash_mark=null,heartbeat=0,owner='',automatic_runs_stopped=if('%s'='user',0,automatic_runs_stopped)"
			" where id=1 and owner='%s'", status_esc, (int)time(NULL), error_esc, summary_esc, reason, owner_esc);
	(void)zbx_dbconn_execute(db, "update topo_run_mark set crash_mark=null where id=1 and owner='%s'", owner_esc);
	zbx_free(owner_esc);
	zbx_free(status_esc);
	zbx_free(error_esc);
	zbx_free(summary_esc);

	if (ZBX_DB_OK >= ret)
	{
		zabbix_log(LOG_LEVEL_WARNING, "topology processor lost the run lock while finishing");
		return FAIL;
	}

	topology_processor_audit(db, status, summary_jv);

	return SUCCEED;
}

/* A run that lost its lock is no crash (topology-10 section 7.1 item 3, D227): the process that finds it ends its own run row, found by the
 * status and the run_id. `owner` and `heartbeat` are of the new owner and stay, and the automatic runs go on. Called after every run and
 * after a take that did not start one: nothing matches when the run has ended, or when another node has started a run since. When this write
 * fails too, the row stays `running` and topology_processor_detect_crash() finds it. */
static void	topology_processor_end_lost(zbx_dbconn_t *db, const char *owner)
{
	char	*owner_esc = zbx_dbconn_dyn_escape_string(db, owner);
	int	ret;

	/* a run that a user requested ends the stop of the automatic runs, as in topology_processor_finish() */
	ret = zbx_dbconn_execute(db, "update topo_run set status='error',finished_at=%d,"
			"error='The run lost its lock: the database did not answer for too long',"
			"automatic_runs_stopped=if(started_reason='user',0,automatic_runs_stopped)"
			" where id=1 and status='running' and run_id=left('%s',32)", (int)time(NULL), owner_esc);
	zbx_free(owner_esc);

	if (ZBX_DB_OK < ret)
	{
		zabbix_log(LOG_LEVEL_WARNING, "topology processor: the run lost its lock and ended with an error");
		topology_processor_audit(db, "error", NULL);
	}
}

static int	topology_processor_debug_crash(const char *point)
{
#if defined(ZBX_TOPOLOGY_PROCESSOR_DEBUG)
	const char	*failpoint = getenv("ZBX_TOPOLOGY_FAILPOINT");
	if (NULL != failpoint && 0 == strcmp(failpoint, point))
	{
		zabbix_log(LOG_LEVEL_WARNING, "topology processor debug failpoint reached: %s", point);
		abort();
	}
#else
	ZBX_UNUSED(point);
#endif
	return SUCCEED;
}

static void	topology_processor_drop_candidates(zbx_topology_run_t *run, zbx_uint64_t hostid)
{
	/* PHP: $link_candidates / $neighbor_snapshots of the failed reporter are dropped from Phase 2 */
	for (int i = zbx_jv_len(run->link_candidates) - 1; 0 <= i; i--)
	{
		if ((zbx_uint64_t)zbx_jv_get_int(zbx_jv_val_at(run->link_candidates, i), "hostid", 0) == hostid)
			zbx_jv_remove_at(run->link_candidates, i);
	}
	for (int i = zbx_jv_len(run->neighbor_snapshots) - 1; 0 <= i; i--)
	{
		if ((zbx_uint64_t)zbx_jv_get_int(zbx_jv_val_at(run->neighbor_snapshots, i), "hostid", 0) == hostid)
			zbx_jv_del(run->neighbor_snapshots, zbx_jv_key_at(run->neighbor_snapshots, i));
	}
}

static int	topology_processor_step(zbx_dbconn_t *work_db, zbx_dbconn_t *coord_db, const char *owner,
		zbx_topology_model_t *model, zbx_topology_run_t *run, topology_processor_marks_t *marks, int idx,
		int *last_heartbeat)
{
	const topology_processor_plan_t	*step = &marks->plan[idx];
	zbx_uint64_t	hostid = step->hostid;
	const char	*host = step->host, *stage = step->stage, *operation = step->operation;
	char		*mark, failpoint[128];

	topology_processor_where(operation);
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

	tick = topology_processor_tick(coord_db, owner, last_heartbeat);
	if (0 == tick)
		return 0;
	if (FAIL == tick)
		return FAIL;
	mark = topology_processor_reporter_mark(model, hostid, host, stage);
	if (SUCCEED != topology_processor_mark_via_coord(coord_db, owner, marks, mark))
	{
		zbx_free(mark);
		return FAIL;
	}
	zbx_free(marks->committed);	/* a rolled back step leaves no mark of its successor */
	zabbix_log(LOG_LEVEL_DEBUG, "topology processor reporter step: hostid:" ZBX_FS_UI64 " host:%s stage:%s mark:%s",
			hostid, host, stage, mark);

#if defined(ZBX_TOPOLOGY_PROCESSOR_DEBUG)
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
			tick = topology_processor_tick(coord_db, owner, last_heartbeat);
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

	if (0 == strcmp(operation, "self") || 0 == strcmp(operation, "ports") || 0 == strncmp(operation, "neighbors:", 10))
	{
		int		ret = FAIL;
		int		group = 0 == strncmp(operation, "neighbors:", 10) ? atoi(operation + 10) : 0;

		if (SUCCEED != zbx_topology_begin(run))
			return FAIL;	/* D101: the fence is not this run's: nothing written, the run stops (FAIL ends the loops; run->stopped says why) */
		for (int i = 0; i < model->reporters.values_num; i++)
		{
			zbx_topology_model_reporter_t	*reporter =
					(zbx_topology_model_reporter_t *)model->reporters.values[i];
			topology_processor_model_tick_t self_tick;

			if (hostid != reporter->hostid)
				continue;
			if (0 == ZBX_IS_RUNNING())
			{
				zbx_dbconn_rollback(work_db);
				return 0;
			}
			tick = topology_processor_tick(coord_db, owner, last_heartbeat);
			if (1 != tick)
			{
				zbx_dbconn_rollback(work_db);
				return tick;
			}
			self_tick.db = coord_db;
			self_tick.owner = owner;
			self_tick.last_heartbeat = last_heartbeat;
			if (0 == strcmp(operation, "self"))
				ret = zbx_topology_self_identity(run, work_db, model, reporter, topology_processor_model_tick,
						&self_tick);
			else if (0 == strcmp(operation, "ports"))
				ret = zbx_topology_self_ports(run, work_db, model, reporter, topology_processor_model_tick,
						&self_tick);
			else
			{
				const char *segment = zbx_topology_self_segment(run, reporter);

				zbx_uint64_t	device_id = 0;

				/* model 6.4: a skipped reporter has no Device: its neighbor rows are not read */
				if (SUCCEED != zbx_topology_self_device_of(reporter, &device_id))
					ret = SUCCEED;
				else
				{
					ret = zbx_topology_pass_b_reporter(run, model, reporter, device_id,
							ZBX_NULL2EMPTY_STR(segment), group);
				}
				if (SUCCEED == ret && 0 == group)
				{
					zbx_snprintf(failpoint, sizeof(failpoint), "reporter:" ZBX_FS_UI64 ":passB", hostid);
					(void)topology_processor_debug_crash(failpoint);
				}
			}
			if (SUCCEED != ret)
			{
				zbx_dbconn_rollback(work_db);
				/* what the run read in the rolled back step is no longer what the tables hold */
				zbx_topology_store_forget_all(run);
				zbx_topology_store_forget_keys(run);
				zbx_topology_store_forget_observations(run, 0);
				zbx_topology_ports_cache_clear(run, 0);
				if (1 == ret || 0 == ZBX_IS_RUNNING() || 0 != run->stopped)
					return 0;
				if (SUCCEED != topology_processor_row_owned(coord_db, owner))
					return FAIL;
				zabbix_log(LOG_LEVEL_WARNING, "topology processor reporter step failed: hostid:" ZBX_FS_UI64 " step:%s",
						hostid, operation);
				zbx_jv_inc(zbx_jv_obj_at(run->summary, "reporters_skipped"), "error", 1);
				if (0 == strncmp(operation, "neighbors:", 10))
				{
					topology_processor_drop_candidates(run, hostid);
					zbx_topology_self_note_failed(run, model, reporter, "neighbors", "step failed");
					reporter->failed = 1;
					reporter->failed_step = zbx_strdup(reporter->failed_step, "neighbors");
					return SUCCEED;
				}
				zbx_topology_self_note_failed(run, model, reporter, 0 == strcmp(operation, "self") ? "identity" :
						"tables", "step failed");
				/* pass A no longer keeps nodes or keys in the model (server/011): nothing to reload */
				reporter->failed = 1;
				reporter->failed_step = zbx_strdup(reporter->failed_step, operation);
				return SUCCEED;
			}
		}
		if (0 == ZBX_IS_RUNNING())
		{
			zbx_dbconn_rollback(work_db);
			return 0;
		}
		tick = topology_processor_tick(coord_db, owner, last_heartbeat);
		if (1 != tick)
		{
			zbx_dbconn_rollback(work_db);
			return tick;
		}
		if (0 == strcmp(operation, "ports"))
		{
			zbx_snprintf(failpoint, sizeof(failpoint), "reporter:" ZBX_FS_UI64 ":passA", hostid);
			(void)topology_processor_debug_crash(failpoint);
		}
		{
			char	*next = NULL;

			for (int n = idx + 1; n < marks->plan_num && NULL == next; n++)
			{
				const topology_processor_plan_t	*ahead = &marks->plan[n];

				for (int i = 0; i < model->reporters.values_num; i++)
				{
					const zbx_topology_model_reporter_t	*reporter =
							(const zbx_topology_model_reporter_t *)model->reporters.values[i];

					if (ahead->hostid == reporter->hostid)
					{
						if (0 == reporter->failed)
							next = topology_processor_reporter_mark(model, ahead->hostid,
									ahead->host, ahead->stage);
						break;
					}
				}
			}
			if (NULL == next)
				next = topology_processor_global_mark_json("resolve");
			if (SUCCEED != topology_processor_mark_put(work_db, next))
			{
				zbx_free(next);
				zbx_dbconn_rollback(work_db);
				return FAIL;
			}
			zbx_free(marks->committed);
			marks->committed = next;
		}
		while (ZBX_DB_DOWN == (ret = zbx_dbconn_commit(work_db)))
			;
		if (ZBX_DB_OK != ret)
		{
			zbx_free(marks->committed);
			zbx_dbconn_rollback(work_db);
			return FAIL;
		}
		if (0 == strncmp(operation, "neighbors:", 10) && 3 == group)
			zbx_jv_inc(run->summary, "reporters_processed", 1);
	}

	if (0 == ZBX_IS_RUNNING())
		return 0;
	(void)topology_processor_debug_crash("between_reporter_steps");

	return SUCCEED;
}

static int	topology_processor_commit(zbx_dbconn_t *db)
{
	int	ret;

	while (ZBX_DB_DOWN == (ret = zbx_dbconn_commit(db)))
		;
	if (ZBX_DB_OK != ret)
	{
		zbx_dbconn_rollback(db);
		return FAIL;
	}
	return SUCCEED;
}

/* Everything of the PHP normalize stage that is not the load of the reporters, and the start of a full run:
 * the pseudo port reindex, the decision records, the accepted manual links (the PHP run) */
static int	topology_processor_prepare(zbx_dbconn_t *work_db, zbx_dbconn_t *coord_db, const char *owner,
		zbx_topology_run_t *run, zbx_topology_model_t *model, int *last_heartbeat)
{
	ZBX_UNUSED(model);
	if (1 != topology_processor_tick(coord_db, owner, last_heartbeat))
		return FAIL;
	if (SUCCEED != zbx_topology_begin(run))
		return FAIL;
	if (SUCCEED != zbx_topology_farport_reindex_pseudo_ports(run) || SUCCEED != topology_processor_commit(work_db))
	{
		zbx_dbconn_rollback(work_db);
		return FAIL;
	}
	if (SUCCEED != zbx_topology_decisions_load(run))
		return FAIL;
	/* a full run deletes the manual links that the operator accepted discovery for, before Observe */
	if (SUCCEED != zbx_topology_begin(run))
		return FAIL;
	if (SUCCEED != zbx_topology_close_delete_accepted_manual_links(run) ||
			SUCCEED != zbx_topology_close_clear_orphaned_associations(run))
	{
		zbx_dbconn_rollback(work_db);
		return FAIL;
	}
	return topology_processor_commit(work_db);
}

/* Resolve: the operator records, then Phase 2 (links and observations) in one transaction (the PHP run) */
static int	topology_processor_resolve(zbx_dbconn_t *work_db, zbx_dbconn_t *coord_db, const char *owner,
		zbx_topology_run_t *run, int *last_heartbeat,
		zbx_topology_model_t *model)
{
	zbx_vector_uint64_t	frozen_edges;
	zbx_jv_t		*stored;
	int			ret = SUCCEED;

	ZBX_UNUSED(coord_db);
	ZBX_UNUSED(owner);
	ZBX_UNUSED(last_heartbeat);
	/* D101: the operator records are written in a transaction that starts with the check of the fence (they were statements of their own, outside any transaction) */
	if (SUCCEED != zbx_topology_begin(run))
		return FAIL;
	if (SUCCEED != zbx_topology_decisions_apply_operator_records(run))
	{
		zbx_dbconn_rollback(work_db);
		return FAIL;
	}
	if (0 != run->stopped)
	{
		zbx_dbconn_rollback(work_db);
		return 0;
	}
	if (SUCCEED != topology_processor_commit(work_db))
		return FAIL;
	/* model 8.4: the gone rows are resolved after every reporter has made its Devices; the pass writes nothing */
	if (SUCCEED != zbx_topology_pass_gone(run, model))
		return FAIL;
	zbx_vector_uint64_create(&frozen_edges);
	if (SUCCEED != zbx_topology_begin(run))
	{
		zbx_vector_uint64_destroy(&frozen_edges);
		return FAIL;
	}
	if (0 != zbx_jv_len(run->frozen_itemids))
	{
		char			*sql = NULL;
		size_t			alloc = 0, offset = 0;
		zbx_db_result_t		result;
		zbx_db_row_t		row;

		zbx_strcpy_alloc(&sql, &alloc, &offset, "select distinct o.linkid from topo_link_state o join topo_lld_row r on r.topo_lld_rowid=o.row_id"
				" where o.linkid is not null and r.itemid in (");
		for (int i = 0; i < zbx_jv_len(run->frozen_itemids); i++)
		{
			if (0 != i)
				zbx_chrcpy_alloc(&sql, &alloc, &offset, ',');
			zbx_strcpy_alloc(&sql, &alloc, &offset, zbx_jv_key_at(run->frozen_itemids, i));
		}
		zbx_chrcpy_alloc(&sql, &alloc, &offset, ')');
		if (NULL != (result = zbx_dbconn_select(work_db, "%s", sql)))
		{
			zbx_uint64_t	id;

			while (NULL != (row = zbx_db_fetch(result)))
			{
				ZBX_STR2UINT64(id, row[0]);
				zbx_vector_uint64_append(&frozen_edges, id);
			}
			zbx_db_free_result(result);
		}
		zbx_free(sql);
	}
	/* what the stages before have stored; the counts of this one are dropped with its transaction (model 6.11) */
	stored = zbx_jv_clone(run->summary);

	if (SUCCEED != zbx_topology_links_resolve(run, &frozen_edges))
	{
		zbx_dbconn_rollback(work_db);
		if (0 != run->stopped)
			ret = 0;
		else
		{
			run->phase_2_failed = 1;
			zbx_jv_free(run->summary);
			run->summary = stored;
			stored = NULL;
			zbx_jv_inc(zbx_jv_obj_at(run->summary, "reporters_skipped"), "error", 1);
			zabbix_log(LOG_LEVEL_WARNING, "topology processor: failed to resolve the neighbor links");
		}
	}
	else if (0 != run->stopped)
	{
		zbx_dbconn_rollback(work_db);
		ret = 0;
	}
	else
	{
		(void)topology_processor_debug_crash("resolve:before_commit");
		if (SUCCEED != topology_processor_commit(work_db))
			ret = FAIL;
	}
	zbx_jv_free(stored);
	zbx_vector_uint64_destroy(&frozen_edges);
	return ret;
}

static int	topology_processor_run(zbx_dbconn_t *work_db, zbx_dbconn_t *coord_db, const char *owner,
		int request_at, const char *reason, const char *requested_by)
{
	zbx_vector_uint64_t	hostids;
	topology_processor_plan_t	*plan = NULL;
	topology_processor_marks_t	marks = {NULL, 0, NULL};
	zbx_vector_str_t	hosts;
	zbx_topology_model_t	model;
	topology_processor_model_tick_t	model_tick;
	zbx_topology_run_t	run;
	int		last_heartbeat = (int)time(NULL), status = SUCCEED;
	int		model_loaded = 0;

	ZBX_UNUSED(request_at);
	ZBX_UNUSED(requested_by);
	topology_processor_clock_start();
	topology_processor_where("normalize");
	zbx_vector_uint64_create(&hostids);
	zbx_vector_str_create(&hosts);
	model_tick.db = coord_db;
	model_tick.owner = owner;
	model_tick.last_heartbeat = &last_heartbeat;
	zbx_topology_run_init(&run, work_db, (int)time(NULL), topology_processor_model_tick, &model_tick);
	run.full_run = 1;
	zbx_strlcpy(run.fence_owner, owner, sizeof(run.fence_owner));	/* D101: every work transaction starts with the check of the fence */
	zbx_strlcpy(run.run_id, owner, sizeof(run.run_id));	/* the run row has left(owner, 32) as run_id */
	if (SUCCEED == status)
	{
		int	load_status = zbx_topology_model_load(work_db, topology_processor_model_tick, &model_tick, &model);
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

	/* ---- the stages before pass A (PHP normalize stage that is not the load itself) ---- */
	if (SUCCEED == status)
		status = topology_processor_prepare(work_db, coord_db, owner, &run, &model, &last_heartbeat);

	if (SUCCEED == status)
	{
		status = zbx_topology_self_prepare(&run, work_db, &model, topology_processor_model_tick, &model_tick);
	}

	if (SUCCEED == status)
	{
		/* the steps in order: self, ports, then neighbors:0..3 for each reporter */
		int	n = hostids.values_num;

		plan = (topology_processor_plan_t *)zbx_malloc(NULL, sizeof(topology_processor_plan_t) * (size_t)(6 * n + 1));
		for (int k = 0; k < 6; k++)
		{
			for (int i = 0; i < n; i++)
			{
				topology_processor_plan_t	*step = &plan[k * n + i];

				step->hostid = hostids.values[i];
				step->host = hosts.values[i];
				step->stage = 2 > k ? "passA" : "passB";
				if (0 == k)
					zbx_strlcpy(step->operation, "self", sizeof(step->operation));
				else if (1 == k)
					zbx_strlcpy(step->operation, "ports", sizeof(step->operation));
				else
					zbx_snprintf(step->operation, sizeof(step->operation), "neighbors:%d", k - 2);
			}
		}
		marks.plan = plan;
		marks.plan_num = 6 * n;
	}
	topology_processor_stage(TM_SELF);
	for (int i = 0; SUCCEED == status && i < hostids.values_num; i++)
		status = topology_processor_step(work_db, coord_db, owner, &model, &run, &marks, i, &last_heartbeat);
	if (SUCCEED == status)
	{
		if (SUCCEED != zbx_topology_self_after_identity(&run, work_db, &model, topology_processor_model_tick,
				&model_tick))
			status = FAIL;
	}
	for (int i = 0; SUCCEED == status && i < hostids.values_num; i++)
		status = topology_processor_step(work_db, coord_db, owner, &model, &run, &marks,
				hostids.values_num + i, &last_heartbeat);
	topology_processor_stage(TM_OBSERVE);
	/* pass B: the four groups of PHP (model 6.5, 2.56), each reporter in hostid order, each part its own transaction */
	for (int group = 0; group < 4; group++)
	{
		for (int i = 0; SUCCEED == status && i < hostids.values_num; i++)
			status = topology_processor_step(work_db, coord_db, owner, &model, &run, &marks,
					(2 + group) * hostids.values_num + i, &last_heartbeat);
	}

	if (SUCCEED == status && 1 != topology_processor_tick(coord_db, owner, &last_heartbeat))
		status = FAIL;
	if (SUCCEED == status && SUCCEED != topology_processor_global_mark(coord_db, owner, &marks, "resolve"))
		status = FAIL;
	topology_processor_stage(TM_RECONCILE);
	topology_processor_where("resolve");
	if (SUCCEED == status)
	{
		(void)topology_processor_debug_crash("global:resolve");
		status = topology_processor_resolve(work_db, coord_db, owner, &run, &last_heartbeat, &model);
	}
	if (SUCCEED == status && 1 != topology_processor_tick(coord_db, owner, &last_heartbeat))
		status = FAIL;
	if (SUCCEED == status && SUCCEED != topology_processor_global_mark(coord_db, owner, &marks, "finish"))
		status = FAIL;
	if (SUCCEED == status)
	{
		run.full_run = 1;
		topology_processor_stage(TM_CLOSING);
		topology_processor_where("closing");
		if (SUCCEED != zbx_topology_close_run(&run, &model))
			status = FAIL;
		else if (0 != run.stopped)
			status = 0;
	}
	if (SUCCEED == status)
	{
		(void)topology_processor_debug_crash("global:finish");
		(void)topology_processor_debug_crash("after_last_step");
	}

	zbx_free(plan);
	zbx_free(marks.committed);
	zbx_vector_uint64_destroy(&hostids);
	zbx_vector_str_clear_ext(&hosts, zbx_str_free);
	zbx_vector_str_destroy(&hosts);

	if (0 == ZBX_IS_RUNNING() || 0 != run.stopped)
	{
		int restore_status = 0 != run.stopped && -1 == run.stopped ? SUCCEED :
				topology_processor_restore_request(coord_db, owner, request_at, reason, requested_by,
						"The run was stopped by a stop of the server", 1, NULL);
		if (0 != model_loaded)
			zbx_topology_model_clear(&model);
		zbx_topology_run_clear(&run);
		if (SUCCEED != restore_status)
			return FAIL;
		return 0;
	}

	if (FAIL == status)
	{
		if (SUCCEED == topology_processor_row_owned(coord_db, owner))
			(void)topology_processor_finish(coord_db, owner, reason, "error",
					"The topology processor could not complete the run", run.summary);
		if (0 != model_loaded)
			zbx_topology_model_clear(&model);
		zbx_topology_run_clear(&run);
		return FAIL;
	}
	{
		char	error[160] = "";
		int	run_ok;

		topology_processor_stats(&run, last_heartbeat);
		run_ok = 0 != run.close_ok && 0 == run.phase_2_failed;

		if (0 != run.phase_2_failed)
			zbx_strlcpy(error, "The links and observations of this run could not be stored.", sizeof(error));
		else if (0 == run.close_ok)
		{
			/* a reporter whose step failed is in the log already; these have no identity to work with */
			const zbx_jv_t	*skipped = zbx_jv_get(run.summary, "reporters_skipped_list");

			for (int i = 0; i < zbx_jv_len(skipped); i++)
			{
				const zbx_jv_t	*reporter = zbx_jv_val_at(skipped, i);

				zabbix_log(LOG_LEVEL_WARNING, "topology processor cannot process reporter \"%s\": %s",
						zbx_jv_get_str(reporter, "host", ""), zbx_jv_get_str(reporter, "reason", ""));
			}

			zbx_snprintf(error, sizeof(error), "No reporter could be processed (%d failed). See the log of"
					" Zabbix server.", run.close_skipped);
		}
		status = topology_processor_finish(coord_db, owner, reason, 0 != run_ok ? "done" : "error", error,
				run.summary);
	}
	if (0 != model_loaded)
		zbx_topology_model_clear(&model);
	zbx_topology_run_clear(&run);
	return status;
}

ZBX_THREAD_ENTRY(zbx_topology_processor_thread, args)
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
	zabbix_log(LOG_LEVEL_INFORMATION, "topology processor started");
	work_db = zbx_dbconn_create();
	coord_db = zbx_dbconn_create();
	if (ZBX_DB_OK != zbx_dbconn_open(work_db) || ZBX_DB_OK != zbx_dbconn_open(coord_db))
	{
		zabbix_log(LOG_LEVEL_WARNING, "cannot open database connections for topology processor");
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
	(void)topology_processor_detect_crash(coord_db, node_id, server_start);

	while (ZBX_IS_RUNNING())
	{
		int now = (int)time(NULL);

		if (SUCCEED == zbx_topology_processor_poll_due(now, last_poll, ZBX_TOPOLOGY_PROCESSOR_POLL, topology_processor_floor_end))
		{
			last_poll = now;
			if (ZBX_DB_OK > zbx_dbconn_execute(coord_db,
					"update topo_run set executor_seen_at=%d where id=1", now))
			{
				zabbix_log(LOG_LEVEL_WARNING, "cannot update topology processor executor_seen_at");
				zbx_sleep(1);
				continue;
			}
			{
				char		cuid[64], reason[24] = "", requested_by[101] = "";
				int		request_at = 0, take;
				char		*reason_ptr = NULL, *by_ptr = NULL;
				/* before each take: the run of another node can die, or its lock be taken over, while we work */
				(void)topology_processor_detect_crash(coord_db, node_id, server_start);
				zbx_new_cuid(cuid);
				/* Owner: <random-CUID>:<HA-node-id-or-standalone>:<server-PID>:<server-start-ms>. */
				zbx_snprintf(owner, sizeof(owner), "%s:%s:%d:" ZBX_FS_UI64, cuid, node_id, server_pid, server_start);
				take = topology_processor_take_request(coord_db, owner, &request_at, &reason_ptr, &by_ptr);
				if (2 == take)
				{
					zbx_update_selfmon_counter(&thread_args->info, ZBX_PROCESS_STATE_BUSY);
					zbx_setproctitle("%s #%d [running]", get_process_type_string(thread_args->info.process_type),
							thread_args->info.process_num);
					zbx_strlcpy(reason, ZBX_NULL2EMPTY_STR(reason_ptr), sizeof(reason));
					zbx_strlcpy(requested_by, ZBX_NULL2EMPTY_STR(by_ptr), sizeof(requested_by));
					(void)topology_processor_run(work_db, coord_db, owner, request_at, reason, requested_by);
					zbx_update_selfmon_counter(&thread_args->info, ZBX_PROCESS_STATE_IDLE);
					zbx_setproctitle("%s #%d [polling]", get_process_type_string(thread_args->info.process_type),
							thread_args->info.process_num);
				}
				if (1 == take || 2 == take)
					topology_processor_end_lost(coord_db, owner);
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
