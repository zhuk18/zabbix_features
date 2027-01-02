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

#include "../topology/topology_normalize.h"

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
 * A discovery rule with a topology prototype (table topology_prototype) writes the rows that survived the LLD filter into topo_lld_row
 * (the header of the rule in topo_lld_snapshot), as objects with normalized field names. Each row has a type, device, port or neighbor
 * (model 5.1, D189). The topology prototype makes the device and port rows, and with "neighbors" on the neighbor rows (D209); a row that no
 * prototype takes, or whose prototype has "Discover" off, is not used.
 *
 * The contract table below MUST be kept in sync with ui/include/classes/topology/CTopologySection.php (macros,
 * required fields and "one of" groups) and with the field names that the run reads (src/zabbix_server/topology/).
 *
 * A change here needs the same change in ui/include/classes/topology/CTopologySection.php, a case in
 * database/topology/discovery/row_contract_cases.json, and the level 1 test test_contract_tables.php green.
 */

#define ZBX_TOPOLOGY_SECTION_PORT		1
#define ZBX_TOPOLOGY_SECTION_NEIGHBOR	2
#define ZBX_TOPOLOGY_SECTION_LEARNED_MACS	3
#define ZBX_TOPOLOGY_SECTION_LAG		4
#define ZBX_TOPOLOGY_SECTION_DEVICE	5
#define ZBX_TOPOLOGY_SECTION_ADDRESS	6


#define ZBX_LLD_TOPO_STR	0	/* emitted as JSON string */
#define ZBX_LLD_TOPO_UINT	1	/* emitted as JSON number; a non-numeric value invalidates the row */
#define ZBX_LLD_TOPO_IP		2	/* an IPv4 or IPv6 address, emitted in the normal form; another value invalidates the row */
#define ZBX_LLD_TOPO_PREFIX	3	/* the prefix length of the address before it: emitted as a number when it fits, else left out */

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

/* topo_lld_snapshot.mib_state (model 2.167 section 5.4, D81); 0 is not checked: a rule without the template script */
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
	{"{#REM_SYS_DESC}",	"rem_sys_desc",		ZBX_LLD_TOPO_STR,	0, 0, NULL},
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

/* ADDRESS (topology-1-model.md §5.2, D253): one IP address of a port of the reporter; the run does not read these rows. The prefix stands after the address */
static const zbx_lld_topo_field_t	topo_address[] = {
	{"{#IP_ADDRESS}",	"ip_address",		ZBX_LLD_TOPO_IP,	1, 0, NULL},
	{"{#IFINDEX}",		"if_index",		ZBX_LLD_TOPO_UINT,	1, 0, NULL},
	{"{#IP_PREFIX}",	"ip_prefix",		ZBX_LLD_TOPO_PREFIX,	0, 0, NULL},
	{NULL, NULL, 0, 0, 0, NULL}
};

/* {#SNMPINDEX} stands in for a missing {#IFINDEX} for PORTS only: stock IF-MIB discovery emits it as the ifIndex. */
/* For other topology types it is a different table index (for NEIGHBORS - TimeMark.LocalPortNum.RemIndex).          */
#define ZBX_LLD_TOPO_SNMPINDEX_MACRO	"{#SNMPINDEX}"

#define ZBX_LLD_TOPO_TYPES_NUM		4	/* port, neighbor, device, address */

/* the name of a row type in the Info lines (LLD spec section 3.5) */
static const char	*lld_topology_section_name(int section)
{
	switch (section)
	{
		case ZBX_TOPOLOGY_SECTION_PORT:
			return "Port";
		case ZBX_TOPOLOGY_SECTION_NEIGHBOR:
			return "Neighbor";
		case ZBX_TOPOLOGY_SECTION_DEVICE:
			return "Device";
		case ZBX_TOPOLOGY_SECTION_ADDRESS:
			return "Address";
		default:
			return "";
	}
}

/* the row type that {#TOPOLOGY.TYPE} names (model 5.1); 0: none of them */
static int	lld_topology_section_by_value(const char *value)
{
	if (0 == strcmp(value, "port"))
		return ZBX_TOPOLOGY_SECTION_PORT;

	if (0 == strcmp(value, "neighbor"))
		return ZBX_TOPOLOGY_SECTION_NEIGHBOR;

	if (0 == strcmp(value, "device"))
		return ZBX_TOPOLOGY_SECTION_DEVICE;

	if (0 == strcmp(value, "address"))
		return ZBX_TOPOLOGY_SECTION_ADDRESS;

	return 0;
}

static const zbx_lld_topo_field_t	*lld_topology_contract(int section)
{
	switch (section)
	{
		case ZBX_TOPOLOGY_SECTION_PORT:
			return topo_ports;
		case ZBX_TOPOLOGY_SECTION_NEIGHBOR:
			return topo_neighbors;
		case ZBX_TOPOLOGY_SECTION_LEARNED_MACS:
			return topo_learned_macs;
		case ZBX_TOPOLOGY_SECTION_LAG:
			return topo_lag;
		case ZBX_TOPOLOGY_SECTION_DEVICE:
			return topo_device;
		case ZBX_TOPOLOGY_SECTION_ADDRESS:
			return topo_address;
		default:
			return NULL;
	}
}

typedef struct
{
	int		section;
	zbx_uint64_t	if_index;
	char		*json;
	char		*key;		/* the raw key of the observation (task 213): stable across polls, from the row as LLD sees it */
	char		*name;		/* the name of the observation */
}
zbx_lld_topo_row_t;

static int	lld_topology_row_compare(const void *d1, const void *d2)
{
	const zbx_lld_topo_row_t	*r1 = *(const zbx_lld_topo_row_t * const *)d1;
	const zbx_lld_topo_row_t	*r2 = *(const zbx_lld_topo_row_t * const *)d2;

	ZBX_RETURN_IF_NOT_EQUAL(r1->section, r2->section);
	ZBX_RETURN_IF_NOT_EQUAL(r1->if_index, r2->if_index);

	return strcmp(r1->json, r2->json);
}

/* rows are unique per (section, raw key): the hashsets below keep pointers to rows */
static zbx_hash_t	lld_topology_row_key_hash(const void *data)
{
	const zbx_lld_topo_row_t	*row = *(const zbx_lld_topo_row_t * const *)data;

	return ZBX_DEFAULT_STRING_HASH_ALGO(row->key, strlen(row->key), (zbx_hash_t)row->section);
}

static int	lld_topology_row_key_compare(const void *d1, const void *d2)
{
	const zbx_lld_topo_row_t	*r1 = *(const zbx_lld_topo_row_t * const *)d1;
	const zbx_lld_topo_row_t	*r2 = *(const zbx_lld_topo_row_t * const *)d2;

	ZBX_RETURN_IF_NOT_EQUAL(r1->section, r2->section);

	return strcmp(r1->key, r2->key);
}

ZBX_PTR_VECTOR_DECL(lld_topo_row_ptr, zbx_lld_topo_row_t *)
ZBX_PTR_VECTOR_IMPL(lld_topo_row_ptr, zbx_lld_topo_row_t *)

static void	lld_topology_row_free(zbx_lld_topo_row_t *row)
{
	zbx_free(row->json);
	zbx_free(row->key);
	zbx_free(row->name);
	zbx_free(row);
}

/* the value of a field of the contract by its field name; NULL when the row has none */
static const char	*lld_topology_field_value(const zbx_lld_topo_field_t *contract, char **values, const char *field)
{
	for (int n = 0; NULL != contract[n].macro; n++)
	{
		if (0 == strcmp(contract[n].field, field))
			return values[n];
	}

	return NULL;
}

/* the first of the fields that the row has (a value that is not empty) */
static const char	*lld_topology_first(const zbx_lld_topo_field_t *contract, char **values, const char *f1, const char *f2,
		const char *f3, const char *f4)
{
	const char	*fields[4] = {f1, f2, f3, f4}, *v;

	for (int i = 0; i < 4 && NULL != fields[i]; i++)
	{
		if (NULL != (v = lld_topology_field_value(contract, values, fields[i])) && '\0' != *v)
			return v;
	}

	return NULL;
}

/* A key longer than the column is replaced by the hash of its text (task 213); the same text always gives the same key. */
#define ZBX_LLD_TOPO_KEY_LEN	400

static char	*lld_topology_key_fit(char *key)
{
	unsigned char	digest[ZBX_SHA256_DIGEST_SIZE];
	char		hex[2 * ZBX_SHA256_DIGEST_SIZE + 1];

	if (strlen(key) <= ZBX_LLD_TOPO_KEY_LEN)
		return key;

	zbx_sha256_hash_len(key, strlen(key), (char *)digest);
	zbx_bin2hex(digest, sizeof(digest), hex, sizeof(hex));
	zbx_free(key);

	return zbx_dsprintf(NULL, "h:%s", hex);
}

/* The raw key of an observation per section (reviews/observations-as-objects-2026-12-14.md section 10 item 1): LLDP the local port number, the remote chassis type and value, the remote */
/* port; CDP the local if_index, the remote name, the remote port; where a row has no chassis the identity falls back to the address, then the name (the run's remote_key);        */
/* Ports and LAG the if_index; learned MACs the if_index, the MAC and the VLAN; Device one constant. The values are those of the built row. */
static char	*lld_topology_key_default(int section, const zbx_lld_topo_field_t *contract, char **values)
{
	const char	*local, *ident, *port, *source, *ctype;

	switch (section)
	{
		case ZBX_TOPOLOGY_SECTION_PORT:
		case ZBX_TOPOLOGY_SECTION_LAG:
			return zbx_dsprintf(NULL, "%s", ZBX_NULL2EMPTY_STR(lld_topology_field_value(contract, values, "if_index")));
		case ZBX_TOPOLOGY_SECTION_LEARNED_MACS:
			return zbx_dsprintf(NULL, "%s/%s/%s", ZBX_NULL2EMPTY_STR(lld_topology_field_value(contract, values, "if_index")),
					ZBX_NULL2EMPTY_STR(lld_topology_field_value(contract, values, "mac")),
					ZBX_NULL2EMPTY_STR(lld_topology_field_value(contract, values, "vlan")));
		case ZBX_TOPOLOGY_SECTION_DEVICE:
			return zbx_strdup(NULL, "device");
		case ZBX_TOPOLOGY_SECTION_ADDRESS:
			return zbx_strdup(NULL, ZBX_NULL2EMPTY_STR(lld_topology_field_value(contract, values, "ip_address")));
		default:
			break;
	}

	source = ZBX_NULL2STR(lld_topology_field_value(contract, values, "source"));
	port = ZBX_NULL2EMPTY_STR(lld_topology_field_value(contract, values, "rem_port"));

	if (0 == strcmp(source, "cdp"))
	{
		local = lld_topology_first(contract, values, "if_index", "loc_port_num", "if_name", NULL);
		ident = lld_topology_first(contract, values, "rem_sysname", "rem_mgmt_ip", "rem_chassis", "rem_man_addrs");

		return lld_topology_key_fit(zbx_dsprintf(NULL, "%s/%s/%s", ZBX_NULL2EMPTY_STR(local), ZBX_NULL2EMPTY_STR(ident), port));
	}

	local = lld_topology_first(contract, values, "loc_port_num", "if_index", "if_name", NULL);
	ident = lld_topology_first(contract, values, "rem_chassis", "rem_mgmt_ip", "rem_man_addrs", "rem_sysname");
	ctype = NULL != ident && ident == lld_topology_field_value(contract, values, "rem_chassis") ?
			lld_topology_field_value(contract, values, "rem_chassis_type") : NULL;

	return lld_topology_key_fit(zbx_dsprintf(NULL, "%s/%s/%s/%s", ZBX_NULL2EMPTY_STR(local), ZBX_NULL2EMPTY_STR(ctype),
			ZBX_NULL2EMPTY_STR(ident), port));
}

/* the default name of an observation per section */
static char	*lld_topology_name_default(int section, const zbx_lld_topo_field_t *contract, char **values)
{
	const char	*local, *ident, *source;
	char		*name;

	switch (section)
	{
		case ZBX_TOPOLOGY_SECTION_PORT:
			return zbx_dsprintf(NULL, "Port %s", ZBX_NULL2EMPTY_STR(lld_topology_first(contract, values, "name", "if_index", NULL, NULL)));
		case ZBX_TOPOLOGY_SECTION_LAG:
			return zbx_dsprintf(NULL, "LAG member %s of %s", ZBX_NULL2EMPTY_STR(lld_topology_field_value(contract, values, "if_index")),
					ZBX_NULL2EMPTY_STR(lld_topology_field_value(contract, values, "lag_if_index")));
		case ZBX_TOPOLOGY_SECTION_LEARNED_MACS:
			return zbx_dsprintf(NULL, "MAC %s on port %s", ZBX_NULL2EMPTY_STR(lld_topology_field_value(contract, values, "mac")),
					ZBX_NULL2EMPTY_STR(lld_topology_field_value(contract, values, "if_index")));
		case ZBX_TOPOLOGY_SECTION_DEVICE:
			return zbx_dsprintf(NULL, "Device %s", ZBX_NULL2EMPTY_STR(lld_topology_first(contract, values, "loc_sysname",
					"loc_chassis", "loc_cdp_device_id", NULL)));
		case ZBX_TOPOLOGY_SECTION_ADDRESS:
			return zbx_dsprintf(NULL, "Address %s on port %s", ZBX_NULL2EMPTY_STR(lld_topology_field_value(contract,
					values, "ip_address")), ZBX_NULL2EMPTY_STR(lld_topology_field_value(contract, values,
					"if_index")));
		default:
			break;
	}

	local = lld_topology_first(contract, values, "if_name", "loc_port_id", "loc_port_num", "if_index");
	ident = lld_topology_first(contract, values, "rem_sysname", "rem_chassis", "rem_mgmt_ip", "rem_man_addrs");
	source = ZBX_NULL2STR(lld_topology_field_value(contract, values, "source"));
	name = zbx_dsprintf(NULL, "%s: port %s sees %s %s",
			0 == strcmp(source, "cdp") ? "CDP" : (0 == strcmp(source, "mndp") ? "MNDP" : "LLDP"),
			ZBX_NULL2EMPTY_STR(local), ZBX_NULL2EMPTY_STR(ident),
			ZBX_NULL2EMPTY_STR(lld_topology_field_value(contract, values, "rem_port")));

	return name;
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
 * Parameters: section - [IN]                                           *
 *             contract      - [IN] fields of the topology type               *
 *             entry    - [IN] LLD entry                                      *
 *             reasons  - [IN/OUT] per-reason counters of dropped rows        *
 *             row      - [OUT] built row on success                          *
 *                                                                            *
 * Return value: SUCCEED - row satisfies the contract                         *
 *               FAIL    - row is invalid (reasons updated)                   *
 *                                                                            *
 ******************************************************************************/
static int	lld_topology_row_build(int section, const zbx_lld_topo_field_t *contract,
		const zbx_lld_entry_t *entry, int *reasons, int *identity_only, zbx_lld_topo_row_t **row)
{
	char		*values[ZBX_LLD_TOPO_MAX_FIELDS] = {NULL};
	zbx_uint64_t	numbers[ZBX_LLD_TOPO_MAX_FIELDS] = {0}, if_index = 0;
	int		n, ret = SUCCEED, group_ok[3] = {0}, group_seen[3] = {0};
	struct zbx_json	j;

	for (n = 0; NULL != contract[n].macro; n++)
	{
		values[n] = lld_topology_macro_get(entry, contract[n].macro);

		if (NULL == values[n] && 0 == strcmp(contract[n].field, "if_index") &&
				ZBX_TOPOLOGY_SECTION_PORT == section)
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
		else if (ZBX_LLD_TOPO_IP == contract[n].type)
		{
			char	*text = zbx_topology_normalize_ip(values[n]);

			if (NULL == text)
			{
				reasons[2 * n + 1]++;
				ret = FAIL;
			}
			else
			{
				zbx_free(values[n]);
				values[n] = text;
			}
		}
		else if (ZBX_LLD_TOPO_PREFIX == contract[n].type && (SUCCEED != zbx_is_uint64(values[n], &numbers[n]) ||
				1 > numbers[n] || (NULL != values[0] && NULL != strchr(values[0], ':') ? 128 : 32) < numbers[n]))
		{
			zbx_free(values[n]);	/* the address alone is shown */
		}
	}

	/* model 5.2 (D200): the remote identity of a neighbor is also given by a port ID of the type macAddress; the run */
	/* decides whether the MAC can be used */
	if (ZBX_TOPOLOGY_SECTION_NEIGHBOR == section && 0 == group_ok[1] &&
			NULL != lld_topology_field_value(contract, values, "rem_port") &&
			0 == strcmp(ZBX_NULL2EMPTY_STR(lld_topology_field_value(contract, values, "rem_port_type")),
			"macAddress"))
	{
		group_ok[1] = 1;
	}

	*identity_only = (ZBX_TOPOLOGY_SECTION_NEIGHBOR == section && SUCCEED == ret && 0 == group_ok[1] &&
			(0 == group_seen[2] || 0 != group_ok[2]));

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

			if (ZBX_LLD_TOPO_UINT == contract[n].type || ZBX_LLD_TOPO_PREFIX == contract[n].type)
				zbx_json_adduint64(&j, contract[n].field, numbers[n]);
			else
				zbx_json_addstring(&j, contract[n].field, values[n], ZBX_JSON_TYPE_STRING);

			if (0 == strcmp(contract[n].field, "if_index"))
				if_index = numbers[n];
		}

		*row = (zbx_lld_topo_row_t *)zbx_malloc(NULL, sizeof(zbx_lld_topo_row_t));
		(*row)->section = section;
		(*row)->if_index = if_index;
		(*row)->json = zbx_strdup(NULL, j.buffer);
		(*row)->key = lld_topology_key_default(section, contract, values);
		(*row)->name = lld_topology_name_default(section, contract, values);

		if (255 < strlen((*row)->name))
		{
			char	*cut = (char *)zbx_malloc(NULL, 256);

			(void)zbx_strlcpy_utf8(cut, (*row)->name, 256);
			zbx_free((*row)->name);
			(*row)->name = cut;
		}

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
			zbx_snprintf_alloc(&buf, &alloc, &offset, "%s%s %s (%d)", 0 == offset ? "" : ", ",
					ZBX_LLD_TOPO_IP == contract[n].type ? "invalid" : "non-numeric", contract[n].macro,
					reasons[2 * n + 1]);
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
 *           (ui/include/classes/topology/CTopologyRunRules.php).                        *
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
 * Purpose: request a `data` run for the LLD manager and log the request      *
 *                                                                            *
 * Parameters: cause - [IN] why the manager asks: "quiet time", "cap" or      *
 *                     "stop of the server"                                   *
 *                                                                            *
 * Comments: server/037 part 4, D133 item 3. One line at LOG_LEVEL_DEBUG: the *
 *           time, the reason (data) with its cause, and whether a request    *
 *           already waited, in which case that one took this request (the    *
 *           statement of zbx_topology_run_request() changes nothing for a    *
 *           `data` request on a waiting one). The read is made only at the   *
 *           debug level and before the request; the request is the same.     *
 *                                                                            *
 ******************************************************************************/
void	zbx_topology_run_request_data(const char *cause)
{
	char	waiting[MAX_STRING_LEN] = "none";

	if (SUCCEED == ZBX_CHECK_LOG_LEVEL(LOG_LEVEL_DEBUG))
	{
		zbx_db_result_t	result;
		zbx_db_row_t	row;

		if (NULL != (result = zbx_db_select("select requested_at,requested_reason from topo_run where id=1")))
		{
			if (NULL != (row = zbx_db_fetch(result)) && 0 != atoi(row[0]))
				zbx_snprintf(waiting, sizeof(waiting), "yes, %s since %s", row[1], row[0]);

			zbx_db_free_result(result);
		}
	}

	zbx_topology_run_request("data");

	zabbix_log(LOG_LEVEL_DEBUG, "topology run request: time %d, reason data (%s), a waiting request: %s%s",
			(int)time(NULL), cause, waiting, 0 == strcmp(waiting, "none") ? "" : " (it took this request)");
}

/******************************************************************************
 *                                                                            *
 * Purpose: one number of the top level of the run summary                    *
 *                                                                            *
 * Parameters: jp   - [IN] the summary (JSON object)                          *
 *             name - [IN] the key: devices_created, links_removed         *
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

/******************************************************************************
 *                                                                            *
 * Purpose: reads the run row into the copy of the configuration cache        *
 *                                                                            *
 * Comments: topology-10 section 4: timer #1 calls it every 5 seconds over    *
 *           its own database connection; the item zabbix[topology,<mode>]    *
 *           reads the copy and opens no connection (D60). One row by primary *
 *           key, without the summary; the summary is read only when a run    *
 *           has ended done since the last read (status done with another     *
 *           run_id): devices_created, links_created and links_removed of the *
 *           last run that ended done, 0 before the first run and for a key   *
 *           that the summary lacks. A run that failed does not change them   *
 *           (D72, D88), nor does a run that works (its row has no summary);  *
 *           lastrun is still the end of any run.                             *
 *                                                                            *
 ******************************************************************************/
void	zbx_topology_run_read(void)
{
	zbx_db_result_t		result;
	zbx_db_row_t		row;
	zbx_dc_topology_run_t	run;

	zbx_dc_topology_run_get(&run);
	run.clock = (int)time(NULL);

	if (NULL == (result = zbx_db_select("select status,heartbeat,requested_at,finished_at,run_id,"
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
	run.automatic_runs_stopped = 0 == atoi(row[5]) ? 0 : 1;

	if (ZBX_DC_TOPO_STATUS_DONE == run.status &&
			(ZBX_DC_TOPO_RUN_READ != run.state || 0 != strcmp(run.run_id, row[4])))
	{
		zbx_db_result_t	summary_result;
		zbx_db_row_t	summary_row;

		zbx_strlcpy(run.run_id, row[4], sizeof(run.run_id));
		run.devices_created = 0;
		run.links_removed = 0;
		run.links_created = 0;

		/* the run that ended: its summary, read once */
		if (NULL != (summary_result = zbx_db_select("select summary from topo_run where id=1")))
		{
			struct zbx_json_parse	jp;

			if (NULL != (summary_row = zbx_db_fetch(summary_result)) &&
					SUCCEED != zbx_db_is_null(summary_row[0]) &&
					SUCCEED == zbx_json_open(summary_row[0], &jp))
			{
				run.devices_created = topology_summary_number(&jp, "devices_created");
				run.links_removed = topology_summary_number(&jp, "links_removed");
				run.links_created = topology_summary_number(&jp, "links_created");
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
 * Purpose: the value of the internal item zabbix[topology,<mode>]            *
 *                                                                            *
 * Parameters: mode  - [IN] request_wait (default, empty), status, lastrun,   *
 *                          devices_created, links_created, links_removed     *
 *             value - [OUT] the value                                        *
 *             error - [OUT] the message when the item is not supported       *
 *                                                                            *
 * Comments: topology-10 section 4 (D248): read from the copy of the run row  *
 *           that timer #1 keeps in the configuration cache; no database      *
 *           connection. request_wait is computed now from the copied         *
 *           requested_at. status: 0 idle, 1 running, 2 done, 3 error,        *
 *           4 interrupted, 5 while the automatic runs are stopped after a    *
 *           crash and no run works (a value of the item only). A running row *
 *           whose heartbeat is older than the lock timeout (120 s) does not  *
 *           work: it is an error, as the run summary of the frontend says.   *
 *                                                                            *
 ******************************************************************************/
int	zbx_topology_run_get(const char *mode, zbx_uint64_t *value, char **error)
{
#define ZBX_TOPO_RUN_LOCK_TIMEOUT	120
#define ZBX_TOPO_RUN_STATUS_STOPPED	5
	zbx_dc_topology_run_t	run;
	int			now = (int)time(NULL);

	if ('\0' != *mode && 0 != strcmp(mode, "request_wait") && 0 != strcmp(mode, "status") &&
			0 != strcmp(mode, "lastrun") && 0 != strcmp(mode, "devices_created") &&
			0 != strcmp(mode, "links_created") && 0 != strcmp(mode, "links_removed"))
	{
		*error = zbx_strdup(NULL, "Invalid second parameter.");
		return FAIL;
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
		int	working = ZBX_DC_TOPO_STATUS_RUNNING == run.status &&
				ZBX_TOPO_RUN_LOCK_TIMEOUT >= now - run.heartbeat;

		if (0 != run.automatic_runs_stopped && 0 == working)
			*value = ZBX_TOPO_RUN_STATUS_STOPPED;
		else if (ZBX_DC_TOPO_STATUS_RUNNING == run.status && 0 == working)
			*value = ZBX_DC_TOPO_STATUS_ERROR;
		else
			*value = run.status;
	}
	else if (0 == strcmp(mode, "lastrun"))
		*value = (zbx_uint64_t)run.finished_at;
	else if (0 == strcmp(mode, "devices_created"))
		*value = run.devices_created;
	else if (0 == strcmp(mode, "links_created"))
		*value = run.links_created;
	else
		*value = run.links_removed;
#undef ZBX_TOPO_RUN_STATUS_STOPPED
#undef ZBX_TOPO_RUN_LOCK_TIMEOUT

	return SUCCEED;
}

/******************************************************************************
 *                                                                            *
 * Purpose: read the result of the native topology step from an LLD value    *
 *                                                                            *
 * Parameters: source - [IN] the parsed LLD value                             *
 *             result - [OUT] mib_state and rows_dropped per source;          *
 *                            rows_received is set to 0 (the caller counts)   *
 *                                                                            *
 * Comments: LLD spec 2.34 sections 3.3 and 4.3 (D56, D121): the step gives   *
 *           {"data":[...],"topology":{"sources":[{"source":"lldp",           *
 *           "mib":"found"|"not_found","dropped":N},...]}}. A bare array, an  *
 *           object without "topology" (a rule without the template script) or    *
 *           without a list of sources gives no source. An entry without a    *
 *           known source or a valid "mib", and a source that is there twice, *
 *           is left out; "dropped" that is not a count is 0.                 *
 *                                                                            *
 ******************************************************************************/
void	lld_topology_result_get(const zbx_jsonobj_t *source, zbx_lld_topo_result_t *result)
{
	static const char	*names[ZBX_LLD_TOPO_SOURCES_MAX] = {"device", "ports", "lldp", "cdp", "fdb", "lag", "mndp",
			"ipaddr"};
	const zbx_jsonobj_t	*topology, *list;

	memset(result, 0, sizeof(*result));

	if (NULL == source || ZBX_JSON_TYPE_OBJECT != source->type ||
			NULL == (topology = zbx_jsonobj_get_value(source, "topology")) ||
			ZBX_JSON_TYPE_OBJECT != topology->type ||
			NULL == (list = zbx_jsonobj_get_value(topology, "sources")) || ZBX_JSON_TYPE_ARRAY != list->type)
	{
		return;
	}

	for (int i = 0; i < list->data.array.values_num && ZBX_LLD_TOPO_SOURCES_MAX > result->sources_num; i++)
	{
		const zbx_jsonobj_t	*entry = list->data.array.values[i], *value;
		const char		*name = NULL;
		int			mib_state = 0, dropped = 0;

		if (ZBX_JSON_TYPE_OBJECT != entry->type)
			continue;

		if (NULL != (value = zbx_jsonobj_get_value(entry, "source")) && ZBX_JSON_TYPE_STRING == value->type)
		{
			for (int n = 0; n < ZBX_LLD_TOPO_SOURCES_MAX; n++)
			{
				if (0 == strcmp(value->data.string, names[n]))
					name = names[n];
			}
		}

		if (NULL != (value = zbx_jsonobj_get_value(entry, "mib")) && ZBX_JSON_TYPE_STRING == value->type)
		{
			if (0 == strcmp(value->data.string, "found"))
				mib_state = ZBX_LLD_TOPO_MIB_FOUND;
			else if (0 == strcmp(value->data.string, "not_found"))
				mib_state = ZBX_LLD_TOPO_MIB_NOT_FOUND;
		}

		if (NULL == name || 0 == mib_state)
			continue;

		for (int n = 0; n < result->sources_num; n++)
		{
			if (result->sources[n].source == name)
				name = NULL;
		}

		if (NULL == name)
			continue;

		if (NULL != (value = zbx_jsonobj_get_value(entry, "dropped")) && ZBX_JSON_TYPE_NUMBER == value->type &&
				0 <= value->data.number && INT_MAX >= value->data.number)
		{
			dropped = (int)value->data.number;
		}

		result->sources[result->sources_num].source = name;
		result->sources[result->sources_num].mib_state = mib_state;
		result->sources[result->sources_num].rows_dropped = dropped;
		result->sources_num++;
	}
}

int	lld_topology_result_equal(const zbx_lld_topo_result_t *r1, const zbx_lld_topo_result_t *r2)
{
	if (r1->sources_num != r2->sources_num)
		return FAIL;

	for (int i = 0; i < r1->sources_num; i++)
	{
		if (r1->sources[i].source != r2->sources[i].source || r1->sources[i].mib_state != r2->sources[i].mib_state ||
				r1->sources[i].rows_dropped != r2->sources[i].rows_dropped)
		{
			return FAIL;
		}
	}

	return SUCCEED;
}

#define ZBX_LLD_TOPO_ROW_CURRENT	0
#define ZBX_LLD_TOPO_ROW_LOST		1

/* a row of topo_lld_row as it is stored */
typedef struct
{
	char		*key;
	char		*json;
	char		*name;
	zbx_uint64_t	rowid, if_index;
	int		section, status, ts_delete, seen;
}
lld_topo_stored_t;

static zbx_hash_t	lld_topo_stored_hash(const void *data)
{
	const lld_topo_stored_t	*stored = (const lld_topo_stored_t *)data;

	return ZBX_DEFAULT_STRING_HASH_ALGO(stored->key, strlen(stored->key), (zbx_hash_t)stored->section);
}

static int	lld_topo_stored_compare(const void *d1, const void *d2)
{
	const lld_topo_stored_t	*s1 = (const lld_topo_stored_t *)d1, *s2 = (const lld_topo_stored_t *)d2;

	ZBX_RETURN_IF_NOT_EQUAL(s1->section, s2->section);

	return strcmp(s1->key, s2->key);
}

static void	lld_topo_stored_free(lld_topo_stored_t *stored)
{
	zbx_free(stored->key);
	zbx_free(stored->json);
	zbx_free(stored->name);
}

/******************************************************************************
 *                                                                            *
 * Purpose: store the rows of a value of a topology rule: the header rules,   *
 *          the diff of the rows by raw key, the header (task 213, variant H) *
 *                                                                            *
 * Comments: One transaction that locks the header row of the rule. Rows are  *
 *           written only when they changed; a value with the same data       *
 *           writes the header only (model 5.5 rule 5). A row that the value  *
 *           no longer has becomes lost (kept for its lifetime, never read by *
 *           the run) or is deleted at once (lifetime "immediately").         *
 *                                                                            *
 ******************************************************************************/
/* set when a value stored other topology rows; the LLD worker takes it and tells the LLD manager, which asks for the run when the data has settled (server/033) */
static int	lld_topology_changed = 0;

int	lld_topology_changed_take(void)
{
	int	changed = lld_topology_changed;

	lld_topology_changed = 0;

	return changed;
}

/******************************************************************************
 *                                                                            *
 * Purpose: finds the row types that the topology prototype of a rule gives   *
 *                                                                            *
 * Parameters: itemid - [IN] discovery rule                                   *
 *             types  - [OUT] bit (1 << section) for each row type that the   *
 *                            prototype gives: with "Discover" on the device  *
 *                            and port rows, and with "neighbors" on the          *
 *                            neighbor rows                                   *
 *                                                                            *
 * Return value: the number of topology prototypes of the rule (0 or 1)       *
 *                                                                            *
 ******************************************************************************/
static int	lld_topology_prototype_types(zbx_uint64_t itemid, int *types)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	int		num = 0;

	*types = 0;

	result = zbx_db_select("select discover,neighbors from topology_prototype where itemid=" ZBX_FS_UI64, itemid);

	while (NULL != (row = zbx_db_fetch(result)))
	{
		num++;

		if (ZBX_PROTOTYPE_DISCOVER != atoi(row[0]))
			continue;

		*types |= (1 << ZBX_TOPOLOGY_SECTION_DEVICE) | (1 << ZBX_TOPOLOGY_SECTION_PORT) |
				(1 << ZBX_TOPOLOGY_SECTION_ADDRESS);

		if (0 != atoi(row[1]))
			*types |= 1 << ZBX_TOPOLOGY_SECTION_NEIGHBOR;
	}

	zbx_db_free_result(result);

	return num;
}

/******************************************************************************
 *                                                                            *
 * Purpose: tells whether a value of the rule has topology rows to store      *
 *                                                                            *
 * Parameters: itemid - [IN] discovery rule                                   *
 *             types  - [OUT] see lld_topology_prototype_types()              *
 *                                                                            *
 * Return value: SUCCEED - the rule has a topology prototype, or it has       *
 *                         stored rows: those are lost now and end as other   *
 *                         lost rows do                                       *
 *               FAIL    - the rule has nothing to do with the topology       *
 *                                                                            *
 ******************************************************************************/
int	lld_topology_types_get(zbx_uint64_t itemid, int *types)
{
	zbx_db_result_t	result;
	int		ret;

	if (0 != lld_topology_prototype_types(itemid, types))
		return SUCCEED;

	result = zbx_db_select("select null from topo_lld_row where itemid=" ZBX_FS_UI64 " limit 1", itemid);
	ret = (NULL != zbx_db_fetch(result) ? SUCCEED : FAIL);
	zbx_db_free_result(result);

	return ret;
}

/******************************************************************************
 *                                                                            *
 * Purpose: keeps the result of each source of the step (model section 5.4    *
 *          topo_lld_source); called under the lock of the header, which      *
 *          exists. Nothing is written when the stored results are the same.  *
 *                                                                            *
 ******************************************************************************/
static int	lld_topology_sources_store(zbx_uint64_t itemid, const zbx_lld_topo_result_t *topo_result)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	int		stored = 0, same = 1;

	if (NULL == (result = zbx_db_select("select source,mib_state,rows_dropped from topo_lld_source where itemid="
			ZBX_FS_UI64, itemid)))
	{
		return FAIL;
	}

	while (NULL != (row = zbx_db_fetch(result)))
	{
		int	found = 0;

		for (int i = 0; i < topo_result->sources_num; i++)
		{
			if (0 == strcmp(row[0], topo_result->sources[i].source) &&
					atoi(row[1]) == topo_result->sources[i].mib_state &&
					atoi(row[2]) == topo_result->sources[i].rows_dropped)
			{
				found = 1;
				break;
			}
		}

		if (0 == found)
			same = 0;

		stored++;
	}

	zbx_db_free_result(result);

	if (0 != same && stored == topo_result->sources_num)
		return SUCCEED;

	if (0 != stored && ZBX_DB_OK > zbx_db_execute("delete from topo_lld_source where itemid=" ZBX_FS_UI64, itemid))
		return FAIL;

	for (int i = 0; i < topo_result->sources_num; i++)
	{
		/* the names are those of the list in lld_topology_result_get() */
		if (ZBX_DB_OK > zbx_db_execute("insert into topo_lld_source (itemid,source,mib_state,rows_dropped) values ("
				ZBX_FS_UI64 ",'%s',%d,%d)", itemid, topo_result->sources[i].source,
				topo_result->sources[i].mib_state, topo_result->sources[i].rows_dropped))
		{
			return FAIL;
		}
	}

	return SUCCEED;
}

/* whether the current address rows of the rule are those of the value: the header's hash has no address rows (D253) */
static int	lld_topology_addresses_same(zbx_uint64_t itemid, const zbx_vector_lld_topo_row_ptr_t *rows)
{
	zbx_db_result_t		result;
	zbx_db_row_t		row;
	zbx_vector_str_t	stored, received;
	int			ret = 0;

	if (NULL == (result = zbx_db_select("select row_json from topo_lld_row where itemid=" ZBX_FS_UI64
			" and section=%d and status=0", itemid, ZBX_TOPOLOGY_SECTION_ADDRESS)))
	{
		return 0;
	}

	zbx_vector_str_create(&stored);
	zbx_vector_str_create(&received);

	while (NULL != (row = zbx_db_fetch(result)))
		zbx_vector_str_append(&stored, zbx_strdup(NULL, row[0]));

	zbx_db_free_result(result);

	for (int i = 0; i < rows->values_num; i++)
	{
		if (ZBX_TOPOLOGY_SECTION_ADDRESS == rows->values[i]->section)
			zbx_vector_str_append(&received, rows->values[i]->json);
	}

	if (stored.values_num == received.values_num)
	{
		int	i;

		zbx_vector_str_sort(&stored, ZBX_DEFAULT_STR_COMPARE_FUNC);
		zbx_vector_str_sort(&received, ZBX_DEFAULT_STR_COMPARE_FUNC);

		for (i = 0; i < stored.values_num && 0 == strcmp(stored.values[i], received.values[i]); i++)
			;

		ret = i == stored.values_num;
	}

	zbx_vector_str_clear_ext(&stored, zbx_str_free);
	zbx_vector_str_destroy(&stored);
	zbx_vector_str_destroy(&received);

	return ret;
}

typedef struct
{
	zbx_uint64_t	next;	/* the next id of the range */
	int		left;	/* the ids of the range that are not used yet */
	int		header_absent;	/* the header of the rule did not exist when the ids were taken */
}
lld_topo_ids_t;

static int	lld_topology_rows_store_once(zbx_uint64_t itemid, zbx_uint64_t hostid, int now, int server_time,
		const zbx_vector_lld_topo_row_ptr_t *rows, const char *hash, int rows_total, const zbx_lld_topo_result_t *topo_result,
		const zbx_lld_lifetime_t *lifetime, lld_topo_ids_t ids_range, int types)
{
	zbx_db_result_t		result;
	zbx_db_row_t		db_row;
	int			exists = 0, same = 0, ret = FAIL, stored_clock = 0, rows_lost = 0, lost_now = 0;
	zbx_uint64_t		generation = 0;
	zbx_hashset_t		stored_rows;
	zbx_hashset_iter_t	iter;
	lld_topo_stored_t	*stored, probe;
	zbx_vector_uint64_t	delete_ids;
	zbx_db_insert_t		db_insert;
	int			inserts = 0, run_changed = 0;	/* run_changed: a row that the run reads has changed (D253) */
	zbx_uint64_t		rowid;
	char			*sql = NULL;
	size_t			sql_alloc = 0, sql_offset = 0;

	zbx_hashset_create(&stored_rows, 64, lld_topo_stored_hash, lld_topo_stored_compare);
	zbx_vector_uint64_create(&delete_ids);

	zbx_db_begin();

	/* the prototypes are read again under the lock of the rule; when they changed while the value was in work, the value writes */
	/* nothing and the next one does. The API takes the same order: the rule, then the header.                                   */
	if (NULL == (result = zbx_db_select("select itemid from items where itemid=" ZBX_FS_UI64 ZBX_FOR_UPDATE, itemid)))
		goto out;

	{
		int	found = (NULL != zbx_db_fetch(result)), types_now = 0;

		zbx_db_free_result(result);

		if (0 != found)
			(void)lld_topology_prototype_types(itemid, &types_now);

		if (0 == found || types_now != types)
		{
			same = 1;	/* nothing is written, no run is asked for */
			ret = SUCCEED;
			goto out;
		}
	}

	/* The lock of the rule's header row: a second value of the rule (a push and a poll) and the other writers wait here. A rule without a header yet has no row to lock: "for update" */
	/* on a missing row takes a gap lock, two workers of different rules hold the same gap and both wait for it at the insert (a deadlock, task 214 part 2). The header that was      */
	/* missing a moment ago (ids_reserve) is inserted without that lock; if another worker was first, the insert fails on the key and the try is repeated with the header there.   */
	if (0 != ids_range.header_absent)
	{
		result = NULL;
	}
	else
	{
		result = zbx_db_select("select rows_hash,clock,rows_lost,generation from topo_lld_snapshot where itemid="
				ZBX_FS_UI64 " for update", itemid);

		if (NULL == result)
			goto out;
	}

	if (NULL != result && NULL != (db_row = zbx_db_fetch(result)))
	{
		stored_clock = atoi(db_row[1]);

		/* the snapshot clock never goes back: a value older than the stored one (a delayed or replayed */
		/* send) changes nothing; an equal clock is accepted. A stored clock that is itself too far in  */
		/* the future (written before the future-timestamp rule) is not a clock to protect: the value   */
		/* replaces it.                                                                                 */
		if (stored_clock > now && stored_clock <= server_time + ZBX_LLD_TOPO_FUTURE_TOLERANCE)
		{
			zbx_db_free_result(result);

			/* 2.104 (FR-B D-19): the value is not used; the time and the reason are kept for the last run page */
			if (ZBX_DB_OK > zbx_db_execute("update topo_lld_snapshot set ignored_clock=%d,ignored_reason='older'"
					" where itemid=" ZBX_FS_UI64, now, itemid))
			{
				goto out;
			}

			ret = SUCCEED;
			goto out;
		}

		exists = 1;
		same = 0 == strcmp(hash, db_row[0]);
		rows_lost = atoi(db_row[2]);
		ZBX_STR2UINT64(generation, db_row[3]);
	}

	if (NULL != result)
		zbx_db_free_result(result);

	if (1 == same && 0 == lld_topology_addresses_same(itemid, rows))
		same = 0;

	if (1 == same)
	{
		/* identical data: only the observation time, the counters and the result of the collection move (model 2.156 section 5.5 rule 5: [] with the MIB and [] */
		/* without it have the same hash); lost rows whose lifetime is over are deleted (only when the header says that there are lost rows)                    */
		if (0 < rows_lost)
		{
			if (ZBX_DB_OK > zbx_db_execute("delete from topo_lld_row where itemid=" ZBX_FS_UI64 " and status=%d and ts_delete>0"
					" and ts_delete<=%d", itemid, ZBX_LLD_TOPO_ROW_LOST, server_time))
			{
				goto out;
			}

			result = zbx_db_select("select count(*) from topo_lld_row where itemid=" ZBX_FS_UI64 " and status=%d", itemid,
					ZBX_LLD_TOPO_ROW_LOST);

			if (NULL == result)
				goto out;

			if (NULL != (db_row = zbx_db_fetch(result)))
				rows_lost = atoi(db_row[0]);

			zbx_db_free_result(result);
		}

		if (ZBX_DB_OK > zbx_db_execute("update topo_lld_snapshot set clock=%d,rows_total=%d,rows_valid=%d,"
				"rows_received=%d,rows_lost=%d,ignored_clock=null,ignored_reason=null where itemid=" ZBX_FS_UI64,
				now, rows_total, rows->values_num, topo_result->rows_received, rows_lost, itemid) ||
				SUCCEED != lld_topology_sources_store(itemid, topo_result))
		{
			goto out;
		}

		ret = SUCCEED;
		goto out;
	}

	result = zbx_db_select("select topo_lld_rowid,raw_key,row_json,name,if_index,status,ts_delete,section"
			" from topo_lld_row where itemid=" ZBX_FS_UI64, itemid);

	if (NULL == result)
		goto out;

	while (NULL != (db_row = zbx_db_fetch(result)))
	{
		lld_topo_stored_t	entry;

		memset(&entry, 0, sizeof(entry));
		ZBX_STR2UINT64(entry.rowid, db_row[0]);
		entry.key = zbx_strdup(NULL, db_row[1]);
		entry.json = zbx_strdup(NULL, db_row[2]);
		entry.name = zbx_strdup(NULL, db_row[3]);
		ZBX_STR2UINT64(entry.if_index, db_row[4]);
		entry.status = atoi(db_row[5]);
		entry.ts_delete = atoi(db_row[6]);

		entry.section = atoi(db_row[7]);

		zbx_hashset_insert(&stored_rows, &entry, sizeof(entry));
	}

	zbx_db_free_result(result);

	zbx_db_insert_prepare(&db_insert, "topo_lld_row", "topo_lld_rowid", "itemid", "raw_key", "section",
			"name", "row_json", "if_index", "status", "first_seen", "last_seen", "ts_delete", "disabled", (char *)NULL);

	for (int i = 0; i < rows->values_num; i++)
	{
		const zbx_lld_topo_row_t	*row = rows->values[i];

		probe.key = row->key;
		probe.section = row->section;

		if (NULL != (stored = (lld_topo_stored_t *)zbx_hashset_search(&stored_rows, &probe)))
		{
			stored->seen = 1;

			if (ZBX_LLD_TOPO_ROW_CURRENT == stored->status && 0 == strcmp(stored->json, row->json) &&
					0 == strcmp(stored->name, row->name) && stored->if_index == row->if_index)
			{
				continue;
			}

			{
				char	*json_esc = zbx_db_dyn_escape_string(row->json), *name_esc = zbx_db_dyn_escape_string(row->name);

				zbx_snprintf_alloc(&sql, &sql_alloc, &sql_offset, "update topo_lld_row set row_json='%s',name='%s',"
						"if_index=" ZBX_FS_UI64 ",status=%d,ts_delete=0,last_seen=%d where"
						" topo_lld_rowid=" ZBX_FS_UI64 ";\n", json_esc, name_esc, row->if_index,
						ZBX_LLD_TOPO_ROW_CURRENT, now, stored->rowid);
				zbx_free(json_esc);
				zbx_free(name_esc);
			}

			run_changed |= ZBX_TOPOLOGY_SECTION_ADDRESS != row->section;

			continue;
		}

		/* task 214 part 2: the id comes from the range that the caller took before the lock of the header; a range that is too small (a   */
		/* row that the pre-read did not see) takes one id here, in the transaction: the safety net, it is the order that deadlocked      */
		if (0 < ids_range.left)
		{
			rowid = ids_range.next++;
			ids_range.left--;
		}
		else
		{
			rowid = zbx_db_get_maxid_num("topo_lld_row", 1);
			zabbix_log(LOG_LEVEL_WARNING, "topology rows of discovery rule " ZBX_FS_UI64 ": an id taken inside the transaction", itemid);
		}

		zbx_db_insert_add_values(&db_insert, rowid, itemid, row->key,
				row->section, row->name, row->json, row->if_index, ZBX_LLD_TOPO_ROW_CURRENT, now, now, 0, 0);
		inserts++;
		run_changed |= ZBX_TOPOLOGY_SECTION_ADDRESS != row->section;
	}

	/* the rows that the value no longer has */
	zbx_hashset_iter_reset(&stored_rows, &iter);

	while (NULL != (stored = (lld_topo_stored_t *)zbx_hashset_iter_next(&iter)))
	{
		if (0 != stored->seen)
			continue;

		if (ZBX_LLD_TOPO_ROW_LOST == stored->status)
		{
			if (0 < stored->ts_delete && stored->ts_delete <= server_time)
			{
				zbx_vector_uint64_append(&delete_ids, stored->rowid);
				run_changed |= ZBX_TOPOLOGY_SECTION_ADDRESS != stored->section;
			}
			else
				lost_now++;

			continue;
		}

		if (ZBX_LLD_LIFETIME_TYPE_IMMEDIATELY == lifetime->type ||
				(ZBX_LLD_LIFETIME_TYPE_AFTER == lifetime->type && 0 >= lifetime->duration))
		{
			zbx_vector_uint64_append(&delete_ids, stored->rowid);
			run_changed |= ZBX_TOPOLOGY_SECTION_ADDRESS != stored->section;
			continue;
		}

		run_changed |= ZBX_TOPOLOGY_SECTION_ADDRESS != stored->section;

		/* lost: the last time the row was seen is the clock of the header that is replaced */
		zbx_snprintf_alloc(&sql, &sql_alloc, &sql_offset, "update topo_lld_row set status=%d,ts_delete=%d,last_seen=%d where"
				" topo_lld_rowid=" ZBX_FS_UI64 ";\n", ZBX_LLD_TOPO_ROW_LOST,
				ZBX_LLD_LIFETIME_TYPE_NEVER == lifetime->type ? 0 : server_time + lifetime->duration, stored_clock,
				stored->rowid);
		lost_now++;
	}

	if (0 != inserts)
	{
		if (ZBX_DB_OK > zbx_db_insert_execute(&db_insert))
		{
			zbx_db_insert_clean(&db_insert);
			goto out;
		}
	}

	zbx_db_insert_clean(&db_insert);

	/* the updates were collected as statements separated by ";\n": one by one (a value changes few rows) */
	if (NULL != sql && 0 != sql_offset)
	{
		/* sql holds statements separated by ";\n" */
		char	*stmt = sql, *end;

		while (NULL != (end = strstr(stmt, ";\n")))
		{
			*end = '\0';

			if (ZBX_DB_OK > zbx_db_execute("%s", stmt))
				goto out;

			stmt = end + 2;
		}
	}

	if (0 != delete_ids.values_num)
	{
		zbx_vector_uint64_sort(&delete_ids, ZBX_DEFAULT_UINT64_COMPARE_FUNC);

		if (ZBX_DB_OK > zbx_db_execute_multiple_query("delete from topo_lld_row where", "topo_lld_rowid", &delete_ids))
			goto out;
	}

	if (1 == exists)
	{
		if (ZBX_DB_OK > zbx_db_execute("update topo_lld_snapshot set hostid=" ZBX_FS_UI64 ",clock=%d,rows_hash='%s',"
				"rows_total=%d,rows_valid=%d,rows_received=%d,rows_lost=%d,generation="
				ZBX_FS_UI64 ",ignored_clock=null,ignored_reason=null where itemid=" ZBX_FS_UI64,
				hostid, now, hash, rows_total, rows->values_num, topo_result->rows_received, lost_now,
				generation + 1, itemid))
		{
			goto out;
		}
	}
	else
	{
		zbx_db_insert_t	hdr;

		zbx_db_insert_prepare(&hdr, "topo_lld_snapshot", "itemid", "hostid", "clock", "rows_hash",
				"rows_total", "rows_valid", "rows_received", "rows_lost", "generation", (char *)NULL);
		zbx_db_insert_add_values(&hdr, itemid, hostid, now, hash, rows_total, rows->values_num,
				topo_result->rows_received, lost_now, (zbx_uint64_t)1);

		if (ZBX_DB_OK > zbx_db_insert_execute(&hdr))
		{
			zbx_db_insert_clean(&hdr);
			goto out;
		}

		zbx_db_insert_clean(&hdr);
	}

	/* after the header: the rows of the sources refer to it */
	if (SUCCEED != lld_topology_sources_store(itemid, topo_result))
		goto out;

	ret = SUCCEED;
out:
	if (SUCCEED == ret)
	{
		if (ZBX_DB_OK > zbx_db_commit())
			ret = FAIL;
		else if (0 == same && (0 != run_changed || (0 == exists && 0 == rows->values_num)))
			lld_topology_changed = 1;	/* other rows (model 5.5 rule 5 does not apply) */
	}
	else
		zbx_db_rollback();

	zbx_hashset_iter_reset(&stored_rows, &iter);

	while (NULL != (stored = (lld_topo_stored_t *)zbx_hashset_iter_next(&iter)))
		lld_topo_stored_free(stored);

	zbx_hashset_destroy(&stored_rows);
	zbx_vector_uint64_destroy(&delete_ids);
	zbx_free(sql);

	return ret;
}


#define ZBX_LLD_TOPO_IDS_TRIES	3

/* The ids are taken in a short transaction of their own: zbx_db_get_maxid_num() reads "ids", adds and reads again, and repeats until the two reads agree. Without a transaction   */
/* another worker adds between them, both repeat for minutes and no LLD value is stored (server/065). In a transaction the update holds the row until the commit, which is before    */
/* any other lock is taken. A try fails when two workers make the missing row of "ids" at once: the next one finds it.                                                              */
static int	lld_topology_ids_take(int need, zbx_uint64_t *first)
{
	for (int i = 0; i < ZBX_LLD_TOPO_IDS_TRIES; i++)
	{
		zbx_db_begin();

		*first = zbx_db_get_maxid_num("topo_lld_row", need);

		if (ZBX_DB_OK <= zbx_db_commit() && 0 != *first)
			return SUCCEED;
	}

	return FAIL;
}

/* Task 214 part 2: the ids of the new rows are taken BEFORE the lock of the header row (the ids table is the row that the workers fight for: a worker that held the header and waited */
/* for the ids while another held the ids and waited for a row was the deadlock of 213). The count of new rows comes from a read without a lock: the header (the same data takes none) */
/* and the raw keys that the rule has. A writer that changes the rows between the read and the lock (the API that drops them) is the only way to need more: that id is taken in the      */
/* transaction. The retry of the whole transaction stays as the safety net and is logged.                                                                                              */
static int	lld_topology_ids_reserve(zbx_uint64_t itemid, const char *hash, const zbx_vector_lld_topo_row_ptr_t *rows,
		lld_topo_ids_t *range)
{
	zbx_db_result_t		result;
	zbx_db_row_t		db_row;
	zbx_vector_str_t	keys;
	int			need = 0, same = 0;

	range->next = 0;
	range->left = 0;
	range->header_absent = 0;

	result = zbx_db_select("select rows_hash from topo_lld_snapshot where itemid=" ZBX_FS_UI64, itemid);

	if (NULL == result)
		return FAIL;

	if (NULL != (db_row = zbx_db_fetch(result)))
		same = 0 == strcmp(hash, db_row[0]);
	else
		range->header_absent = 1;

	zbx_db_free_result(result);

	/* the same data writes the header only */
	if (0 != same && 0 != lld_topology_addresses_same(itemid, rows))
		return SUCCEED;

	zbx_vector_str_create(&keys);

	if (0 == range->header_absent)
	{
		result = zbx_db_select("select section,raw_key from topo_lld_row where itemid=" ZBX_FS_UI64, itemid);

		if (NULL == result)
		{
			zbx_vector_str_destroy(&keys);
			return FAIL;
		}

		while (NULL != (db_row = zbx_db_fetch(result)))
			zbx_vector_str_append(&keys, zbx_dsprintf(NULL, "%s/%s", db_row[0], db_row[1]));

		zbx_db_free_result(result);
		zbx_vector_str_sort(&keys, ZBX_DEFAULT_STR_COMPARE_FUNC);
	}

	for (int i = 0; i < rows->values_num; i++)
	{
		char	*key = zbx_dsprintf(NULL, "%d/%s", rows->values[i]->section, rows->values[i]->key);

		if (FAIL == zbx_vector_str_bsearch(&keys, key, ZBX_DEFAULT_STR_COMPARE_FUNC))
			need++;

		zbx_free(key);
	}

	zbx_vector_str_clear_ext(&keys, zbx_str_free);
	zbx_vector_str_destroy(&keys);

	if (0 != need)
	{
		if (SUCCEED != lld_topology_ids_take(need, &range->next))
			return FAIL;

		range->left = need;
	}

	return SUCCEED;
}

/* A deadlock that remains (the header of a rule and the rows of another) rolls the transaction back as a whole: the value is stored again, nothing of the first try is left. Each retry is logged (level 3). */
#define ZBX_LLD_TOPO_STORE_TRIES	10

static int	lld_topology_rows_store(zbx_uint64_t itemid, zbx_uint64_t hostid, int now, int server_time,
		const zbx_vector_lld_topo_row_ptr_t *rows, const char *hash, int rows_total, const zbx_lld_topo_result_t *topo_result,
		const zbx_lld_lifetime_t *lifetime, int types)
{
	int		i, ret = FAIL;
	lld_topo_ids_t	range;

	if (SUCCEED != lld_topology_ids_reserve(itemid, hash, rows, &range))
		return FAIL;

	for (i = 0; i < ZBX_LLD_TOPO_STORE_TRIES && SUCCEED != ret; i++)
	{
		if (0 != i)
		{
			zabbix_log(LOG_LEVEL_WARNING, "retrying the topology snapshot of discovery rule " ZBX_FS_UI64 " (try %d)",
					itemid, i + 1);

			range.header_absent = 0;	/* a repeated try takes the lock: the header is there, or another worker has it */
		}

		/* the range is used again by each try: a rolled back try left no row with those ids */
		ret = lld_topology_rows_store_once(itemid, hostid, now, server_time, rows, hash, rows_total,
				topo_result, lifetime, range, types);
	}

	return ret;
}

/******************************************************************************
 *                                                                            *
 * Purpose: finds the type of an LLD row (model 5.1)                          *
 *                                                                            *
 * Parameters: entry   - [IN]                                                 *
 *             unknown - [OUT] the value of {#TOPOLOGY.TYPE} that names no    *
 *                             type, cut short (the device's text)            *
 *             size    - [IN]                                                 *
 *                                                                            *
 * Return value: the type, 0: nothing fits, -1: unknown value                 *
 *                                                                            *
 ******************************************************************************/
static int	lld_topology_row_type(const zbx_lld_entry_t *entry, char *unknown, size_t size)
{
	static const struct
	{
		const char	*macro;
		int		section;
	}
	signs[] = {	/* the order matters: a CDP row has {#IFINDEX} too, every row can have {#LOC_CHASSIS} */
		{"{#REM_CHASSIS}", ZBX_TOPOLOGY_SECTION_NEIGHBOR},
		{"{#REM_MGMT_IP}", ZBX_TOPOLOGY_SECTION_NEIGHBOR},
		{"{#REM_MAN_ADDRS}", ZBX_TOPOLOGY_SECTION_NEIGHBOR},
		{"{#REM_SYSNAME}", ZBX_TOPOLOGY_SECTION_NEIGHBOR},
		{"{#REM_PORT}", ZBX_TOPOLOGY_SECTION_NEIGHBOR},
		{"{#LOC_PORT_NUM}", ZBX_TOPOLOGY_SECTION_NEIGHBOR},
		{"{#LOC_PORT_ID}", ZBX_TOPOLOGY_SECTION_NEIGHBOR},
		{"{#IFINDEX}", ZBX_TOPOLOGY_SECTION_PORT},
		{"{#LOC_CHASSIS}", ZBX_TOPOLOGY_SECTION_DEVICE},
		{"{#LOC_CDP_DEVICE_ID}", ZBX_TOPOLOGY_SECTION_DEVICE},
		{"{#LOC_SYSNAME}", ZBX_TOPOLOGY_SECTION_DEVICE}
	};
	char	*value;
	int	section;

	if (NULL != (value = lld_topology_macro_get(entry, "{#TOPOLOGY.TYPE}")))
	{
		if (0 == (section = lld_topology_section_by_value(value)))
		{
			(void)zbx_strlcpy_utf8(unknown, value, size);
			section = -1;
		}

		zbx_free(value);

		return section;
	}

	for (size_t i = 0; i < ARRSIZE(signs); i++)
	{
		if (NULL != (value = lld_topology_macro_get(entry, signs[i].macro)))
		{
			zbx_free(value);
			return signs[i].section;
		}
	}

	return 0;
}

/******************************************************************************
 *                                                                            *
 * Purpose: store the LLD rows of a topology rule                             *
 *                                                                            *
 * Parameters: itemid   - [IN] discovery rule                                 *
 *             hostid   - [IN] host of the rule                               *
 *             lld_rows - [IN] rows that passed the LLD filter                *
 *             topo_result - [IN] the result of the collection (per source,   *
 *                           and the rows before the filter)                  *
 *             value_clock - [IN] the timestamp of the value (or the server   *
 *                           time when it has none)                           *
 *             server_time - [IN] the server time                             *
 *             info     - [OUT] problems to append to the rule's info text    *
 *             lifetime - [IN] the lifetime of lost rows                      *
 *             row_types - [IN] the row types that the prototypes give        *
 *                                                                            *
 * Comments: Called only after successful processing, so an empty row set is  *
 *           a valid snapshot and a failed rule never overwrites the last     *
 *           good one. A failure here must not affect prototype processing.   *
 *                                                                            *
 ******************************************************************************/
void	lld_topology_snapshot_update(zbx_uint64_t itemid, zbx_uint64_t hostid,
		const zbx_vector_lld_row_ptr_t *lld_rows, const zbx_lld_topo_result_t *topo_result, int value_clock,
		int server_time, char **info, const zbx_lld_lifetime_t *lifetime, int row_types)
{
	static const int		types[ZBX_LLD_TOPO_TYPES_NUM] = {ZBX_TOPOLOGY_SECTION_PORT,
					ZBX_TOPOLOGY_SECTION_NEIGHBOR, ZBX_TOPOLOGY_SECTION_DEVICE,
					ZBX_TOPOLOGY_SECTION_ADDRESS};
	zbx_vector_lld_topo_row_ptr_t	rows;
	int				reasons[ZBX_LLD_TOPO_TYPES_NUM][ZBX_LLD_TOPO_MAX_REASONS],
					total[ZBX_LLD_TOPO_TYPES_NUM] = {0}, valid[ZBX_LLD_TOPO_TYPES_NUM] = {0},
					duplicates[ZBX_LLD_TOPO_TYPES_NUM] = {0}, silent[ZBX_LLD_TOPO_TYPES_NUM] = {0}, rows_total = lld_rows->values_num,
					without = 0, unknown_num = 0, device_rows = 0;
	char				*rows_json = NULL, hash[2 * ZBX_SHA256_DIGEST_SIZE + 1], unknown_first[64] = "";
	unsigned char			digest[ZBX_SHA256_DIGEST_SIZE];
	size_t				alloc = 0, offset = 0;

	/* topology-1-model.md "Snapshot rules" rule 9: a value dated too far ahead changes nothing; the rule stays supported */
	if (value_clock > server_time + ZBX_LLD_TOPO_FUTURE_TOLERANCE)
	{
		*info = zbx_dsprintf(*info, "Topology: value timestamp %d s in the future, ignored\n", value_clock - server_time);

		/* 2.104 (FR-B D-20): the time and the reason are kept for the last run page; a rule without a snapshot has no row to keep them in */
		(void)zbx_db_execute("update topo_lld_snapshot set ignored_clock=%d,ignored_reason='future' where itemid=" ZBX_FS_UI64,
				value_clock, itemid);

		return;
	}

	memset(reasons, 0, sizeof(reasons));
	zbx_vector_lld_topo_row_ptr_create(&rows);

	for (int i = 0; i < lld_rows->values_num; i++)
	{
		zbx_lld_topo_row_t	*row;
		char			unknown[sizeof(unknown_first)];
		int			n = 0, section, identity_only;

		if (0 == (section = lld_topology_row_type(lld_rows->values[i]->data, unknown, sizeof(unknown))))
		{
			without++;
			continue;
		}

		if (-1 == section)
		{
			if (0 == unknown_num++)
				zbx_strlcpy(unknown_first, unknown, sizeof(unknown_first));

			continue;
		}

		if (ZBX_TOPOLOGY_SECTION_NEIGHBOR == section)
		{
			/* a prototype with "Discover" on gives the device rows; "Neighbors" is where a neighbor row */
			/* starts, an override that matches the row replaces it (D216) */
			if (0 == (row_types & (1 << ZBX_TOPOLOGY_SECTION_DEVICE)) ||
					SUCCEED != lld_override_topology(&lld_rows->values[i]->overrides,
					0 != (row_types & (1 << section))))
			{
				rows_total--;	/* a row that is not taken is not counted (D220) */
				continue;
			}
		}
		else if (0 == (row_types & (1 << section)))	/* no prototype with "Discover" on gives this type */
		{
			rows_total--;
			continue;
		}

		while (types[n] != section)
			n++;

		total[n]++;

		if (SUCCEED == lld_topology_row_build(section, lld_topology_contract(section), lld_rows->values[i]->data,
				reasons[n], &identity_only, &row))
		{
			zbx_vector_lld_topo_row_ptr_append(&rows, row);
			valid[n]++;
		}
		else if (0 != identity_only && 0 < topo_result->sources_num)
		{
			/* LLD spec 3.5 (D200): a neighbor of the template script that nothing identifies is skipped with no */
			/* line, it stays counted in rows_total; an own collector keeps the line */
			reasons[n][2 * ZBX_LLD_TOPO_MAX_FIELDS]--;
			silent[n]++;
		}
	}

	/* DEVICE (LLD spec section 3.5): one device has one identity; with more than one valid row no Device row is stored, the rows */
	/* of the other types are */
	for (int n = 0; n < ZBX_LLD_TOPO_TYPES_NUM; n++)
	{
		int	kept = 0;

		if (ZBX_TOPOLOGY_SECTION_DEVICE != types[n] || 1 >= valid[n])
			continue;

		device_rows = valid[n];

		for (int i = 0; i < rows.values_num; i++)
		{
			if (ZBX_TOPOLOGY_SECTION_DEVICE == rows.values[i]->section)
				lld_topology_row_free(rows.values[i]);
			else
				rows.values[kept++] = rows.values[i];
		}

		rows.values_num = kept;
	}

	/* deterministic order: identical data always produces an identical hash */
	zbx_vector_lld_topo_row_ptr_sort(&rows, lld_topology_row_compare);

	/* one object per (section, raw key): the first row in the order above wins, the others are counted (as LLD does for item keys that repeat) */
	{
		zbx_hashset_t	keys;
		int		kept = 0;

		zbx_hashset_create(&keys, 64, lld_topology_row_key_hash, lld_topology_row_key_compare);

		for (int i = 0; i < rows.values_num; i++)
		{
			if (NULL != zbx_hashset_search(&keys, &rows.values[i]))
			{
				for (int n = 0; n < ZBX_LLD_TOPO_TYPES_NUM; n++)
				{
					if (types[n] == rows.values[i]->section)
						duplicates[n]++;
				}

				lld_topology_row_free(rows.values[i]);
				continue;
			}

			zbx_hashset_insert(&keys, &rows.values[i], sizeof(zbx_lld_topo_row_t *));
			rows.values[kept++] = rows.values[i];
		}

		rows.values_num = kept;
		zbx_hashset_destroy(&keys);
	}

	/* the hash is of the rows that the run reads: the address rows are compared when it is the same (D253: an address alone */
	/* requests no run, and it is no new data for the page)                                                               */
	zbx_chrcpy_alloc(&rows_json, &alloc, &offset, '[');

	for (int i = 0, n = 0; i < rows.values_num; i++)
	{
		if (ZBX_TOPOLOGY_SECTION_ADDRESS == rows.values[i]->section)
			continue;

		if (0 != n++)
			zbx_chrcpy_alloc(&rows_json, &alloc, &offset, ',');

		zbx_strcpy_alloc(&rows_json, &alloc, &offset, rows.values[i]->json);
	}

	zbx_chrcpy_alloc(&rows_json, &alloc, &offset, ']');

	zbx_sha256_hash_len(rows_json, offset, (char *)digest);
	zbx_bin2hex(digest, sizeof(digest), hash, sizeof(hash));

	if (SUCCEED != lld_topology_rows_store(itemid, hostid, value_clock, server_time, &rows, hash, rows_total,
			topo_result, lifetime, row_types))
	{
		zabbix_log(LOG_LEVEL_WARNING, "cannot store topology snapshot of discovery rule " ZBX_FS_UI64,
				itemid);
	}

	/* LLD spec section 3.5: the lines name the row type */
	for (int n = 0; n < ZBX_LLD_TOPO_TYPES_NUM; n++)
	{
		int		section = types[n];
		const char	*name = lld_topology_section_name(section);

		if (ZBX_TOPOLOGY_SECTION_DEVICE == section && 0 != device_rows)
		{
			char	*line = zbx_dsprintf(NULL, "Topology (%s): %d rows, one expected\n", name, device_rows);

			*info = zbx_strdcat(*info, line);
			zbx_free(line);
		}
		else if (valid[n] + silent[n] != total[n])
		{
			char	*text = NULL, *line;

			lld_topology_reasons_format(lld_topology_contract(section), reasons[n], &text);
			line = zbx_dsprintf(NULL, "Topology (%s): %d of %d rows skipped: %s\n", name,
					total[n] - valid[n] - silent[n], total[n], ZBX_NULL2EMPTY_STR(text));
			*info = zbx_strdcat(*info, line);
			zbx_free(line);
			zbx_free(text);
		}

		if (0 != duplicates[n])
		{
			char	*line = zbx_dsprintf(NULL, "Topology (%s): %d rows with a key that another row has, the first one is"
					" used\n", name, duplicates[n]);

			*info = zbx_strdcat(*info, line);
			zbx_free(line);
		}
	}

	/* a rule without prototypes is no topology rule any more: nothing is said of its rows */
	if (0 != unknown_num && 0 != row_types)
	{
		char	*line = zbx_dsprintf(NULL, "Topology: %d rows skipped: unknown {#TOPOLOGY.TYPE} \"%s\"\n",
				unknown_num, unknown_first);

		*info = zbx_strdcat(*info, line);
		zbx_free(line);
	}

	if (0 != without && 0 != row_types)
	{
		char	*line = zbx_dsprintf(NULL, "Topology: %d rows skipped: neither a device, a port nor a neighbor\n",
				without);

		*info = zbx_strdcat(*info, line);
		zbx_free(line);
	}

	/* LLD spec 2.54 section 3.5 (D194): of the step result only a source with dropped rows is a line, in the order of */
	/* the step parameter; "MIB found" and "MIB not found" are no error */
	for (int i = 0; i < topo_result->sources_num; i++)
	{
		char	*line;

		if (ZBX_LLD_TOPO_MIB_FOUND != topo_result->sources[i].mib_state || 0 == topo_result->sources[i].rows_dropped)
			continue;

		line = zbx_dsprintf(NULL, "Topology source %s: %d rows dropped\n", topo_result->sources[i].source,
				topo_result->sources[i].rows_dropped);
		*info = zbx_strdcat(*info, line);
		zbx_free(line);
	}

	zbx_free(rows_json);
	zbx_vector_lld_topo_row_ptr_clear_ext(&rows, lld_topology_row_free);
	zbx_vector_lld_topo_row_ptr_destroy(&rows);
}
