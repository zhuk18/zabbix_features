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

#include "lld.h"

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

#include <stdlib.h>
#include <signal.h>

/*
 * Topology type snapshots.
 *
 * A discovery rule with topology_type != NONE writes the rows that survived the LLD filter into
 * topo_lld_snapshot, as objects with normalized field names. The server never reads topology tables; matching
 * and reconciliation stay in ingest.php.
 *
 * The contract table below MUST be kept in sync with ui/include/classes/topology/CTopologyType.php (macros,
 * required fields and "one of" groups) and with the field names read by database/topology/discovery/ingest.php.
 *
 * A change here needs the same change in ui/include/classes/topology/CTopologyType.php, a case in
 * database/topology/discovery/row_contract_cases.json, and the level 1 test test_contract_tables.php green.
 */

#define ZBX_LLD_TOPO_TYPE_PORTS		1
#define ZBX_LLD_TOPO_TYPE_NEIGHBORS	2
#define ZBX_LLD_TOPO_TYPE_LEARNED_MACS	3
#define ZBX_LLD_TOPO_TYPE_LAG		4
#define ZBX_LLD_TOPO_TYPE_DEVICE	5

#define ZBX_LLD_TOPO_STR	0	/* emitted as JSON string */
#define ZBX_LLD_TOPO_UINT	1	/* emitted as JSON number; a non-numeric value invalidates the row */

typedef struct
{
	const char	*macro;
	const char	*field;
	unsigned char	type;
	unsigned char	required;
	unsigned char	group;		/* 0 - none; otherwise at least one field of the group must be non-empty */
	const char	*deflt;		/* value used when the macro is absent, NULL - omit */
}
zbx_lld_topo_field_t;

/* A value whose timestamp is more than this many seconds after the server time is refused; a stored clock that far ahead     */
/* does not block a valid value (topology-1-model.md "Snapshot rules" rule 9). The one place the tolerance is defined.       */
#define ZBX_LLD_TOPO_FUTURE_TOLERANCE	300

/* topo_lld_snapshot.source_state (model 2.156 section 5.4); 0 is unknown: a rule without the native step */
#define ZBX_LLD_TOPO_SOURCE_PRESENT	1
#define ZBX_LLD_TOPO_SOURCE_ABSENT	2

#define ZBX_LLD_TOPO_MAX_FIELDS		20
#define ZBX_LLD_TOPO_MAX_REASONS	(2 * ZBX_LLD_TOPO_MAX_FIELDS + 2)

static const zbx_lld_topo_field_t	topo_ports[] = {
	{"{#IFINDEX}",		"if_index",		ZBX_LLD_TOPO_UINT,	1, 0, NULL},
	{"{#IFNAME}",		"name",			ZBX_LLD_TOPO_STR,	0, 0, NULL},
	{"{#IFDESCR}",		"descr",		ZBX_LLD_TOPO_STR,	0, 0, NULL},
	{"{#IFALIAS}",		"alias",		ZBX_LLD_TOPO_STR,	0, 0, NULL},
	{"{#IFTYPE}",		"if_type",		ZBX_LLD_TOPO_STR,	0, 0, NULL},
	{"{#IFMAC}",		"mac",			ZBX_LLD_TOPO_STR,	0, 0, NULL},
	{"{#IFADMINSTATUS}",	"admin_status",		ZBX_LLD_TOPO_STR,	0, 0, NULL},
	{"{#IFOPERSTATUS}",	"oper_status",		ZBX_LLD_TOPO_STR,	0, 0, NULL},
	{"{#IFSPEED}",		"speed",		ZBX_LLD_TOPO_STR,	0, 0, NULL},
	{"{#LOC_CHASSIS}",	"loc_chassis",		ZBX_LLD_TOPO_STR,	0, 0, NULL},
	{"{#LOC_CHASSIS_TYPE}",	"loc_chassis_type",	ZBX_LLD_TOPO_STR,	0, 0, NULL},
	{NULL, NULL, 0, 0, 0, NULL}
};

/* NEIGHBORS (topology-1-model.md §5.2): the local port is {#IFINDEX} (CDP, other rules) or {#LOC_PORT_NUM} (LLDP: ingest resolves it, §6.7.6) or, alone, {#IFNAME} (2.104: resolved by name, §6.7.6) - group 2; */
/* the remote identity is one of chassis, management IP, raw management addresses and sysname - group 1                                                 */
static const zbx_lld_topo_field_t	topo_neighbors[] = {
	{"{#IFINDEX}",		"if_index",		ZBX_LLD_TOPO_UINT,	0, 2, NULL},
	{"{#LOC_PORT_NUM}",	"loc_port_num",		ZBX_LLD_TOPO_UINT,	0, 2, NULL},
	{"{#LOC_PORT_ID}",	"loc_port_id",		ZBX_LLD_TOPO_STR,	0, 0, NULL},
	{"{#LOC_PORT_ID_TYPE}",	"loc_port_id_type",	ZBX_LLD_TOPO_STR,	0, 0, NULL},
	{"{#LOC_PORT_DESC}",	"loc_port_desc",	ZBX_LLD_TOPO_STR,	0, 0, NULL},
	{"{#IFNAME}",		"if_name",		ZBX_LLD_TOPO_STR,	0, 2, NULL},
	{"{#REM_CHASSIS}",	"rem_chassis",		ZBX_LLD_TOPO_STR,	0, 1, NULL},
	{"{#REM_MGMT_IP}",	"rem_mgmt_ip",		ZBX_LLD_TOPO_STR,	0, 1, NULL},
	{"{#REM_MAN_ADDRS}",	"rem_man_addrs",	ZBX_LLD_TOPO_STR,	0, 1, NULL},
	{"{#REM_SYSNAME}",	"rem_sysname",		ZBX_LLD_TOPO_STR,	0, 1, NULL},
	{"{#REM_CHASSIS_TYPE}",	"rem_chassis_type",	ZBX_LLD_TOPO_STR,	0, 0, NULL},
	{"{#REM_PORT}",		"rem_port",		ZBX_LLD_TOPO_STR,	0, 0, NULL},
	{"{#REM_PORT_TYPE}",	"rem_port_type",	ZBX_LLD_TOPO_STR,	0, 0, NULL},
	{"{#REM_PORT_DESC}",	"rem_port_desc",	ZBX_LLD_TOPO_STR,	0, 0, NULL},
	{"{#REM_SYS_CAP}",	"rem_sys_cap",		ZBX_LLD_TOPO_STR,	0, 0, NULL},
	{"{#LOC_CHASSIS}",	"loc_chassis",		ZBX_LLD_TOPO_STR,	0, 0, NULL},
	{"{#LOC_CHASSIS_TYPE}",	"loc_chassis_type",	ZBX_LLD_TOPO_STR,	0, 0, NULL},
	{"{#SOURCE}",		"source",		ZBX_LLD_TOPO_STR,	0, 0, "lldp"},
	{NULL, NULL, 0, 0, 0, NULL}
};

static const zbx_lld_topo_field_t	topo_learned_macs[] = {
	{"{#IFINDEX}",		"if_index",		ZBX_LLD_TOPO_UINT,	1, 0, NULL},
	{"{#MAC}",		"mac",			ZBX_LLD_TOPO_STR,	0, 1, NULL},
	{"{#PORT_MAC_COUNT}",	"port_mac_count",	ZBX_LLD_TOPO_UINT,	0, 1, NULL},
	{"{#VLAN}",		"vlan",			ZBX_LLD_TOPO_STR,	0, 0, NULL},
	{NULL, NULL, 0, 0, 0, NULL}
};

static const zbx_lld_topo_field_t	topo_lag[] = {
	{"{#IFINDEX}",		"if_index",		ZBX_LLD_TOPO_UINT,	1, 0, NULL},
	{"{#LAG_IFINDEX}",	"lag_if_index",		ZBX_LLD_TOPO_UINT,	1, 0, NULL},
	{NULL, NULL, 0, 0, 0, NULL}
};

/* DEVICE (topology-1-model.md §5.2, 2.96): the reporter itself, one row; at least one of its own chassis id, CDP device ID and system name */
static const zbx_lld_topo_field_t	topo_device[] = {
	{"{#LOC_CHASSIS}",	"loc_chassis",		ZBX_LLD_TOPO_STR,	0, 1, NULL},
	{"{#LOC_CDP_DEVICE_ID}","loc_cdp_device_id",	ZBX_LLD_TOPO_STR,	0, 1, NULL},
	{"{#LOC_SYSNAME}",	"loc_sysname",		ZBX_LLD_TOPO_STR,	0, 1, NULL},
	{"{#LOC_CHASSIS_TYPE}",	"loc_chassis_type",	ZBX_LLD_TOPO_STR,	0, 0, NULL},
	{"{#LOC_SYS_CAP}",	"loc_sys_cap",		ZBX_LLD_TOPO_STR,	0, 0, NULL},
	{NULL, NULL, 0, 0, 0, NULL}
};

/* {#SNMPINDEX} stands in for a missing {#IFINDEX} for PORTS only: stock IF-MIB discovery emits it as the ifIndex. */
/* For other topology types it is a different table index (for NEIGHBORS - TimeMark.LocalPortNum.RemIndex).          */
#define ZBX_LLD_TOPO_SNMPINDEX_MACRO	"{#SNMPINDEX}"

static const char	*lld_topology_type_name(int topology_type)
{
	switch (topology_type)
	{
		case ZBX_LLD_TOPO_TYPE_PORTS:
			return "PORTS";
		case ZBX_LLD_TOPO_TYPE_NEIGHBORS:
			return "NEIGHBORS";
		case ZBX_LLD_TOPO_TYPE_LEARNED_MACS:
			return "LEARNED_MACS";
		case ZBX_LLD_TOPO_TYPE_LAG:
			return "LAG";
		case ZBX_LLD_TOPO_TYPE_DEVICE:
			return "DEVICE";
		default:
			return NULL;
	}
}

static const zbx_lld_topo_field_t	*lld_topology_contract(int topology_type)
{
	switch (topology_type)
	{
		case ZBX_LLD_TOPO_TYPE_PORTS:
			return topo_ports;
		case ZBX_LLD_TOPO_TYPE_NEIGHBORS:
			return topo_neighbors;
		case ZBX_LLD_TOPO_TYPE_LEARNED_MACS:
			return topo_learned_macs;
		case ZBX_LLD_TOPO_TYPE_LAG:
			return topo_lag;
		case ZBX_LLD_TOPO_TYPE_DEVICE:
			return topo_device;
		default:
			return NULL;
	}
}

typedef struct
{
	zbx_uint64_t	if_index;
	char		*json;
}
zbx_lld_topo_row_t;

static int	lld_topology_row_compare(const void *d1, const void *d2)
{
	const zbx_lld_topo_row_t	*r1 = *(const zbx_lld_topo_row_t * const *)d1;
	const zbx_lld_topo_row_t	*r2 = *(const zbx_lld_topo_row_t * const *)d2;

	ZBX_RETURN_IF_NOT_EQUAL(r1->if_index, r2->if_index);

	return strcmp(r1->json, r2->json);
}

ZBX_PTR_VECTOR_DECL(lld_topo_row_ptr, zbx_lld_topo_row_t *)
ZBX_PTR_VECTOR_IMPL(lld_topo_row_ptr, zbx_lld_topo_row_t *)

static void	lld_topology_row_free(zbx_lld_topo_row_t *row)
{
	zbx_free(row->json);
	zbx_free(row);
}

/* fetches macro value, an empty value counts as missing; returns allocated string or NULL */
static char	*lld_topology_macro_get(const zbx_lld_entry_t *entry, const char *macro)
{
	char	*value = NULL;

	if (SUCCEED != lld_macro_value_by_name(entry, macro, &value) || NULL == value || '\0' == *value)
	{
		zbx_free(value);
		return NULL;
	}

	return value;
}

/******************************************************************************
 *                                                                            *
 * Purpose: build one normalized snapshot row from an LLD entry               *
 *                                                                            *
 * Parameters: topology_type - [IN]                                           *
 *             contract      - [IN] fields of the topology type               *
 *             entry    - [IN] LLD entry                                      *
 *             reasons  - [IN/OUT] per-reason counters of dropped rows        *
 *             row      - [OUT] built row on success                          *
 *                                                                            *
 * Return value: SUCCEED - row satisfies the contract                         *
 *               FAIL    - row is invalid (reasons updated)                   *
 *                                                                            *
 ******************************************************************************/
static int	lld_topology_row_build(int topology_type, const zbx_lld_topo_field_t *contract,
		const zbx_lld_entry_t *entry, int *reasons, zbx_lld_topo_row_t **row)
{
	char		*values[ZBX_LLD_TOPO_MAX_FIELDS] = {NULL};
	zbx_uint64_t	numbers[ZBX_LLD_TOPO_MAX_FIELDS] = {0}, if_index = 0;
	int		n, ret = SUCCEED, group_ok[3] = {0}, group_seen[3] = {0};
	struct zbx_json	j;

	for (n = 0; NULL != contract[n].macro; n++)
	{
		values[n] = lld_topology_macro_get(entry, contract[n].macro);

		if (NULL == values[n] && 0 == strcmp(contract[n].field, "if_index") &&
				ZBX_LLD_TOPO_TYPE_PORTS == topology_type)
		{
			values[n] = lld_topology_macro_get(entry, ZBX_LLD_TOPO_SNMPINDEX_MACRO);
		}

		if (NULL == values[n] && NULL != contract[n].deflt)
			values[n] = zbx_strdup(NULL, contract[n].deflt);

		if (0 != contract[n].group)
		{
			group_seen[contract[n].group] = 1;

			if (NULL != values[n])
				group_ok[contract[n].group] = 1;
		}

		if (NULL == values[n])
		{
			if (0 != contract[n].required)
			{
				reasons[2 * n]++;
				ret = FAIL;
			}

			continue;
		}

		if (ZBX_LLD_TOPO_UINT == contract[n].type && SUCCEED != zbx_is_uint64(values[n], &numbers[n]))
		{
			reasons[2 * n + 1]++;
			ret = FAIL;
		}
	}

	for (int g = 1; g < 3; g++)
	{
		if (0 != group_seen[g] && 0 == group_ok[g])
		{
			reasons[2 * ZBX_LLD_TOPO_MAX_FIELDS + g - 1]++;
			ret = FAIL;
		}
	}

	if (SUCCEED == ret)
	{
		zbx_json_init(&j, 256);

		for (n = 0; NULL != contract[n].macro; n++)
		{
			if (NULL == values[n])
				continue;

			if (ZBX_LLD_TOPO_UINT == contract[n].type)
				zbx_json_adduint64(&j, contract[n].field, numbers[n]);
			else
				zbx_json_addstring(&j, contract[n].field, values[n], ZBX_JSON_TYPE_STRING);

			if (0 == strcmp(contract[n].field, "if_index"))
				if_index = numbers[n];
		}

		*row = (zbx_lld_topo_row_t *)zbx_malloc(NULL, sizeof(zbx_lld_topo_row_t));
		(*row)->if_index = if_index;
		(*row)->json = zbx_strdup(NULL, j.buffer);
		zbx_json_free(&j);
	}

	for (n = 0; NULL != contract[n].macro; n++)
		zbx_free(values[n]);

	return ret;
}

/* human readable reasons grouped by requirement: "missing {#IFINDEX} (2), missing one of {#A}|{#B} (1)" */
static void	lld_topology_reasons_format(const zbx_lld_topo_field_t *contract, const int *reasons, char **out)
{
	size_t	alloc = 0, offset = 0;
	char	*buf = NULL;
	int	n;

	for (n = 0; NULL != contract[n].macro; n++)
	{
		if (0 != reasons[2 * n])
		{
			zbx_snprintf_alloc(&buf, &alloc, &offset, "%smissing %s (%d)", 0 == offset ? "" : ", ",
					contract[n].macro, reasons[2 * n]);
		}

		if (0 != reasons[2 * n + 1])
		{
			zbx_snprintf_alloc(&buf, &alloc, &offset, "%snon-numeric %s (%d)", 0 == offset ? "" : ", ",
					contract[n].macro, reasons[2 * n + 1]);
		}
	}

	for (int g = 1; g < 3; g++)
	{
		int	count = reasons[2 * ZBX_LLD_TOPO_MAX_FIELDS + g - 1];

		if (0 == count)
			continue;

		zbx_snprintf_alloc(&buf, &alloc, &offset, "%smissing one of ", 0 == offset ? "" : ", ");

		for (int first = 1, i = 0; NULL != contract[i].macro; i++)
		{
			if (g != contract[i].group)
				continue;

			zbx_snprintf_alloc(&buf, &alloc, &offset, "%s%s", 0 == first ? "|" : "", contract[i].macro);
			first = 0;
		}

		zbx_snprintf_alloc(&buf, &alloc, &offset, " (%d)", count);
	}

	*out = buf;
}

/******************************************************************************
 *                                                                            *
 * Purpose: request a run of the topology reconciliation (the run row)        *
 *                                                                            *
 * Parameters: reason - [IN] "data" (a snapshot with new rows was written or  *
 *                      deleted), "timer" (the server's timer)                *
 *                                                                            *
 * Comments: Model 2.146 section 6.1 "Requests and the executor" (D44). One    *
 *           conditional UPDATE of the row `topo_run` (id 1), no other read:  *
 *           no request waits: its time and its reason are recorded; one      *
 *           waits: its time stays, a stronger reason (user > timer > data)   *
 *           replaces the reason and the user, a weaker or equal one changes  *
 *           nothing. The statement never reads or waits for the lock of a    *
 *           run (`owner`, `heartbeat`): it does not touch them, and the row  *
 *           lock of the run is held only by single-statement writes of the   *
 *           run. The assignments are in the order that lets each one read    *
 *           `requested_at` and `requested_reason` as they were: the same     *
 *           statement as topology_request_statement() of the PHP side        *
 *           (database/topology/topology_run.inc.php).                        *
 *                                                                            *
 ******************************************************************************/
void	zbx_topology_run_request(const char *reason)
{
#define ZBX_TOPO_REASON_RANK	"case requested_reason when 'user' then 3 when 'timer' then 2 when 'data' then 1 else 0 end"
	int	rank = 0 == strcmp(reason, "timer") ? 2 : 1;

	if (ZBX_DB_OK > zbx_db_execute("update topo_run set"
			" requested_by=case when (requested_at=0 or %d>" ZBX_TOPO_REASON_RANK ") then '' else requested_by end,"
			" requested_reason=case when (requested_at=0 or %d>" ZBX_TOPO_REASON_RANK ") then '%s' else requested_reason end,"
			" requested_at=case when requested_at=0 then %d else requested_at end"
			" where id=1", rank, rank, reason, (int)time(NULL)))
	{
		zabbix_log(LOG_LEVEL_WARNING, "cannot request a topology run (%s): is the table topo_run there?", reason);
	}
#undef ZBX_TOPO_REASON_RANK
}

/******************************************************************************
 *                                                                            *
 * Purpose: reads the run row for the internal item zabbix[topology,<mode>]   *
 *                                                                            *
 * Parameters: mode  - [IN] request_wait (default, empty), status, lastrun,   *
 *                          executor_lastaccess                               *
 *             value - [OUT] the value                                        *
 *             error - [OUT] the message when the item is not supported       *
 *                                                                            *
 * Comments: Model 2.155 section 6.1 "Internal item" (D55, FR-C O-18). The    *
 *           row is read at each check of the item (one row by primary key,   *
 *           once a minute for each of the four items): nothing is kept by    *
 *           timer #1, so the value is the state of the row at the time of    *
 *           the check, whichever process wrote it. status: 0 idle, 1         *
 *           running, 2 done, 3 error; a running row whose heartbeat is older *
 *           than the lock timeout (120 s) is an error, as the run summary of *
 *           the frontend says.                                               *
 *                                                                            *
 ******************************************************************************/
int	zbx_topology_run_get(const char *mode, zbx_uint64_t *value, char **error)
{
#define ZBX_TOPO_RUN_LOCK_TIMEOUT	120
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	zbx_dbconn_t	*db;
	int		ret = FAIL, now = (int)time(NULL);

	if ('\0' != *mode && 0 != strcmp(mode, "request_wait") && 0 != strcmp(mode, "status") &&
			0 != strcmp(mode, "lastrun") && 0 != strcmp(mode, "executor_lastaccess") &&
			0 != strcmp(mode, "stopped"))
	{
		*error = zbx_strdup(NULL, "Invalid second parameter.");
		return FAIL;
	}

	/* the internal poller has no database connection of its own: one short connection for each check */
	db = zbx_dbconn_create();

	if (ZBX_DB_OK != zbx_dbconn_open(db))
	{
		zbx_dbconn_free(db);
		*error = zbx_strdup(NULL, "Cannot connect to the database to read the topology run state.");
		return FAIL;
	}

	result = zbx_dbconn_select(db, "select status,heartbeat,requested_at,finished_at,executor_seen_at,"
			"automatic_runs_stopped from topo_run where id=1");

	if (NULL == result)
	{
		zbx_dbconn_close(db);
		zbx_dbconn_free(db);
		*error = zbx_strdup(NULL, "Cannot read the topology run state: is the table topo_run there?");
		return FAIL;
	}

	if (NULL == (row = zbx_db_fetch(result)))
	{
		*error = zbx_strdup(NULL, "The topology run state is not there (the table topo_run has no row).");
		goto out;
	}

	if ('\0' == *mode || 0 == strcmp(mode, "request_wait"))
	{
		int	requested_at = atoi(row[2]);

		*value = 0 == requested_at || requested_at > now ? 0 : (zbx_uint64_t)(now - requested_at);
	}
	else if (0 == strcmp(mode, "status"))
	{
		if (0 == strcmp(row[0], "running"))
			*value = ZBX_TOPO_RUN_LOCK_TIMEOUT < now - atoi(row[1]) ? 3 : 1;
		else if (0 == strcmp(row[0], "interrupted"))
			*value = 4;
		else if (0 == strcmp(row[0], "done"))
			*value = 2;
		else if (0 == strcmp(row[0], "error"))
			*value = 3;
		else
			*value = 0;
	}
	else if (0 == strcmp(mode, "lastrun"))
		*value = (zbx_uint64_t)atoi(row[3]);
	else if (0 == strcmp(mode, "stopped"))
		*value = 0 == atoi(row[5]) ? 0 : 1;
	else
		*value = (zbx_uint64_t)atoi(row[4]);

	ret = SUCCEED;
out:
	zbx_db_free_result(result);
	zbx_dbconn_close(db);
	zbx_dbconn_free(db);
#undef ZBX_TOPO_RUN_LOCK_TIMEOUT

	return ret;
}

/******************************************************************************
 *                                                                            *
 * Purpose: read the result of the native topology step from an LLD value    *
 *                                                                            *
 * Parameters: source - [IN] the parsed LLD value                             *
 *             result - [OUT] source_state and rows_dropped; rows_received is *
 *                            set to 0 (the caller counts the rows)           *
 *                                                                            *
 * Comments: LLD spec 2.25 sections 3.3 and 4.3 (D56): the step gives         *
 *           {"data":[...],"topology":{"source":"present"|"absent",           *
 *           "dropped":N}}. A bare array, an object without "topology" (a     *
 *           rule without the native step) or a value that is not one of      *
 *           these gives 0 unknown and 0 dropped.                             *
 *                                                                            *
 ******************************************************************************/
void	lld_topology_result_get(const zbx_jsonobj_t *source, zbx_lld_topo_result_t *result)
{
	const zbx_jsonobj_t	*topology, *value;

	memset(result, 0, sizeof(*result));

	if (NULL == source || ZBX_JSON_TYPE_OBJECT != source->type ||
			NULL == (topology = zbx_jsonobj_get_value(source, "topology")) ||
			ZBX_JSON_TYPE_OBJECT != topology->type)
	{
		return;
	}

	if (NULL != (value = zbx_jsonobj_get_value(topology, "source")) && ZBX_JSON_TYPE_STRING == value->type)
	{
		if (0 == strcmp(value->data.string, "present"))
			result->source_state = ZBX_LLD_TOPO_SOURCE_PRESENT;
		else if (0 == strcmp(value->data.string, "absent"))
			result->source_state = ZBX_LLD_TOPO_SOURCE_ABSENT;
	}

	if (NULL != (value = zbx_jsonobj_get_value(topology, "dropped")) && ZBX_JSON_TYPE_NUMBER == value->type &&
			0 <= value->data.number && INT_MAX >= value->data.number)
	{
		result->rows_dropped = (int)value->data.number;
	}
}

static int	lld_topology_snapshot_write(zbx_uint64_t itemid, zbx_uint64_t hostid, int topology_type, int now, int server_time,
		const char *rows_json, const char *hash, int rows_total, int rows_valid, const zbx_lld_topo_result_t *topo_result)
{
	zbx_db_result_t	result;
	zbx_db_row_t	db_row;
	int		exists = 0, same = 0, ret = SUCCEED, stored;

	result = zbx_db_select("select topology_type,rows_hash,clock from topo_lld_snapshot where itemid=" ZBX_FS_UI64, itemid);

	if (NULL != (db_row = zbx_db_fetch(result)))
	{
		stored = atoi(db_row[2]);

		/* the snapshot clock never goes back: a value older than the stored one (a delayed or replayed */
		/* send) changes nothing; an equal clock is accepted. A stored clock that is itself too far in  */
		/* the future (written before the future-timestamp rule) is not a clock to protect: the value   */
		/* replaces it.                                                                                 */
		if (stored > now && stored <= server_time + ZBX_LLD_TOPO_FUTURE_TOLERANCE)
		{
			zbx_db_free_result(result);

			/* 2.104 (FR-B D-19): the value is not used; the time and the reason are kept for the last run page */
			if (ZBX_DB_OK > zbx_db_execute("update topo_lld_snapshot set ignored_clock=%d,ignored_reason='older'"
					" where itemid=" ZBX_FS_UI64, now, itemid))
			{
				ret = FAIL;
			}

			return ret;
		}

		exists = 1;
		same = topology_type == atoi(db_row[0]) && 0 == strcmp(hash, db_row[1]);
	}

	zbx_db_free_result(result);

	if (1 == same)
	{
		/* identical data: only the observation time, the counters and the result of the collection move (model 2.156 */
		/* section 5.5 rule 5: [] with the source table and [] without it have the same hash)                        */
		if (ZBX_DB_OK > zbx_db_execute("update topo_lld_snapshot set clock=%d,rows_total=%d,rows_valid=%d,"
				"source_state=%d,rows_dropped=%d,rows_received=%d,"
				"ignored_clock=null,ignored_reason=null where itemid=" ZBX_FS_UI64, now, rows_total, rows_valid,
				topo_result->source_state, topo_result->rows_dropped, topo_result->rows_received, itemid))
		{
			ret = FAIL;
		}

		return ret;
	}

	if (1 == exists)
	{
		char	*sql = NULL, *rows_esc;
		size_t	sql_alloc = 0, sql_offset = 0;

		rows_esc = zbx_db_dyn_escape_string(rows_json);

		zbx_snprintf_alloc(&sql, &sql_alloc, &sql_offset,
				"update topo_lld_snapshot set hostid=" ZBX_FS_UI64 ",topology_type=%d,clock=%d,rows_hash='%s',"
				"rows_total=%d,rows_valid=%d,source_state=%d,rows_dropped=%d,rows_received=%d,rows_json='%s',"
				"ignored_clock=null,ignored_reason=null where itemid=" ZBX_FS_UI64,
				hostid, topology_type, now, hash, rows_total, rows_valid, topo_result->source_state,
				topo_result->rows_dropped, topo_result->rows_received, rows_esc, itemid);

		if (ZBX_DB_OK > zbx_db_execute("%s", sql))
			ret = FAIL;
		else
			zbx_topology_run_request("data");      /* other rows_hash or topology type: new rows (model 5.5 rule 5 does not apply) */

		zbx_free(sql);
		zbx_free(rows_esc);

		return ret;
	}

	zbx_db_insert_t	db_insert;

	zbx_db_insert_prepare(&db_insert, "topo_lld_snapshot", "itemid", "hostid", "topology_type", "clock", "rows_hash",
			"rows_json", "rows_total", "rows_valid", "source_state", "rows_dropped", "rows_received", (char *)NULL);
	zbx_db_insert_add_values(&db_insert, itemid, hostid, topology_type, now, hash, rows_json, rows_total, rows_valid,
			topo_result->source_state, topo_result->rows_dropped, topo_result->rows_received);

	if (ZBX_DB_OK > zbx_db_insert_execute(&db_insert))
		ret = FAIL;
	else
		zbx_topology_run_request("data");      /* a new snapshot */

	zbx_db_insert_clean(&db_insert);

	return ret;
}

/******************************************************************************
 *                                                                            *
 * Purpose: store the LLD rows of a rule with a topology type as a snapshot   *
 *                                                                            *
 * Parameters: itemid   - [IN] discovery rule                                 *
 *             hostid   - [IN] host of the rule                               *
 *             topology_type - [IN] topology type of the rule                 *
 *             lld_rows - [IN] rows that passed the LLD filter                *
 *             topo_result - [IN] the result of the collection (source state, *
 *                           rows dropped by the step, rows before the filter)*
 *             value_clock - [IN] the timestamp of the value (or the server time  *
 *                           when it has none)                                *
 *             server_time - [IN] the server time                             *
 *             info     - [OUT] problems to append to the rule's info text    *
 *                                                                            *
 * Comments: Called only after successful processing, so an empty row set is  *
 *           a valid snapshot and a failed rule never overwrites the last     *
 *           good one. A failure here must not affect prototype processing.   *
 *                                                                            *
 ******************************************************************************/
void	lld_topology_snapshot_update(zbx_uint64_t itemid, zbx_uint64_t hostid, int topology_type,
		const zbx_vector_lld_row_ptr_t *lld_rows, const zbx_lld_topo_result_t *topo_result, int value_clock,
		int server_time, char **info)
{
	const zbx_lld_topo_field_t	*contract = lld_topology_contract(topology_type);
	zbx_vector_lld_topo_row_ptr_t	rows;
	int				reasons[ZBX_LLD_TOPO_MAX_REASONS] = {0}, rows_total = lld_rows->values_num;
	char				*rows_json = NULL, hash[2 * ZBX_SHA256_DIGEST_SIZE + 1];
	unsigned char			digest[ZBX_SHA256_DIGEST_SIZE];
	size_t				alloc = 0, offset = 0;
	int				device_rows = 0;

	if (NULL == contract)
		return;

	/* topology-1-model.md "Snapshot rules" rule 9: a value dated too far ahead changes nothing; the rule stays supported */
	if (value_clock > server_time + ZBX_LLD_TOPO_FUTURE_TOLERANCE)
	{
		*info = zbx_dsprintf(*info, "Topology: value timestamp %d s in the future, ignored\n", value_clock - server_time);

		/* 2.104 (FR-B D-20): the time and the reason are kept for the last run page; a rule without a snapshot has no row to keep them in */
		(void)zbx_db_execute("update topo_lld_snapshot set ignored_clock=%d,ignored_reason='future' where itemid=" ZBX_FS_UI64,
				value_clock, itemid);

		return;
	}

	zbx_vector_lld_topo_row_ptr_create(&rows);

	for (int i = 0; i < lld_rows->values_num; i++)
	{
		zbx_lld_topo_row_t	*row;

		if (SUCCEED == lld_topology_row_build(topology_type, contract, lld_rows->values[i]->data, reasons, &row))
			zbx_vector_lld_topo_row_ptr_append(&rows, row);
	}

	/* DEVICE (LLD spec 2.19 section 3.5): one device has one identity, more than one valid row gives an empty snapshot */
	if (ZBX_LLD_TOPO_TYPE_DEVICE == topology_type && 1 < rows.values_num)
	{
		device_rows = rows.values_num;
		zbx_vector_lld_topo_row_ptr_clear_ext(&rows, lld_topology_row_free);
	}

	/* deterministic order: identical data always produces an identical hash */
	zbx_vector_lld_topo_row_ptr_sort(&rows, lld_topology_row_compare);

	zbx_chrcpy_alloc(&rows_json, &alloc, &offset, '[');

	for (int i = 0; i < rows.values_num; i++)
	{
		if (0 != i)
			zbx_chrcpy_alloc(&rows_json, &alloc, &offset, ',');

		zbx_strcpy_alloc(&rows_json, &alloc, &offset, rows.values[i]->json);
	}

	zbx_chrcpy_alloc(&rows_json, &alloc, &offset, ']');

	zbx_sha256_hash_len(rows_json, offset, (char *)digest);
	zbx_bin2hex(digest, sizeof(digest), hash, sizeof(hash));

	if (SUCCEED != lld_topology_snapshot_write(itemid, hostid, topology_type, value_clock, server_time, rows_json, hash, rows_total,
			rows.values_num, topo_result))
	{
		zabbix_log(LOG_LEVEL_WARNING, "cannot store topology snapshot of discovery rule " ZBX_FS_UI64,
				itemid);
	}

	if (0 != device_rows)
	{
		*info = zbx_dsprintf(*info, "Topology (DEVICE): %d rows, one expected\n", device_rows);
	}
	else if (rows.values_num != rows_total)
	{
		char	*text = NULL;

		lld_topology_reasons_format(contract, reasons, &text);

		*info = zbx_dsprintf(*info, "Topology (%s): %d of %d rows skipped: %s\n", lld_topology_type_name(topology_type),
				rows_total - rows.values_num, rows_total, ZBX_NULL2EMPTY_STR(text));
		zbx_free(text);
	}

	zbx_free(rows_json);
	zbx_vector_lld_topo_row_ptr_clear_ext(&rows, lld_topology_row_free);
	zbx_vector_lld_topo_row_ptr_destroy(&rows);
}

/*
 * topology-12 server executor prototype. This process deliberately only reads
 * snapshots and writes coordination state in topo_run; pass A and pass B are
 * marked, but topology reconciliation remains a stub in this task.
 */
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

static char	*topology_manager_reporter_mark(zbx_dbconn_t *work_db, zbx_dbconn_t *coord_db, const char *owner,
		zbx_uint64_t hostid, const char *host, const char *stage)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	zbx_json_t	json;
	char		*sql_esc, *mark;

	zbx_json_init(&json, ZBX_JSON_STAT_BUF_LEN);
	zbx_json_addstring(&json, "stage", stage, ZBX_JSON_TYPE_STRING);
	zbx_json_adduint64(&json, "hostid", hostid);
	zbx_json_addstring(&json, "host", host, ZBX_JSON_TYPE_STRING);
	zbx_json_addarray(&json, "snapshots");

	result = zbx_dbconn_select(work_db,
			"select s.itemid,i.name,s.rows_hash from topo_lld_snapshot s"
			" join items i on i.itemid=s.itemid and i.status=0 and i.topology_type=s.topology_type"
			" join hosts h on h.hostid=s.hostid and h.status=0"
			" where s.hostid=" ZBX_FS_UI64 " order by s.unit,s.topology_type,s.itemid", hostid);

	if (NULL == result)
	{
		zbx_json_free(&json);
		return NULL;
	}

	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_uint64_t itemid;
		ZBX_STR2UINT64(itemid, row[0]);
		zbx_json_addobject(&json, NULL);
		zbx_json_adduint64(&json, "itemid", itemid);
		zbx_json_addstring(&json, "name", row[1], ZBX_JSON_TYPE_STRING);
		zbx_json_addstring(&json, "snapshot_key", row[0], ZBX_JSON_TYPE_STRING);
		zbx_json_addstring(&json, "rows_hash", row[2], ZBX_JSON_TYPE_STRING);
		zbx_json_close(&json);
	}

	zbx_db_free_result(result);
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

static int	topology_manager_finish(zbx_dbconn_t *db, const char *owner, const char *reason, const char *status)
{
	char	*owner_esc, *status_esc, *error_esc = NULL, *summary_esc;
	int	ret;
	const char	*error = 0 == strcmp(status, "error") ? "The topology manager stub could not read a reporter snapshot" : "";

	owner_esc = zbx_dbconn_dyn_escape_string(db, owner);
	status_esc = zbx_dbconn_dyn_escape_string(db, status);
	error_esc = zbx_dbconn_dyn_escape_string(db, error);
	summary_esc = zbx_dbconn_dyn_escape_string(db, "{\"executor\":\"c-skeleton\"}");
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
		zbx_uint64_t hostid, const char *host, const char *stage, int *last_heartbeat)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	char		*mark, failpoint[128];
	int		tick;

	tick = topology_manager_tick(coord_db, owner, last_heartbeat);
	if (0 == tick)
		return 0;
	if (FAIL == tick)
		return FAIL;
	mark = topology_manager_reporter_mark(work_db, coord_db, owner, hostid, host, stage);
	if (NULL == mark)
		return FAIL;

	zbx_snprintf(failpoint, sizeof(failpoint), "reporter:" ZBX_FS_UI64 ":%s", hostid, stage);
	(void)topology_manager_debug_crash(failpoint);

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

	result = zbx_dbconn_select(work_db,
			"select s.rows_json from topo_lld_snapshot s join items i on i.itemid=s.itemid"
			" and i.status=0 and i.topology_type=s.topology_type"
			" join hosts h on h.hostid=s.hostid and h.status=0"
			" where s.hostid=" ZBX_FS_UI64 " order by s.unit,s.topology_type,s.itemid", hostid);
	zbx_free(mark);
	if (NULL == result)
		return FAIL;
	while (NULL != (row = zbx_db_fetch(result)))
	{
		ZBX_UNUSED(row);
		tick = topology_manager_tick(coord_db, owner, last_heartbeat);
		if (0 == tick || FAIL == tick)
		{
			zbx_db_free_result(result);
			return tick;
		}
	}
	zbx_db_free_result(result);
	if (0 == ZBX_IS_RUNNING())
		return 0;
	(void)topology_manager_debug_crash("between_reporter_steps");

	return SUCCEED;
}

static int	topology_manager_run(zbx_dbconn_t *work_db, zbx_dbconn_t *coord_db, const char *owner,
		int request_at, const char *reason, const char *requested_by)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	zbx_vector_uint64_t	hostids;
	zbx_vector_str_t	hosts;
	int		last_heartbeat = (int)time(NULL), status = SUCCEED;

	ZBX_UNUSED(request_at);
	ZBX_UNUSED(requested_by);
	zbx_vector_uint64_create(&hostids);
	zbx_vector_str_create(&hosts);

	result = zbx_dbconn_select(work_db,
		"select distinct h.hostid,h.name from hosts h join topo_lld_snapshot s on s.hostid=h.hostid"
			" join items i on i.itemid=s.itemid and i.status=0 and i.topology_type=s.topology_type"
			" where h.status=0 order by h.hostid");
	if (NULL == result)
		status = FAIL;
	else
	{
		while (NULL != (row = zbx_db_fetch(result)))
		{
			zbx_uint64_t hostid;
			ZBX_STR2UINT64(hostid, row[0]);
			zbx_vector_uint64_append(&hostids, hostid);
			zbx_vector_str_append(&hosts, zbx_strdup(NULL, row[1]));
		}
		zbx_db_free_result(result);
	}

	for (int i = 0; SUCCEED == status && i < hostids.values_num; i++)
	{
		for (int phase = 0; phase < 2 && SUCCEED == status; phase++)
		{
			const char *stage = 0 == phase ? "passA" : "passB";
			status = topology_manager_step(work_db, coord_db, owner, hostids.values[i], hosts.values[i],
					stage, &last_heartbeat);
		}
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
		if (SUCCEED != topology_manager_restore_request(coord_db, owner, request_at, reason, requested_by))
			return FAIL;
		return 0;
	}

	if (FAIL == status)
	{
		if (SUCCEED == topology_manager_row_owned(coord_db, owner))
			(void)topology_manager_finish(coord_db, owner, reason, "error");
		return FAIL;
	}

	return topology_manager_finish(coord_db, owner, reason, "done");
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

	/* Child process entry points remain alive until the main process finishes its shutdown. */
	while (1)
		zbx_sleep(SEC_PER_MIN);
}
