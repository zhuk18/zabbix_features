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

/* the pure part of the targets of a topology-mode discovery rule: no database, unit tested */

#include "topology_targets.h"

#include "zbxcommon.h"

static int	topology_targets_in(const char *address, const zbx_iprange_t *allowed, int allowed_num)
{
	zbx_iprange_t	one;
	int		ip[ZBX_IPRANGE_GROUPS_V6];

	if (SUCCEED != zbx_iprange_parse(&one, address))
		return FAIL;

	zbx_iprange_first(&one, ip);

	for (int i = 0; i < allowed_num; i++)
	{
		if (allowed[i].type == one.type && SUCCEED == zbx_iprange_validate(&allowed[i], ip))
			return SUCCEED;
	}

	return FAIL;
}

void	zbx_topology_targets_filter(const zbx_vector_ptr_t *cands, const zbx_vector_str_t *used,
		const zbx_iprange_t *allowed, int allowed_num, zbx_vector_str_t *out, int *reasons)
{
	for (int i = 0; i < cands->values_num; i++)
	{
		const zbx_topo_target_cand_t	*c = (const zbx_topo_target_cand_t *)cands->values[i];
		zbx_topo_target_reason_t	reason = ZBX_TOPO_TARGET_OK;
		char				*address = NULL;

		if (0 != c->has_host)
			reason = ZBX_TOPO_TARGET_HAS_HOST;
		else if (0 != c->no_host)
			reason = ZBX_TOPO_TARGET_NO_HOST;
		else if (0 != c->stale)
			reason = ZBX_TOPO_TARGET_STALE;
		else if (0 != c->duplicate)
			reason = ZBX_TOPO_TARGET_DUPLICATE;
		else if (0 == c->addresses.values_num)
			reason = ZBX_TOPO_TARGET_NO_ADDRESS;
		else
		{
			for (int j = 0; j < c->addresses.values_num && NULL == address; j++)
			{
				if (SUCCEED == topology_targets_in(c->addresses.values[j], allowed, allowed_num))
					address = c->addresses.values[j];
			}

			if (NULL == address)
				reason = ZBX_TOPO_TARGET_OUTSIDE;
			else if (0 == c->capable)
				reason = ZBX_TOPO_TARGET_NO_CAPABILITY;
			else
			{
				for (int j = 0; j < used->values_num; j++)
				{
					if (0 == strcmp(used->values[j], address))
						reason = ZBX_TOPO_TARGET_ADDRESS_USED;
				}

				for (int j = 0; j < out->values_num; j++)
				{
					if (0 == strcmp(out->values[j], address))
						reason = ZBX_TOPO_TARGET_ADDRESS_USED;
				}
			}
		}

		if (NULL != reasons)
			reasons[i] = reason;

		if (ZBX_TOPO_TARGET_OK == reason)
			zbx_vector_str_append(out, address);
	}
}

void	zbx_topology_crawl_rows_free(zbx_vector_ptr_t *rows)
{
	for (int i = 0; i < rows->values_num; i++)
	{
		zbx_topo_crawl_row_t	*r = (zbx_topo_crawl_row_t *)rows->values[i];

		zbx_free(r->address);
		zbx_free(r);
	}

	zbx_vector_ptr_clear(rows);
}

static int	topology_targets_listed(const zbx_vector_str_t *list, const char *address)
{
	for (int i = 0; i < list->values_num; i++)
	{
		if (0 == strcmp(list->values[i], address))
			return SUCCEED;
	}

	return FAIL;
}

/*
 * One row for every candidate. The target set is the one of zbx_topology_targets_filter(); for the others the reason is
 * the first of the table of model 6.12: has_host, no_host, duplicate, no_address, not_routable, outside, in_use, else
 * `other` (stale, no capability, address taken by an earlier Device).
 */
int	zbx_topology_targets_classify(const zbx_vector_ptr_t *cands, const zbx_vector_str_t *used,
		const zbx_iprange_t *allowed, int allowed_num, zbx_vector_ptr_t *rows)
{
	zbx_vector_str_t	found;
	int			*reasons, next = 0;

	zbx_vector_str_create(&found);
	reasons = (int *)zbx_malloc(NULL, sizeof(int) * (size_t)(cands->values_num + 1));
	zbx_topology_targets_filter(cands, used, allowed, allowed_num, &found, reasons);

	for (int i = 0; i < cands->values_num; i++)
	{
		const zbx_topo_target_cand_t	*c = (const zbx_topo_target_cand_t *)cands->values[i];
		zbx_topo_crawl_row_t		*r = (zbx_topo_crawl_row_t *)zbx_malloc(NULL, sizeof(zbx_topo_crawl_row_t));
		const char			*address = NULL;

		r->deviceid = c->deviceid;

		if (ZBX_TOPO_TARGET_OK == reasons[i])
		{
			address = found.values[next++];
			r->reason = "target";
		}
		else
		{
			for (int j = 0; j < c->addresses.values_num && NULL == address; j++)
			{
				if (SUCCEED == topology_targets_in(c->addresses.values[j], allowed, allowed_num))
					address = c->addresses.values[j];
			}

			if (0 != c->has_host)
				r->reason = "has_host";
			else if (0 != c->no_host)
				r->reason = "no_host";
			else if (0 != c->duplicate)
				r->reason = "duplicate";
			else if (0 == c->addresses.values_num)
				r->reason = 0 != c->unroutable ? "not_routable" : "no_address";
			else if (NULL == address)
				r->reason = "outside";
			else if (SUCCEED == topology_targets_listed(used, address))
				r->reason = "in_use";
			else
				r->reason = "other";

			if (NULL == address && 0 < c->addresses.values_num)
				address = c->addresses.values[0];
		}

		r->address = NULL != address ? zbx_strdup(NULL, address) : NULL;
		zbx_vector_ptr_append(rows, r);
	}

	zbx_free(reasons);
	zbx_vector_str_destroy(&found);

	return SUCCEED;
}
