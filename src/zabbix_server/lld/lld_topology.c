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
#include "zbxcacheconfig.h"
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

/* topo_lld_snapshot.mib_state (model 2.167 section 5.4, D81); 0 is not checked: a rule without the native step */
#define ZBX_LLD_TOPO_MIB_FOUND		1
#define ZBX_LLD_TOPO_MIB_NOT_FOUND	2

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
static char	*lld_topology_macro_get(const zbx_lld_entry_t *entry, const zbx_lld_topo_proto_t *proto, const char *macro)
{
	char	*value = NULL;

	/* a topology prototype (task 210) maps this contract macro to a text with LLD macros or to a constant; a macro that it does not map keeps the contract macro */
	if (NULL != proto)
	{
		for (int i = 0; i < proto->macros.values_num; i++)
		{
			if (0 != strcmp(proto->macros.values[i], macro))
				continue;

			value = zbx_strdup(NULL, proto->values.values[i]);
			(void)zbx_substitute_lld_macros(&value, entry, ZBX_MACRO_ANY, NULL, 0);

			if ('\0' == *value)
				zbx_free(value);

			return value;
		}
	}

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
		const zbx_lld_entry_t *entry, const zbx_lld_topo_proto_t *proto, int *reasons, zbx_lld_topo_row_t **row)
{
	char		*values[ZBX_LLD_TOPO_MAX_FIELDS] = {NULL};
	zbx_uint64_t	numbers[ZBX_LLD_TOPO_MAX_FIELDS] = {0}, if_index = 0;
	int		n, ret = SUCCEED, group_ok[3] = {0}, group_seen[3] = {0};
	struct zbx_json	j;

	for (n = 0; NULL != contract[n].macro; n++)
	{
		values[n] = lld_topology_macro_get(entry, proto, contract[n].macro);

		if (NULL == values[n] && 0 == strcmp(contract[n].field, "if_index") &&
				ZBX_LLD_TOPO_TYPE_PORTS == topology_type)
		{
			values[n] = lld_topology_macro_get(entry, NULL, ZBX_LLD_TOPO_SNMPINDEX_MACRO);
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
 * Purpose: one number of the top level of the run summary                    *
 *                                                                            *
 * Parameters: jp   - [IN] the summary (JSON object)                          *
 *             name - [IN] the key: devices_created, links_superseded         *
 *                                                                            *
 * Return value: the number; 0 when the key is not there or not a number     *
 *                                                                            *
 ******************************************************************************/
static zbx_uint64_t	topology_summary_number(const struct zbx_json_parse *jp, const char *name)
{
	char		buf[MAX_ID_LEN + 1];
	zbx_uint64_t	value;

	if (SUCCEED != zbx_json_value_by_name(jp, name, buf, sizeof(buf), NULL) ||
			SUCCEED != zbx_is_uint64(buf, &value))
	{
		return 0;
	}

	return value;
}

/* the outcomes of an observation (model section 7.2) in the order of zbx_dc_topology_run_t.observations[]; fdb_not_used is release 3 and not counted */
static const char	*topo_outcomes[ZBX_DC_TOPO_OUTCOMES_NUM] = {"applied", "device_only", "conflict", "ambiguous",
		"local_port_unresolved", "old_snapshot", "port_limit", "shadowed"};

/******************************************************************************
 *                                                                            *
 * Purpose: the sum of the numbers of an object of the run summary            *
 *                                                                            *
 * Parameters: jp   - [IN] the summary (JSON object)                          *
 *             name - [IN] the key of the object: reporters_skipped           *
 *                                                                            *
 * Return value: the sum of its numbers (the reasons of the skipped           *
 *               reporters); 0 when the key is not there, or the value is an  *
 *               empty list ([], the form of an empty map in PHP)             *
 *                                                                            *
 ******************************************************************************/
static zbx_uint64_t	topology_summary_sum(const struct zbx_json_parse *jp, const char *name)
{
	struct zbx_json_parse	jp_map;
	const char		*p = NULL;
	char			key[MAX_STRING_LEN], buf[MAX_ID_LEN + 1];
	zbx_uint64_t		sum = 0, value;
	zbx_json_type_t		type;

	if (SUCCEED != zbx_json_brackets_by_name(jp, name, &jp_map))
		return 0;

	while (NULL != (p = zbx_json_pair_next(&jp_map, p, key, sizeof(key))))
	{
		if (NULL != zbx_json_decodevalue(p, buf, sizeof(buf), &type) && SUCCEED == zbx_is_uint64(buf, &value))
			sum += value;
	}

	return sum;
}

/******************************************************************************
 *                                                                            *
 * Purpose: reads the run row into the copy of the configuration cache        *
 *                                                                            *
 * Comments: Model 2.160 section 6.1 "Internal item" (D60 item 2): timer #1   *
 *           calls it every 5 seconds over its own database connection; the   *
 *           item zabbix[topology,<mode>] reads the copy and opens no         *
 *           connection. One row by primary key, without the summary; the     *
 *           summary is read only when a run has ended done since the last    *
 *           read (status done with another run_id): devices_created and      *
 *           links_superseded of the last run that ended done (2.159; Dima,   *
 *           answer 2 of report 176), and (0.5, D88) links_created, the sum   *
 *           of reporters_skipped and the observations per outcome; 0 before  *
 *           the first run, 0 for a key that the summary lacks. A run that    *
 *           failed does not change them (a failed stage is rolled back), nor *
 *           does a run that works (its row has no summary); lastrun is still *
 *           the end of any run.                                              *
 *                                                                            *
 ******************************************************************************/
void	zbx_topology_run_read(void)
{
	zbx_db_result_t		result;
	zbx_db_row_t		row;
	zbx_dc_topology_run_t	run;

	zbx_dc_topology_run_get(&run);
	run.clock = (int)time(NULL);

	if (NULL == (result = zbx_db_select("select status,heartbeat,requested_at,finished_at,executor_seen_at,run_id,"
			"automatic_runs_stopped from topo_run where id=1")))
	{
		run.state = ZBX_DC_TOPO_RUN_NO_ROW;
		goto out;
	}

	if (NULL == (row = zbx_db_fetch(result)))
	{
		zbx_db_free_result(result);
		run.state = ZBX_DC_TOPO_RUN_NO_ROW;
		goto out;
	}

	if (0 == strcmp(row[0], "running"))
		run.status = ZBX_DC_TOPO_STATUS_RUNNING;
	else if (0 == strcmp(row[0], "done"))
		run.status = ZBX_DC_TOPO_STATUS_DONE;
	else if (0 == strcmp(row[0], "error"))
		run.status = ZBX_DC_TOPO_STATUS_ERROR;
	else if (0 == strcmp(row[0], "interrupted"))
		run.status = ZBX_DC_TOPO_STATUS_INTERRUPTED;
	else
		run.status = ZBX_DC_TOPO_STATUS_IDLE;

	run.heartbeat = atoi(row[1]);
	run.requested_at = atoi(row[2]);
	run.finished_at = atoi(row[3]);
	run.executor_seen_at = atoi(row[4]);
	run.automatic_runs_stopped = 0 == atoi(row[6]) ? 0 : 1;

	if (ZBX_DC_TOPO_STATUS_DONE == run.status &&
			(ZBX_DC_TOPO_RUN_READ != run.state || 0 != strcmp(run.run_id, row[5])))
	{
		zbx_db_result_t	summary_result;
		zbx_db_row_t	summary_row;

		zbx_strlcpy(run.run_id, row[5], sizeof(run.run_id));
		run.devices_created = 0;
		run.links_superseded = 0;
		run.links_created = 0;
		run.reporters_skipped = 0;
		memset(run.observations, 0, sizeof(run.observations));

		/* the run that ended: its summary, read once */
		if (NULL != (summary_result = zbx_db_select("select summary from topo_run where id=1")))
		{
			struct zbx_json_parse	jp;

			if (NULL != (summary_row = zbx_db_fetch(summary_result)) &&
					SUCCEED != zbx_db_is_null(summary_row[0]) &&
					SUCCEED == zbx_json_open(summary_row[0], &jp))
			{
				struct zbx_json_parse	jp_obs;

				run.devices_created = topology_summary_number(&jp, "devices_created");
				run.links_superseded = topology_summary_number(&jp, "links_superseded");
				run.links_created = topology_summary_number(&jp, "links_created");
				run.reporters_skipped = topology_summary_sum(&jp, "reporters_skipped");

				/* the observations of the run per outcome (model 7.2); an outcome that the summary lacks is 0 */
				if (SUCCEED == zbx_json_brackets_by_name(&jp, "observations", &jp_obs))
				{
					for (int i = 0; i < ZBX_DC_TOPO_OUTCOMES_NUM; i++)
						run.observations[i] = topology_summary_number(&jp_obs, topo_outcomes[i]);
				}
			}

			zbx_db_free_result(summary_result);
		}
	}

	zbx_db_free_result(result);
	run.state = ZBX_DC_TOPO_RUN_READ;
out:
	zbx_dc_topology_run_set(&run);
}

/******************************************************************************
 *                                                                            *
 * Purpose: the value of the internal item zabbix[topology,<mode>,<outcome>]  *
 *                                                                            *
 * Parameters: mode    - [IN] request_wait (default, empty), status, lastrun, *
 *                            executor_lastaccess, devices_created,           *
 *                            links_superseded, links_created,                *
 *                            reporters_skipped, observations, stopped        *
 *             outcome - [IN] an outcome of model 7.2, only with the mode     *
 *                            observations (D88); empty: all observations     *
 *             value   - [OUT] the value                                      *
 *             error - [OUT] the message when the item is not supported       *
 *                                                                            *
 * Comments: Model 2.160 section 6.1 "Internal item" (D55, D59, D60): read    *
 *           from the copy of the run row that timer #1 keeps in the          *
 *           configuration cache (zbx_topology_run_read()); no database       *
 *           connection. request_wait is computed now from the copied         *
 *           requested_at. status: 0 idle, 1 running, 2 done, 3 error; a      *
 *           running row whose heartbeat is older than the lock timeout (120  *
 *           s) is an error, as the run summary of the frontend says.         *
 *                                                                            *
 ******************************************************************************/
int	zbx_topology_run_get(const char *mode, const char *outcome, zbx_uint64_t *value, char **error)
{
#define ZBX_TOPO_RUN_LOCK_TIMEOUT	120
	zbx_dc_topology_run_t	run;
	int			now = (int)time(NULL), outcome_index = ZBX_DC_TOPO_OUTCOMES_NUM;

	if ('\0' != *mode && 0 != strcmp(mode, "request_wait") && 0 != strcmp(mode, "status") &&
			0 != strcmp(mode, "lastrun") && 0 != strcmp(mode, "executor_lastaccess") &&
			0 != strcmp(mode, "devices_created") && 0 != strcmp(mode, "links_superseded") &&
			0 != strcmp(mode, "links_created") && 0 != strcmp(mode, "reporters_skipped") &&
			0 != strcmp(mode, "observations") && 0 != strcmp(mode, "stopped"))
	{
		*error = zbx_strdup(NULL, "Invalid second parameter.");
		return FAIL;
	}

	/* D88: the third parameter is an outcome of model 7.2 and is accepted only with the mode observations; empty is all observations */
	if ('\0' != *outcome)
	{
		if (0 != strcmp(mode, "observations"))
		{
			*error = zbx_strdup(NULL, "Invalid third parameter: the outcome is accepted only with the mode \"observations\".");
			return FAIL;
		}

		for (outcome_index = 0; outcome_index < ZBX_DC_TOPO_OUTCOMES_NUM; outcome_index++)
		{
			if (0 == strcmp(outcome, topo_outcomes[outcome_index]))
				break;
		}

		if (ZBX_DC_TOPO_OUTCOMES_NUM == outcome_index)
		{
			*error = zbx_dsprintf(NULL, "Invalid third parameter: unknown outcome \"%s\" (one of: applied, device_only, conflict,"
					" ambiguous, local_port_unresolved, old_snapshot, port_limit, shadowed).", outcome);
			return FAIL;
		}
	}

	zbx_dc_topology_run_get(&run);

	if (ZBX_DC_TOPO_RUN_UNKNOWN == run.state)
	{
		*error = zbx_strdup(NULL, "The topology run state is not read yet.");
		return FAIL;
	}

	if (ZBX_DC_TOPO_RUN_NO_ROW == run.state)
	{
		*error = zbx_strdup(NULL, "Cannot read the topology run state: is the table topo_run there, with its row?");
		return FAIL;
	}

	if ('\0' == *mode || 0 == strcmp(mode, "request_wait"))
	{
		*value = 0 == run.requested_at || run.requested_at > now ? 0 : (zbx_uint64_t)(now - run.requested_at);
	}
	else if (0 == strcmp(mode, "status"))
	{
		if (ZBX_DC_TOPO_STATUS_RUNNING == run.status && ZBX_TOPO_RUN_LOCK_TIMEOUT < now - run.heartbeat)
			*value = ZBX_DC_TOPO_STATUS_ERROR;
		else
			*value = run.status;
	}
	else if (0 == strcmp(mode, "lastrun"))
		*value = (zbx_uint64_t)run.finished_at;
	else if (0 == strcmp(mode, "executor_lastaccess"))
		*value = (zbx_uint64_t)run.executor_seen_at;
	else if (0 == strcmp(mode, "devices_created"))
		*value = run.devices_created;
	else if (0 == strcmp(mode, "stopped"))
		*value = 0 == run.automatic_runs_stopped ? 0 : 1;
	else if (0 == strcmp(mode, "links_created"))
		*value = run.links_created;
	else if (0 == strcmp(mode, "reporters_skipped"))
		*value = run.reporters_skipped;
	else if (0 == strcmp(mode, "observations"))
	{
		if (ZBX_DC_TOPO_OUTCOMES_NUM != outcome_index)
		{
			*value = run.observations[outcome_index];
		}
		else
		{
			*value = 0;

			for (int i = 0; i < ZBX_DC_TOPO_OUTCOMES_NUM; i++)
				*value += run.observations[i];
		}
	}
	else
		*value = run.links_superseded;
#undef ZBX_TOPO_RUN_LOCK_TIMEOUT

	return SUCCEED;
}

/******************************************************************************
 *                                                                            *
 * Purpose: read the result of the native topology step from an LLD value    *
 *                                                                            *
 * Parameters: source - [IN] the parsed LLD value                             *
 *             result - [OUT] mib_state and rows_dropped; rows_received is    *
 *                            set to 0 (the caller counts the rows)           *
 *                                                                            *
 * Comments: LLD spec 2.27 sections 3.3 and 4.3 (D56, D81): the step gives    *
 *           {"data":[...],"topology":{"mib":"found"|"not_found",             *
 *           "dropped":N}}. A bare array, an object without "topology" (a     *
 *           rule without the native step), a "topology" without a valid      *
 *           "mib" (also the old key "source": no release has it) or a value  *
 *           that is not one of these gives 0 not checked and 0 dropped:      *
 *           "dropped" means something only when the MIB was checked.        *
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

	if (NULL != (value = zbx_jsonobj_get_value(topology, "mib")) && ZBX_JSON_TYPE_STRING == value->type)
	{
		if (0 == strcmp(value->data.string, "found"))
			result->mib_state = ZBX_LLD_TOPO_MIB_FOUND;
		else if (0 == strcmp(value->data.string, "not_found"))
			result->mib_state = ZBX_LLD_TOPO_MIB_NOT_FOUND;
	}

	if (0 == result->mib_state)
		return;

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
		/* section 5.5 rule 5: [] with the MIB and [] without it have the same hash)                        */
		if (ZBX_DB_OK > zbx_db_execute("update topo_lld_snapshot set clock=%d,rows_total=%d,rows_valid=%d,"
				"mib_state=%d,rows_dropped=%d,rows_received=%d,"
				"ignored_clock=null,ignored_reason=null where itemid=" ZBX_FS_UI64, now, rows_total, rows_valid,
				topo_result->mib_state, topo_result->rows_dropped, topo_result->rows_received, itemid))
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
				"rows_total=%d,rows_valid=%d,mib_state=%d,rows_dropped=%d,rows_received=%d,rows_json='%s',"
				"ignored_clock=null,ignored_reason=null where itemid=" ZBX_FS_UI64,
				hostid, topology_type, now, hash, rows_total, rows_valid, topo_result->mib_state,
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
			"rows_json", "rows_total", "rows_valid", "mib_state", "rows_dropped", "rows_received", (char *)NULL);
	zbx_db_insert_add_values(&db_insert, itemid, hostid, topology_type, now, hash, rows_json, rows_total, rows_valid,
			topo_result->mib_state, topo_result->rows_dropped, topo_result->rows_received);

	if (ZBX_DB_OK > zbx_db_insert_execute(&db_insert))
		ret = FAIL;
	else
		zbx_topology_run_request("data");      /* a new snapshot */

	zbx_db_insert_clean(&db_insert);

	return ret;
}

/******************************************************************************
 *                                                                            *
 * Purpose: load the topology prototype of a discovery rule (task 210)        *
 *                                                                            *
 * Return value: SUCCEED - the rule has a prototype, proto is filled          *
 *               FAIL    - no prototype (the Topology type of the rule rules) *
 *                                                                            *
 ******************************************************************************/
int	lld_topology_proto_load(zbx_uint64_t itemid, zbx_lld_topo_proto_t *proto)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	zbx_uint64_t	protoid;
	int		source;
	char		*source_macro = NULL;

	zbx_vector_str_create(&proto->macros);
	zbx_vector_str_create(&proto->values);
	proto->kind = 0;
	proto->discover = 0;

	result = zbx_db_select("select topology_prototypeid,kind,source,source_macro,discover from topology_prototype"
			" where itemid=" ZBX_FS_UI64, itemid);

	if (NULL == (row = zbx_db_fetch(result)))
	{
		zbx_db_free_result(result);
		lld_topology_proto_clear(proto);

		return FAIL;
	}

	ZBX_STR2UINT64(protoid, row[0]);
	proto->kind = atoi(row[1]);
	source = atoi(row[2]);
	source_macro = zbx_strdup(NULL, row[3]);
	proto->discover = atoi(row[4]);
	zbx_db_free_result(result);

	/* the source of a Neighbor row: LLDP or CDP is a constant, "from a macro" is the text of the prototype; none keeps {#SOURCE} */
	if (ZBX_LLD_TOPO_TYPE_NEIGHBORS == proto->kind)
	{
		if (1 == source)
		{
			zbx_vector_str_append(&proto->macros, zbx_strdup(NULL, "{#SOURCE}"));
			zbx_vector_str_append(&proto->values, zbx_strdup(NULL, "lldp"));
		}
		else if (2 == source)
		{
			zbx_vector_str_append(&proto->macros, zbx_strdup(NULL, "{#SOURCE}"));
			zbx_vector_str_append(&proto->values, zbx_strdup(NULL, "cdp"));
		}
		else if ('\0' != *source_macro)
		{
			zbx_vector_str_append(&proto->macros, zbx_strdup(NULL, "{#SOURCE}"));
			zbx_vector_str_append(&proto->values, zbx_strdup(NULL, source_macro));
		}
	}

	zbx_free(source_macro);

	result = zbx_db_select("select name,value from topology_prototype_field where topology_prototypeid=" ZBX_FS_UI64
			" order by topology_prototype_fieldid", protoid);

	while (NULL != (row = zbx_db_fetch(result)))
	{
		/* an empty field is not mapped: the contract macro of the row stays */
		if ('\0' == *row[1])
			continue;

		/* a field set in the prototype wins over the source of a Neighbor */
		int	found = 0;

		for (int i = 0; i < proto->macros.values_num; i++)
		{
			if (0 == strcmp(proto->macros.values[i], row[0]))
			{
				zbx_free(proto->values.values[i]);
				proto->values.values[i] = zbx_strdup(NULL, row[1]);
				found = 1;
				break;
			}
		}

		if (0 == found)
		{
			zbx_vector_str_append(&proto->macros, zbx_strdup(NULL, row[0]));
			zbx_vector_str_append(&proto->values, zbx_strdup(NULL, row[1]));
		}
	}
	zbx_db_free_result(result);

	return SUCCEED;
}

void	lld_topology_proto_clear(zbx_lld_topo_proto_t *proto)
{
	zbx_vector_str_clear_ext(&proto->macros, zbx_str_free);
	zbx_vector_str_clear_ext(&proto->values, zbx_str_free);
	zbx_vector_str_destroy(&proto->macros);
	zbx_vector_str_destroy(&proto->values);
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
		int server_time, char **info, const zbx_lld_topo_proto_t *proto)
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

		if (SUCCEED == lld_topology_row_build(topology_type, contract, lld_rows->values[i]->data, proto, reasons, &row))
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
