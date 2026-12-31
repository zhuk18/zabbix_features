/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software; you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

/*
 * server/011: IngestFarPort.php in C (the step "Far port", model sections 6.7.2, 6.7.3, 8.1).
 * PHP IngestData (task 154) is not ported: what PHP asks of $this->run->data is read with SQL here
 * (realPorts, pseudoPorts, hasRealPort, findPort, attrs).
 */

#include "zbxcommon.h"
#include "topology_dbq.h"
#include "zbxdb.h"
#include "zbxlog.h"
#include "zbxnum.h"
#include "zbxstr.h"

#include "topology_normalize.h"
#include "topology_run.h"

#include <ctype.h>
#include <math.h>
#include <string.h>

/* a Port of a Device as IngestData::portInfoOf describes it, with its attrs */
typedef struct
{
	zbx_uint64_t	id;
	int		has_if;		/* the key if_index is in attrs */
	zbx_int64_t	if_index;
	int		pseudo;		/* attrs.pseudo is true or "true" */
	int		real;		/* attrs.pseudo is false or "false" */
	char		*name;		/* NULL = no name key (or not a scalar) */
	zbx_jv_t	*attrs;
}
fp_port_t;

static void	fp_port_free(fp_port_t *port)
{
	zbx_free(port->name);
	zbx_jv_free(port->attrs);
	zbx_free(port);
}

static void	fp_ports_free(zbx_vector_ptr_t *ports)
{
	zbx_vector_ptr_clear_ext(ports, (zbx_clean_func_t)fp_port_free);
	zbx_vector_ptr_destroy(ports);
}

/* IngestData::castSigned */
static zbx_int64_t	fp_cast_signed(const zbx_jv_t *value)
{
	switch (zbx_jv_type(value))
	{
		case ZBX_JV_INT:
			return zbx_jv_as_int(value, 0);
		case ZBX_JV_DBL:
			return (zbx_int64_t)round(zbx_jv_as_int(value, 0));
		case ZBX_JV_STR:
			return (zbx_int64_t)round(atof(zbx_jv_as_str(value, "")));
		default:
			return 0;
	}
}

static int	fp_flag(const zbx_jv_t *value, int want)
{
	if (NULL == value)
		return 0;
	if (ZBX_JV_BOOL == zbx_jv_type(value))
		return zbx_jv_as_bool(value, 0) == want;
	if (ZBX_JV_STR == zbx_jv_type(value))
		return 0 == strcmp(zbx_jv_as_str(value, ""), 0 != want ? "true" : "false");
	return 0;
}

/* the text of a scalar as PHP (string) gives it; NULL for null, array, object */
static char	*fp_scalar_text(const zbx_jv_t *value)
{
	char	*text = zbx_jv_text(value);

	if (NULL != text)
		return text;

	return ZBX_JV_DBL == zbx_jv_type(value) ? zbx_dsprintf(NULL, "%.15g", (double)zbx_jv_as_int(value, 0)) : NULL;
}

static int	fp_jv_truthy(const zbx_jv_t *value)
{
	switch (zbx_jv_type(value))
	{
		case ZBX_JV_BOOL:
		case ZBX_JV_INT:
			return 0 != zbx_jv_as_int(value, 0);
		case ZBX_JV_DBL:
			return 0 != zbx_jv_as_int(value, 0);
		case ZBX_JV_STR:
			return '\0' != *zbx_jv_as_str(value, "") && 0 != strcmp(zbx_jv_as_str(value, ""), "0");
		case ZBX_JV_ARR:
		case ZBX_JV_OBJ:
			return 0 != zbx_jv_len(value);
		default:
			return 0;
	}
}

/* a Device's ports in id order (IngestData::portsOf), from the run's read of topo_nodes */
static int	fp_ports_load(zbx_topology_run_t *run, zbx_uint64_t device_id, zbx_vector_ptr_t *ports)
{
	zbx_vector_uint64_t	ids;

	zbx_vector_ptr_create(ports);
	zbx_vector_uint64_create(&ids);
	if (SUCCEED != zbx_topology_store_ports_of(run, device_id, &ids))
	{
		zbx_vector_uint64_destroy(&ids);
		return FAIL;
	}
	for (int i = 0; i < ids.values_num; i++)
	{
		fp_port_t	*port = (fp_port_t *)zbx_calloc(NULL, 1, sizeof(*port));
		zbx_jv_t	*value;

		port->id = ids.values[i];
		port->attrs = zbx_topology_store_node_attrs(run, port->id);
		if (zbx_jv_has(port->attrs, "if_index"))
		{
			port->has_if = 1;
			port->if_index = fp_cast_signed(zbx_jv_get(port->attrs, "if_index"));
		}
		value = zbx_jv_get(port->attrs, "pseudo");
		port->pseudo = fp_flag(value, 1);
		port->real = fp_flag(value, 0);
		if (zbx_jv_has(port->attrs, "name"))
			port->name = fp_scalar_text(zbx_jv_get(port->attrs, "name"));
		zbx_vector_ptr_append(ports, port);
	}
	zbx_vector_uint64_destroy(&ids);
	return SUCCEED;
}

static int	fp_has_real_port(const zbx_vector_ptr_t *ports)
{
	for (int i = 0; i < ports->values_num; i++)
	{
		if (0 != ((const fp_port_t *)ports->values[i])->real)
			return 1;
	}
	return 0;
}

/* nameKey(name) ?? '' : allocated, "" when no key */
static char	*fp_name_key(const char *name)
{
	char	*key = NULL == name ? NULL : zbx_topology_normalize_name_key(name);

	return NULL != key ? key : zbx_strdup(NULL, "");
}

/* IngestFarPort::normalizePortName */
void	zbx_topology_farport_normalize_port_name(const char *name, char *out, size_t out_size)
{
	char	*key = fp_name_key(name);

	zbx_strlcpy(out, key, out_size);
	zbx_free(key);
}

/* IngestFarPort::pseudoLocalIfIndex */
int	zbx_topology_farport_pseudo_local_if_index(const char *remote_port_id, const char *remote_port_id_subtype,
		int *if_index)
{
	if (NULL == remote_port_id_subtype || 0 != strcmp(remote_port_id_subtype, "local") || NULL == remote_port_id)
		return FAIL;
	return zbx_topology_normalize_numeric_id(remote_port_id, if_index);
}

/* IngestFarPort::farPseudoName */
char	*zbx_topology_farport_far_pseudo_name(const zbx_jv_t *row)
{
	const char	*rem_port = zbx_jv_get_str(row, "rem_port", ""), *desc = zbx_jv_get_str(row, "rem_port_desc", ""),
			*type = zbx_jv_get_str(row, "rem_port_type", ""),
			*source = zbx_jv_get_str(row, "source", "lldp");
	int		number, by_port_id;

	by_port_id = 0 == strcmp(source, "cdp") || 0 == strcmp(type, "interfaceName") ||
			(0 == strcmp(type, "local") && SUCCEED != zbx_topology_normalize_numeric_id(rem_port, &number));

	if (0 != by_port_id)
		return zbx_strdup(NULL, '\0' != *rem_port ? rem_port : desc);
	return zbx_strdup(NULL, '\0' != *desc ? desc : rem_port);
}

/* ------------------------------------------------------------------------------------------------------------ */
/* pseudoNote                                                                                                    */
/* ------------------------------------------------------------------------------------------------------------ */

/* PHP "static $seen" of pseudoNote: port id => {outcome, index (-1 = null)}; reset by reindex_pseudo_ports(),
 * which runs once at the start of every run before any other function of this file (the PHP run) */
static zbx_jv_t	*fp_seen;

static int	fp_priority(const char *outcome)
{
	static const char *const names[] = {"ambiguous", "move_failed", "kept_manual", "converted", "removed"};

	for (int i = 0; i < 5; i++)
	{
		if (0 == strcmp(names[i], outcome))
			return i + 1;
	}
	return 6;
}

static int	fp_is_core_key(const char *key)
{
	return 0 == strcmp(key, "outcome") || 0 == strcmp(key, "device_id") || 0 == strcmp(key, "port_id") ||
			0 == strcmp(key, "name");
}

/* IngestFarPort::pseudoNote; `extra` is an object or NULL and is owned by the call */
static void	fp_pseudo_note(zbx_topology_run_t *run, const char *outcome, zbx_uint64_t device_id,
		zbx_uint64_t port_id, const char *name, zbx_jv_t *extra)
{
	zbx_jv_t	*list = zbx_jv_arr_at(run->summary, "pseudo_ports"), *seen, *entry;
	char		counter[64], port_key[32];
	zbx_int64_t	index;

	if (NULL == extra)
		extra = zbx_jv_obj();
	if (NULL == fp_seen)
		fp_seen = zbx_jv_obj();

	zbx_snprintf(port_key, sizeof(port_key), ZBX_FS_UI64, port_id);

	if (NULL != (seen = zbx_jv_get(fp_seen, port_key)))
	{
		const char	*seen_outcome = zbx_jv_get_str(seen, "outcome", "");

		index = zbx_jv_get_int(seen, "index", -1);

		if (fp_priority(outcome) < fp_priority(seen_outcome))
		{
			zbx_snprintf(counter, sizeof(counter), "pseudo_ports_%s", seen_outcome);
			zbx_jv_inc(run->summary, counter, -1);
			zbx_snprintf(counter, sizeof(counter), "pseudo_ports_%s", outcome);
			zbx_jv_inc(run->summary, counter, 1);

			if (-1 != index && NULL != (entry = zbx_jv_val_at(list, (int)index)))
			{
				zbx_jv_t	*also, *diff, *old_also = zbx_jv_get(entry, "also");
				char		*before_outcome = zbx_strdup(NULL, zbx_jv_get_str(entry, "outcome", ""));

				also = NULL != old_also && ZBX_JV_OBJ == zbx_jv_type(old_also) ? zbx_jv_clone(old_also) :
						zbx_jv_obj();
				diff = zbx_jv_obj();
				for (int i = 0; i < zbx_jv_len(entry); i++)
				{
					const char	*key = zbx_jv_key_at(entry, i);

					if (!fp_is_core_key(key) && 0 != strcmp(key, "also"))
						zbx_jv_set(diff, key, zbx_jv_clone(zbx_jv_val_at(entry, i)));
				}
				zbx_jv_set(also, before_outcome, diff);
				zbx_free(before_outcome);

				/* the entry is rewritten in place: [core] + $extra + ['also' => $also] */
				while (0 < zbx_jv_len(entry))
				{
					char	*key = zbx_strdup(NULL, zbx_jv_key_at(entry, 0));

					zbx_jv_del(entry, key);
					zbx_free(key);
				}
				zbx_jv_set(entry, "outcome", zbx_jv_str(outcome));
				zbx_jv_set(entry, "device_id", zbx_jv_int((zbx_int64_t)device_id));
				zbx_jv_set(entry, "port_id", zbx_jv_int((zbx_int64_t)port_id));
				zbx_jv_set(entry, "name", zbx_jv_str(name));
				for (int i = 0; i < zbx_jv_len(extra); i++)
				{
					const char	*key = zbx_jv_key_at(extra, i);

					if (!fp_is_core_key(key))
						zbx_jv_set(entry, key, zbx_jv_clone(zbx_jv_val_at(extra, i)));
				}
				if (!zbx_jv_has(entry, "also"))
					zbx_jv_set(entry, "also", also);
				else
					zbx_jv_free(also);
			}
			zbx_jv_set(seen, "outcome", zbx_jv_str(outcome));
		}
		else if (-1 != index && NULL != (entry = zbx_jv_val_at(list, (int)index)))
		{
			zbx_jv_t	*also = zbx_jv_obj_at(entry, "also");

			zbx_jv_set(also, outcome, extra);
			extra = NULL;
		}
		zbx_jv_free(extra);
		return;
	}

	zbx_snprintf(counter, sizeof(counter), "pseudo_ports_%s", outcome);
	zbx_jv_inc(run->summary, counter, 1);

	index = -1;
	if (200 > zbx_jv_len(list))
	{
		entry = zbx_jv_push(list, zbx_jv_obj());
		zbx_jv_set(entry, "outcome", zbx_jv_str(outcome));
		zbx_jv_set(entry, "device_id", zbx_jv_int((zbx_int64_t)device_id));
		zbx_jv_set(entry, "port_id", zbx_jv_int((zbx_int64_t)port_id));
		zbx_jv_set(entry, "name", zbx_jv_str(name));
		for (int i = 0; i < zbx_jv_len(extra); i++)
		{
			const char	*key = zbx_jv_key_at(extra, i);

			if (!fp_is_core_key(key))
				zbx_jv_set(entry, key, zbx_jv_clone(zbx_jv_val_at(extra, i)));
		}
		index = zbx_jv_len(list) - 1;
	}
	seen = zbx_jv_set(fp_seen, port_key, zbx_jv_obj());
	zbx_jv_set(seen, "outcome", zbx_jv_str(outcome));
	zbx_jv_set(seen, "index", zbx_jv_int(index));
	zbx_jv_free(extra);
}

/* ------------------------------------------------------------------------------------------------------------ */
/* small SQL helpers                                                                                             */
/* ------------------------------------------------------------------------------------------------------------ */

static int	fp_ret(int *down, int ret)
{
	if (NULL != down)
		*down = ZBX_DB_DOWN == ret;
	return ZBX_DB_OK <= ret ? SUCCEED : FAIL;
}

#define fp_exec(run, down, ...)	fp_ret(down, zbx_dbconn_execute((run)->db, __VA_ARGS__))

/* a link with both Ports, copied out of the result; `attrs` as zbx_topology_link_attrs() makes them */
typedef struct
{
	zbx_uint64_t	id;
	zbx_uint64_t	src_id;		/* the Ports */
	zbx_uint64_t	dst_id;
	zbx_uint64_t	dst_device;
	char		*attrs;
}
fp_edge_t;

static void	fp_edge_free(fp_edge_t *edge)
{
	zbx_free(edge->attrs);
	zbx_free(edge);
}

static int	fp_edges_of_port(zbx_topology_run_t *run, zbx_uint64_t port_id, int ordered, zbx_vector_ptr_t *edges)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;

	zbx_vector_ptr_create(edges);
	if (NULL == (result = zbx_dbconn_select(run->db, "select " ZBX_TOPOLOGY_LINK_FIELDS " from topo_link"
			" where dst_portid is not null and (src_portid=" ZBX_FS_UI64 " or dst_portid=" ZBX_FS_UI64 ")%s",
			port_id, port_id, 0 != ordered ? " order by topo_linkid" : "")))
	{
		return FAIL;
	}
	while (NULL != (row = zbx_db_fetch(result)))
	{
		fp_edge_t	*edge = (fp_edge_t *)zbx_calloc(NULL, 1, sizeof(*edge));
		zbx_jv_t	*attrs = zbx_topology_link_attrs(row);

		ZBX_STR2UINT64(edge->id, row[0]);
		ZBX_STR2UINT64(edge->src_id, row[1]);
		ZBX_STR2UINT64(edge->dst_device, row[2]);
		ZBX_STR2UINT64(edge->dst_id, row[3]);
		edge->attrs = zbx_jv_dump(attrs);
		zbx_jv_free(attrs);
		zbx_vector_ptr_append(edges, edge);
	}
	zbx_db_free_result(result);
	return SUCCEED;
}

/* the Device of a Port; 0 on a database error or no such Port */
static zbx_uint64_t	fp_device_of(zbx_topology_run_t *run, zbx_uint64_t port_id)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	zbx_uint64_t	device_id = 0;

	if (NULL == (result = zbx_dbconn_select(run->db, "select device_id from topo_nodes where id=" ZBX_FS_UI64,
			port_id)))
	{
		return 0;
	}
	if (NULL != (row = zbx_db_fetch(result)) && SUCCEED != zbx_db_is_null(row[0]))
		ZBX_STR2UINT64(device_id, row[0]);
	zbx_db_free_result(result);

	return device_id;
}

/* the ends and the values of a link; dst_portid 0 = the far Port is not known */
static int	fp_write_link(zbx_topology_run_t *run, zbx_uint64_t linkid, zbx_uint64_t src_portid,
		zbx_uint64_t dst_deviceid, zbx_uint64_t dst_portid, const zbx_jv_t *attrs)
{
	char	*set = zbx_topology_link_set(run->db, attrs, 0 != dst_portid), port[32];
	int	ret, down;

	if (0 == dst_portid)
		zbx_strlcpy(port, "null", sizeof(port));
	else
		zbx_snprintf(port, sizeof(port), ZBX_FS_UI64, dst_portid);

	ret = fp_exec(run, &down, "update topo_link set src_portid=" ZBX_FS_UI64 ",dst_deviceid=" ZBX_FS_UI64
			",dst_portid=%s,%s,updated_at=%d where topo_linkid=" ZBX_FS_UI64, src_portid, dst_deviceid, port,
			set, run->now, linkid);
	zbx_free(set);
	return 0 != down ? -1 : ret;
}

/* ------------------------------------------------------------------------------------------------------------ */
/* mergePseudoPort                                                                                               */
/* ------------------------------------------------------------------------------------------------------------ */

/* IngestFarPort::mergePseudoPort */
int	zbx_topology_farport_merge_pseudo_port(zbx_topology_run_t *run, zbx_uint64_t reporter_device_id,
		zbx_uint64_t real_port_id, const char *real_port_name)
{
	zbx_vector_ptr_t	ports, matches, edges;
	char			*normalized_real = fp_name_key(real_port_name);
	int			ret = FAIL, all_repointed = 1;
	fp_port_t		*match;
	zbx_uint64_t		pseudo_port_id;

	zbx_vector_ptr_create(&matches);
	if (SUCCEED != fp_ports_load(run, reporter_device_id, &ports))
		goto out_matches;

	/* IngestData::pseudoPorts(device, except real port) in the order of the ids */
	for (int i = 0; i < ports.values_num; i++)
	{
		fp_port_t	*port = (fp_port_t *)ports.values[i];
		char		*key;

		if (0 == port->pseudo || port->id == real_port_id)
			continue;
		key = fp_name_key(port->name);
		if (0 == strcmp(key, normalized_real))
			zbx_vector_ptr_append(&matches, port);
		zbx_free(key);
	}

	if (1 != matches.values_num)
	{
		for (int i = 0; 1 < matches.values_num && i < matches.values_num; i++)
		{
			fp_port_t	*m = (fp_port_t *)matches.values[i];
			zbx_jv_t	*extra = zbx_jv_obj();

			zbx_jv_set(extra, "real_port_id", zbx_jv_int((zbx_int64_t)real_port_id));
			zbx_jv_set(extra, "real_port", zbx_jv_str(real_port_name));
			fp_pseudo_note(run, "ambiguous", reporter_device_id, m->id, NULL != m->name ? m->name : "", extra);
		}
		ret = SUCCEED;
		goto out_ports;
	}

	match = (fp_port_t *)matches.values[0];
	pseudo_port_id = match->id;

	if (SUCCEED != fp_edges_of_port(run, pseudo_port_id, 0, &edges))
	{
		zbx_vector_ptr_destroy(&edges);
		goto out_ports;
	}

	for (int i = 0; i < edges.values_num; i++)
	{
		fp_edge_t	*edge = (fp_edge_t *)edges.values[i];
		zbx_uint64_t	other_id, new_src, new_dst;
		int		exists, occupied = 0, update_ret;
		zbx_jv_t	*attrs;
		zbx_db_result_t	result;

		other_id = edge->src_id == pseudo_port_id ? edge->dst_id : edge->src_id;
		if (other_id == real_port_id)
		{
			/* already directly linked: drop the redundant edge */
			zbx_topology_store_forget_observations(run, 0);	/* the edge of an observation goes away (ON DELETE SET NULL) */
			if (SUCCEED != fp_exec(run, NULL, "delete from topo_link where topo_linkid=" ZBX_FS_UI64, edge->id))
				goto out_edges;
			continue;
		}

		if (other_id < real_port_id)
		{
			new_src = other_id;
			new_dst = real_port_id;
		}
		else
		{
			new_src = real_port_id;
			new_dst = other_id;
		}

		attrs = zbx_jv_parse_obj(edge->attrs);
		/* the other side's merge may have made this edge redundant */
		if (SUCCEED != zbx_topology_exists(run, &exists, "select 1 from topo_link where src_portid=" ZBX_FS_UI64
				" and dst_portid=" ZBX_FS_UI64 " and topo_linkid<>" ZBX_FS_UI64, new_src, new_dst, edge->id))
		{
			zbx_jv_free(attrs);
			goto out_edges;
		}
		if (0 != exists)
		{
			zbx_jv_free(attrs);
			zbx_topology_store_forget_observations(run, 0);	/* the edge of an observation goes away (ON DELETE SET NULL) */
			if (SUCCEED != fp_exec(run, NULL, "delete from topo_link where topo_linkid=" ZBX_FS_UI64, edge->id))
				goto out_edges;
			continue;
		}

		/* a Port has at most one active link */
		if (NULL == (result = zbx_dbconn_select(run->db, "select 1 from topo_link where topo_linkid<>" ZBX_FS_UI64
				" and (src_portid=" ZBX_FS_UI64 " or dst_portid=" ZBX_FS_UI64 ")", edge->id, real_port_id,
				real_port_id)))
		{
			zbx_jv_free(attrs);
			goto out_edges;
		}
		if (NULL != zbx_db_fetch(result))
			occupied = 1;
		zbx_db_free_result(result);

		if (0 != occupied)
		{
			zbx_jv_t	*extra = zbx_jv_obj();

			zbx_jv_set(extra, "edge_id", zbx_jv_int((zbx_int64_t)edge->id));
			zbx_jv_set(extra, "real_port_id", zbx_jv_int((zbx_int64_t)real_port_id));
			zbx_jv_set(extra, "real_port", zbx_jv_str(real_port_name));
			fp_pseudo_note(run, "move_failed", reporter_device_id, pseudo_port_id,
					NULL != match->name ? match->name : "", extra);
			all_repointed = 0;
			zbx_jv_free(attrs);
			continue;
		}

		update_ret = fp_write_link(run, edge->id, new_src, new_dst == real_port_id ? reporter_device_id :
				(other_id == edge->dst_id ? edge->dst_device : fp_device_of(run, other_id)), new_dst, attrs);
		zbx_jv_free(attrs);
		if (-1 == update_ret)
			goto out_edges;
		if (SUCCEED != update_ret)
		{
			/* not expected after the checks above; reported instead of aborting the reporter */
			zbx_jv_t	*extra = zbx_jv_obj();

			zbx_jv_set(extra, "edge_id", zbx_jv_int((zbx_int64_t)edge->id));
			zbx_jv_set(extra, "error", zbx_jv_str("update of the edge failed"));
			fp_pseudo_note(run, "move_failed", reporter_device_id, pseudo_port_id,
					NULL != match->name ? match->name : "", extra);
			all_repointed = 0;
		}
	}

	ret = SUCCEED;
	if (0 != all_repointed)
	{
		zbx_topology_store_forget_node(run, pseudo_port_id);	/* the Port goes away below; its cached attrs and the Port index are read again */
		if (SUCCEED != fp_exec(run, NULL, "delete from topo_nodes where id=" ZBX_FS_UI64 " and type='port'",
				pseudo_port_id))
		{
			ret = FAIL;
		}
		else
		{
			zabbix_log(LOG_LEVEL_DEBUG, "topology: merged pseudo-Port #" ZBX_FS_UI64 " into real Port #"
					ZBX_FS_UI64 " ('%s') on device #" ZBX_FS_UI64, pseudo_port_id, real_port_id,
					real_port_name, reporter_device_id);
		}
	}
out_edges:
	zbx_vector_ptr_clear_ext(&edges, (zbx_clean_func_t)fp_edge_free);
	zbx_vector_ptr_destroy(&edges);
out_ports:
	fp_ports_free(&ports);
out_matches:
	zbx_vector_ptr_destroy(&matches);
	zbx_free(normalized_real);
	return ret;
}

/* ------------------------------------------------------------------------------------------------------------ */
/* identifyFarPort                                                                                               */
/* ------------------------------------------------------------------------------------------------------------ */

/* the ports (by index in `ports`) whose name key equals the key of `name` */
static void	fp_by_name(const zbx_vector_ptr_t *ports, const char *name, zbx_vector_uint64_t *hits)
{
	char	*key = fp_name_key(name);

	if ('\0' != *key)
	{
		for (int i = 0; i < ports->values_num; i++)
		{
			const fp_port_t	*port = (const fp_port_t *)ports->values[i];
			char		*port_key;

			if (0 == port->real)
				continue;
			port_key = fp_name_key(port->name);
			if (0 == strcmp(port_key, key))
				zbx_vector_uint64_append(hits, (zbx_uint64_t)i);
			zbx_free(port_key);
		}
	}
	zbx_free(key);
}

/* The bridge path (model 2.190 §6.7.2, D141, corpus F25; 2.192, D144): the name keys of the Ports of the Device whose ifType in the PORTS rows ({#IFTYPE}) is 209 (bridge). The raw ifType is
 * not kept in the Port (only its class); the run reads it once, from the PORTS rows of its reporters, into the map run->bridge_ports (Device id => names), built next to the map of port MACs. */
static void	fp_bridge_keys(const zbx_topology_run_t *run, zbx_uint64_t device_id, zbx_vector_str_t *keys)
{
	char		id[32];
	const zbx_jv_t	*names;

	if (NULL == run->bridge_ports)
		return;

	zbx_snprintf(id, sizeof(id), ZBX_FS_UI64, device_id);
	if (NULL == (names = zbx_jv_get(run->bridge_ports, id)))
		return;

	for (int i = 0; i < zbx_jv_len(names); i++)
	{
		char	*key = fp_name_key(zbx_jv_as_str(zbx_jv_val_at(names, i), ""));

		if ('\0' != *key)
			zbx_vector_str_append(keys, key);
		else
			zbx_free(key);
	}
}

/* The bridge path of a port id: `rem_port` is `<bridge>/.../<port>`, the first part is a Port of the Device whose ifType is 209 (`bridge_keys`) and the primary match by name found no
 * Port: the Port named by the last part, when it is exactly one; else 0 (as before: rem_port_desc, then port_unmatched). */
static zbx_uint64_t	fp_bridge_path(const zbx_vector_ptr_t *ports, const char *rem_port, const zbx_vector_str_t *bridge_keys)
{
	const char		*slash = strchr(rem_port, '/'), *last = strrchr(rem_port, '/');
	char			*first, *first_key;
	zbx_vector_uint64_t	hits;
	zbx_uint64_t		id = 0;
	int			is_bridge = 0;

	if (NULL == slash || '\0' == *(last + 1))
		return 0;

	first = zbx_strdup(NULL, rem_port);
	first[slash - rem_port] = '\0';
	first_key = fp_name_key(first);
	zbx_free(first);

	/* the first part is a Port of this Device (a real one) of type 209 */
	for (int i = 0; i < ports->values_num && 0 == is_bridge; i++)
	{
		const fp_port_t	*port = (const fp_port_t *)ports->values[i];
		char		*port_key;

		if (0 == port->real)
			continue;
		port_key = fp_name_key(port->name);
		if (0 == strcmp(port_key, first_key))
		{
			for (int k = 0; k < bridge_keys->values_num; k++)
			{
				if (0 == strcmp(bridge_keys->values[k], first_key))
					is_bridge = 1;
			}
		}
		zbx_free(port_key);
	}
	zbx_free(first_key);

	if (0 == is_bridge)
		return 0;

	zbx_vector_uint64_create(&hits);
	fp_by_name(ports, last + 1, &hits);
	if (1 == hits.values_num)
		id = ((const fp_port_t *)ports->values[hits.values[0]])->id;
	zbx_vector_uint64_destroy(&hits);

	return id;
}

/* IngestFarPort::identifyFarPort over the already loaded ports of the Device (the real ones count).
 * Returns the id of the one Port, 0 for none; *shared = 1 when a step matched several. */
static zbx_uint64_t	fp_identify_far_port(const zbx_vector_ptr_t *ports, const zbx_jv_t *row, const zbx_vector_str_t *bridge_keys, int *shared)
{
	const char		*rem_port = zbx_jv_get_str(row, "rem_port", ""), *desc = zbx_jv_get_str(row,
					"rem_port_desc", ""), *type = zbx_jv_get_str(row, "rem_port_type", "");
	zbx_vector_uint64_t	primary, fallback;
	zbx_uint64_t		id = 0;
	int			number, by_name = 0;

	*shared = 0;
	zbx_vector_uint64_create(&primary);
	zbx_vector_uint64_create(&fallback);

	if ('\0' != *rem_port)
	{
		if (0 == strcmp(zbx_jv_get_str(row, "source", "lldp"), "cdp") || 0 == strcmp(type, "interfaceName"))
		{
			fp_by_name(ports, rem_port, &primary);
			by_name = 1;
		}
		else if (0 == strcmp(type, "macAddress"))
		{
			zbx_vector_uint64_t	idx;
			const char		**macs;
			char			**lower, *id_lower;
			int			n = 0, hit = -1;

			zbx_vector_uint64_create(&idx);
			macs = (const char **)zbx_malloc(NULL, sizeof(char *) * (size_t)(ports->values_num + 1));
			lower = (char **)zbx_malloc(NULL, sizeof(char *) * (size_t)(ports->values_num + 1));
			for (int i = 0; i < ports->values_num; i++)
			{
				const fp_port_t	*port = (const fp_port_t *)ports->values[i];
				char		*mac;

				if (0 == port->real)
					continue;
				mac = zbx_strdup(NULL, zbx_jv_get_str(port->attrs, "mac", ""));
				for (char *p = mac; '\0' != *p; p++)
					*p = (char)tolower((unsigned char)*p);
				lower[n] = mac;
				macs[n++] = mac;
				zbx_vector_uint64_append(&idx, (zbx_uint64_t)i);
			}
			id_lower = zbx_strdup(NULL, rem_port);
			for (char *p = id_lower; '\0' != *p; p++)
				*p = (char)tolower((unsigned char)*p);
			if (SUCCEED == zbx_topology_normalize_port_mac(id_lower, macs, n, &hit) && -1 != hit)
				zbx_vector_uint64_append(&primary, idx.values[hit]);
			zbx_free(id_lower);
			for (int i = 0; i < n; i++)
				zbx_free(lower[i]);
			zbx_free(lower);
			zbx_free(macs);
			zbx_vector_uint64_destroy(&idx);
		}
		else if (0 == strcmp(type, "local") && SUCCEED == zbx_topology_normalize_numeric_id(rem_port, &number))
		{
			zbx_vector_uint64_t	by_desc;

			zbx_vector_uint64_create(&by_desc);
			if ('\0' != *desc)
				fp_by_name(ports, desc, &by_desc);
			if (1 == by_desc.values_num)
			{
				zbx_vector_uint64_append(&primary, by_desc.values[0]);
			}
			else
			{
				for (int i = 0; i < ports->values_num; i++)
				{
					const fp_port_t	*port = (const fp_port_t *)ports->values[i];

					if (0 != port->real && (port->has_if ? port->if_index : 0) == number)
						zbx_vector_uint64_append(&primary, (zbx_uint64_t)i);
				}
				if (0 == primary.values_num)
					fp_by_name(ports, rem_port, &primary);
			}
			zbx_vector_uint64_destroy(&by_desc);
		}
		else
		{
			fp_by_name(ports, rem_port, &primary);
			by_name = 1;
		}

		/* model 2.190 §6.7.2 "Bridge path": the primary match by name found no Port */
		if (0 != by_name && 0 == primary.values_num && NULL != bridge_keys)
		{
			zbx_uint64_t	bridged = fp_bridge_path(ports, rem_port, bridge_keys);

			if (0 != bridged)
			{
				for (int i = 0; i < ports->values_num; i++)
				{
					if (((const fp_port_t *)ports->values[i])->id == bridged)
						zbx_vector_uint64_append(&primary, (zbx_uint64_t)i);
				}
			}
		}
	}

	if (1 < primary.values_num)
	{
		*shared = 1;
	}
	else if (1 == primary.values_num)
	{
		id = ((const fp_port_t *)ports->values[primary.values[0]])->id;
	}
	else if ('\0' != *desc)
	{
		fp_by_name(ports, desc, &fallback);
		if (1 < fallback.values_num)
			*shared = 1;
		else if (1 == fallback.values_num)
			id = ((const fp_port_t *)ports->values[fallback.values[0]])->id;
	}

	zbx_vector_uint64_destroy(&primary);
	zbx_vector_uint64_destroy(&fallback);
	return id;
}

/* ------------------------------------------------------------------------------------------------------------ */
/* convertLeftoverPseudoPorts                                                                                    */
/* ------------------------------------------------------------------------------------------------------------ */

/* the object of `advertised` reduced to the far port hint keys: array_filter(array_intersect_key(...)) */
static zbx_jv_t	*fp_hint_from(const zbx_jv_t *advertised)
{
	zbx_jv_t	*hint = zbx_jv_obj();

	for (int i = 0; i < zbx_jv_len(advertised); i++)
	{
		const char	*key = zbx_jv_key_at(advertised, i);
		const zbx_jv_t	*value = zbx_jv_val_at(advertised, i);

		if (0 != strcmp(key, "rem_port") && 0 != strcmp(key, "rem_port_desc") &&
				0 != strcmp(key, "rem_port_type"))
		{
			continue;
		}
		if (zbx_jv_is_null(value) || (ZBX_JV_STR == zbx_jv_type(value) &&
				'\0' == *zbx_jv_as_str(value, "")))
		{
			continue;
		}
		zbx_jv_set(hint, key, zbx_jv_clone(value));
	}
	return hint;
}

/* IngestFarPort::convertLeftoverPseudoPorts */
int	zbx_topology_farport_convert_leftover_pseudo_ports(zbx_topology_run_t *run, zbx_uint64_t device_id)
{
	zbx_vector_ptr_t	ports;
	int			ret = FAIL;

	if (SUCCEED != fp_ports_load(run, device_id, &ports))
		return FAIL;
	if (0 == fp_has_real_port(&ports))
	{
		ret = SUCCEED;
		goto out;
	}

	for (int p = 0; p < ports.values_num; p++)
	{
		const fp_port_t	*pport = (const fp_port_t *)ports.values[p];
		zbx_vector_ptr_t	edges;
		zbx_uint64_t		port_id = pport->id;
		char			*name;
		zbx_jv_t		*kept_manual, *failed;
		int			converted = 0, links = 0, tick;

		if (0 == pport->pseudo)
			continue;
		if (1 != (tick = zbx_topology_run_tick(run)))
		{
			ret = SUCCEED;
			goto out;
		}

		name = zbx_strdup(NULL, zbx_jv_get_str(pport->attrs, "name", ""));
		kept_manual = zbx_jv_arr();
		failed = zbx_jv_arr();

		if (SUCCEED != fp_edges_of_port(run, port_id, 1, &edges))
		{
			zbx_vector_ptr_destroy(&edges);
			zbx_free(name);
			zbx_jv_free(kept_manual);
			zbx_jv_free(failed);
			goto out;
		}

		for (int e = 0; e < edges.values_num; e++)
		{
			fp_edge_t	*edge = (fp_edge_t *)edges.values[e];
			zbx_jv_t	*attrs, *hint = NULL, *new_attrs, *via;
			zbx_uint64_t	other;
			int		pseudo_is_src, exists, update_ret;
			zbx_db_result_t	result;
			zbx_db_row_t	row;
			char		*error = NULL;

			if (1 != zbx_topology_run_tick(run))
			{
				ret = SUCCEED;
				zbx_vector_ptr_clear_ext(&edges, (zbx_clean_func_t)fp_edge_free);
				zbx_vector_ptr_destroy(&edges);
				zbx_free(name);
				zbx_jv_free(kept_manual);
				zbx_jv_free(failed);
				goto out;
			}
			links++;
			attrs = zbx_jv_parse_obj(edge->attrs);
			via = zbx_jv_get(attrs, "discovered_via");

			if (zbx_jv_is_null(via) || (ZBX_JV_STR == zbx_jv_type(via) &&
					0 == strcmp(zbx_jv_as_str(via, ""), "manual")))
			{
				zbx_jv_push(kept_manual, zbx_jv_int((zbx_int64_t)edge->id));
				zbx_jv_free(attrs);
				continue;
			}

			pseudo_is_src = edge->src_id == port_id;
			other = 0 != pseudo_is_src ? edge->dst_id : edge->src_id;

			if (SUCCEED != zbx_topology_exists(run, &exists, "select 1 from topo_link where dst_portid is null"
					" and src_portid=" ZBX_FS_UI64 " and dst_deviceid=" ZBX_FS_UI64, other, device_id))
			{
				zbx_jv_free(attrs);
				goto out_edges_fail;
			}
			if (0 != exists)
			{
				zbx_jv_push(failed, zbx_jv_int((zbx_int64_t)edge->id));
				zbx_jv_free(attrs);
				continue;
			}

			if (NULL == (result = zbx_dbconn_select(run->db, "select remote_attrs from topo_link_state"
					" where local_port_id=" ZBX_FS_UI64 " and device_id=" ZBX_FS_UI64
					" and outcome<>'old_snapshot' order by last_seen desc,row_id desc limit 1", other,
					device_id)))
			{
				zbx_jv_free(attrs);
				goto out_edges_fail;
			}
			if (NULL != (row = zbx_db_fetch(result)) && NULL != row[0])
			{
				zbx_jv_t	*advertised = zbx_jv_parse_obj(row[0]);

				hint = fp_hint_from(advertised);
				zbx_jv_free(advertised);
			}
			zbx_db_free_result(result);
			if (NULL == hint || 0 == zbx_jv_len(hint))
			{
				zbx_jv_free(hint);
				hint = zbx_jv_obj();
				zbx_jv_set(hint, "rem_port_desc", zbx_jv_str(name));
			}

			new_attrs = zbx_jv_obj();
			zbx_jv_set(new_attrs, "discovered_via", NULL != via ? zbx_jv_clone(via) : zbx_jv_null());
			zbx_jv_set(new_attrs, "far_port_reason", zbx_jv_str("port_unmatched"));
			zbx_jv_set(new_attrs, "far_port_hint", hint);
			zbx_jv_set(new_attrs, "last_seen", zbx_jv_int(zbx_jv_get_int(attrs, "last_seen", 0)));

			if (SUCCEED != zbx_topology_store_validate_link(run, other, device_id, 0, new_attrs, &error))
			{
				zabbix_log(LOG_LEVEL_WARNING, "topology: convert of the pseudo-Port edge failed: %s",
						NULL != error ? error : "");
				zbx_free(error);
				zbx_jv_free(new_attrs);
				zbx_jv_free(attrs);
				goto out_edges_fail;
			}
			update_ret = fp_write_link(run, edge->id, other, device_id, 0, new_attrs);
			zbx_jv_free(new_attrs);
			zbx_jv_free(attrs);
			if (SUCCEED != update_ret)
				goto out_edges_fail;
			converted++;
			continue;
out_edges_fail:
			zbx_vector_ptr_clear_ext(&edges, (zbx_clean_func_t)fp_edge_free);
			zbx_vector_ptr_destroy(&edges);
			zbx_free(name);
			zbx_jv_free(kept_manual);
			zbx_jv_free(failed);
			goto out;
		}
		zbx_vector_ptr_clear_ext(&edges, (zbx_clean_func_t)fp_edge_free);
		zbx_vector_ptr_destroy(&edges);

		if (0 < zbx_jv_len(kept_manual))
		{
			zbx_jv_t	*extra = zbx_jv_obj();

			zbx_jv_set(extra, "edge_ids", zbx_jv_clone(kept_manual));
			fp_pseudo_note(run, "kept_manual", device_id, port_id, name, extra);
		}
		if (0 < zbx_jv_len(failed))
		{
			zbx_jv_t	*extra = zbx_jv_obj();

			zbx_jv_set(extra, "edge_ids", zbx_jv_clone(failed));
			fp_pseudo_note(run, "move_failed", device_id, port_id, name, extra);
		}
		if (0 < zbx_jv_len(kept_manual) || 0 < zbx_jv_len(failed))
		{
			/* model 2.180 (D128, 9.7): the Device is a reporter now; the kept pseudo Port loses its binding */
			if (NULL != zbx_jv_get(pport->attrs, "bind_if_index") || NULL != zbx_jv_get(pport->attrs, "interface_name"))
			{
				zbx_jv_t	*unbound = zbx_jv_clone(pport->attrs);

				zbx_jv_del(unbound, "bind_if_index");
				zbx_jv_del(unbound, "interface_name");
				if (SUCCEED != zbx_topology_store_write_attrs(run, port_id, unbound, pport->attrs, NULL))
				{
					zbx_jv_free(unbound);
					zbx_free(name);
					zbx_jv_free(kept_manual);
					zbx_jv_free(failed);
					goto out;
				}
				zbx_jv_free(unbound);
			}
			zbx_free(name);
			zbx_jv_free(kept_manual);
			zbx_jv_free(failed);
			continue;	/* the port stays: something is still attached to it */
		}
		zbx_jv_free(kept_manual);
		zbx_jv_free(failed);

		if (SUCCEED != fp_exec(run, NULL, "delete from topo_nodes where id=" ZBX_FS_UI64 " and type='port'",
				port_id))
		{
			zbx_free(name);
			goto out;
		}
		zbx_topology_store_forget_node(run, port_id);
		{
			zbx_jv_t	*extra = zbx_jv_obj();

			zbx_jv_set(extra, "links", zbx_jv_int(converted));
			fp_pseudo_note(run, 0 < links ? "converted" : "removed", device_id, port_id, name, extra);
		}
		zbx_free(name);
	}
	ret = SUCCEED;
out:
	fp_ports_free(&ports);
	return ret;
}

/* ------------------------------------------------------------------------------------------------------------ */
/* ifType, status                                                                                                */
/* ------------------------------------------------------------------------------------------------------------ */

/* IngestFarPort::ifType */
const char	*zbx_topology_farport_if_type(const char *value, const char *name)
{
	static const char *const virtual_types[] = {"24", "53", "131", "135", "136", "150", "166", "209", NULL};
	static const char *const prefixes[] = {"mgmt", "management", "fxp0", "me0", "oob", NULL};
	char	*trimmed, *key;
	size_t	len;
	int	digits = 1;

	trimmed = zbx_strdup(NULL, NULL != value ? value : "");
	zbx_lrtrim(trimmed, " \t\n\r\v");
	len = strlen(trimmed);

	if (0 == strcmp(trimmed, "physical") || 0 == strcmp(trimmed, "lag") || 0 == strcmp(trimmed, "mgmt") ||
			0 == strcmp(trimmed, "virtual"))
	{
		const char	*ret = 0 == strcmp(trimmed, "physical") ? "physical" : (0 == strcmp(trimmed, "lag") ?
				"lag" : (0 == strcmp(trimmed, "mgmt") ? "mgmt" : "virtual"));

		zbx_free(trimmed);
		return ret;
	}

	for (size_t i = 0; i < len; i++)
	{
		if (0 == isdigit((unsigned char)trimmed[i]))
			digits = 0;
	}
	if (0 != digits && 0 < len)
	{
		/* (int) of the digits: leading zeros do not matter */
		const char	*p = trimmed;

		while ('0' == *p && '\0' != p[1])
			p++;
		if (0 == strcmp(p, "161"))
		{
			zbx_free(trimmed);
			return "lag";
		}
		for (int i = 0; NULL != virtual_types[i]; i++)
		{
			if (0 == strcmp(p, virtual_types[i]))
			{
				zbx_free(trimmed);
				return "virtual";
			}
		}
	}
	zbx_free(trimmed);

	key = fp_name_key(name);
	for (int i = 0; NULL != prefixes[i]; i++)
	{
		if ('\0' != *key && 0 == strncmp(key, prefixes[i], strlen(prefixes[i])))
		{
			zbx_free(key);
			return "mgmt";
		}
	}
	zbx_free(key);
	return "physical";
}

/* IngestFarPort::status: IF-MIB 1 = up, everything else counts as down */
const char	*zbx_topology_farport_status(const char *value)
{
	return NULL != value && (0 == strcmp(value, "1") || 0 == strcmp(value, "up")) ? "up" : "down";
}

/* ------------------------------------------------------------------------------------------------------------ */
/* allocPseudoIndex, pseudoPort, reindexPseudoPorts                                                              */
/* ------------------------------------------------------------------------------------------------------------ */

/* PHP crc32() (CRC-32 of zlib / IEEE 802.3) */
static zbx_uint64_t	fp_crc32(const char *text)
{
	zbx_uint64_t	crc = 0xffffffffu;

	for (const unsigned char *p = (const unsigned char *)text; '\0' != *p; p++)
	{
		crc ^= *p;
		for (int k = 0; k < 8; k++)
			crc = (crc >> 1) ^ (0 != (crc & 1) ? 0xedb88320u : 0);
	}
	return crc ^ 0xffffffffu;
}

static int	fp_if_index_used(const zbx_vector_ptr_t *ports, zbx_int64_t index)
{
	for (int i = 0; i < ports->values_num; i++)
	{
		const fp_port_t	*port = (const fp_port_t *)ports->values[i];

		if (0 != port->has_if && port->if_index == index)
			return 1;
	}
	return 0;
}

/* IngestFarPort::allocPseudoIndex over the loaded ports of the Device (ports made in this run are in the database) */
static zbx_int64_t	fp_alloc_pseudo_index_ports(const zbx_vector_ptr_t *ports, const char *key)
{
	zbx_int64_t	index = -(zbx_int64_t)(fp_crc32(key) % 999999 + 1);

	for (int tries = 0; tries < 1000; tries++, index--)
	{
		if (0 == fp_if_index_used(ports, index))
			break;
	}
	return index;
}

static int	fp_alloc_pseudo_index(zbx_topology_run_t *run, zbx_uint64_t device_id, const char *key,
		zbx_int64_t *index)
{
	zbx_vector_ptr_t	ports;
	int			ret;

	if (SUCCEED == (ret = fp_ports_load(run, device_id, &ports)))
		*index = fp_alloc_pseudo_index_ports(&ports, key);
	fp_ports_free(&ports);
	return ret;
}

/* IngestFarPort::pseudoPort: the id of the Port, 0 on failure */
static zbx_uint64_t	fp_pseudo_port(zbx_topology_run_t *run, const zbx_jv_t *candidate)
{
	zbx_uint64_t		device_id = (zbx_uint64_t)zbx_jv_get_int(candidate, "remote_device_id", 0), found, id = 0;
	const char		*key = zbx_jv_get_str(candidate, "pseudo_key", "");
	const zbx_jv_t		*pseudo_index = zbx_jv_get(candidate, "pseudo_index");
	zbx_vector_ptr_t	ports;
	zbx_int64_t		index;
	int			local = !zbx_jv_is_null(pseudo_index);
	zbx_jv_t		*overlay, *label, *mac;

	if (0 != local && 0 != (found = zbx_topology_store_find_port(run, device_id,
			zbx_jv_as_int(pseudo_index, 0))))
	{
		return found;
	}

	if (SUCCEED != fp_ports_load(run, device_id, &ports))
	{
		fp_ports_free(&ports);
		return 0;
	}
	for (int i = 0; i < ports.values_num; i++)
	{
		const fp_port_t	*port = (const fp_port_t *)ports.values[i];
		char		*port_key;
		int		same;

		if (0 == port->pseudo)
			continue;
		port_key = fp_name_key(port->name);
		same = 0 == strcmp(port_key, key);
		zbx_free(port_key);
		if (0 != same)
		{
			id = port->id;
			fp_ports_free(&ports);
			return id;
		}
	}

	index = 0 != local ? zbx_jv_as_int(pseudo_index, 0) : fp_alloc_pseudo_index_ports(&ports, key);
	fp_ports_free(&ports);

	label = zbx_jv_get(candidate, "port_label");
	mac = zbx_jv_get(candidate, "pseudo_mac");
	overlay = zbx_jv_obj();
	zbx_jv_set(overlay, "if_index", zbx_jv_int(index));
	zbx_jv_set(overlay, "name", NULL != label ? zbx_jv_clone(label) : zbx_jv_null());
	zbx_jv_set(overlay, "pseudo", zbx_jv_bool(1));
	zbx_jv_set(overlay, "mac", NULL != mac ? zbx_jv_clone(mac) : zbx_jv_null());
	if (0 != local)
		zbx_jv_set(overlay, "local_ifindex", zbx_jv_bool(1));

	id = zbx_topology_store_port(run, device_id, index, overlay, NULL);
	zbx_jv_free(overlay);
	return id;
}

/* IngestFarPort::reindexPseudoPorts */
int	zbx_topology_farport_reindex_pseudo_ports(zbx_topology_run_t *run)
{
	zbx_db_result_t		result;
	zbx_db_row_t		row;
	zbx_vector_ptr_t	rows;
	int			ret = FAIL;

	/* the "static $seen" of pseudoNote is per run: this function is the first of this file in a run */
	zbx_jv_free(fp_seen);
	fp_seen = NULL;

	zbx_vector_ptr_create(&rows);
	if (NULL == (result = zbx_dbconn_select(run->db, "select id,device_id,attrs from topo_nodes where type='port'"
			" and device_id is not null and instr(attrs,'pseudo')>0 order by id")))
	{
		goto out;
	}
	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_jv_t	*r = zbx_jv_obj();

		zbx_jv_set(r, "id", zbx_jv_str(row[0]));
		zbx_jv_set(r, "device_id", zbx_jv_str(row[1]));
		zbx_jv_set(r, "attrs", zbx_jv_str(NULL != row[2] ? row[2] : ""));
		zbx_vector_ptr_append(&rows, r);
	}
	zbx_db_free_result(result);

	for (int i = 0; i < rows.values_num; i++)
	{
		const zbx_jv_t	*r = (const zbx_jv_t *)rows.values[i];
		zbx_uint64_t	id, device_id;
		zbx_jv_t	*attrs = zbx_jv_parse_obj(zbx_jv_get_str(r, "attrs", "")), *pseudo = zbx_jv_get(attrs, "pseudo"),
				*if_index = zbx_jv_get(attrs, "if_index");
		char		*name, *key, *json, *escaped, *index_text;
		zbx_int64_t	index;
		int		update_ret;

		ZBX_STR2UINT64(id, zbx_jv_get_str(r, "id", "0"));
		ZBX_STR2UINT64(device_id, zbx_jv_get_str(r, "device_id", "0"));

		/* isTrue(attrs.pseudo) and number(attrs.if_index) > 0 */
		if (0 == fp_flag(pseudo, 1) || 0 >= fp_cast_signed(if_index) || NULL == if_index)
		{
			zbx_jv_free(attrs);
			continue;
		}
		name = fp_scalar_text(zbx_jv_get(attrs, "name"));
		index_text = fp_scalar_text(if_index);
		if (0 != fp_jv_truthy(zbx_jv_get(attrs, "local_ifindex")) ||
				0 == strcmp(NULL != name ? name : "", NULL != index_text ? index_text : ""))
		{
			zbx_free(name);
			zbx_free(index_text);
			zbx_jv_free(attrs);
			continue;
		}
		zbx_free(index_text);
		key = fp_name_key(name);
		zbx_free(name);
		if (SUCCEED != fp_alloc_pseudo_index(run, device_id, key, &index))
		{
			zbx_free(key);
			zbx_jv_free(attrs);
			goto out;
		}
		zbx_free(key);
		zbx_jv_set(attrs, "if_index", zbx_jv_int(index));
		json = zbx_jv_dump(attrs);
		escaped = zbx_dbconn_dyn_escape_string(run->db, json);
		update_ret = fp_exec(run, NULL, "update topo_nodes set attrs='%s',updated_at=%d where id=" ZBX_FS_UI64,
				escaped, run->now, id);
		zbx_topology_store_forget_node(run, id);
		zbx_free(json);
		zbx_free(escaped);
		zbx_jv_free(attrs);
		if (SUCCEED != update_ret)
			goto out;
		zbx_jv_inc(run->summary, "pseudo_ports_reindexed", 1);
	}
	ret = SUCCEED;
out:
	for (int i = 0; i < rows.values_num; i++)
		zbx_jv_free((zbx_jv_t *)rows.values[i]);
	zbx_vector_ptr_destroy(&rows);
	return ret;
}

/* ------------------------------------------------------------------------------------------------------------ */
/* classifyCandidates                                                                                            */
/* ------------------------------------------------------------------------------------------------------------ */

static void	fp_set_str(zbx_jv_t *object, const char *key, const char *value)
{
	zbx_jv_set(object, key, zbx_jv_str(value));
}

static void	fp_id_text(const zbx_jv_t *candidate, const char *key, char *out, size_t out_size)
{
	const zbx_jv_t	*value = zbx_jv_get(candidate, key);

	if (zbx_jv_is_null(value))
		zbx_strlcpy(out, "", out_size);
	else
		zbx_snprintf(out, out_size, ZBX_FS_I64, zbx_jv_as_int(value, 0));
}

/* group[a][b] = [indexes]: two nested objects of arrays, in insertion order */
static void	fp_group_add(zbx_jv_t *groups, const char *key_a, const char *key_b, int index)
{
	zbx_jv_t	*level = zbx_jv_obj_at(groups, key_a);
	zbx_jv_t	*list = zbx_jv_arr_at(level, key_b);

	zbx_jv_push(list, zbx_jv_int(index));
}

/* IngestFarPort::classifyCandidates (works on the array of candidate objects in place) */
int	zbx_topology_farport_classify_candidates(zbx_topology_run_t *run, zbx_jv_t *candidates)
{
	zbx_jv_t	*authoritative = zbx_jv_obj(), *by_id = zbx_jv_obj(), *by_device = zbx_jv_obj();
	int		ret = FAIL, count = zbx_jv_len(candidates);

	for (int i = 0; i < count; i++)
	{
		zbx_jv_t	*candidate = zbx_jv_val_at(candidates, i);
		zbx_jv_t	*pre = zbx_jv_get(candidate, "pre_outcome");
		zbx_uint64_t	device_id;
		char		key[32];
		zbx_jv_t	*cached;
		int		is_auth;

		if (1 != zbx_topology_run_tick(run))
		{
			ret = SUCCEED;
			goto out;
		}
		if (zbx_jv_has(candidate, "gone"))
			continue;	/* resolved by zbx_topology_farport_find() in the pass of the gone rows */
		fp_set_str(candidate, "level", "port");
		zbx_jv_set(candidate, "far_port_reason", zbx_jv_null());
		zbx_jv_set(candidate, "remote_port_id", zbx_jv_null());
		if (!zbx_jv_is_null(pre))
			continue;

		/* model 2.181 (D129, 8.1): no rem_port and no rem_port_desc: the neighbor does not advertise its port; a device-level candidate, no pseudo Port */
		if ('\0' == *zbx_jv_get_str(candidate, "rem_port", "") && '\0' == *zbx_jv_get_str(candidate, "rem_port_desc", ""))
		{
			fp_set_str(candidate, "level", "device");
			fp_set_str(candidate, "far_port_reason", "port_not_advertised");
			continue;
		}

		device_id = (zbx_uint64_t)zbx_jv_get_int(candidate, "remote_device_id", 0);
		zbx_snprintf(key, sizeof(key), ZBX_FS_UI64, device_id);
		cached = zbx_jv_get(authoritative, key);
		if (NULL == cached)
		{
			zbx_vector_ptr_t	ports;

			if (SUCCEED != fp_ports_load(run, device_id, &ports))
			{
				fp_ports_free(&ports);
				goto out;
			}
			cached = zbx_jv_set(authoritative, key, zbx_jv_bool(fp_has_real_port(&ports)));
			fp_ports_free(&ports);
		}
		is_auth = zbx_jv_as_bool(cached, 0);

		if (0 != is_auth)
		{
			/* a reporter: its walk is the only description of its ports (6.7.2) */
			zbx_vector_ptr_t	ports;
			zbx_uint64_t		port;
			int			shared;

			if (SUCCEED != fp_ports_load(run, device_id, &ports))
			{
				fp_ports_free(&ports);
				goto out;
			}
			zbx_vector_str_t	bridge_keys;
			int			bridges = 0;

			zbx_vector_str_create(&bridge_keys);
			/* the map of the run, only for a port id that has a path in it */
			if (NULL != strchr(zbx_jv_get_str(candidate, "rem_port", ""), '/'))
				fp_bridge_keys(run, device_id, &bridge_keys);
			bridges = 0 != bridge_keys.values_num;
			port = fp_identify_far_port(&ports, candidate, bridges ? &bridge_keys : NULL, &shared);
			zbx_vector_str_clear_ext(&bridge_keys, zbx_str_free);
			zbx_vector_str_destroy(&bridge_keys);
			fp_ports_free(&ports);

			if (0 != port)
			{
				zbx_jv_set(candidate, "remote_port_id", zbx_jv_int((zbx_int64_t)port));
			}
			else
			{
				fp_set_str(candidate, "level", "device");
				fp_set_str(candidate, "far_port_reason", 0 != shared ? "port_shared_id" : "port_unmatched");
			}
		}
		else
		{
			fp_set_str(candidate, "level", "pending");	/* a pseudo-Port, unless shared */
		}
	}

	/* port_shared_id: the same far port id advertised on two or more local ports of one reporter */
	for (int i = 0; i < count; i++)
	{
		zbx_jv_t	*candidate = zbx_jv_val_at(candidates, i);
		const char	*level = zbx_jv_get_str(candidate, "level", ""), *rem_port = zbx_jv_get_str(candidate,
					"rem_port", ""), *reason = zbx_jv_get_str(candidate, "far_port_reason", "");
		char		hostid[32], device[32], local[32], *id_key, *lower;

		if (1 != zbx_topology_run_tick(run))
		{
			ret = SUCCEED;
			goto out;
		}
		if ((0 != strcmp(level, "device") && 0 != strcmp(level, "pending")) ||
				0 == strcmp(reason, "port_shared_id") || '\0' == *rem_port)
		{
			continue;
		}
		fp_id_text(candidate, "hostid", hostid, sizeof(hostid));
		fp_id_text(candidate, "remote_device_id", device, sizeof(device));
		fp_id_text(candidate, "local_port_id", local, sizeof(local));
		lower = zbx_strdup(NULL, rem_port);
		for (char *p = lower; '\0' != *p; p++)
			*p = (char)tolower((unsigned char)*p);
		id_key = zbx_dsprintf(NULL, "%s|%s|%s|%s", hostid, device, zbx_jv_get_str(candidate, "rem_port_type",
				""), lower);
		fp_group_add(by_id, id_key, local, i);
		zbx_free(id_key);
		zbx_free(lower);
	}
	for (int g = 0; g < zbx_jv_len(by_id); g++)
	{
		zbx_jv_t	*local_ports = zbx_jv_val_at(by_id, g);

		if (2 > zbx_jv_len(local_ports))
			continue;
		for (int l = 0; l < zbx_jv_len(local_ports); l++)
		{
			zbx_jv_t	*indexes = zbx_jv_val_at(local_ports, l);

			for (int k = 0; k < zbx_jv_len(indexes); k++)
			{
				zbx_jv_t	*candidate = zbx_jv_val_at(candidates, (int)zbx_jv_as_int(
						zbx_jv_val_at(indexes, k), 0));

				fp_set_str(candidate, "level", "device");
				fp_set_str(candidate, "far_port_reason", "port_shared_id");
			}
		}
	}

	/* lag_ambiguous: several local ports of one reporter, one far Device, no port told apart */
	for (int i = 0; i < count; i++)
	{
		zbx_jv_t	*candidate = zbx_jv_val_at(candidates, i);
		char		hostid[32], device[32], local[32], *key;

		if (0 != strcmp(zbx_jv_get_str(candidate, "level", ""), "device") ||
				0 != strcmp(zbx_jv_get_str(candidate, "far_port_reason", ""), "port_unmatched"))
		{
			continue;
		}
		fp_id_text(candidate, "hostid", hostid, sizeof(hostid));
		fp_id_text(candidate, "remote_device_id", device, sizeof(device));
		fp_id_text(candidate, "local_port_id", local, sizeof(local));
		key = zbx_dsprintf(NULL, "%s|%s", hostid, device);
		fp_group_add(by_device, key, local, i);
		zbx_free(key);
	}
	for (int g = 0; g < zbx_jv_len(by_device); g++)
	{
		zbx_jv_t	*local_ports = zbx_jv_val_at(by_device, g);

		if (2 > zbx_jv_len(local_ports))
			continue;
		for (int l = 0; l < zbx_jv_len(local_ports); l++)
		{
			zbx_jv_t	*indexes = zbx_jv_val_at(local_ports, l);

			for (int k = 0; k < zbx_jv_len(indexes); k++)
			{
				zbx_jv_t	*candidate = zbx_jv_val_at(candidates, (int)zbx_jv_as_int(
						zbx_jv_val_at(indexes, k), 0));

				fp_set_str(candidate, "far_port_reason", "lag_ambiguous");
			}
		}
	}

	/* the remaining far Devices have no authoritative ports: the advertisement is the only description */
	for (int i = 0; i < count; i++)
	{
		zbx_jv_t	*candidate = zbx_jv_val_at(candidates, i);
		zbx_uint64_t	id;

		if (1 != zbx_topology_run_tick(run))
		{
			ret = SUCCEED;
			goto out;
		}
		if (0 != strcmp(zbx_jv_get_str(candidate, "level", ""), "pending"))
			continue;
		fp_set_str(candidate, "level", "port");
		if (0 == (id = fp_pseudo_port(run, candidate)))
			goto out;
		zbx_jv_set(candidate, "remote_port_id", zbx_jv_int((zbx_int64_t)id));
	}
	ret = SUCCEED;
out:
	zbx_jv_free(authoritative);
	zbx_jv_free(by_id);
	zbx_jv_free(by_device);
	return ret;
}

/* model 8.4: a gone row is resolved like a current one, but it makes no Port. Sets "level", "far_port_reason" and    */
/* "remote_port_id" of the candidate of a gone row whose Device is known.                                             */
int	zbx_topology_farport_find(zbx_topology_run_t *run, zbx_jv_t *candidate, const zbx_jv_t *row)
{
	zbx_uint64_t		device_id = (zbx_uint64_t)zbx_jv_get_int(candidate, "remote_device_id", 0), port = 0;
	const char		*reason = "port_unmatched", *rem_port = zbx_jv_get_str(row, "rem_port", "");
	zbx_vector_ptr_t	ports;
	int			shared = 0;

	if ('\0' == *rem_port && '\0' == *zbx_jv_get_str(row, "rem_port_desc", ""))
		reason = "port_not_advertised";
	else if (0 != device_id)
	{
		if (SUCCEED != fp_ports_load(run, device_id, &ports))
		{
			fp_ports_free(&ports);
			return FAIL;
		}
		if (0 != fp_has_real_port(&ports))
		{
			zbx_vector_str_t	bridge_keys;

			zbx_vector_str_create(&bridge_keys);
			if (NULL != strchr(rem_port, '/'))
				fp_bridge_keys(run, device_id, &bridge_keys);
			port = fp_identify_far_port(&ports, row, 0 != bridge_keys.values_num ? &bridge_keys : NULL,
					&shared);
			zbx_vector_str_clear_ext(&bridge_keys, zbx_str_free);
			zbx_vector_str_destroy(&bridge_keys);
			if (0 != shared)
				reason = "port_shared_id";
		}
		else
		{
			/* a Device without its own ports: the pseudo Port that a current row made, if it is still there */
			char	*label = zbx_topology_farport_far_pseudo_name(row), key[1024];
			int	index;

			zbx_topology_farport_normalize_port_name(label, key, sizeof(key));
			zbx_free(label);
			if (SUCCEED == zbx_topology_farport_pseudo_local_if_index(zbx_jv_get_str(row, "rem_port", NULL),
					zbx_jv_get_str(row, "rem_port_type", NULL), &index))
			{
				port = zbx_topology_store_find_port(run, device_id, index);
			}
			for (int i = 0; 0 == port && i < ports.values_num; i++)
			{
				const fp_port_t	*p = (const fp_port_t *)ports.values[i];
				char		*name;

				if (0 == p->pseudo)
					continue;
				name = fp_name_key(p->name);
				if (0 == strcmp(name, key))
					port = p->id;
				zbx_free(name);
			}
		}
		fp_ports_free(&ports);
	}

	if (0 != port)
	{
		fp_set_str(candidate, "level", "port");
		zbx_jv_set(candidate, "far_port_reason", zbx_jv_null());
		zbx_jv_set(candidate, "remote_port_id", zbx_jv_int((zbx_int64_t)port));
	}
	else
	{
		fp_set_str(candidate, "level", "device");
		fp_set_str(candidate, "far_port_reason", reason);
		zbx_jv_set(candidate, "remote_port_id", zbx_jv_null());
	}
	return SUCCEED;
}
