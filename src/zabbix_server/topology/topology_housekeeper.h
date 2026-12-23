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

#ifndef ZABBIX_TOPOLOGY_HOUSEKEEPER_H
#define ZABBIX_TOPOLOGY_HOUSEKEEPER_H

/* Housekeeping of the topology data (model 2.197 section 8.10, D152, server/056). */

typedef struct
{
	int	skipped;		/* 1: a run or an action holds the run lock or the fence; nothing was deleted, the next cycle tries again */
	int	devices;		/* rule 1: Devices not seen for longer than max(P, freshness threshold) */
	int	ports;			/* all Ports deleted: of the Devices of rule 1 (FK) and of rule 3 */
	int	links;			/* all links deleted: of the Devices and Ports of rule 1 (FK) and of rule 2 */
	int	links_superseded;	/* rule 2 */
	int	ports_orphan;		/* rule 3 */
	int	observations;		/* the observations of the deleted Ports (FK cascade) */
	int	fence_lost;		/* 1: the fence was lost between two batches, the cycle stopped */
	int	failed;			/* 1: a database query failed, the cycle stopped (the log says so) */
}
zbx_topology_hk_result_t;

/* the hooks of the tests (NULL in the server): `before_batch` runs after the fence of the cycle is taken and before the transaction of each batch starts */
typedef struct
{
	void	(*before_batch)(void *data, const char *rule);
	void	*data;
}
zbx_topology_hk_hooks_t;

/*
 * One cycle on the connection of the caller (zbx_db_connect() done): `period` is P in seconds, `batch` the largest number of rows of one delete (config_max_hk_delete, 0: no limit), `now` the clock of
 * the cycle. Takes the run lock without waiting and the fence; writes one audit record when something was deleted. Without the topology tables or with a lock that is not free it does nothing
 * (`skipped`).
 */
void	zbx_topology_housekeeping(int now, int period, int batch, const zbx_topology_hk_hooks_t *hooks,
		zbx_topology_hk_result_t *result);

/* the number of rows that the cycle deleted, for the line of the housekeeper in the log */
int	zbx_topology_housekeeping_deleted(const zbx_topology_hk_result_t *result);

#endif
