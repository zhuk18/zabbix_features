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
	int			unroutable;	/* an address was seen and left out: link-local, loopback or unspecified (model 6.12 `not_routable`) */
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

/* one row of topo_crawl_target (model 2.195 §6.12): the Device, the address that was looked at (NULL: none) and the reason, "target" for a target */
typedef struct
{
	zbx_uint64_t	deviceid;
	char		*address;
	const char	*reason;
}
zbx_topo_crawl_row_t;

/* the decision of the run for every Device of the scope of the rule, as the table of model §6.12 names it (the first reason that applies, in the order of the table, else `other`); the same
 * filter decides the targets as for the discoverer: a Device is "target" here if and only if its address is in `targets` of zbx_topology_targets_read() for the same allowed subnets.
 * `rows` gets zbx_topo_crawl_row_t * (free with zbx_topology_crawl_rows_free()). Returns FAIL when the database cannot be read. */
int	zbx_topology_targets_classify(const zbx_vector_ptr_t *cands, const zbx_vector_str_t *used,
		const zbx_iprange_t *allowed, int allowed_num, zbx_vector_ptr_t *rows);
int	zbx_topology_targets_decide(const zbx_iprange_t *allowed, int allowed_num, zbx_vector_ptr_t *rows);
void	zbx_topology_crawl_rows_free(zbx_vector_ptr_t *rows);

/* replaces the rows of `topo_crawl_target` of the rule by the decision, in one transaction (model §6.12) */
void	zbx_topology_targets_record(zbx_uint64_t druleid, const zbx_iprange_t *allowed, int allowed_num);

/* the settings of Administration -> General -> Topology (UI spec 12.14) and their defaults */
#define ZBX_TOPO_SETTING_LINK_STALE_PERIOD	"topology_link_stale_period"
#define ZBX_TOPO_SETTING_MAX_PORT_NEIGHBORS	"topology_max_port_neighbors"
#define ZBX_TOPO_FRESH_DEFAULT			604800
#define ZBX_TOPO_PORT_NEIGHBORS_DEFAULT		32

/* the value of the setting "Link is stale after" (a time period of at least 1 minute) in seconds; the default for */
/* NULL or any other text                                                                                        */
int	zbx_topology_fresh_parse(const char *text);

/* the freshness threshold of model 8.8 in seconds, read from the settings; uses the zbx_db_* connection */
int	zbx_topology_fresh_seconds(void);

/* the targets (addresses, allocated) of the current database state for the allowed subnets; uses the zbx_db_* connection */
void	zbx_topology_targets_read(const zbx_iprange_t *allowed, int allowed_num, zbx_vector_str_t *out);

/* SUCCEED when the address belongs to a Device that the operator decision no_host finds (model §6.7.8, server/034) */
int	zbx_topology_targets_address_no_host(const char *ip);

/* discovery callback: replaces the allowed subnets in `ipranges` by one range per target */
void	zbx_topology_targets_discovery(zbx_uint64_t druleid, zbx_vector_iprange_t *ipranges);

/* after a run: wakes every topology-mode discovery rule whose target set got a new address */
void	zbx_topology_targets_after_run(void);

#endif
