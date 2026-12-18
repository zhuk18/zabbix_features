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

#ifndef ZABBIX_TOPOLOGY_TARGETS_H
#define ZABBIX_TOPOLOGY_TARGETS_H

#include "zbxalgo.h"
#include "zbxdiscovery.h"
#include "zbxip.h"

/* why a Device without a host is not a target */
typedef enum
{
	ZBX_TOPO_TARGET_OK = 0,
	ZBX_TOPO_TARGET_HAS_HOST,
	ZBX_TOPO_TARGET_STALE,
	ZBX_TOPO_TARGET_DUPLICATE,
	ZBX_TOPO_TARGET_NO_ADDRESS,
	ZBX_TOPO_TARGET_OUTSIDE,
	ZBX_TOPO_TARGET_NO_CAPABILITY,
	ZBX_TOPO_TARGET_ADDRESS_USED,
	ZBX_TOPO_TARGET_NO_HOST
}
zbx_topo_target_reason_t;

typedef struct
{
	zbx_uint64_t		deviceid;
	int			has_host;
	int			stale;
	int			duplicate;
	int			capable;	/* a bridge or router capability was reported */
	int			no_host;	/* the operator decision no_host finds the Device (D115) */
	zbx_vector_str_t	addresses;	/* in the order of preference, without link-local ones */
}
zbx_topo_target_cand_t;

/*
 * The targets of one cycle: for every candidate, in the order given, the first address inside the allowed
 * subnets, when the Device has no host and no operator decision no_host, is current, is no duplicate candidate, has a capability, and the
 * address is used by no host interface and taken by no Device before it. `reasons` (NULL or one int per
 * candidate) gets the reason. The addresses of `out` are not copied (they belong to the candidates).
 */
void	zbx_topology_targets_filter(const zbx_vector_ptr_t *cands, const zbx_vector_str_t *used,
		const zbx_iprange_t *allowed, int allowed_num, zbx_vector_str_t *out, int *reasons);

/* the targets (addresses, allocated) of the current database state for the allowed subnets; uses the zbx_db_* connection */
void	zbx_topology_targets_read(const zbx_iprange_t *allowed, int allowed_num, zbx_vector_str_t *out);

/* SUCCEED when the address belongs to a Device that the operator decision no_host finds (model §6.7.8, server/034) */
int	zbx_topology_targets_address_no_host(const char *ip);

/* discovery callback: replaces the allowed subnets in `ipranges` by one range per target */
void	zbx_topology_targets_discovery(zbx_uint64_t druleid, zbx_vector_iprange_t *ipranges);

/* after a run: wakes every topology-mode discovery rule whose target set got a new address */
void	zbx_topology_targets_after_run(void);

#endif
