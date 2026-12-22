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

/* The use of the targets (topology_targets_read.c) by the server: the discovery callback and the wake of the rules after a run. */

#include "topology_targets.h"

#include "zbxcacheconfig.h"
#include "zbxcommon.h"
#include "zbxdb.h"
#include "zbxdbhigh.h"
#include "zbxdiscovery.h"
#include "zbxipcservice.h"
#include "zbxnum.h"
#include "zbxstr.h"
#include "zbx_item_constants.h"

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
		{
			zbx_topology_targets_read(ipranges.values, ipranges.values_num, &targets);
			zbx_topology_targets_record(druleid, ipranges.values, ipranges.values_num);
		}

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
