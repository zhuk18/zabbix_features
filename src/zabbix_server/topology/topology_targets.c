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

/*
 * The targets of a topology-mode network discovery rule, read from what the runs wrote (topo_nodes,
 * topo_observations) and from the host interfaces. They are read from the database when the rule is due: the
 * discoverer has no run of its own, and a run keeps nothing in memory after it ends.
 */

#include "topology_targets.h"
#include "topology_jv.h"
#include "topology_run.h"

#include "zbxcacheconfig.h"
#include "zbxcommon.h"
#include "zbxdb.h"
#include "zbxdbhigh.h"
#include "zbxdiscovery.h"
#include "zbxipcservice.h"
#include "zbxnum.h"
#include "zbxstr.h"
#include "zbxtime.h"
#include "zbx_item_constants.h"

#define ZBX_TOPO_TARGETS_FRESH_DEFAULT	604800

static void	topology_targets_cand_free(zbx_topo_target_cand_t *c)
{
	zbx_vector_str_clear_ext(&c->addresses, zbx_str_free);
	zbx_vector_str_destroy(&c->addresses);
	zbx_free(c);
}

static int	topology_targets_fresh_seconds(void)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	int		ret = ZBX_TOPO_TARGETS_FRESH_DEFAULT, value;

	if (NULL == (result = zbx_db_select("select value from globalmacro"
			" where macro='{$TOPOLOGY.LINK.FRESH.SECONDS}'")))
		return ret;

	if (NULL != (row = zbx_db_fetch(result)) && SUCCEED == zbx_is_uint31(row[0], &value) && 60 <= value)
		ret = value;

	zbx_db_free_result(result);

	return ret;
}

static int	topology_targets_capable(const char *caps)
{
	const char	*p = caps;

	/* the capability names as received, separated by white space (CTopologyDeviceClass::bitsOf) */
	while ('\0' != *p)
	{
		const char	*e;

		while (' ' == *p || '\t' == *p || '\n' == *p)
			p++;

		for (e = p; '\0' != *e && ' ' != *e && '\t' != *e && '\n' != *e; e++)
			;

		if ((6 == e - p && 0 == strncmp(p, "bridge", 6)) || (6 == e - p && 0 == strncmp(p, "router", 6)))
			return SUCCEED;

		p = e;
	}

	return FAIL;
}

/* appends an address that can be probed (not hidden, not link-local) once */
static void	topology_targets_add_address(zbx_vector_str_t *addresses, const char *address)
{
	char	*text;

	if (NULL == address || '\0' == *address || NULL == (text = zbx_topology_addr_ip_text(address)))
		return;

	if (0 != zbx_topology_addr_counts_as_identity(text))
	{
		for (int i = 0; i < addresses->values_num; i++)
		{
			if (0 == strcmp(addresses->values[i], text))
			{
				zbx_free(text);
				return;
			}
		}

		zbx_vector_str_append(addresses, text);
		return;
	}

	zbx_free(text);
}

/* IPv4 before IPv6, then the text */
static int	topology_targets_address_compare(const void *a, const void *b)
{
	const char	*s1 = *(const char * const *)a, *s2 = *(const char * const *)b;
	int		v6_1 = NULL != strchr(s1, ':'), v6_2 = NULL != strchr(s2, ':');

	return v6_1 != v6_2 ? v6_1 - v6_2 : strcmp(s1, s2);
}

static int	topology_targets_cand_compare(const void *d1, const void *d2)
{
	const zbx_topo_target_cand_t	*c1 = *(const zbx_topo_target_cand_t * const *)d1;
	const zbx_topo_target_cand_t	*c2 = *(const zbx_topo_target_cand_t * const *)d2;

	ZBX_RETURN_IF_NOT_EQUAL(c1->deviceid, c2->deviceid);

	return 0;
}

void	zbx_topology_targets_read(const zbx_iprange_t *allowed, int allowed_num, zbx_vector_str_t *out)
{
	zbx_db_result_t		result;
	zbx_db_row_t		row;
	zbx_vector_ptr_t	cands;
	zbx_vector_str_t	used, found;
	int			now = (int)time(NULL), fresh, *reasons;

	fresh = topology_targets_fresh_seconds();

	zbx_vector_ptr_create(&cands);
	zbx_vector_str_create(&used);
	zbx_vector_str_create(&found);

	if (NULL == (result = zbx_db_select("select id,attrs from topo_nodes where type='device'"
			" and represented_by_node_id is null order by id")))
		goto out;

	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_topo_target_cand_t	*c;
		zbx_jv_t		*attrs, *dups;

		c = (zbx_topo_target_cand_t *)zbx_malloc(NULL, sizeof(zbx_topo_target_cand_t));
		memset(c, 0, sizeof(*c));
		zbx_vector_str_create(&c->addresses);
		ZBX_STR2UINT64(c->deviceid, row[0]);

		if (NULL != (attrs = zbx_jv_parse_obj(row[1])))
		{
			zbx_int64_t	last_seen = zbx_jv_get_int(attrs, "last_seen", 0);

			c->stale = last_seen < (zbx_int64_t)now - fresh;
			dups = zbx_jv_get(attrs, "duplicate_candidates");
			c->duplicate = NULL != dups && 0 < zbx_jv_len(dups);
			/* the management address of the Device goes first */
			topology_targets_add_address(&c->addresses, zbx_jv_get_str(attrs, "mgmt_ip", NULL));
			zbx_jv_free(attrs);
		}

		zbx_vector_ptr_append(&cands, c);
	}

	zbx_db_free_result(result);

	if (NULL != (result = zbx_db_select("select o.device_id,o.remote_attrs from topo_observations o join topo_nodes d"
			" on d.id=o.device_id where d.represented_by_node_id is null order by o.id")))
	{
		while (NULL != (row = zbx_db_fetch(result)))
		{
			zbx_topo_target_cand_t	key, *c, *keyp = &key;
			zbx_jv_t		*attrs;
			const char		*caps, *address;
			int			i;

			ZBX_STR2UINT64(key.deviceid, row[0]);

			if (FAIL == (i = zbx_vector_ptr_bsearch(&cands, keyp, topology_targets_cand_compare)) ||
					NULL == (attrs = zbx_jv_parse_obj(row[1])))
			{
				continue;
			}

			c = (zbx_topo_target_cand_t *)cands.values[i];

			if (NULL != (caps = zbx_jv_get_str(attrs, "rem_sys_cap", NULL)) &&
					SUCCEED == topology_targets_capable(caps))
			{
				c->capable = 1;
			}

			if (NULL != (address = zbx_jv_get_str(attrs, "rem_mgmt_ip", NULL)))
				topology_targets_add_address(&c->addresses, address);

			zbx_jv_free(attrs);
		}

		zbx_db_free_result(result);
	}

	/* the order of preference: the management address of the Device (already first), then IPv4 before IPv6 */
	for (int i = 0; i < cands.values_num; i++)
	{
		zbx_topo_target_cand_t	*c = (zbx_topo_target_cand_t *)cands.values[i];

		if (1 < c->addresses.values_num)
		{
			qsort(c->addresses.values + 1, (size_t)c->addresses.values_num - 1, sizeof(char *),
					topology_targets_address_compare);
		}
	}

	if (NULL != (result = zbx_db_select("select distinct ip from interface where ip<>''")))
	{
		while (NULL != (row = zbx_db_fetch(result)))
			zbx_vector_str_append(&used, zbx_strdup(NULL, row[0]));

		zbx_db_free_result(result);
	}

	reasons = (int *)zbx_malloc(NULL, sizeof(int) * (size_t)(cands.values_num + 1));
	zbx_topology_targets_filter(&cands, &used, allowed, allowed_num, &found, reasons);

	for (int i = 0; i < cands.values_num; i++)
	{
		zbx_topo_target_cand_t	*c = (zbx_topo_target_cand_t *)cands.values[i];

		zabbix_log(LOG_LEVEL_DEBUG, "%s() device:" ZBX_FS_UI64 " reason:%d addresses:%d allowed:%d", __func__,
				c->deviceid, reasons[i], c->addresses.values_num, allowed_num);
	}

	zbx_free(reasons);

	for (int i = 0; i < found.values_num; i++)
		zbx_vector_str_append(out, zbx_strdup(NULL, found.values[i]));
out:
	zbx_vector_str_destroy(&found);
	zbx_vector_str_clear_ext(&used, zbx_str_free);
	zbx_vector_str_destroy(&used);
	zbx_vector_ptr_clear_ext(&cands, (zbx_ptr_free_func_t)topology_targets_cand_free);
	zbx_vector_ptr_destroy(&cands);
}

void	zbx_topology_targets_discovery(zbx_uint64_t druleid, zbx_vector_iprange_t *ipranges)
{
	zbx_vector_str_t	targets;

	zbx_vector_str_create(&targets);
	zbx_topology_targets_read(ipranges->values, ipranges->values_num, &targets);

	zbx_vector_iprange_clear(ipranges);

	for (int i = 0; i < targets.values_num; i++)
	{
		zbx_iprange_t	ipr;

		if (SUCCEED == zbx_iprange_parse(&ipr, targets.values[i]))
			zbx_vector_iprange_append(ipranges, ipr);
	}

	zabbix_log(LOG_LEVEL_DEBUG, "%s() druleid:" ZBX_FS_UI64 " targets:%d", __func__, druleid,
			ipranges->values_num);

	zbx_vector_str_clear_ext(&targets, zbx_str_free);
	zbx_vector_str_destroy(&targets);
}

/* the targets of one rule as the manager saw them after the run before */
typedef struct
{
	zbx_uint64_t		druleid;
	zbx_vector_str_t	targets;
}
zbx_topo_rule_targets_t;

static zbx_vector_ptr_t	rule_targets;
static int		rule_targets_created = 0;

static void	topology_targets_wake_discoverer(void)
{
	zbx_ipc_socket_t	socket;
	char			*error = NULL;

	if (FAIL == zbx_ipc_socket_open(&socket, ZBX_IPC_SERVICE_DISCOVERER, SEC_PER_MIN, &error))
	{
		zabbix_log(LOG_LEVEL_WARNING, "cannot wake the discoverer: %s", error);
		zbx_free(error);
		return;
	}

	if (FAIL == zbx_ipc_socket_write(&socket, ZBX_IPC_DISCOVERER_WAKE, NULL, 0))
		zabbix_log(LOG_LEVEL_WARNING, "cannot wake the discoverer");

	zbx_ipc_socket_close(&socket);
}

void	zbx_topology_targets_after_run(void)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	int		woken = 0;

	if (0 == rule_targets_created)
	{
		zbx_vector_ptr_create(&rule_targets);
		rule_targets_created = 1;
	}

	zbx_db_connect(ZBX_DB_CONNECT_NORMAL);

	if (NULL == (result = zbx_db_select("select druleid,iprange from drules where target_type=%d and status=%d"
			" and proxyid is null", ZBX_DRULE_TARGET_TOPOLOGY, DRULE_STATUS_MONITORED)))
		goto out;

	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_dc_drule_t		drule;
		zbx_vector_iprange_t	ipranges;
		zbx_vector_str_t	targets;
		zbx_topo_rule_targets_t	*previous = NULL;
		zbx_uint64_t		druleid;
		int			added = 0;
		char			error[MAX_STRING_LEN];

		ZBX_STR2UINT64(druleid, row[0]);

		memset(&drule, 0, sizeof(drule));
		drule.name = (char *)"topology targets";
		drule.iprange = zbx_strdup(NULL, row[1]);
		zbx_vector_iprange_create(&ipranges);
		zbx_vector_str_create(&targets);

		if (SUCCEED == zbx_discovery_process_drule_iprange(&drule, &ipranges, error, sizeof(error)))
			zbx_topology_targets_read(ipranges.values, ipranges.values_num, &targets);

		for (int i = 0; i < rule_targets.values_num; i++)
		{
			if (((zbx_topo_rule_targets_t *)rule_targets.values[i])->druleid == druleid)
				previous = (zbx_topo_rule_targets_t *)rule_targets.values[i];
		}

		if (NULL == previous)
		{
			previous = (zbx_topo_rule_targets_t *)zbx_malloc(NULL, sizeof(zbx_topo_rule_targets_t));
			previous->druleid = druleid;
			zbx_vector_str_create(&previous->targets);
			zbx_vector_ptr_append(&rule_targets, previous);
		}

		for (int i = 0; i < targets.values_num && 0 == added; i++)
		{
			int	j;

			for (j = 0; j < previous->targets.values_num; j++)
			{
				if (0 == strcmp(previous->targets.values[j], targets.values[i]))
					break;
			}

			added = j == previous->targets.values_num;
		}

		zbx_vector_str_clear_ext(&previous->targets, zbx_str_free);

		for (int i = 0; i < targets.values_num; i++)
			zbx_vector_str_append(&previous->targets, targets.values[i]);

		if (0 != added)
		{
			zabbix_log(LOG_LEVEL_INFORMATION, "topology: %d targets for discovery rule " ZBX_FS_UI64
					", it starts now", targets.values_num, druleid);
			zbx_dc_drule_wake(druleid);
			woken++;
		}

		zbx_vector_str_destroy(&targets);	/* the strings moved to `previous` */
		zbx_vector_iprange_destroy(&ipranges);
		zbx_free(drule.iprange);
	}

	zbx_db_free_result(result);

	if (0 != woken)
		topology_targets_wake_discoverer();
out:
	zbx_db_close();
}
