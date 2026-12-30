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
 * How long things live (model 8.7, D236): at its end, in the transaction of the links, a run deletes the Ports and
 * Devices that have no reason to exist. The links are already those of the rows (topology_links.c).
 *
 * A Port stays while a link touches it, a neighbor row has its result on it, it is bound, it was made by the operator
 * (model 9.7), or: a Port of a reporter while its row exists, a pseudo Port while a row of another reporter names it.
 * A Device stays while it has a host or a proxy, a link touches it or its Ports, a row that is not disabled has a
 * result that names it, an operator decision names it, or it is a manual Device.
 *
 * A reporter that failed keeps the results of its rows and its links, so nothing that its rows name goes.
 */

#include "topology_run.h"

#include "zbxdb.h"
#include "topology_dbq.h"
#include "zbxalgo.h"
#include "zbxcommon.h"
#include "zbxnum.h"
#include "zbxstr.h"

#include <string.h>
#include <strings.h>
#include <stdlib.h>

/* rows of topo_lld_row of a PORTS rule: TOPOLOGY_SECTION_PORT */
#define TLIFE_SECTION_PORT	1

/* the rows that can name something: those that the operator did not disable */
#define TLIFE_RESULTS		"select null from topo_link_state o join topo_lld_row r on r.topo_lld_rowid=o.row_id" \
				" where r.disabled=0 and "

typedef struct
{
	zbx_uint64_t	id, device_id, hostid;	/* hostid: of the Device of the Port, 0 = the Device has no host */
	char		*name;			/* normalized */
	char		*mac;
	zbx_int64_t	if_index;
	int		pseudo, local_ifindex, keep;
}
tlife_port_t;

typedef struct
{
	zbx_uint64_t	id, hostid;
	char		*name_key;
}
tlife_scope_port_t;

static void	tlife_port_free(void *data)
{
	tlife_port_t	*port = (tlife_port_t *)data;

	zbx_free(port->name);
	zbx_free(port->mac);
	zbx_free(port);
}

static void	tlife_scope_port_free(void *data)
{
	tlife_scope_port_t	*port = (tlife_scope_port_t *)data;

	zbx_free(port->name_key);
	zbx_free(port);
}

static char	*tlife_normalized(const char *name)
{
	char	buffer[1024];

	if (NULL == name || '\0' == *name)
		return NULL;

	zbx_topology_farport_normalize_port_name(name, buffer, sizeof(buffer));

	return zbx_strdup(NULL, buffer);
}

static int	tlife_same_name(const char *normalized, const char *name)
{
	char	*other;
	int	ret;

	if (NULL == normalized || NULL == (other = tlife_normalized(name)))
		return FAIL;

	ret = 0 == strcmp(normalized, other) ? SUCCEED : FAIL;
	zbx_free(other);

	return ret;
}

/* The indexes of the Ports: the rows are compared with the Ports of their host or Device only. At the target size   */
/* (50 000 Ports) a loop over all Ports for each row would be billions of steps in the transaction of the links     */
static int	tlife_port_host_cmp(const void *a, const void *b)
{
	const tlife_port_t	*x = *(const tlife_port_t * const *)a, *y = *(const tlife_port_t * const *)b;

	ZBX_RETURN_IF_NOT_EQUAL(x->hostid, y->hostid);
	return 0;
}

static int	tlife_port_device_cmp(const void *a, const void *b)
{
	const tlife_port_t	*x = *(const tlife_port_t * const *)a, *y = *(const tlife_port_t * const *)b;

	ZBX_RETURN_IF_NOT_EQUAL(x->device_id, y->device_id);
	return 0;
}

/* the first Port of a sorted index that is not before `key` */
static int	tlife_first(const zbx_vector_ptr_t *index, const tlife_port_t *key, int (*cmp)(const void *, const void *))
{
	int	low = 0, high = index->values_num;

	while (low < high)
	{
		int	mid = low + (high - low) / 2;

		if (0 > cmp(&index->values[mid], &key))
			low = mid + 1;
		else
			high = mid;
	}

	return low;
}

/* "<sql><column> in (ids)", in as many statements as needed, is what zbx_db_add_condition_alloc() writes */
static zbx_db_result_t	tlife_select_in(zbx_dbconn_t *db, const char *head, const char *column,
		const zbx_vector_uint64_t *ids)
{
	char		*sql = NULL;
	size_t		alloc = 0, offset = 0;
	zbx_db_result_t	result;

	zbx_strcpy_alloc(&sql, &alloc, &offset, head);
	zbx_db_add_condition_alloc(&sql, &alloc, &offset, column, ids->values, ids->values_num);
	result = zbx_dbconn_select(db, "%s", sql);
	zbx_free(sql);

	return result;
}

static int	tlife_delete(zbx_topology_run_t *run, zbx_dbconn_t *db, const char *type, zbx_vector_uint64_t *ids)
{
	for (int i = 0; i < ids->values_num; i += 500)
	{
		char	*sql = NULL;
		size_t	alloc = 0, offset = 0;
		int	num = ids->values_num - i < 500 ? ids->values_num - i : 500, ret;

		zbx_snprintf_alloc(&sql, &alloc, &offset, "delete from topo_nodes where type='%s' and", type);
		zbx_db_add_condition_alloc(&sql, &alloc, &offset, "id", ids->values + i, num);
		ret = zbx_dbconn_execute(db, "%s", sql);
		zbx_free(sql);

		if (ZBX_DB_OK > ret)
			return FAIL;

		for (int k = 0; k < num; k++)
			zbx_topology_store_forget_node(run, ids->values[i + k]);
	}

	return SUCCEED;
}

/* the Ports of the reporters that have a row of a PORTS rule stay */
static int	tlife_ports_with_rows(zbx_topology_run_t *run, zbx_dbconn_t *db, zbx_vector_ptr_t *ports)
{
	zbx_vector_ptr_t	index;
	zbx_vector_uint64_t	hostids;
	zbx_db_result_t		result;
	zbx_db_row_t		row;

	zbx_vector_uint64_create(&hostids);

	for (int i = 0; i < ports->values_num; i++)
	{
		const tlife_port_t	*port = (const tlife_port_t *)ports->values[i];

		if (0 != port->hostid && 0 == port->pseudo)
			zbx_vector_uint64_append(&hostids, port->hostid);
	}

	if (0 == hostids.values_num)
	{
		zbx_vector_uint64_destroy(&hostids);
		return SUCCEED;
	}

	zbx_vector_uint64_sort(&hostids, ZBX_DEFAULT_UINT64_COMPARE_FUNC);
	zbx_vector_uint64_uniq(&hostids, ZBX_DEFAULT_UINT64_COMPARE_FUNC);

	if (NULL == (result = tlife_select_in(db, "select s.hostid,r.if_index,r.name,r.row_json from topo_lld_row r"
			" join topo_lld_snapshot s on s.itemid=r.itemid where r.section=1 and", "s.hostid", &hostids)))
	{
		zbx_vector_uint64_destroy(&hostids);
		return FAIL;
	}

	zbx_vector_ptr_create(&index);
	for (int i = 0; i < ports->values_num; i++)
	{
		const tlife_port_t	*port = (const tlife_port_t *)ports->values[i];

		if (0 != port->hostid && 0 == port->pseudo)
			zbx_vector_ptr_append(&index, ports->values[i]);
	}
	zbx_vector_ptr_sort(&index, tlife_port_host_cmp);

	while (1 == zbx_topology_run_tick(run) && NULL != (row = zbx_db_fetch(result)))
	{
		tlife_port_t	key;
		zbx_int64_t	if_index = atoll(row[1]);
		zbx_jv_t	*json = zbx_jv_parse_obj(row[3]);
		char		*name = tlife_normalized(row[2]),
				*json_name = tlife_normalized(zbx_jv_get_str(json, "name", ""));

		ZBX_STR2UINT64(key.hostid, row[0]);

		for (int i = tlife_first(&index, &key, tlife_port_host_cmp); i < index.values_num; i++)
		{
			tlife_port_t	*port = (tlife_port_t *)index.values[i];

			if (port->hostid != key.hostid)
				break;

			if (0 == port->keep && ((0 != if_index && if_index == port->if_index) ||
					(NULL != port->name && NULL != name && 0 == strcmp(port->name, name)) ||
					(NULL != port->name && NULL != json_name && 0 == strcmp(port->name, json_name))))
			{
				port->keep = 1;
			}
		}

		zbx_free(name);
		zbx_free(json_name);
		zbx_jv_free(json);
	}
	zbx_db_free_result(result);
	zbx_vector_ptr_destroy(&index);
	zbx_vector_uint64_destroy(&hostids);

	return SUCCEED;
}

/* a pseudo Port, or a Port of a Device without a host, stays while a row names it */
static int	tlife_ports_named(zbx_topology_run_t *run, zbx_dbconn_t *db, zbx_vector_ptr_t *ports)
{
	zbx_vector_ptr_t	index;
	zbx_vector_uint64_t	deviceids;
	zbx_db_result_t		result;
	zbx_db_row_t		row;

	zbx_vector_uint64_create(&deviceids);

	for (int i = 0; i < ports->values_num; i++)
	{
		const tlife_port_t	*port = (const tlife_port_t *)ports->values[i];

		if (0 == port->keep && (0 == port->hostid || 0 != port->pseudo))
			zbx_vector_uint64_append(&deviceids, port->device_id);
	}

	if (0 == deviceids.values_num)
	{
		zbx_vector_uint64_destroy(&deviceids);
		return SUCCEED;
	}

	zbx_vector_uint64_sort(&deviceids, ZBX_DEFAULT_UINT64_COMPARE_FUNC);
	zbx_vector_uint64_uniq(&deviceids, ZBX_DEFAULT_UINT64_COMPARE_FUNC);

	if (NULL == (result = tlife_select_in(db, "select o.device_id,o.remote_attrs from topo_link_state o"
			" join topo_lld_row r on r.topo_lld_rowid=o.row_id where r.disabled=0 and", "o.device_id",
			&deviceids)))
	{
		zbx_vector_uint64_destroy(&deviceids);
		return FAIL;
	}

	zbx_vector_ptr_create(&index);
	for (int i = 0; i < ports->values_num; i++)
	{
		const tlife_port_t	*port = (const tlife_port_t *)ports->values[i];

		if (0 == port->keep && (0 == port->hostid || 0 != port->pseudo))
			zbx_vector_ptr_append(&index, ports->values[i]);
	}
	zbx_vector_ptr_sort(&index, tlife_port_device_cmp);

	while (1 == zbx_topology_run_tick(run) && NULL != (row = zbx_db_fetch(result)))
	{
		tlife_port_t	key;
		zbx_jv_t	*attrs = zbx_jv_parse_obj(row[1]);
		char		*label = zbx_topology_farport_far_pseudo_name(attrs);
		const char	*rem_port = zbx_jv_get_str(attrs, "rem_port", "");
		int		local_if_index = 0, numbered;

		numbered = SUCCEED == zbx_topology_farport_pseudo_local_if_index(rem_port,
				zbx_jv_get_str(attrs, "rem_port_type", ""), &local_if_index);
		ZBX_STR2UINT64(key.device_id, row[0]);

		for (int i = tlife_first(&index, &key, tlife_port_device_cmp); i < index.values_num; i++)
		{
			tlife_port_t	*port = (tlife_port_t *)index.values[i];

			if (port->device_id != key.device_id)
				break;

			if (0 != port->keep)
				continue;

			if (SUCCEED == tlife_same_name(port->name, label) ||
					SUCCEED == tlife_same_name(port->name, rem_port) ||
					SUCCEED == tlife_same_name(port->name, zbx_jv_get_str(attrs, "rem_port_desc", "")) ||
					(0 != numbered && 0 != port->local_ifindex && local_if_index == port->if_index) ||
					(NULL != port->mac && 0 == strcasecmp(port->mac, rem_port)))
			{
				port->keep = 1;
			}
		}

		zbx_free(label);
		zbx_jv_free(attrs);
	}
	zbx_db_free_result(result);
	zbx_vector_ptr_destroy(&index);
	zbx_vector_uint64_destroy(&deviceids);

	return SUCCEED;
}

static int	tlife_ports(zbx_topology_run_t *run, zbx_dbconn_t *db)
{
	zbx_vector_ptr_t	ports;
	zbx_vector_uint64_t	ids;
	zbx_db_result_t		result;
	zbx_db_row_t		row;
	int			ret = FAIL;

	zbx_vector_ptr_create(&ports);
	zbx_vector_uint64_create(&ids);

	if (NULL == (result = zbx_dbconn_select(db, "select p.id,p.device_id,p.attrs,h.host_ref from topo_nodes p"
			" join topo_nodes d on d.id=p.device_id"
			" left join topo_nodes h on h.id=d.represented_by_node_id and h.type='host'"
			" where p.type='port'"
			" and not exists (select null from topo_edges e where e.src_id=p.id)"
			" and not exists (select null from topo_edges e where e.dst_id=p.id)"
			" and not exists (" TLIFE_RESULTS "o.local_port_id=p.id)")))
		goto out;

	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_jv_t	*attrs = zbx_jv_parse_obj(row[2]);
		tlife_port_t	*port;
		const char	*mac;

		/* model 9.7: the run never deletes a manual Port; one that a PORTS row takes becomes a reported one */
		if (NULL != zbx_jv_get(attrs, "bind_if_index") || NULL != zbx_jv_get(attrs, "interface_name") ||
				0 == strcmp(zbx_jv_get_str(attrs, "source", ""), "manual"))
		{
			zbx_jv_free(attrs);
			continue;
		}

		port = (tlife_port_t *)zbx_calloc(NULL, 1, sizeof(tlife_port_t));
		ZBX_STR2UINT64(port->id, row[0]);
		ZBX_STR2UINT64(port->device_id, row[1]);

		if (SUCCEED != zbx_db_is_null(row[3]))
			ZBX_STR2UINT64(port->hostid, row[3]);

		port->name = tlife_normalized(zbx_jv_get_str(attrs, "name", ""));
		mac = zbx_jv_get_str(attrs, "mac", "");
		port->mac = '\0' == *mac ? NULL : zbx_strdup(NULL, mac);
		port->if_index = zbx_jv_get_int(attrs, "if_index", 0);
		port->pseudo = zbx_jv_as_bool(zbx_jv_get(attrs, "pseudo"), 0);
		port->local_ifindex = zbx_jv_as_bool(zbx_jv_get(attrs, "local_ifindex"), 0);
		zbx_vector_ptr_append(&ports, port);
		zbx_jv_free(attrs);
	}
	zbx_db_free_result(result);

	if (SUCCEED != tlife_ports_with_rows(run, db, &ports) || SUCCEED != tlife_ports_named(run, db, &ports))
		goto out;

	/* a stopped run: the Ports that stay are not all marked, so nothing is deleted */
	if (0 != run->stopped)
	{
		ret = SUCCEED;
		goto out;
	}

	for (int i = 0; i < ports.values_num; i++)
	{
		const tlife_port_t	*port = (const tlife_port_t *)ports.values[i];

		if (0 == port->keep)
			zbx_vector_uint64_append(&ids, port->id);
	}

	ret = tlife_delete(run, db, "port", &ids);
out:
	zbx_vector_ptr_clear_ext(&ports, tlife_port_free);
	zbx_vector_ptr_destroy(&ports);
	zbx_vector_uint64_destroy(&ids);

	return ret;
}

static void	tlife_add_key(const char *key, zbx_vector_str_t *keys)
{
	if (NULL != key && '\0' != *key)
		zbx_vector_str_append(keys, zbx_strdup(NULL, key));
}

/* the identity keys that the operator decisions name (a no_host record is none), sorted */
static int	tlife_decision_keys(zbx_dbconn_t *db, zbx_vector_str_t *keys)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;

	if (NULL == (result = zbx_dbconn_select(db, "select key_a,key_b,keys_b from topo_decision where kind<>'no_host'")))
		return FAIL;

	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_jv_t	*more;

		tlife_add_key(row[0], keys);
		tlife_add_key(SUCCEED == zbx_db_is_null(row[1]) ? NULL : row[1], keys);

		if (SUCCEED == zbx_db_is_null(row[2]) || NULL == (more = zbx_jv_parse(row[2])))
			continue;

		for (int i = 0; i < zbx_jv_len(more); i++)
			tlife_add_key(zbx_jv_as_str(zbx_jv_val_at(more, i), ""), keys);

		zbx_jv_free(more);
	}
	zbx_db_free_result(result);
	zbx_vector_str_sort(keys, ZBX_DEFAULT_STR_COMPARE_FUNC);

	return SUCCEED;
}

/* A `port:` key "port:<reporter hostid>:<port name key>:<name key>" finds the Devices without an identity key that */
/* have the name and were seen at that port of the reporter (6.7.8): their ids are appended to `kept`.             */
static int	tlife_port_key_devices(zbx_topology_run_t *run, zbx_dbconn_t *db, const zbx_vector_str_t *keys, zbx_vector_uint64_t *kept)
{
	zbx_vector_ptr_t	ports;
	zbx_db_result_t		result;
	zbx_db_row_t		row;
	int			num = 0, ret = FAIL;

	for (int i = 0; i < keys->values_num; i++)
		num += 0 == strncmp(keys->values[i], "port:", 5);

	if (0 == num)
		return SUCCEED;

	zbx_vector_ptr_create(&ports);

	if (NULL == (result = zbx_dbconn_select(db, "select p.id,p.attrs,h.host_ref from topo_nodes p"
			" join topo_nodes d on d.id=p.device_id"
			" join topo_nodes h on h.id=d.represented_by_node_id and h.type='host' where p.type='port'"
			" order by p.id")))
		goto out;

	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_jv_t		*attrs = zbx_jv_parse_obj(row[1]);
		tlife_scope_port_t	*port = (tlife_scope_port_t *)zbx_malloc(NULL, sizeof(tlife_scope_port_t));

		port->name_key = zbx_topology_addr_name_key(zbx_jv_get_str(attrs, "name", ""));
		ZBX_STR2UINT64(port->id, row[0]);
		ZBX_STR2UINT64(port->hostid, row[2]);
		zbx_vector_ptr_append(&ports, port);
		zbx_jv_free(attrs);
	}
	zbx_db_free_result(result);

	if (NULL == (result = zbx_dbconn_select(db, "select d.id,d.attrs from topo_nodes d where d.type='device'"
			" and not exists (select null from topo_identity_keys k where k.device_id=d.id)")))
		goto out;

	while (1 == zbx_topology_run_tick(run) && NULL != (row = zbx_db_fetch(result)))
	{
		zbx_jv_t		*attrs = zbx_jv_parse_obj(row[1]);
		char			*name_key = zbx_topology_addr_name_key(zbx_jv_get_str(attrs, "sysname", ""));
		zbx_vector_uint64_t	seen;

		zbx_vector_uint64_create(&seen);

		if (NULL != name_key && '\0' != *name_key)
			zbx_topology_addr_scope_ports(attrs, &seen);

		for (int i = 0; i < seen.values_num; i++)
		{
			const tlife_scope_port_t	*port = NULL;
			char				*key;
			int				low = 0, high = ports.values_num;

			while (low < high)	/* the Ports are ordered by id */
			{
				int			mid = low + (high - low) / 2;
				const tlife_scope_port_t	*at = (const tlife_scope_port_t *)ports.values[mid];

				if (at->id == seen.values[i])
				{
					port = at;
					break;
				}
				if (at->id < seen.values[i])
					low = mid + 1;
				else
					high = mid;
			}

			if (NULL == port || NULL == port->name_key || '\0' == *port->name_key)
				continue;

			key = zbx_dsprintf(NULL, "port:" ZBX_FS_UI64 ":%s:%s", port->hostid, port->name_key, name_key);

			if (FAIL != zbx_vector_str_bsearch(keys, key, ZBX_DEFAULT_STR_COMPARE_FUNC))
			{
				zbx_uint64_t	id;

				ZBX_STR2UINT64(id, row[0]);
				zbx_vector_uint64_append(kept, id);
			}

			zbx_free(key);
		}

		zbx_vector_uint64_destroy(&seen);
		zbx_free(name_key);
		zbx_jv_free(attrs);
	}
	zbx_db_free_result(result);
	ret = SUCCEED;
out:
	zbx_vector_ptr_clear_ext(&ports, tlife_scope_port_free);
	zbx_vector_ptr_destroy(&ports);

	return ret;
}

/* the Devices that the acknowledgements of the manual links name */
static int	tlife_acknowledged_devices(zbx_dbconn_t *db, zbx_vector_uint64_t *kept)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;

	if (NULL == (result = zbx_dbconn_select(db, "select attrs from topo_edges where attrs like '%%shadow_ack%%'")))
		return FAIL;

	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_jv_t	*attrs = zbx_jv_parse_obj(row[0]), *list = zbx_jv_get(attrs, "shadow_ack");

		for (int i = 0; NULL != list && i < zbx_jv_len(list); i++)
		{
			zbx_uint64_t	id = (zbx_uint64_t)zbx_jv_get_int(zbx_jv_val_at(list, i), "device_id", 0);

			if (0 != id)
				zbx_vector_uint64_append(kept, id);
		}

		zbx_jv_free(attrs);
	}
	zbx_db_free_result(result);

	return SUCCEED;
}

static int	tlife_devices(zbx_topology_run_t *run, zbx_dbconn_t *db)
{
	zbx_vector_uint64_t	candidates, kept, ids;
	zbx_vector_str_t	keys;
	zbx_db_result_t		result;
	zbx_db_row_t		row;
	int			ret = FAIL;

	zbx_vector_uint64_create(&candidates);
	zbx_vector_uint64_create(&kept);
	zbx_vector_uint64_create(&ids);
	zbx_vector_str_create(&keys);

	if (NULL == (result = zbx_dbconn_select(db, "select d.id from topo_nodes d where d.type='device'"
			" and d.represented_by_node_id is null"
			" and not exists (select null from topo_edges e where e.src_id=d.id)"
			" and not exists (select null from topo_edges e where e.dst_id=d.id)"
			" and not exists (select null from topo_nodes p join topo_edges e on e.src_id=p.id"
			" where p.device_id=d.id)"
			" and not exists (select null from topo_nodes p join topo_edges e on e.dst_id=p.id"
			" where p.device_id=d.id)"
			" and not exists (" TLIFE_RESULTS "o.device_id=d.id)"
			" order by d.id")))
		goto out;

	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_uint64_t	id;

		ZBX_STR2UINT64(id, row[0]);
		zbx_vector_uint64_append(&candidates, id);
	}
	zbx_db_free_result(result);

	if (0 == candidates.values_num)
	{
		ret = SUCCEED;
		goto out;
	}

	if (SUCCEED != tlife_decision_keys(db, &keys) || SUCCEED != tlife_port_key_devices(run, db, &keys, &kept) ||
			SUCCEED != tlife_acknowledged_devices(db, &kept))
		goto out;

	if (0 != run->stopped)
	{
		ret = SUCCEED;
		goto out;
	}

	/* a manual Device, or one of whose keys a decision names */
	if (NULL == (result = tlife_select_in(db, "select device_id,key_,kind from topo_identity_keys where",
			"device_id", &candidates)))
		goto out;

	while (NULL != (row = zbx_db_fetch(result)))
	{
		if (0 == strcmp(row[2], "manual") ||
				FAIL != zbx_vector_str_bsearch(&keys, row[1], ZBX_DEFAULT_STR_COMPARE_FUNC))
		{
			zbx_uint64_t	id;

			ZBX_STR2UINT64(id, row[0]);
			zbx_vector_uint64_append(&kept, id);
		}
	}
	zbx_db_free_result(result);
	zbx_vector_uint64_sort(&kept, ZBX_DEFAULT_UINT64_COMPARE_FUNC);

	for (int i = 0; i < candidates.values_num; i++)
	{
		if (FAIL == zbx_vector_uint64_bsearch(&kept, candidates.values[i], ZBX_DEFAULT_UINT64_COMPARE_FUNC))
			zbx_vector_uint64_append(&ids, candidates.values[i]);
	}

	/* the Ports of a deleted Device go by the foreign key */
	ret = tlife_delete(run, db, "device", &ids);
out:
	zbx_vector_str_clear_ext(&keys, zbx_str_free);
	zbx_vector_str_destroy(&keys);
	zbx_vector_uint64_destroy(&candidates);
	zbx_vector_uint64_destroy(&kept);
	zbx_vector_uint64_destroy(&ids);

	return ret;
}

int	zbx_topology_life_apply(zbx_topology_run_t *run, zbx_dbconn_t *db)
{
	return SUCCEED == tlife_ports(run, db) && SUCCEED == tlife_devices(run, db) ? SUCCEED : FAIL;
}
