/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software; you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

#include "topology_run.h"

#include "zbxstr.h"
#include "topology_dbq.h"
#include "topology_normalize.h"

#include <ctype.h>
#include <string.h>

/*
 * server/011: IngestStore.php and IngestKeys.php. Every read is a SELECT on run->db (the data layer of the run is the
 * database, there is no port of IngestData). The SQL and the ORDER BY are those of PHP before task 154.
 */

#define TOPOLOGY_KEY_MAX	300

static int	topology_blank(const zbx_jv_t *value)
{
	return zbx_jv_is_null(value) || (ZBX_JV_STR == zbx_jv_type(value) && '\0' == *zbx_jv_as_str(value, ""));
}

/* PHP `$left + $right` of arrays with string keys: the keys of left, then the keys of right that left has not */
static zbx_jv_t	*topology_plus(const zbx_jv_t *left, const zbx_jv_t *right)
{
	zbx_jv_t	*result = NULL != left && ZBX_JV_OBJ == zbx_jv_type(left) ? zbx_jv_clone(left) : zbx_jv_obj();

	if (NULL != right && ZBX_JV_OBJ == zbx_jv_type(right))
	{
		for (int i = 0; i < zbx_jv_len(right); i++)
		{
			const char	*key = zbx_jv_key_at(right, i);

			if (0 == zbx_jv_has(result, key))
				zbx_jv_set(result, key, zbx_jv_clone(zbx_jv_val_at(right, i)));
		}
	}

	return result;
}

/* a statement result as "found a row" */
int	zbx_topology_exists(zbx_topology_run_t *run, int *found, const char *sql_fmt, ...)
{
	va_list		args;
	zbx_db_result_t	result;

	if (SUCCEED != zbx_topology_db_flush())
		return FAIL;

	va_start(args, sql_fmt);
	result = zbx_dbconn_vselect(run->db, sql_fmt, args);
	va_end(args);

	if (NULL == result)
		return FAIL;

	*found = NULL != zbx_db_fetch(result);
	zbx_db_free_result(result);

	return SUCCEED;
}

char	*zbx_topology_esc(zbx_dbconn_t *db, const char *value)
{
	return zbx_dbconn_dyn_escape_string(db, NULL != value ? value : "");
}

/* "NULL" or the number, into a caller buffer */
static const char	*topology_sql_id(char *buf, size_t size, zbx_uint64_t id)
{
	if (0 == id)
		return "NULL";

	zbx_snprintf(buf, size, ZBX_FS_UI64, id);

	return buf;
}

/* "NULL" or the quoted escaped text; allocated */
static char	*topology_sql_text(zbx_dbconn_t *db, const char *value)
{
	char	*escaped, *out;

	if (NULL == value)
		return zbx_strdup(NULL, "NULL");

	escaped = zbx_topology_esc(db, value);
	out = zbx_dsprintf(NULL, "'%s'", escaped);
	zbx_free(escaped);

	return out;
}

/* ===================== IngestStore ===================== */

/* ---------------------------------------------------------------------------------------------------------------- */
/* the read side of topo_nodes: attrs by id and the Ports of a Device by if_index, read once per run and kept equal to the table */

typedef struct
{
	zbx_uint64_t	id;
	zbx_jv_t	*attrs;
	zbx_uint64_t	device_id;	/* of a Port, once known; 0 = not known */
	char		type[16];	/* topo_nodes.type, "" = not known */
}
store_attrs_t;

typedef struct
{
	zbx_uint64_t	device_id;
	zbx_int64_t	if_index;
	zbx_uint64_t	id;
}
store_port_t;

static zbx_hash_t	store_port_hash(const void *data)
{
	return zbx_hash_modfnv(data, offsetof(store_port_t, id), ZBX_DEFAULT_HASH_SEED);
}

static int	store_port_compare(const void *a, const void *b)
{
	return memcmp(a, b, offsetof(store_port_t, id));
}

static void	store_cache_create(zbx_topology_run_t *run)
{
	if (0 != run->nodes_cached)
		return;

	zbx_hashset_create(&run->node_attrs, 1024, ZBX_DEFAULT_UINT64_HASH_FUNC, ZBX_DEFAULT_UINT64_COMPARE_FUNC);
	zbx_hashset_create(&run->port_by_index, 1024, store_port_hash, store_port_compare);
	zbx_hashset_create(&run->ports_read, 256, ZBX_DEFAULT_UINT64_HASH_FUNC, ZBX_DEFAULT_UINT64_COMPARE_FUNC);	/* store_device_t: its key is device_id */
	run->nodes_cached = 1;
}

typedef struct
{
	zbx_uint64_t		device_id;
	zbx_vector_uint64_t	ids;
}
store_device_t;

static int	store_if_index(const zbx_jv_t *attrs, zbx_int64_t *index);

/* the Ports of one Device are read again when they are needed next */
static void	store_forget_device(zbx_topology_run_t *run, zbx_uint64_t device_id)
{
	store_device_t	*device = (store_device_t *)zbx_hashset_search(&run->ports_read, &device_id);

	if (NULL == device)
		return;

	for (int i = 0; i < device->ids.values_num; i++)
	{
		const store_attrs_t	*entry = (const store_attrs_t *)zbx_hashset_search(&run->node_attrs, &device->ids.values[i]);
		store_port_t		key, *held;

		key.device_id = device_id;
		if (NULL != entry && 0 != store_if_index(entry->attrs, &key.if_index) &&
				NULL != (held = (store_port_t *)zbx_hashset_search(&run->port_by_index, &key)) &&
				held->id == device->ids.values[i])
		{
			zbx_hashset_remove_direct(&run->port_by_index, held);
		}
	}

	zbx_vector_uint64_destroy(&device->ids);
	zbx_hashset_remove_direct(&run->ports_read, device);
}

static void	store_forget_ports(zbx_topology_run_t *run)
{
	zbx_hashset_iter_t	iter;
	store_device_t		*device;

	zbx_hashset_iter_reset(&run->ports_read, &iter);
	while (NULL != (device = (store_device_t *)zbx_hashset_iter_next(&iter)))
		zbx_vector_uint64_destroy(&device->ids);

	zbx_hashset_clear(&run->port_by_index);
	zbx_hashset_clear(&run->ports_read);
}

void	zbx_topology_store_forget_all(zbx_topology_run_t *run)
{
	zbx_hashset_iter_t	iter;
	store_attrs_t		*entry;

	if (0 == run->nodes_cached)
		return;

	zbx_hashset_iter_reset(&run->node_attrs, &iter);
	while (NULL != (entry = (store_attrs_t *)zbx_hashset_iter_next(&iter)))
		zbx_jv_free(entry->attrs);

	zbx_hashset_clear(&run->node_attrs);
	store_forget_ports(run);
}

void	zbx_topology_store_forget_node(zbx_topology_run_t *run, zbx_uint64_t node_id)
{
	store_attrs_t	*entry;

	zbx_topology_ports_cache_clear(run, 0);	/* a deleted Port leaves its LAG (ON DELETE SET NULL) */
	zbx_topology_store_forget_observations(run, 0);	/* and its observations go (ON DELETE CASCADE) */

	if (0 == run->nodes_cached)
		return;

	if (NULL == (entry = (store_attrs_t *)zbx_hashset_search(&run->node_attrs, &node_id)))
	{
		store_forget_ports(run);	/* not read by this run: the Device of the node is not known */
		return;
	}

	if (0 != entry->device_id)
		store_forget_device(run, entry->device_id);
	else
		store_forget_ports(run);

	zbx_jv_free(entry->attrs);
	zbx_hashset_remove_direct(&run->node_attrs, entry);
}

/* number(attrs.if_index) of the SQL `cast(json_unquote(json_extract(attrs,'$.if_index')) as signed)`: an integer or a text; 0 when absent */
static int	store_if_index(const zbx_jv_t *attrs, zbx_int64_t *index)
{
	const zbx_jv_t	*value = zbx_jv_get(attrs, "if_index");

	if (NULL == value)
		return 0;

	if (ZBX_JV_INT == zbx_jv_type(value))
		*index = zbx_jv_as_int(value, 0);
	else if (ZBX_JV_STR == zbx_jv_type(value))
		*index = (zbx_int64_t)strtoll(zbx_jv_as_str(value, "0"), NULL, 10);
	else
		return 0;

	return 1;
}

/* the cache keeps its own copy of the attrs */
static void	store_put_attrs(zbx_topology_run_t *run, zbx_uint64_t id, const zbx_jv_t *attrs)
{
	store_attrs_t	*entry, local;

	store_cache_create(run);

	if (NULL != (entry = (store_attrs_t *)zbx_hashset_search(&run->node_attrs, &id)))
	{
		zbx_jv_free(entry->attrs);
		entry->attrs = zbx_jv_clone(attrs);
		return;
	}

	local.id = id;
	local.attrs = zbx_jv_clone(attrs);
	local.device_id = 0;
	local.type[0] = '\0';
	zbx_hashset_insert(&run->node_attrs, &local, sizeof(local));
}

static void	store_put_port(zbx_topology_run_t *run, zbx_uint64_t device_id, const zbx_jv_t *attrs, zbx_uint64_t id)
{
	store_port_t	entry;

	entry.device_id = device_id;
	if (0 == store_if_index(attrs, &entry.if_index))
		return;

	entry.id = id;
	if (NULL == zbx_hashset_search(&run->port_by_index, &entry))	/* the lowest id holds the index (order by id limit 1) */
		zbx_hashset_insert(&run->port_by_index, &entry, sizeof(entry));
}

/* the Ports of a Device, one read: their attrs by id and the (Device, if_index) index */
static int	store_read_ports(zbx_topology_run_t *run, zbx_uint64_t device_id)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	store_device_t	device;

	store_cache_create(run);

	if (NULL == (result = zbx_dbconn_select(run->db, "select id,attrs from topo_nodes where device_id=" ZBX_FS_UI64
			" and type='port' order by id", device_id)))
	{
		return FAIL;
	}

	device.device_id = device_id;
	zbx_vector_uint64_create(&device.ids);

	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_uint64_t	id;
		zbx_jv_t	*attrs = zbx_jv_parse_obj(row[1]);

		ZBX_STR2UINT64(id, row[0]);
		store_put_attrs(run, id, attrs);
		((store_attrs_t *)zbx_hashset_search(&run->node_attrs, &id))->device_id = device_id;
		zbx_strlcpy(((store_attrs_t *)zbx_hashset_search(&run->node_attrs, &id))->type, "port", 16);
		store_put_port(run, device_id, attrs, id);
		zbx_vector_uint64_append(&device.ids, id);
		zbx_jv_free(attrs);
	}
	zbx_db_free_result(result);
	zbx_hashset_insert(&run->ports_read, &device, sizeof(device));

	return SUCCEED;
}

int	zbx_topology_store_ports_of(zbx_topology_run_t *run, zbx_uint64_t device_id, zbx_vector_uint64_t *ids)
{
	const store_device_t	*device;

	store_cache_create(run);

	if (NULL == zbx_hashset_search(&run->ports_read, &device_id) && SUCCEED != store_read_ports(run, device_id))
		return FAIL;

	device = (const store_device_t *)zbx_hashset_search(&run->ports_read, &device_id);
	zbx_vector_uint64_append_array(ids, device->ids.values, device->ids.values_num);

	return SUCCEED;
}

/* IngestStore::findPort: the Port of a Device by if_index (lowest id), 0 if none */
zbx_uint64_t	zbx_topology_store_find_port(zbx_topology_run_t *run, zbx_uint64_t device_id, zbx_int64_t if_index)
{
	store_port_t	key, *entry;

	store_cache_create(run);

	if (NULL == zbx_hashset_search(&run->ports_read, &device_id) && SUCCEED != store_read_ports(run, device_id))
		return 0;

	key.device_id = device_id;
	key.if_index = if_index;

	return NULL != (entry = (store_port_t *)zbx_hashset_search(&run->port_by_index, &key)) ? entry->id : 0;
}

/* IngestStore::nodeAttrs: the attrs of a node; the caller frees the copy */
zbx_jv_t	*zbx_topology_store_node_attrs(zbx_topology_run_t *run, zbx_uint64_t node_id)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	zbx_jv_t	*attrs;
	store_attrs_t	*entry;

	store_cache_create(run);

	if (NULL != (entry = (store_attrs_t *)zbx_hashset_search(&run->node_attrs, &node_id)))
		return zbx_jv_clone(entry->attrs);

	if (NULL == (result = zbx_dbconn_select(run->db, "select attrs,type,device_id from topo_nodes where id=" ZBX_FS_UI64,
			node_id)))
	{
		return zbx_jv_obj();
	}

	attrs = zbx_jv_parse_obj(NULL != (row = zbx_db_fetch(result)) ? row[0] : NULL);

	if (NULL != row)
	{
		store_put_attrs(run, node_id, attrs);
		entry = (store_attrs_t *)zbx_hashset_search(&run->node_attrs, &node_id);
		zbx_strlcpy(entry->type, row[1], sizeof(entry->type));

		if (0 == strcmp(entry->type, "port") && SUCCEED != zbx_db_is_null(row[2]))
			ZBX_STR2UINT64(entry->device_id, row[2]);
	}
	zbx_db_free_result(result);

	return attrs;
}

/* topo_nodes.type of a node, "" when the node does not exist (read with its attrs, kept by the run) */
const char	*zbx_topology_store_node_type(zbx_topology_run_t *run, zbx_uint64_t node_id)
{
	const store_attrs_t	*entry;
	zbx_jv_t		*attrs;

	if (NULL == (entry = (const store_attrs_t *)zbx_hashset_search(&run->node_attrs, &node_id)) && 0 != run->nodes_cached)
		entry = NULL;

	if (NULL != entry && '\0' == *entry->type)	/* its attrs were written by the run before it read the row */
	{
		zbx_db_result_t	result;
		zbx_db_row_t	row;

		if (NULL != (result = zbx_dbconn_select(run->db, "select type from topo_nodes where id=" ZBX_FS_UI64, node_id)))
		{
			if (NULL != (row = zbx_db_fetch(result)))
				zbx_strlcpy(((store_attrs_t *)entry)->type, row[0], sizeof(entry->type));
			zbx_db_free_result(result);
		}
	}
	else if (NULL == entry)
	{
		attrs = zbx_topology_store_node_attrs(run, node_id);
		zbx_jv_free(attrs);
		entry = (const store_attrs_t *)zbx_hashset_search(&run->node_attrs, &node_id);
	}

	return NULL != entry ? entry->type : "";
}

/* IngestStore::writeAttrs: UPDATE topo_nodes SET attrs = ?, updated_at = ? WHERE id = ?, only when attrs differ */
int	zbx_topology_store_write_attrs(zbx_topology_run_t *run, zbx_uint64_t node_id, const zbx_jv_t *attrs,
		const zbx_jv_t *before, int *written)
{
	char		*json, *escaped;
	int		ret;
	zbx_int64_t	index_old, index_new;
	store_attrs_t	*entry;

	if (NULL != written)
		*written = 0;

	if (NULL != before && 0 != zbx_jv_equal(attrs, before))
		return SUCCEED;

	json = zbx_jv_dump(attrs);
	escaped = zbx_topology_esc(run->db, json);
	ret = zbx_dbconn_execute(run->db, "update topo_nodes set attrs='%s',updated_at=%d where id=" ZBX_FS_UI64,
			escaped, run->now, node_id);
	zbx_free(escaped);
	zbx_free(json);

	if (ZBX_DB_OK > ret)
		return FAIL;

	if (NULL != written)
		*written = 1;

	/* a Port that gets, loses or changes its if_index: the index of its Device is read again; anything else only replaces the attrs */
	if (0 != run->nodes_cached)
	{
		int	had = NULL != (entry = (store_attrs_t *)zbx_hashset_search(&run->node_attrs, &node_id)) &&
				0 != store_if_index(entry->attrs, &index_old);
		int	has = 0 != store_if_index(attrs, &index_new);

		if (0 != had ? (0 == has || index_old != index_new) : 0 != has)
		{
			if (NULL != entry && 0 != entry->device_id)
				store_forget_device(run, entry->device_id);
			else
				store_forget_ports(run);
		}
	}

	store_put_attrs(run, node_id, attrs);

	return SUCCEED;
}

zbx_uint64_t	zbx_topology_next_id(zbx_topology_run_t *run, int which)
{
	static const char *const	tables[] = {"topo_nodes", "topo_link"};

	if (0 == run->id_left[which])
	{
		int	block = 0 == run->id_block[which] ? 64 : (4096 > run->id_block[which] ? 2 * run->id_block[which] : 4096);

		if (0 == (run->id_next[which] = zbx_dbconn_get_maxid_num(run->db, tables[which], block)))
			return 0;

		run->id_block[which] = block;
		run->id_left[which] = (zbx_uint64_t)block;
	}

	run->id_left[which]--;

	return run->id_next[which]++;
}

/* the topo_nodes, topo_identity_keys and topo_link rows not yet written: one multi-row INSERT each, written before any
 * other statement (topology_dbq.h), in the order of the foreign keys. topo_link_state is written row by row: its
 * far_port_reason can be too long for the column, and that must fail the step at the row. */
#define STORE_ROWS_MAX	200

typedef struct
{
	zbx_dbconn_t	*db;
	char		*sql;
	size_t		alloc, offset;
	int		rows;
}
store_pending_t;

static store_pending_t	store_pending[ZBX_TOPOLOGY_ROWS_NUM];
static const char	*const store_pending_head[ZBX_TOPOLOGY_ROWS_NUM] = {
	"insert into topo_nodes (id,type,device_id,host_ref,attrs,created_at,updated_at) values ",
	"insert into topo_identity_keys (device_id,key_,kind,first_seen,replaced) values ",
	"insert into topo_link (topo_linkid,src_portid,dst_deviceid,dst_portid,discovered_via,last_seen,faded,"
			"far_port_reason,far_port,far_port_descr,far_port_type,lldp_port,cdp_port,created_at,updated_at)"
			" values "};

int	zbx_topology_db_flush(void)
{
	for (int i = 0; i < ZBX_TOPOLOGY_ROWS_NUM; i++)
	{
		store_pending_t	*pending = &store_pending[i];
		int		ret;

		if (0 == pending->rows)
			continue;

		pending->rows = 0;
		ret = (zbx_dbconn_execute)(pending->db, "%s", pending->sql);

		if (ZBX_DB_OK > ret)
		{
			zbx_topology_db_discard();
			return FAIL;
		}
	}

	return SUCCEED;
}

void	zbx_topology_db_discard(void)
{
	for (int i = 0; i < ZBX_TOPOLOGY_ROWS_NUM; i++)
		store_pending[i].rows = 0;
}

/* appends one "(...)" row; the statement goes out when STORE_ROWS_MAX rows are waiting */
int	zbx_topology_db_row(zbx_dbconn_t *db, int which, const char *fmt, ...)
{
	store_pending_t	*pending = &store_pending[which];
	va_list		args;

	if (0 != pending->rows && pending->db != db && SUCCEED != zbx_topology_db_flush())
		return FAIL;

	pending->db = db;
	if (0 == pending->rows)
	{
		pending->offset = 0;
		zbx_strcpy_alloc(&pending->sql, &pending->alloc, &pending->offset, store_pending_head[which]);
	}
	else
		zbx_chrcpy_alloc(&pending->sql, &pending->alloc, &pending->offset, ',');

	va_start(args, fmt);
	zbx_vsnprintf_alloc(&pending->sql, &pending->alloc, &pending->offset, fmt, args);
	va_end(args);

	if (STORE_ROWS_MAX <= ++pending->rows)
		return zbx_topology_db_flush();

	return SUCCEED;
}

/* a topo_nodes row with an explicit id (as topology_ports.c does it) */
zbx_uint64_t	zbx_topology_store_insert_node(zbx_topology_run_t *run, const char *type, zbx_uint64_t device_id,
		zbx_uint64_t host_ref, const zbx_jv_t *attrs)
{
	zbx_uint64_t	id;
	char		*json, *escaped, *esc_type, dev_buf[32], host_buf[32];
	int		ret;
	store_device_t	*device;

	if (0 == (id = zbx_topology_next_id(run, ZBX_TOPOLOGY_IDS_NODES)))
		return 0;

	json = NULL != attrs ? zbx_jv_dump(attrs) : zbx_strdup(NULL, "{}");
	escaped = zbx_topology_esc(run->db, json);
	esc_type = zbx_topology_esc(run->db, type);
	ret = SUCCEED == zbx_topology_db_row(run->db, ZBX_TOPOLOGY_ROWS_NODES, "(" ZBX_FS_UI64 ",'%s',%s,%s,'%s',%d,%d)", id, esc_type,
			topology_sql_id(dev_buf, sizeof(dev_buf), device_id),
			topology_sql_id(host_buf, sizeof(host_buf), host_ref), escaped, run->now, run->now) ?
			ZBX_DB_OK : ZBX_DB_FAIL;
	zbx_free(esc_type);
	zbx_free(escaped);
	zbx_free(json);

	if (ZBX_DB_OK > ret)
		return 0;

	{
		zbx_jv_t	*empty = NULL;

		if (NULL == attrs)
			attrs = empty = zbx_jv_obj();

		store_cache_create(run);
		store_put_attrs(run, id, attrs);

		zbx_strlcpy(((store_attrs_t *)zbx_hashset_search(&run->node_attrs, &id))->type, type, 16);

		if (0 == strcmp(type, "port"))
			((store_attrs_t *)zbx_hashset_search(&run->node_attrs, &id))->device_id = device_id;

		if (0 == strcmp(type, "device"))	/* a Device of this run has no Ports yet: nothing to read */
		{
			store_device_t	fresh;

			fresh.device_id = id;
			zbx_vector_uint64_create(&fresh.ids);
			zbx_hashset_insert(&run->ports_read, &fresh, sizeof(fresh));
		}

		if (0 == strcmp(type, "port") && NULL != (device = (store_device_t *)zbx_hashset_search(&run->ports_read, &device_id)))
		{
			store_put_port(run, device_id, attrs, id);
			zbx_vector_uint64_append(&device->ids, id);	/* the highest id so far: `order by id` holds */
		}

		zbx_jv_free(empty);
	}

	return id;
}

/* IngestStore::port: merge-upsert of a Port by (device_id, if_index) */
zbx_uint64_t	zbx_topology_store_port(zbx_topology_run_t *run, zbx_uint64_t device_id, zbx_int64_t if_index,
		const zbx_jv_t *overlay, const zbx_jv_t *soft)
{
	zbx_uint64_t	existing_id, new_id;
	zbx_jv_t	*attrs, *defaults;

	if (0 != (existing_id = zbx_topology_store_find_port(run, device_id, if_index)))
	{
		zbx_jv_t	*before = zbx_topology_store_node_attrs(run, existing_id);
		int		ret;

		attrs = topology_plus(overlay, before);
		for (int i = 0; NULL != soft && i < zbx_jv_len(soft); i++)
		{
			const char	*key = zbx_jv_key_at(soft, i);
			const zbx_jv_t	*value = zbx_jv_val_at(soft, i);

			if (0 == topology_blank(value) && 0 != topology_blank(zbx_jv_get(before, key)))
				zbx_jv_set(attrs, key, zbx_jv_clone(value));
		}
		/* model 6.7.3 (2.172, D114): a real Port keeps none of the pseudo-Port attributes; `pseudo` is false, as on */
		/* every real Port, and `local_ifindex` (the pseudo Port was numbered by a numeric local port id) goes       */
		if (NULL != zbx_jv_get(overlay, "pseudo") && 0 == zbx_jv_as_bool(zbx_jv_get(overlay, "pseudo"), 0))
		{
			zbx_jv_del(attrs, "local_ifindex");

			/* model 2.180 (D128, 9.7): a pseudo Port that becomes a real one (the Device is a reporter now) loses its binding */
			if (0 != zbx_jv_as_bool(zbx_jv_get(before, "pseudo"), 0))
			{
				zbx_jv_del(attrs, "bind_if_index");
				zbx_jv_del(attrs, "interface_name");
			}
		}
		ret = zbx_topology_store_write_attrs(run, existing_id, attrs, before, NULL);
		zbx_jv_free(attrs);
		zbx_jv_free(before);

		return SUCCEED == ret ? existing_id : 0;
	}

	defaults = zbx_jv_obj();
	zbx_jv_set(defaults, "if_index", zbx_jv_int(if_index));
	zbx_jv_set(defaults, "name", zbx_jv_str(""));
	zbx_jv_set(defaults, "if_type", zbx_jv_str("physical"));
	zbx_jv_set(defaults, "mac", zbx_jv_null());
	zbx_jv_set(defaults, "speed", zbx_jv_null());
	zbx_jv_set(defaults, "admin_status", zbx_jv_str("up"));
	zbx_jv_set(defaults, "oper_status", zbx_jv_str("up"));
	zbx_jv_set(defaults, "learned_macs", zbx_jv_arr());
	zbx_jv_set(defaults, "pseudo", zbx_jv_bool(0));

	attrs = topology_plus(overlay, defaults);
	zbx_jv_free(defaults);

	for (int i = 0; NULL != soft && i < zbx_jv_len(soft); i++)
	{
		const char	*key = zbx_jv_key_at(soft, i);
		const zbx_jv_t	*value = zbx_jv_val_at(soft, i);

		if (0 == topology_blank(value) && 0 != topology_blank(zbx_jv_get(attrs, key)))
			zbx_jv_set(attrs, key, zbx_jv_clone(value));
	}

	new_id = zbx_topology_store_insert_node(run, "port", device_id, 0, attrs);
	zbx_jv_free(attrs);

	if (0 != new_id)
		zbx_jv_inc(run->summary, "ports_created", 1);

	return new_id;
}

static int	topology_text_equal(const char *column, const char *value)
{
	if (NULL == column || NULL == value)
		return column == value;

	return 0 == strcmp(column, value);
}

/* JSON equality of the stored remote_attrs: PHP `[] === []` holds for any empty array, an empty object is one too */
static int	topology_attrs_equal(const zbx_jv_t *a, const zbx_jv_t *b)
{
	if (0 == zbx_jv_len(a) && 0 == zbx_jv_len(b))
		return 1;

	return 0 != zbx_jv_equal(a, b);
}

/* the results of an item, read once: a row of topo_link_state by its primary key, the row of the observation (task 214: every row has its result; the claim is no key) */
typedef struct
{
	char		*key;		/* "<row_id>" */
	zbx_uint64_t	local_port_id, linkid, device_id, row_id;	/* 0 = NULL */
	zbx_jv_t	*remote_attrs;
	char		*outcome, *precision, *reason;		/* precision and reason: NULL = NULL */
	char		*local_port_ref, *remote_key;		/* the claim of the row: no key of the table, it changes with the row */
	int		last_seen;
}
store_obs_t;

static zbx_hash_t	store_obs_hash(const void *data)
{
	return ZBX_DEFAULT_STRING_HASH_FUNC(((const store_obs_t *)data)->key);
}

static int	store_obs_compare(const void *a, const void *b)
{
	return strcmp(((const store_obs_t *)a)->key, ((const store_obs_t *)b)->key);
}

static void	store_obs_free(store_obs_t *entry)
{
	zbx_free(entry->key);
	zbx_free(entry->outcome);
	zbx_free(entry->precision);
	zbx_free(entry->reason);
	zbx_free(entry->local_port_ref);
	zbx_free(entry->remote_key);
	zbx_jv_free(entry->remote_attrs);
}

void	zbx_topology_store_forget_observations(zbx_topology_run_t *run, int destroy)
{
	zbx_hashset_iter_t	iter;
	store_obs_t		*entry;

	if (0 == run->obs_cached)
		return;

	zbx_hashset_iter_reset(&run->obs, &iter);
	while (NULL != (entry = (store_obs_t *)zbx_hashset_iter_next(&iter)))
		store_obs_free(entry);

	zbx_hashset_clear(&run->obs);
	zbx_hashset_clear(&run->obs_items);

	if (0 != destroy)
	{
		zbx_hashset_destroy(&run->obs);
		zbx_hashset_destroy(&run->obs_items);
		run->obs_cached = 0;
	}
}

static char	*store_obs_key(zbx_uint64_t row_id)
{
	return zbx_dsprintf(NULL, ZBX_FS_UI64, row_id);
}

static zbx_uint64_t	store_obs_id(const char *column)
{
	zbx_uint64_t	id = 0;

	if (NULL != column)
		ZBX_STR2UINT64(id, column);

	return id;
}

static void	store_obs_put(zbx_topology_run_t *run, const store_obs_t *src)
{
	store_obs_t	*entry = (store_obs_t *)zbx_hashset_search(&run->obs, src);

	if (NULL != entry)
		store_obs_free(entry);
	else
		entry = (store_obs_t *)zbx_hashset_insert(&run->obs, src, sizeof(*src));

	*entry = *src;
}

static int	store_obs_read_item(zbx_topology_run_t *run, zbx_uint64_t itemid)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;

	if (0 == run->obs_cached)
	{
		zbx_hashset_create(&run->obs, 1024, store_obs_hash, store_obs_compare);
		zbx_hashset_create(&run->obs_items, 256, ZBX_DEFAULT_UINT64_HASH_FUNC, ZBX_DEFAULT_UINT64_COMPARE_FUNC);
		run->obs_cached = 1;
	}

	if (NULL != zbx_hashset_search(&run->obs_items, &itemid))
		return SUCCEED;

	if (NULL == (result = zbx_dbconn_select(run->db, "select o.row_id,o.local_port_ref,o.remote_key,o.local_port_id,"
			"o.remote_attrs,o.outcome,o.linkid,o.device_id,o.link_precision,o.far_port_reason,"
			"o.last_seen,o.row_id from topo_link_state o join topo_lld_row r on r.topo_lld_rowid=o.row_id"
			" where r.itemid=" ZBX_FS_UI64, itemid)))
	{
		return FAIL;
	}

	while (NULL != (row = zbx_db_fetch(result)))
	{
		store_obs_t	local;

		local.key = store_obs_key(store_obs_id(row[11]));
		local.local_port_id = store_obs_id(row[3]);
		local.remote_attrs = zbx_jv_parse_obj(row[4]);
		local.outcome = zbx_strdup(NULL, row[5]);
		local.linkid = store_obs_id(row[6]);
		local.device_id = store_obs_id(row[7]);
		local.precision = NULL != row[8] ? zbx_strdup(NULL, row[8]) : NULL;
		local.reason = NULL != row[9] ? zbx_strdup(NULL, row[9]) : NULL;
		local.last_seen = atoi(row[10]);
		local.row_id = store_obs_id(row[11]);
		local.local_port_ref = zbx_strdup(NULL, row[1]);
		local.remote_key = zbx_strdup(NULL, row[2]);
		store_obs_put(run, &local);
	}
	zbx_db_free_result(result);
	zbx_hashset_insert(&run->obs_items, &itemid, sizeof(itemid));

	return SUCCEED;
}

/* IngestStore::observation: the result of a row (task 214: the identity of a result is its row, not its claim) is inserted, or updated when something differs; the results of an item
 * are read once (store_obs_read_item) and kept equal to the table */
zbx_uint64_t	zbx_topology_store_observation(zbx_topology_run_t *run, zbx_uint64_t itemid, const char *local_port_ref,
		zbx_uint64_t local_port_id, const char *remote_key, const zbx_jv_t *remote_attrs, const char *outcome,
		zbx_uint64_t linkid, zbx_uint64_t device_id, int seen_at, const char *precision,
		const char *far_port_reason, zbx_uint64_t row_id)
{
	zbx_uint64_t	id = 0;
	char		*attrs_json, *esc_ref, *esc_key, *esc_attrs, *esc_outcome, *sql_prec, *sql_reason;
	char		b_port[32], b_link[32], b_dev[32], b_row[32];
	int		ret;
	zbx_jv_t	*empty = NULL;
	store_obs_t	probe, *stored;

	if (0 == row_id)
	{
		zabbix_log(LOG_LEVEL_WARNING, "topology: a result without the row of its observation (rule #" ZBX_FS_UI64 ")", itemid);
		return 0;
	}

	if (SUCCEED != store_obs_read_item(run, itemid))
		return 0;

	if (NULL == remote_attrs)
		remote_attrs = empty = zbx_jv_obj();

	probe.key = store_obs_key(row_id);
	stored = (store_obs_t *)zbx_hashset_search(&run->obs, &probe);

	attrs_json = zbx_jv_dump(remote_attrs);
	esc_ref = zbx_topology_esc(run->db, local_port_ref);
	esc_key = zbx_topology_esc(run->db, remote_key);
	esc_attrs = zbx_topology_esc(run->db, attrs_json);
	esc_outcome = zbx_topology_esc(run->db, outcome);
	sql_prec = topology_sql_text(run->db, precision);
	sql_reason = topology_sql_text(run->db, far_port_reason);

	if (NULL != stored)
	{
		int	same;

		id = row_id;

		if (0 == strcmp(outcome, "old_snapshot"))
		{
			/* 2.128 (7.2): the Device that was found, else that of the last verdict */
			if (0 == device_id)
				device_id = stored->device_id;
			if (0 == local_port_id)
				local_port_id = stored->local_port_id;
		}

		same = topology_attrs_equal(stored->remote_attrs, remote_attrs) && 0 == strcmp(stored->outcome, outcome) &&
				stored->local_port_id == local_port_id && stored->linkid == linkid &&
				stored->device_id == device_id && topology_text_equal(stored->precision, precision) &&
				topology_text_equal(stored->reason, far_port_reason) &&
				seen_at == stored->last_seen && row_id == stored->row_id &&
				0 == strcmp(stored->local_port_ref, local_port_ref) && 0 == strcmp(stored->remote_key, remote_key);

		if (0 == same)
		{
			ret = zbx_dbconn_execute(run->db, "update topo_link_state set local_port_ref='%s',remote_key='%s',"
					"local_port_id=%s,remote_attrs='%s',"
					"outcome='%s',linkid=%s,device_id=%s,link_precision=%s,far_port_reason=%s,"
					"last_seen=%d where row_id=" ZBX_FS_UI64,
					esc_ref, esc_key,
					topology_sql_id(b_port, sizeof(b_port), local_port_id), esc_attrs, esc_outcome,
					topology_sql_id(b_link, sizeof(b_link), linkid),
					topology_sql_id(b_dev, sizeof(b_dev), device_id), sql_prec, sql_reason,
					seen_at, row_id);
			if (ZBX_DB_OK > ret)
			{
				id = 0;
			}
			else
			{
				{
					zbx_jv_t	*copy = zbx_jv_clone(remote_attrs);	/* may be the stored one */

					zbx_jv_free(stored->remote_attrs);
					stored->remote_attrs = copy;
				}
				zbx_free(stored->outcome);
				zbx_free(stored->precision);
				zbx_free(stored->reason);
				zbx_free(stored->local_port_ref);
				zbx_free(stored->remote_key);
				stored->local_port_ref = zbx_strdup(NULL, local_port_ref);
				stored->remote_key = zbx_strdup(NULL, remote_key);
				stored->outcome = zbx_strdup(NULL, outcome);
				stored->precision = NULL != precision ? zbx_strdup(NULL, precision) : NULL;
				stored->reason = NULL != far_port_reason ? zbx_strdup(NULL, far_port_reason) : NULL;
				stored->local_port_id = local_port_id;
				stored->linkid = linkid;
				stored->device_id = device_id;
				stored->last_seen = seen_at;
				stored->row_id = row_id;
			}
		}
		goto out;
	}

	/* one statement per row: a value that does not fit the table (far_port_reason) fails the step at this row, as in PHP */
	ret = zbx_dbconn_execute(run->db, "insert into topo_link_state (row_id,local_port_ref,local_port_id,"
			"remote_key,remote_attrs,outcome,linkid,device_id,link_precision,far_port_reason,"
			"first_seen,last_seen) values (%s,'%s',%s,'%s','%s','%s',%s,%s,%s,%s,%d,%d)",
			topology_sql_id(b_row, sizeof(b_row), row_id),
			esc_ref, topology_sql_id(b_port, sizeof(b_port), local_port_id), esc_key,
			esc_attrs, esc_outcome, topology_sql_id(b_link, sizeof(b_link), linkid),
			topology_sql_id(b_dev, sizeof(b_dev), device_id), sql_prec, sql_reason, seen_at, seen_at);
	if (ZBX_DB_OK > ret)
		goto out;

	id = row_id;

	if (0 != id)
	{
		store_obs_t	added;

		added.key = probe.key;
		probe.key = NULL;	/* the cache owns it now */
		added.local_port_id = local_port_id;
		added.linkid = linkid;
		added.device_id = device_id;
		added.row_id = row_id;
		added.local_port_ref = zbx_strdup(NULL, local_port_ref);
		added.remote_key = zbx_strdup(NULL, remote_key);
		added.remote_attrs = zbx_jv_clone(remote_attrs);
		added.outcome = zbx_strdup(NULL, outcome);
		added.precision = NULL != precision ? zbx_strdup(NULL, precision) : NULL;
		added.reason = NULL != far_port_reason ? zbx_strdup(NULL, far_port_reason) : NULL;
		added.last_seen = seen_at;
		store_obs_put(run, &added);
	}
out:
	zbx_free(probe.key);
	zbx_free(sql_reason);
	zbx_free(sql_prec);
	zbx_free(esc_outcome);
	zbx_free(esc_attrs);
	zbx_free(esc_key);
	zbx_free(esc_ref);
	zbx_free(attrs_json);
	zbx_jv_free(empty);

	return id;
}

/* model 2.180 (D128, 9.7 item 5): the pseudo Ports of a Device lose their bindings; the bound interface belongs to the host that the Device had */
static int	store_clear_pseudo_bindings(zbx_topology_run_t *run, zbx_uint64_t device_id)
{
	zbx_db_result_t		result;
	zbx_db_row_t		row;
	zbx_vector_uint64_t	ids;
	int			ret = SUCCEED;

	if (NULL == (result = zbx_dbconn_select(run->db, "select id from topo_nodes where type='port' and device_id="
			ZBX_FS_UI64, device_id)))
		return FAIL;

	zbx_vector_uint64_create(&ids);
	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_uint64_t	id;

		ZBX_STR2UINT64(id, row[0]);
		zbx_vector_uint64_append(&ids, id);
	}
	zbx_db_free_result(result);

	for (int i = 0; i < ids.values_num && SUCCEED == ret; i++)
	{
		zbx_jv_t	*before = zbx_topology_store_node_attrs(run, ids.values[i]), *attrs;

		if (0 != zbx_jv_as_bool(zbx_jv_get(before, "pseudo"), 0) &&
				(NULL != zbx_jv_get(before, "bind_if_index") || NULL != zbx_jv_get(before, "interface_name")))
		{
			attrs = zbx_jv_clone(before);
			zbx_jv_del(attrs, "bind_if_index");
			zbx_jv_del(attrs, "interface_name");
			ret = zbx_topology_store_write_attrs(run, ids.values[i], attrs, before, NULL);
			zbx_jv_free(attrs);
		}
		zbx_jv_free(before);
	}
	zbx_vector_uint64_destroy(&ids);

	return ret;
}

/* IngestStore::promote: 1 = promoted, 0 = not (the Device is already represented, or the target is taken), -1 = SQL failed */
int	zbx_topology_store_promote(zbx_topology_run_t *run, zbx_uint64_t device_id, zbx_uint64_t target_nodeid,
		const char *matched_by)
{
	int	found = 0, ret;
	char	*escaped;

	if (SUCCEED != zbx_topology_exists(run, &found, "select 1 from topo_nodes where id=" ZBX_FS_UI64
			" and represented_by_node_id is not null", device_id))
		return -1;
	if (0 != found)
		return 0;

	if (SUCCEED != zbx_topology_exists(run, &found, "select 1 from topo_nodes where type='device'"
			" and represented_by_node_id=" ZBX_FS_UI64, target_nodeid))
		return -1;
	if (0 != found)
		return 0;

	escaped = zbx_topology_esc(run->db, matched_by);
	ret = zbx_dbconn_execute(run->db, "update topo_nodes set represented_by_node_id=" ZBX_FS_UI64
			",represented_by_matched_by='%s',represented_by_at=%d where id=" ZBX_FS_UI64
			" and type='device'", target_nodeid, escaped, run->now, device_id);
	zbx_free(escaped);

	if (ZBX_DB_OK > ret || SUCCEED != store_clear_pseudo_bindings(run, device_id))
		return -1;

	return 1;
}

/* What "Remove association" does (model 10.3): the Device loses its association and the bindings of its pseudo ports;
 * the host node goes when no other Device is represented by it. */
int	zbx_topology_store_depromote(zbx_topology_run_t *run, zbx_uint64_t device_id, zbx_uint64_t target_nodeid)
{
	if (ZBX_DB_OK > zbx_dbconn_execute(run->db, "update topo_nodes set represented_by_node_id=null,"
			"represented_by_matched_by=null,represented_by_at=null where id=" ZBX_FS_UI64
			" and type='device'", device_id) || SUCCEED != store_clear_pseudo_bindings(run, device_id))
		return FAIL;

	if (ZBX_DB_OK > zbx_dbconn_execute(run->db, "delete from topo_nodes where id=" ZBX_FS_UI64
			" and type='host' and not exists (select 1 from (select represented_by_node_id from topo_nodes"
			" where represented_by_node_id=" ZBX_FS_UI64 ") r)", target_nodeid, target_nodeid))
		return FAIL;

	zbx_topology_store_forget_node(run, target_nodeid);

	return SUCCEED;
}

/* IngestStore::findOrCreateHostNode */
zbx_uint64_t	zbx_topology_store_find_or_create_host_node(zbx_topology_run_t *run, zbx_uint64_t hostid)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	zbx_uint64_t	id = 0;
	zbx_jv_t	*attrs;

	if (NULL == (result = zbx_dbconn_select(run->db, "select id from topo_nodes where type='host' and host_ref="
			ZBX_FS_UI64, hostid)))
		return 0;

	if (NULL != (row = zbx_db_fetch(result)))
		ZBX_STR2UINT64(id, row[0]);
	zbx_db_free_result(result);

	if (0 != id)
		return id;

	attrs = zbx_jv_obj();
	id = zbx_topology_store_insert_node(run, "host", 0, hostid, attrs);
	zbx_jv_free(attrs);

	return id;
}

/* API 4.3: far_port_reason is an integer, 0 when the far Port is known */
static const char *const	link_reasons[] = {"", "port_unmatched", "port_shared_id", "lag_ambiguous",
		"lldp_cdp_ports_differ", "manual", "fdb_mac_only", "port_not_advertised", "several_far_ports"};

static int	link_reason_code(const char *reason)
{
	for (int i = 1; i < (int)ARRSIZE(link_reasons); i++)
	{
		if (0 == strcmp(reason, link_reasons[i]))
			return i;
	}

	return 0;
}

/* the columns of a link; the texts are those of `attrs`, cut to the size of their column */
typedef struct
{
	const char	*via, *far_port, *descr, *type, *lldp, *cdp;
	int		seen, faded, reason;
}
link_cols_t;

static void	link_cols(const zbx_jv_t *attrs, int far_known, link_cols_t *c)
{
	const zbx_jv_t	*hint = zbx_jv_get(attrs, "far_port_hint"), *differ = zbx_jv_get(attrs, "ports_differ");
	const zbx_jv_t	*ports = NULL != differ ? differ : hint;

	c->via = zbx_jv_get_str(attrs, "discovered_via", "manual");
	c->seen = (int)zbx_jv_get_int(attrs, "last_seen", 0);
	c->faded = zbx_jv_has(attrs, "faded");
	c->reason = 0 != far_known ? 0 : link_reason_code(zbx_jv_get_str(attrs, "far_port_reason", ""));
	c->far_port = 0 != far_known || NULL == hint ? "" : zbx_jv_get_str(hint, "rem_port", "");
	c->descr = 0 != far_known || NULL == hint ? "" : zbx_jv_get_str(hint, "rem_port_desc", "");
	c->type = 0 != far_known || NULL == hint ? "" : zbx_jv_get_str(hint, "rem_port_type", "");
	c->lldp = NULL == ports ? "" : zbx_jv_get_str(ports, "lldp", "");
	c->cdp = NULL == ports ? "" : zbx_jv_get_str(ports, "cdp", "");
}

static void	link_hint_add(zbx_jv_t *hint, const char *key, const char *value, size_t chars)
{
	char	*cut;

	if ('\0' == *value)
		return;

	cut = zbx_dsprintf(NULL, "%.*s", (int)zbx_strlen_utf8_nchars(value, chars), value);
	zbx_jv_set(hint, key, zbx_jv_str(cut));
	zbx_free(cut);
}

static zbx_jv_t	*link_object(const link_cols_t *c, int far_known)
{
	zbx_jv_t	*attrs = zbx_jv_obj(), *hint = zbx_jv_obj();
	int		manual = 0 == strcmp(c->via, "manual");

	zbx_jv_set(attrs, "discovered_via", zbx_jv_str(c->via));
	if (0 == far_known && 0 != c->reason)
		zbx_jv_set(attrs, "far_port_reason", zbx_jv_str(link_reasons[c->reason]));
	link_hint_add(hint, "rem_port", c->far_port, 255);
	link_hint_add(hint, "rem_port_desc", c->descr, 255);
	link_hint_add(hint, "rem_port_type", c->type, 32);
	link_hint_add(hint, "lldp", c->lldp, 255);
	link_hint_add(hint, "cdp", c->cdp, 255);
	if (0 != zbx_jv_len(hint))
		zbx_jv_set(attrs, 0 != far_known ? "ports_differ" : "far_port_hint", hint);
	else
		zbx_jv_free(hint);
	/* 8.9: a manual link that no row names has no last_seen */
	if (0 == manual || 0 != c->seen)
		zbx_jv_set(attrs, "last_seen", zbx_jv_int(c->seen));
	if (0 != c->faded)
		zbx_jv_set(attrs, "faded", zbx_jv_bool(1));

	return attrs;
}

zbx_jv_t	*zbx_topology_link_attrs(zbx_db_row_t row)
{
	link_cols_t	c;

	c.via = row[4];
	c.seen = atoi(row[5]);
	c.faded = atoi(row[6]);
	c.reason = atoi(row[7]);
	if (0 > c.reason || (int)ARRSIZE(link_reasons) <= c.reason)
		c.reason = 0;
	c.far_port = row[8];
	c.descr = row[9];
	c.type = row[10];
	c.lldp = row[11];
	c.cdp = row[12];

	return link_object(&c, SUCCEED != zbx_db_is_null(row[3]));
}

zbx_jv_t	*zbx_topology_link_canonical(const zbx_jv_t *attrs, int far_known)
{
	link_cols_t	c;

	link_cols(attrs, far_known, &c);

	return link_object(&c, far_known);
}

static char	*link_escape(zbx_dbconn_t *db, const char *value, size_t chars)
{
	char	*cut = zbx_dsprintf(NULL, "%.*s", (int)zbx_strlen_utf8_nchars(value, chars), value), *escaped;

	escaped = zbx_dbconn_dyn_escape_string(db, cut);
	zbx_free(cut);

	return escaped;
}

char	*zbx_topology_link_set(zbx_dbconn_t *db, const zbx_jv_t *attrs, int far_known)
{
	link_cols_t	c;
	char		*via, *far_port, *descr, *type, *lldp, *cdp, *set;

	link_cols(attrs, far_known, &c);
	via = link_escape(db, c.via, 16);
	far_port = link_escape(db, c.far_port, 255);
	descr = link_escape(db, c.descr, 255);
	type = link_escape(db, c.type, 32);
	lldp = link_escape(db, c.lldp, 255);
	cdp = link_escape(db, c.cdp, 255);
	set = zbx_dsprintf(NULL, "discovered_via='%s',last_seen=%d,faded=%d,far_port_reason=%d,far_port='%s',"
			"far_port_descr='%s',far_port_type='%s',lldp_port='%s',cdp_port='%s'", via, c.seen, c.faded,
			c.reason, far_port, descr, type, lldp, cdp);
	zbx_free(via);
	zbx_free(far_port);
	zbx_free(descr);
	zbx_free(type);
	zbx_free(lldp);
	zbx_free(cdp);

	return set;
}

int	zbx_topology_link_insert(zbx_topology_run_t *run, zbx_uint64_t linkid, zbx_uint64_t src_portid,
		zbx_uint64_t dst_deviceid, zbx_uint64_t dst_portid, const zbx_jv_t *attrs)
{
	link_cols_t	c;
	char		*via, *far_port, *descr, *type, *lldp, *cdp, b_port[32];
	int		ret;

	link_cols(attrs, 0 != dst_portid, &c);
	via = link_escape(run->db, c.via, 16);
	far_port = link_escape(run->db, c.far_port, 255);
	descr = link_escape(run->db, c.descr, 255);
	type = link_escape(run->db, c.type, 32);
	lldp = link_escape(run->db, c.lldp, 255);
	cdp = link_escape(run->db, c.cdp, 255);
	ret = zbx_topology_db_row(run->db, ZBX_TOPOLOGY_ROWS_LINKS, "(" ZBX_FS_UI64 "," ZBX_FS_UI64 "," ZBX_FS_UI64
			",%s,'%s',%d,%d,%d,'%s','%s','%s','%s','%s',%d,%d)", linkid, src_portid, dst_deviceid,
			topology_sql_id(b_port, sizeof(b_port), dst_portid), via, c.seen, c.faded, c.reason, far_port,
			descr, type, lldp, cdp, run->now, run->now);
	zbx_free(via);
	zbx_free(far_port);
	zbx_free(descr);
	zbx_free(type);
	zbx_free(lldp);
	zbx_free(cdp);

	return ret;
}

/* a link joins a Port to a Device, and to a Port of it when that is known (model 4.2); without the far Port it says why */
int	zbx_topology_store_validate_link(zbx_topology_run_t *run, zbx_uint64_t src_portid, zbx_uint64_t dst_deviceid,
		zbx_uint64_t dst_portid, const zbx_jv_t *attrs, char **error)
{
	if (0 != strcmp(zbx_topology_store_node_type(run, src_portid), "port") ||
			(0 != dst_portid && 0 != strcmp(zbx_topology_store_node_type(run, dst_portid), "port")) ||
			0 != strcmp(zbx_topology_store_node_type(run, dst_deviceid), "device"))
	{
		*error = zbx_dsprintf(NULL, "a link joins a port to a device (and to a port of it), got #" ZBX_FS_UI64
				" -> device #" ZBX_FS_UI64 " port #" ZBX_FS_UI64, src_portid, dst_deviceid, dst_portid);
		return FAIL;
	}

	if (0 == dst_portid && NULL != attrs && 0 == link_reason_code(zbx_jv_get_str(attrs, "far_port_reason", "")))
	{
		*error = zbx_dsprintf(NULL, "a link without a far port needs a known far_port_reason, got \"%s\"",
				zbx_jv_get_str(attrs, "far_port_reason", ""));
		return FAIL;
	}

	return SUCCEED;
}

/* ===================== IngestKeys ===================== */

/* IngestKeys::segmentOf */
const char	*zbx_topology_keys_segment_of(zbx_topology_run_t *run, zbx_uint64_t hostid)
{
	char		hostid_text[32], *segment = NULL;
	zbx_jv_t	*cached;
	zbx_db_result_t	result;
	zbx_db_row_t	row;

	zbx_snprintf(hostid_text, sizeof(hostid_text), ZBX_FS_UI64, hostid);

	if (NULL != (cached = zbx_jv_get(run->run_segments, hostid_text)))
		return zbx_jv_as_str(cached, "server");

	/* a failed SELECT: everything is in the segment `server` (PHP catches the exception the same way) */
	if (NULL != (result = zbx_dbconn_select(run->db, "select monitored_by,proxyid,proxy_groupid from hosts"
			" where hostid=" ZBX_FS_UI64, hostid)))
	{
		if (NULL != (row = zbx_db_fetch(result)))
		{
			int	monitored_by = atoi(row[0]);

			if (2 == monitored_by && NULL != row[2])
				segment = zbx_dsprintf(NULL, "pg:%s", row[2]);
			else if (1 == monitored_by && NULL != row[1])
				segment = zbx_dsprintf(NULL, "proxy:%s", row[1]);
		}
		zbx_db_free_result(result);
	}

	cached = zbx_jv_set(run->run_segments, hostid_text, zbx_jv_str(NULL != segment ? segment : "server"));
	zbx_free(segment);

	return zbx_jv_as_str(cached, "server");
}

/* TopologyNormalize::macLike: aa:bb:cc:dd:ee:ff in any case (the PHP pattern has no /D: a final newline is allowed) */
static int	topology_mac_like(const char *value)
{
	size_t	len = strlen(value);

	if (0 < len && '\n' == value[len - 1])
		len--;
	if (17 != len)
		return 0;

	for (size_t i = 0; i < len; i++)
	{
		if (2 == i % 3)
		{
			if (':' != value[i])
				return 0;
		}
		else if (0 == isxdigit((unsigned char)value[i]))
			return 0;
	}

	return 1;
}

/* IngestKeys::chassisKey */
char	*zbx_topology_keys_chassis_key(const char *value, const char *type, const char *segment)
{
	static const char *const	types[] = {"macAddress", "networkAddress", "local", "chassisComponent", NULL};
	char				*key, *bare_value = NULL;
	int				known = 0;

	if (NULL == value || '\0' == *value)
		return NULL;

	/* 0.26 (D84): 12 hex digits without separators are a MAC with the subtype macAddress (the value as received, old
	   data); without a subtype they are not MAC-shaped (model 6.7.0 2.63), they can be a serial number. PHP's
	   preg_match `$` also takes a final newline, which str_split then leaves as a 7th piece. */
	if (NULL != type && 0 == strcmp(type, "macAddress"))
	{
		size_t	len = strlen(value);

		if (12 == len || (13 == len && '\n' == value[12]))
		{
			if (12 == strspn(value, "0123456789abcdefABCDEF"))
			{
				bare_value = zbx_dsprintf(NULL, "%.2s:%.2s:%.2s:%.2s:%.2s:%.2s%s", value, value + 2,
						value + 4, value + 6, value + 8, value + 10, 13 == len ? ":\n" : "");
				for (char *c = bare_value; '\0' != *c; c++)
				{
					if ('A' <= *c && 'Z' >= *c)
						*c = (char)(*c - 'A' + 'a');
				}
				value = bare_value;
			}
		}
	}

	if ((NULL == type || '\0' == *type || 0 == strcmp(type, "macAddress")) && 0 != topology_mac_like(value))
	{
		if (0 != zbx_topology_normalize_is_placeholder_mac(value))
		{
			zbx_free(bare_value);
			return NULL;	/* a placeholder MAC gives no chassis key (normalization 4.2) */
		}

		key = zbx_dsprintf(NULL, "chassis:mac:%s", value);
		for (char *c = key; '\0' != *c; c++)
		{
			if ('A' <= *c && 'Z' >= *c)
				*c = (char)(*c - 'A' + 'a');
		}
		zbx_free(bare_value);
		return key;
	}

	for (int i = 0; NULL != type && NULL != types[i]; i++)
	{
		if (0 == strcmp(type, types[i]))
			known = 1;
	}
	if (0 == known)
	{
		zbx_free(bare_value);
		return NULL;
	}

	if (0 == strcmp(type, "macAddress"))
	{
		int	octets = zbx_topology_normalize_mac_octets(value, 0, NULL);

		if (0 != octets && 6 != octets)
		{
			zbx_free(bare_value);
			return NULL;	/* 2.112: shaped like a MAC with the wrong number of octets */
		}
	}

	key = zbx_dsprintf(NULL, "chassis:%s:%s:%s", type, NULL != segment ? segment : "", value);
	if (TOPOLOGY_KEY_MAX < strlen(key))
		key[TOPOLOGY_KEY_MAX] = '\0';
	zbx_free(bare_value);

	return key;
}

/* IngestKeys::ipKey */
char	*zbx_topology_keys_ip_key(const char *addr, const char *segment)
{
	char	*key;

	if (NULL == addr || '\0' == *addr)
		return NULL;

	key = zbx_dsprintf(NULL, "ip:%s:%s", NULL != segment ? segment : "", addr);
	if (TOPOLOGY_KEY_MAX < strlen(key))
		key[TOPOLOGY_KEY_MAX] = '\0';

	return key;
}

/* ---------------------------------------------------------------------------------------------------------------- */
/* topo_identity_keys read once per run, kept equal to the table: the insert writes through, the deletes and the
 * replaced flag of topology_decisions.c and topology_self.c call zbx_topology_store_forget_keys */

typedef struct
{
	zbx_uint64_t	device_id;
	char		*key;
	char		kind[16];
	int		replaced;
}
store_key_t;

typedef struct
{
	char			*key;
	zbx_vector_uint64_t	rows;	/* indexes in rows of the cache */
}
store_key_group_t;

typedef struct
{
	zbx_uint64_t		device_id;
	zbx_vector_uint64_t	rows;
}
store_key_device_t;

typedef struct
{
	zbx_vector_ptr_t	rows;	/* store_key_t * */
	zbx_hashset_t		by_key, by_device;
}
store_keys_t;

static zbx_hash_t	store_key_group_hash(const void *data)
{
	return ZBX_DEFAULT_STRING_HASH_FUNC(((const store_key_group_t *)data)->key);
}

static int	store_key_group_compare(const void *a, const void *b)
{
	return strcmp(((const store_key_group_t *)a)->key, ((const store_key_group_t *)b)->key);
}

static void	store_keys_add(store_keys_t *cache, zbx_uint64_t device_id, const char *key, const char *kind, int replaced)
{
	store_key_t		*row = (store_key_t *)zbx_malloc(NULL, sizeof(store_key_t));
	store_key_group_t	probe, *group;
	store_key_device_t	dprobe, *device;
	zbx_uint64_t		index = (zbx_uint64_t)cache->rows.values_num;

	row->device_id = device_id;
	row->key = zbx_strdup(NULL, key);
	zbx_strlcpy(row->kind, kind, sizeof(row->kind));
	row->replaced = 0 != replaced ? 1 : 0;
	zbx_vector_ptr_append(&cache->rows, row);

	probe.key = row->key;
	if (NULL == (group = (store_key_group_t *)zbx_hashset_search(&cache->by_key, &probe)))
	{
		probe.key = zbx_strdup(NULL, key);
		group = (store_key_group_t *)zbx_hashset_insert(&cache->by_key, &probe, sizeof(probe));
		zbx_vector_uint64_create(&group->rows);
	}
	zbx_vector_uint64_append(&group->rows, index);

	dprobe.device_id = device_id;
	if (NULL == (device = (store_key_device_t *)zbx_hashset_search(&cache->by_device, &dprobe)))
	{
		device = (store_key_device_t *)zbx_hashset_insert(&cache->by_device, &dprobe, sizeof(dprobe));
		zbx_vector_uint64_create(&device->rows);
	}
	zbx_vector_uint64_append(&device->rows, index);
}

void	zbx_topology_store_forget_keys(zbx_topology_run_t *run)
{
	store_keys_t		*cache = (store_keys_t *)run->keys_cache;
	zbx_hashset_iter_t	iter;
	store_key_group_t	*group;
	store_key_device_t	*device;

	if (NULL == cache)
		return;

	zbx_hashset_iter_reset(&cache->by_key, &iter);
	while (NULL != (group = (store_key_group_t *)zbx_hashset_iter_next(&iter)))
	{
		zbx_free(group->key);
		zbx_vector_uint64_destroy(&group->rows);
	}
	zbx_hashset_destroy(&cache->by_key);

	zbx_hashset_iter_reset(&cache->by_device, &iter);
	while (NULL != (device = (store_key_device_t *)zbx_hashset_iter_next(&iter)))
		zbx_vector_uint64_destroy(&device->rows);
	zbx_hashset_destroy(&cache->by_device);

	for (int i = 0; i < cache->rows.values_num; i++)
	{
		zbx_free(((store_key_t *)cache->rows.values[i])->key);
		zbx_free(cache->rows.values[i]);
	}
	zbx_vector_ptr_destroy(&cache->rows);
	zbx_free(run->keys_cache);
}

static store_keys_t	*store_keys(zbx_topology_run_t *run)
{
	store_keys_t	*cache = (store_keys_t *)run->keys_cache;
	zbx_db_result_t	result;
	zbx_db_row_t	row;

	if (NULL != cache)
		return cache;

	if (NULL == (result = zbx_dbconn_select(run->db, "select k.device_id,k.key_,k.kind,k.replaced"
			" from topo_identity_keys k join topo_nodes d on d.id=k.device_id")))
		return NULL;

	cache = (store_keys_t *)zbx_malloc(NULL, sizeof(store_keys_t));
	zbx_vector_ptr_create(&cache->rows);
	zbx_hashset_create(&cache->by_key, 1024, store_key_group_hash, store_key_group_compare);
	zbx_hashset_create(&cache->by_device, 1024, ZBX_DEFAULT_UINT64_HASH_FUNC, ZBX_DEFAULT_UINT64_COMPARE_FUNC);

	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_uint64_t	device_id;

		ZBX_STR2UINT64(device_id, row[0]);
		store_keys_add(cache, device_id, row[1], row[2], atoi(row[3]));
	}
	zbx_db_free_result(result);
	run->keys_cache = cache;

	return cache;
}

/* IngestKeys::keyHolders: only keys of Devices that exist, ordered by device id */
int	zbx_topology_keys_holders(zbx_topology_run_t *run, const char *key, int replaced, zbx_vector_uint64_t *ids)
{
	store_keys_t		*cache;
	store_key_group_t	probe, *group;
	int			from = ids->values_num;

	if (NULL == (cache = store_keys(run)))
		return FAIL;

	probe.key = (char *)key;
	if (NULL != (group = (store_key_group_t *)zbx_hashset_search(&cache->by_key, &probe)))
	{
		for (int i = 0; i < group->rows.values_num; i++)
		{
			const store_key_t	*row = (const store_key_t *)cache->rows.values[group->rows.values[i]];

			if (row->replaced == (0 != replaced ? 1 : 0))
				zbx_vector_uint64_append(ids, row->device_id);
		}
	}

	if (ids->values_num - from > 1)
	{
		zbx_vector_uint64_sort(ids, ZBX_DEFAULT_UINT64_COMPARE_FUNC);	/* order by k.device_id */
		zbx_vector_uint64_uniq(ids, ZBX_DEFAULT_UINT64_COMPARE_FUNC);
	}

	return SUCCEED;
}

/* IngestKeys::classHolders: the merge records of 6.7.8 */
int	zbx_topology_keys_class_holders(zbx_topology_run_t *run, const char *key, int replaced,
		zbx_vector_uint64_t *ids)
{
	zbx_vector_uint64_t	own, all;
	zbx_vector_str_t	aliases;
	int			ret = FAIL;

	zbx_vector_uint64_create(&own);
	zbx_vector_uint64_create(&all);
	zbx_vector_str_create(&aliases);

	if (SUCCEED != zbx_topology_keys_holders(run, key, replaced, &own))
		goto out;

	if (0 == replaced)
		zbx_topology_decisions_alias_keys(run, key, &aliases);

	if (0 == aliases.values_num)
	{
		zbx_vector_uint64_append_array(ids, own.values, own.values_num);
		ret = SUCCEED;
		goto out;
	}

	zbx_vector_uint64_append_array(&all, own.values, own.values_num);
	for (int i = 0; i < aliases.values_num; i++)
	{
		zbx_vector_uint64_t	other;

		zbx_vector_uint64_create(&other);
		if (SUCCEED != zbx_topology_keys_holders(run, aliases.values[i], 0, &other))
		{
			zbx_vector_uint64_destroy(&other);
			goto out;
		}
		zbx_vector_uint64_append_array(&all, other.values, other.values_num);
		zbx_vector_uint64_destroy(&other);
	}

	/* array_unique: the first occurrence stays, the order is that of the first occurrences */
	for (int i = 0; i < all.values_num; i++)
	{
		for (int j = 0; j < i; j++)
		{
			if (all.values[j] == all.values[i])
			{
				zbx_vector_uint64_remove(&all, i--);
				break;
			}
		}
	}

	if (1 >= all.values_num || 1 < own.values_num)
	{
		if (1 < own.values_num)
			zbx_vector_uint64_append_array(ids, own.values, own.values_num);
		else
			zbx_vector_uint64_append_array(ids, all.values, all.values_num);
		ret = SUCCEED;
		goto out;
	}

	zbx_topology_decisions_note_ambiguous(run, key, &all);
	zbx_vector_uint64_append_array(ids, own.values, own.values_num);
	ret = SUCCEED;
out:
	zbx_vector_str_clear_ext(&aliases, zbx_str_free);
	zbx_vector_str_destroy(&aliases);
	zbx_vector_uint64_destroy(&all);
	zbx_vector_uint64_destroy(&own);

	return ret;
}

/* IngestKeys::deviceHasKind: 1 / 0, -1 when the statement failed */
int	zbx_topology_keys_device_has_kind(zbx_topology_run_t *run, zbx_uint64_t device_id, const char *kind)
{
	store_keys_t		*cache;
	store_key_device_t	probe, *device;

	if (NULL == (cache = store_keys(run)))
		return -1;

	probe.device_id = device_id;
	if (NULL == (device = (store_key_device_t *)zbx_hashset_search(&cache->by_device, &probe)))
		return 0;

	for (int i = 0; i < device->rows.values_num; i++)
	{
		if (0 == strcmp(((const store_key_t *)cache->rows.values[device->rows.values[i]])->kind, kind))
			return 1;
	}

	return 0;
}

/* IngestKeys::deviceHoldsKey: 1 / 0, -1 when the statement failed */
int	zbx_topology_keys_device_holds_key(zbx_topology_run_t *run, zbx_uint64_t device_id, const char *key)
{
	store_keys_t		*cache;
	store_key_device_t	probe, *device;

	if (NULL == (cache = store_keys(run)))
		return -1;

	probe.device_id = device_id;
	if (NULL == (device = (store_key_device_t *)zbx_hashset_search(&cache->by_device, &probe)))
		return 0;

	for (int i = 0; i < device->rows.values_num; i++)
	{
		if (0 == strcmp(((const store_key_t *)cache->rows.values[device->rows.values[i]])->key, key))
			return 1;
	}

	return 0;
}

/* IngestKeys::insertKey */
int	zbx_topology_keys_insert(zbx_topology_run_t *run, zbx_uint64_t device_id, const char *key, const char *kind,
		int seen_at, int replaced)
{
	char	*esc_key = zbx_topology_esc(run->db, key), *esc_kind = zbx_topology_esc(run->db, kind);
	int	ret;

	ret = SUCCEED == zbx_topology_db_row(run->db, ZBX_TOPOLOGY_ROWS_KEYS, "(" ZBX_FS_UI64 ",'%s','%s',%d,%d)",
			device_id, esc_key, esc_kind, seen_at, 0 != replaced ? 1 : 0) ? ZBX_DB_OK : ZBX_DB_FAIL;
	zbx_free(esc_kind);
	zbx_free(esc_key);

	if (ZBX_DB_OK > ret)
		return FAIL;

	if (NULL != run->keys_cache)
		store_keys_add((store_keys_t *)run->keys_cache, device_id, key, kind, replaced);

	return SUCCEED;
}

/* IngestKeys::registerKeys */
int	zbx_topology_keys_register(zbx_topology_run_t *run, zbx_uint64_t device_id, const zbx_jv_t *incoming,
		int seen_at, int by_reporter)
{
	const char		*cdp_key, *key;
	zbx_vector_uint64_t	holders;
	int			ret = FAIL, found = 0, has;

	if (0 == by_reporter)
	{
		/* 6.4 step 6, 6.7.1: a neighbor row never adds a key to a reporter's Device */
		if (SUCCEED != zbx_topology_exists(run, &found, "select 1 from topo_nodes where id=" ZBX_FS_UI64
				" and represented_by_matched_by='reporter_self' and represented_by_node_id is not null",
				device_id))
			return FAIL;
		if (0 != found)
			return SUCCEED;
	}

	zbx_vector_uint64_create(&holders);

	/* 2.55 (6.7.1 row 5): the device id key of the claim, when no other Device has it */
	if (0 == zbx_jv_is_null(zbx_jv_get(incoming, "cdp_key")))
	{
		cdp_key = zbx_jv_get_str(incoming, "cdp_key", "");

		if (SUCCEED != zbx_topology_keys_holders(run, cdp_key, 0, &holders))
			goto out;
		if (0 == holders.values_num &&
				SUCCEED != zbx_topology_keys_insert(run, device_id, cdp_key, "cdp", seen_at, 0))
			goto out;
		zbx_vector_uint64_clear(&holders);
	}

	/* 2.47 (6.7.0): the chassis is the identity key of a claim with one */
	if (0 != zbx_jv_is_null(zbx_jv_get(incoming, "chassis_key")))
	{
		ret = SUCCEED;
		goto out;
	}
	key = zbx_jv_get_str(incoming, "chassis_key", "");

	if (0 > (has = zbx_topology_keys_device_holds_key(run, device_id, key)))
		goto out;
	if (0 != has)
	{
		ret = SUCCEED;
		goto out;
	}
	if (0 > (has = zbx_topology_keys_device_has_kind(run, device_id, "chassis")))
		goto out;
	if (0 != has)
	{
		ret = SUCCEED;
		goto out;
	}

	/* the reporter's own key is always on its Device, even when another Device holds it */
	if (0 == by_reporter)
	{
		if (SUCCEED != zbx_topology_keys_holders(run, key, 0, &holders))
			goto out;
		for (int i = 0; i < holders.values_num; i++)
		{
			if (holders.values[i] != device_id)
			{
				ret = SUCCEED;
				goto out;
			}
		}
	}

	ret = zbx_topology_keys_insert(run, device_id, key, "chassis", seen_at, 0);
out:
	zbx_vector_uint64_destroy(&holders);

	return ret;
}
