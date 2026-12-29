/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software; you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

/*
 * server/011: the port of PHP IngestLinks (link(), deviceLink(), linkReporterSelf(),
 * resolveLinks(), countContradictedManualLinks()) and of topo_hidden_neighbor()
 * (ui/include/classes/topology/CTopologyContradiction.php).
 *
 * resolveLinks is ported statement by statement, in the order of PHP, with the same row order. Every read that PHP
 * did through IngestData (task 154) is a SELECT here (lowest id first, as PHP).
 */

#include "topology_run.h"

#include "zbxdb.h"
#include "topology_dbq.h"
#include "zbxlog.h"
#include "zbxnum.h"
#include "zbxstr.h"

#include <string.h>
#include <stdlib.h>

#define TL_I64_MAX	0x7fffffffffffffffLL

/* ------------------------------------------------------------------------------------------------------------------ */
/* small maps                                                                                                         */
/* ------------------------------------------------------------------------------------------------------------------ */

typedef struct
{
	char		*key;
	zbx_int64_t	i;
	void		*p;
	int		seq;
}
sent_t;

typedef struct
{
	zbx_hashset_t	set;
	int		seq;
	void		(*freep)(void *);
}
smap_t;

typedef struct
{
	zbx_uint64_t	key;
	zbx_int64_t	i;
	void		*p;
}
pent_t;

typedef struct
{
	zbx_hashset_t	set;
	void		(*freep)(void *);
}
pmap_t;

static zbx_hash_t	tl_str_hash(const void *d)
{
	return zbx_default_string_hash_func(*(const char * const *)d);
}

static int	tl_str_cmp(const void *a, const void *b)
{
	return strcmp(*(const char * const *)a, *(const char * const *)b);
}

static void	smap_create(smap_t *m, void (*freep)(void *))
{
	zbx_hashset_create(&m->set, 0, tl_str_hash, tl_str_cmp);
	m->seq = 0;
	m->freep = freep;
}

static sent_t	*smap_get(smap_t *m, const char *key)
{
	sent_t	k;

	k.key = (char *)key;
	return (sent_t *)zbx_hashset_search(&m->set, &k);
}

/* the entry of the key, created when absent (*created = 1) */
static sent_t	*smap_put(smap_t *m, const char *key, int *created)
{
	sent_t	*e, n;

	if (NULL != (e = smap_get(m, key)))
	{
		if (NULL != created)
			*created = 0;
		return e;
	}
	n.key = zbx_strdup(NULL, key);
	n.i = 0;
	n.p = NULL;
	n.seq = m->seq++;
	if (NULL != created)
		*created = 1;
	return (sent_t *)zbx_hashset_insert(&m->set, &n, sizeof(n));
}

static void	smap_del(smap_t *m, const char *key)
{
	sent_t	*e;
	char	*k;
	void	*p;

	if (NULL == (e = smap_get(m, key)))
		return;
	k = e->key;
	p = e->p;
	zbx_hashset_remove_direct(&m->set, e);
	zbx_free(k);
	if (NULL != p && NULL != m->freep)
		m->freep(p);
}

static void	smap_clear(smap_t *m)
{
	zbx_hashset_iter_t	iter;
	sent_t			*e;

	zbx_hashset_iter_reset(&m->set, &iter);
	while (NULL != (e = (sent_t *)zbx_hashset_iter_next(&iter)))
	{
		zbx_free(e->key);
		if (NULL != e->p && NULL != m->freep)
			m->freep(e->p);
	}
	zbx_hashset_destroy(&m->set);
}

static int	sent_seq_cmp(const void *a, const void *b)
{
	const sent_t	*x = *(const sent_t * const *)a, *y = *(const sent_t * const *)b;

	return x->seq < y->seq ? -1 : (x->seq > y->seq ? 1 : 0);
}

/* the entries in insertion order (PHP array order) */
static void	smap_ordered(smap_t *m, zbx_vector_ptr_t *out)
{
	zbx_hashset_iter_t	iter;
	sent_t			*e;

	zbx_hashset_iter_reset(&m->set, &iter);
	while (NULL != (e = (sent_t *)zbx_hashset_iter_next(&iter)))
		zbx_vector_ptr_append(out, e);
	zbx_vector_ptr_sort(out, sent_seq_cmp);
}

static void	pmap_create(pmap_t *m, void (*freep)(void *))
{
	zbx_hashset_create(&m->set, 0, ZBX_DEFAULT_UINT64_HASH_FUNC, ZBX_DEFAULT_UINT64_COMPARE_FUNC);
	m->freep = freep;
}

static pent_t	*pmap_get(pmap_t *m, zbx_uint64_t key)
{
	pent_t	k;

	k.key = key;
	return (pent_t *)zbx_hashset_search(&m->set, &k);
}

static pent_t	*pmap_put(pmap_t *m, zbx_uint64_t key, int *created)
{
	pent_t	*e, n;

	if (NULL != (e = pmap_get(m, key)))
	{
		if (NULL != created)
			*created = 0;
		return e;
	}
	n.key = key;
	n.i = 0;
	n.p = NULL;
	if (NULL != created)
		*created = 1;
	return (pent_t *)zbx_hashset_insert(&m->set, &n, sizeof(n));
}

static void	pmap_clear(pmap_t *m)
{
	zbx_hashset_iter_t	iter;
	pent_t			*e;

	zbx_hashset_iter_reset(&m->set, &iter);
	while (NULL != (e = (pent_t *)zbx_hashset_iter_next(&iter)))
	{
		if (NULL != e->p && NULL != m->freep)
			m->freep(e->p);
	}
	zbx_hashset_destroy(&m->set);
}

static void	tl_vec_free(void *p)
{
	zbx_vector_uint64_destroy((zbx_vector_uint64_t *)p);
	zbx_free(p);
}

/* the vector of the key, created when absent */
static zbx_vector_uint64_t	*pmap_vec(pmap_t *m, zbx_uint64_t key)
{
	int		created;
	pent_t		*e = pmap_put(m, key, &created);

	if (1 == created)
	{
		e->p = zbx_malloc(NULL, sizeof(zbx_vector_uint64_t));
		zbx_vector_uint64_create((zbx_vector_uint64_t *)e->p);
	}
	return (zbx_vector_uint64_t *)e->p;
}

static zbx_vector_uint64_t	*pmap_vec_get(pmap_t *m, zbx_uint64_t key)
{
	pent_t	*e = pmap_get(m, key);

	return NULL == e ? NULL : (zbx_vector_uint64_t *)e->p;
}

/* keys ascending (PHP ksort / sort of int keys) */
static void	pmap_keys_sorted(pmap_t *m, zbx_vector_uint64_t *out)
{
	zbx_hashset_iter_t	iter;
	pent_t			*e;

	zbx_hashset_iter_reset(&m->set, &iter);
	while (NULL != (e = (pent_t *)zbx_hashset_iter_next(&iter)))
		zbx_vector_uint64_append(out, e->key);
	zbx_vector_uint64_sort(out, ZBX_DEFAULT_UINT64_COMPARE_FUNC);
}

static void	vec_add_unique(zbx_vector_uint64_t *v, zbx_uint64_t value)
{
	if (FAIL == zbx_vector_uint64_search(v, value, ZBX_DEFAULT_UINT64_COMPARE_FUNC))
		zbx_vector_uint64_append(v, value);
}

static zbx_int64_t	tl_max(zbx_int64_t a, zbx_int64_t b)
{
	return a > b ? a : b;
}

/* ------------------------------------------------------------------------------------------------------------------ */
/* state of resolveLinks                                                                                              */
/* ------------------------------------------------------------------------------------------------------------------ */

typedef struct
{
	zbx_uint64_t	id;
	int		device_level;
	zbx_uint64_t	a;
	zbx_uint64_t	b;
	char		*key;
	int		n_occ;
	zbx_uint64_t	occ[2];
	int		manual;
	zbx_int64_t	seen;
	int		acknowledged;
	int		has_sup;
	zbx_int64_t	sup;
	int		deleted;
}
tl_link_t;

typedef struct
{
	zbx_jv_t	*jv;
	zbx_uint64_t	itemid;
	zbx_uint64_t	hostid;
	zbx_int64_t	clock;
	const char	*source;
	const char	*local_port_ref;
	zbx_uint64_t	row_id;		/* task 213: the observation row (topo_lld_row); 0 = none */
	zbx_uint64_t	claim_row_id;	/* task 214: the row that holds the claim when this row is a duplicate of it (pre_outcome duplicate_claim); 0 = none */
	zbx_uint64_t	local_port_id;
	zbx_uint64_t	remote_device_id;
	const char	*remote_key;
	const zbx_jv_t	*remote_attrs;
	const char	*pre_outcome;
	int		device_level;
	const char	*far_port_reason;
	const zbx_jv_t	*hint;
	zbx_uint64_t	remote_port_id;
	const char	*unresolved_reason;
	char		*ekey;
	int		n_occ;
	zbx_uint64_t	occ[2];
}
tl_cand_t;

typedef struct
{
	const char	*outcome;
	zbx_uint64_t	edge_id;
	int		lower;
	int		set;
}
tl_res_t;


typedef struct
{
	char			*key;
	zbx_uint64_t		a;
	zbx_uint64_t		b;
	zbx_uint64_t		dev;
	zbx_vector_uint64_t	indexes;
}
tl_claim_t;



typedef struct
{
	zbx_uint64_t		local;
	zbx_uint64_t		far;
	zbx_vector_uint64_t	lldp_idx;
	zbx_vector_uint64_t	cdp_idx;
	zbx_uint64_t		lldp_port;
	zbx_uint64_t		cdp_port;
	int			lldp_multi;
	int			cdp_multi;
}
tl_pair_t;

typedef struct
{
	zbx_topology_run_t		*run;
	zbx_dbconn_t			*db;
	zbx_jv_t			*summary;
	int				failed;
	pmap_t				device_cache;	/* port => i = device */
	int				devices_loaded;	/* the Devices of all Ports are in device_cache (one read) */

	zbx_vector_ptr_t		links;		/* tl_link_t *, PHP $links order */
	pmap_t				link_of;	/* id => p = link */
	pmap_t				by_port;	/* port => vector of link ids */
	smap_t				link_by_key;	/* key => i = id */
	smap_t				frozen;


	tl_cand_t			*cands;
	int				cands_num;
	tl_res_t			*res;
	zbx_vector_ptr_t		hints;		/* owned zbx_jv_t * of 2.104 */

	pmap_t				shadowing_manual;
	pmap_t				edge_attrs;	/* edge id => p = zbx_jv_t *, the attrs of edges this resolve wrote */

	zbx_vector_uint64_t		ports_differ_ids;
	zbx_vector_ptr_t		ports_differ_hints;	/* borrowed from rl->hints */
}
tl_t;

static void	tl_free_link(tl_link_t *l)
{
	zbx_free(l->key);
	zbx_free(l);
}

static void	tl_jv_free(void *p)
{
	zbx_jv_free((zbx_jv_t *)p);
}

static void	tl_init(tl_t *t, zbx_topology_run_t *run)
{
	memset(t, 0, sizeof(*t));
	t->run = run;
	t->db = run->db;
	t->summary = run->summary;
	pmap_create(&t->device_cache, NULL);
	zbx_vector_ptr_create(&t->links);
	pmap_create(&t->link_of, NULL);
	pmap_create(&t->by_port, tl_vec_free);
	smap_create(&t->link_by_key, NULL);
	smap_create(&t->frozen, NULL);
	zbx_vector_ptr_create(&t->hints);
	pmap_create(&t->shadowing_manual, NULL);
	pmap_create(&t->edge_attrs, tl_jv_free);
	zbx_vector_uint64_create(&t->ports_differ_ids);
	zbx_vector_ptr_create(&t->ports_differ_hints);
}

static void	tl_clear(tl_t *t)
{
	for (int i = 0; i < t->links.values_num; i++)
		tl_free_link((tl_link_t *)t->links.values[i]);
	zbx_vector_ptr_destroy(&t->links);
	pmap_clear(&t->device_cache);
	pmap_clear(&t->link_of);
	pmap_clear(&t->by_port);
	smap_clear(&t->link_by_key);
	smap_clear(&t->frozen);
	pmap_clear(&t->edge_attrs);
	for (int i = 0; i < t->cands_num; i++)
		zbx_free(t->cands[i].ekey);
	zbx_free(t->cands);
	zbx_free(t->res);
	for (int i = 0; i < t->hints.values_num; i++)
		zbx_jv_free((zbx_jv_t *)t->hints.values[i]);
	zbx_vector_ptr_destroy(&t->hints);
	pmap_clear(&t->shadowing_manual);
	zbx_vector_uint64_destroy(&t->ports_differ_ids);
	zbx_vector_ptr_destroy(&t->ports_differ_hints);
}

/* ------------------------------------------------------------------------------------------------------------------ */
/* SQL helpers (the reads PHP did through IngestData)                                                                 */
/* ------------------------------------------------------------------------------------------------------------------ */

/* 1 found, 0 none, -1 SQL failed; lowest id first as PHP */
static int	tl_edge_by_ends(tl_t *t, const char *type, zbx_uint64_t src, zbx_uint64_t dst, zbx_uint64_t *id,
		zbx_jv_t **attrs)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	int		ret = 0;

	if (NULL == (result = zbx_dbconn_select(t->db, "select id,attrs from topo_edges where type='%s' and src_id="
			ZBX_FS_UI64 " and dst_id=" ZBX_FS_UI64 " order by id", type, src, dst)))
		return -1;
	if (NULL != (row = zbx_db_fetch(result)))
	{
		ZBX_STR2UINT64(*id, row[0]);
		*attrs = zbx_jv_parse_obj(row[1]);
		ret = 1;
	}
	zbx_db_free_result(result);
	return ret;
}

/* IngestData::edgeAttrsById: the attrs object of an edge (empty when none) */
static zbx_jv_t	*tl_edge_attrs(tl_t *t, zbx_uint64_t id)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	zbx_jv_t	*attrs;
	pent_t		*cached = pmap_get(&t->edge_attrs, id);

	if (NULL != cached)
		return zbx_jv_clone((zbx_jv_t *)cached->p);

	if (NULL == (result = zbx_dbconn_select(t->db, "select attrs from topo_edges where id=" ZBX_FS_UI64, id)))
	{
		t->failed = 1;
		return zbx_jv_obj();
	}
	attrs = zbx_jv_parse_obj(NULL != (row = zbx_db_fetch(result)) ? row[0] : NULL);
	zbx_db_free_result(result);
	return attrs;
}

static void	tl_edge_attrs_forget(tl_t *t, zbx_uint64_t id)
{
	pent_t	*e = pmap_get(&t->edge_attrs, id);

	if (NULL != e)
	{
		zbx_jv_free((zbx_jv_t *)e->p);
		zbx_hashset_remove(&t->edge_attrs.set, e);
	}
}

static int	tl_set_attrs(tl_t *t, zbx_uint64_t id, const zbx_jv_t *attrs)
{
	char	*json = zbx_jv_dump(attrs), *esc;
	int	ret;

	esc = zbx_dbconn_dyn_escape_string(t->db, json);
	ret = zbx_dbconn_execute(t->db, "update topo_edges set attrs='%s' where id=" ZBX_FS_UI64, esc, id);
	zbx_free(esc);
	zbx_free(json);
	tl_edge_attrs_forget(t, id);
	return ZBX_DB_OK > ret ? FAIL : SUCCEED;
}

static zbx_uint64_t	tl_insert_edge(tl_t *t, const char *type, zbx_uint64_t src, zbx_uint64_t dst,
		const zbx_jv_t *attrs)
{
	char		*json = zbx_jv_dump(attrs), *esc;
	zbx_uint64_t	id = zbx_topology_next_id(t->run, ZBX_TOPOLOGY_IDS_EDGES);
	int		ret;

	esc = zbx_dbconn_dyn_escape_string(t->db, json);
	ret = SUCCEED == zbx_topology_db_row(t->db, ZBX_TOPOLOGY_ROWS_EDGES, "(" ZBX_FS_UI64 ",'%s'," ZBX_FS_UI64 ","
			ZBX_FS_UI64 ",'%s',%d)", id, type, src, dst, esc, t->run->now) ? ZBX_DB_OK : ZBX_DB_FAIL;
	zbx_free(esc);
	zbx_free(json);
	if (ZBX_DB_OK <= ret)
		pmap_put(&t->edge_attrs, id, NULL)->p = zbx_jv_clone(attrs);
	return ZBX_DB_OK > ret ? 0 : id;
}

static int	tl_delete_edge(tl_t *t, zbx_uint64_t id)
{
	zbx_topology_store_forget_observations(t->run, 0);	/* the edge of an observation goes away (ON DELETE SET NULL) */
	tl_edge_attrs_forget(t, id);

	return ZBX_DB_OK > zbx_dbconn_execute(t->db, "delete from topo_edges where id=" ZBX_FS_UI64, id) ? FAIL :
			SUCCEED;
}

/* IngestData::deviceOfPort, cached for the run of resolve; 0 = PHP null */
static zbx_uint64_t	tl_device_of(tl_t *t, zbx_uint64_t port)
{
	pent_t		*e;
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	zbx_uint64_t	device = 0;

	if (0 == t->devices_loaded)
	{
		t->devices_loaded = 1;
		if (NULL != (result = zbx_dbconn_select(t->db, "select id,device_id from topo_nodes where type='port'")))
		{
			while (NULL != (row = zbx_db_fetch(result)))
			{
				zbx_uint64_t	id;

				ZBX_STR2UINT64(id, row[0]);
				e = pmap_put(&t->device_cache, id, NULL);
				e->i = SUCCEED != zbx_db_is_null(row[1]) ? (zbx_int64_t)strtoull(row[1], NULL, 10) : 0;
			}
			zbx_db_free_result(result);
		}
	}
	if (NULL != (e = pmap_get(&t->device_cache, port)))
		return (zbx_uint64_t)e->i;
	if (0 == port)
		return 0;
	if (NULL == (result = zbx_dbconn_select(t->db, "select device_id from topo_nodes where id=" ZBX_FS_UI64
			" and type='port'", port)))
	{
		t->failed = 1;
		return 0;
	}
	if (NULL != (row = zbx_db_fetch(result)) && SUCCEED != zbx_db_is_null(row[0]))
		ZBX_STR2UINT64(device, row[0]);
	zbx_db_free_result(result);
	e = pmap_put(&t->device_cache, port, NULL);
	e->i = (zbx_int64_t)device;
	return device;
}

/* ------------------------------------------------------------------------------------------------------------------ */
/* IngestLinks::link / deviceLink                                                                                     */
/* ------------------------------------------------------------------------------------------------------------------ */

/* PHP IngestLinks::link. Returns the edge id, 0 on failure. */
static zbx_uint64_t	tl_link(tl_t *t, zbx_uint64_t port_a, zbx_uint64_t port_b, const char *source,
		zbx_uint64_t reporter_port_id, zbx_int64_t seen_at, int keep_manual)
{
	int		reporter_is_a = reporter_port_id == port_a;
	const char	*side;
	char		*error = NULL;
	zbx_jv_t	*existing_attrs = NULL, *attrs;
	zbx_uint64_t	id = 0;
	int		found;

	if (port_a > port_b)
	{
		zbx_uint64_t	tmp = port_a;

		port_a = port_b;
		port_b = tmp;
		reporter_is_a = !reporter_is_a;
	}
	side = reporter_is_a ? "last_seen_src" : "last_seen_dst";
	if (SUCCEED != zbx_topology_store_validate_edge(t->run, "physical_link", port_a, port_b, NULL, &error))
	{
		zabbix_log(LOG_LEVEL_WARNING, "topology: %s", ZBX_NULL2STR(error));
		zbx_free(error);
		return 0;
	}
	if (0 > (found = tl_edge_by_ends(t, "physical_link", port_a, port_b, &id, &existing_attrs)))
		return 0;

	if (1 == found)
	{
		zbx_jv_t	*before = existing_attrs;

		attrs = zbx_jv_clone(before);
		if (0 == strcmp(zbx_jv_get_str(attrs, "discovered_via", "manual"), "manual") && 0 == keep_manual)
		{
			zbx_jv_set(attrs, "discovered_via", zbx_jv_str(source));
			zbx_jv_del(attrs, "accepted_at");
			zbx_jv_del(attrs, "accepted_by");
			zbx_jv_del(attrs, "shadow_ack");
		}
		zbx_jv_set(attrs, side, zbx_jv_int(tl_max(zbx_jv_get_int(attrs, side, 0), seen_at)));
		zbx_jv_set(attrs, "last_seen", zbx_jv_int(tl_max(zbx_jv_get_int(attrs, "last_seen_src", 0),
				zbx_jv_get_int(attrs, "last_seen_dst", 0))));
		zbx_jv_set(attrs, "last_seen_port", zbx_jv_int(tl_max(zbx_jv_get_int(attrs, "last_seen_port", 0),
				seen_at)));
		if (0 == zbx_jv_equal(attrs, before) && SUCCEED != tl_set_attrs(t, id, attrs))
			id = 0;
		zbx_jv_free(before);
		zbx_jv_free(attrs);
		return id;
	}

	attrs = zbx_jv_obj();
	zbx_jv_set(attrs, "discovered_via", zbx_jv_str(source));
	zbx_jv_set(attrs, side, zbx_jv_int(seen_at));
	zbx_jv_set(attrs, "last_seen", zbx_jv_int(seen_at));
	zbx_jv_set(attrs, "last_seen_port", zbx_jv_int(seen_at));
	id = tl_insert_edge(t, "physical_link", port_a, port_b, attrs);
	zbx_jv_free(attrs);
	if (0 != id)
		zbx_jv_inc(t->summary, "links_created", 1);
	return id;
}

/* PHP IngestLinks::deviceLink. Returns the edge id, 0 on failure. */
static zbx_uint64_t	tl_device_link(tl_t *t, zbx_uint64_t port_id, zbx_uint64_t device_id, const char *source,
		const char *reason, const zbx_jv_t *hint, zbx_int64_t seen_at, int keep_manual)
{
	zbx_jv_t	*existing_attrs = NULL, *attrs;
	zbx_uint64_t	id = 0;
	int		found, has_hint = NULL != hint && 0 < zbx_jv_len(hint);
	char		*error = NULL;

	if (0 > (found = tl_edge_by_ends(t, "device_link", port_id, device_id, &id, &existing_attrs)))
		return 0;

	if (1 == found)
	{
		zbx_jv_t	*before = existing_attrs;
		int		manual;

		attrs = zbx_jv_clone(before);
		manual = 0 == strcmp(zbx_jv_get_str(attrs, "discovered_via", "manual"), "manual");
		if (0 == manual || 0 == keep_manual)
		{
			if (0 != manual)
			{
				zbx_jv_set(attrs, "discovered_via", zbx_jv_str(source));
				zbx_jv_del(attrs, "accepted_at");
				zbx_jv_del(attrs, "accepted_by");
				zbx_jv_del(attrs, "shadow_ack");
			}
			zbx_jv_set(attrs, "far_port_reason", zbx_jv_str(reason));
			if (0 != has_hint)
				zbx_jv_set(attrs, "far_port_hint", zbx_jv_clone(hint));
		}
		zbx_jv_set(attrs, "last_seen_src", zbx_jv_int(tl_max(zbx_jv_get_int(attrs, "last_seen_src", 0),
				seen_at)));
		zbx_jv_set(attrs, "last_seen", zbx_jv_int(tl_max(zbx_jv_get_int(attrs, "last_seen_src", 0),
				zbx_jv_get_int(attrs, "last_seen_dst", 0))));
		if (0 == zbx_jv_equal(attrs, before))
		{
			if (SUCCEED != zbx_topology_store_validate_edge(t->run, "device_link", port_id, device_id,
					attrs, &error))
			{
				zabbix_log(LOG_LEVEL_WARNING, "topology: %s", ZBX_NULL2STR(error));
				zbx_free(error);
				id = 0;
			}
			else if (SUCCEED != tl_set_attrs(t, id, attrs))
				id = 0;
		}
		zbx_jv_free(before);
		zbx_jv_free(attrs);
		return id;
	}

	attrs = zbx_jv_obj();
	zbx_jv_set(attrs, "discovered_via", zbx_jv_str(source));
	zbx_jv_set(attrs, "far_port_reason", zbx_jv_str(reason));
	zbx_jv_set(attrs, "last_seen_src", zbx_jv_int(seen_at));
	zbx_jv_set(attrs, "last_seen", zbx_jv_int(seen_at));
	if (0 != has_hint)
		zbx_jv_set(attrs, "far_port_hint", zbx_jv_clone(hint));
	if (SUCCEED != zbx_topology_store_validate_edge(t->run, "device_link", port_id, device_id, attrs, &error))
	{
		zabbix_log(LOG_LEVEL_WARNING, "topology: %s", ZBX_NULL2STR(error));
		zbx_free(error);
		zbx_jv_free(attrs);
		return 0;
	}
	id = tl_insert_edge(t, "device_link", port_id, device_id, attrs);
	zbx_jv_free(attrs);
	if (0 != id)
		zbx_jv_inc(t->summary, "links_created", 1);
	return id;
}

/* PHP IngestLinks::linkReporterSelf */
int	zbx_topology_links_link_reporter_self(zbx_topology_run_t *run, zbx_uint64_t device_id, zbx_uint64_t hostid,
		const char *host_label)
{
	zbx_uint64_t	host_node_id;
	zbx_db_result_t	result;
	int		represented;

	if (0 == (host_node_id = zbx_topology_store_find_or_create_host_node(run, hostid)))
		return FAIL;

	/* PHP prints "OK" only when promote() returned true; the C store does not tell "promoted" from "already", so
	   the state is read back and logged (the log text is the only difference) */
	if (-1 == zbx_topology_store_promote(run, device_id, host_node_id, "reporter_self"))
		return FAIL;

	if (NULL == (result = zbx_dbconn_select(run->db, "select 1 from topo_nodes where id=" ZBX_FS_UI64
			" and type='device' and represented_by_node_id=" ZBX_FS_UI64, device_id, host_node_id)))
		return FAIL;
	represented = NULL != zbx_db_fetch(result);
	zbx_db_free_result(result);

	if (0 != represented)
	{
		zabbix_log(LOG_LEVEL_DEBUG, "OK: reporter '%s' device #" ZBX_FS_UI64 " represented_by its own host"
				" node #" ZBX_FS_UI64 " (matched_by: reporter_self)", ZBX_NULL2STR(host_label),
				device_id, host_node_id);
	}
	else
	{
		zabbix_log(LOG_LEVEL_INFORMATION, "CONFLICT: reporter '%s' device #" ZBX_FS_UI64 " or its host node #"
				ZBX_FS_UI64 " already has a represented_by link to something else - leaving it in"
				" place (1:1 constraint)", ZBX_NULL2STR(host_label), device_id, host_node_id);
	}
	return SUCCEED;
}

/* ------------------------------------------------------------------------------------------------------------------ */
/* resolveLinks helpers                                                                                               */
/* ------------------------------------------------------------------------------------------------------------------ */

static char	*tl_pair_key(zbx_uint64_t x, zbx_uint64_t y)
{
	return zbx_dsprintf(NULL, ZBX_FS_UI64 "-" ZBX_FS_UI64, x < y ? x : y, x < y ? y : x);
}

static char	*tl_dev_key(zbx_uint64_t port, zbx_uint64_t device)
{
	return zbx_dsprintf(NULL, ZBX_FS_UI64 ">d" ZBX_FS_UI64, port, device);
}

/* $candidate_entity: the key (allocated, NULL = no entity) and the ports occupied */
static void	tl_cand_entity(tl_cand_t *c)
{
	zbx_free(c->ekey);
	c->n_occ = 0;
	if (0 != c->device_level)
	{
		c->ekey = tl_dev_key(c->local_port_id, c->remote_device_id);
		c->occ[0] = c->local_port_id;
		c->n_occ = 1;
		return;
	}
	if (0 == c->remote_port_id || c->remote_port_id == c->local_port_id)
		return;
	c->ekey = tl_pair_key(c->local_port_id, c->remote_port_id);
	c->occ[0] = c->local_port_id;
	c->occ[1] = c->remote_port_id;
	c->n_occ = 2;
}

static tl_link_t	*tl_link_get(tl_t *t, zbx_uint64_t id)
{
	pent_t	*e = pmap_get(&t->link_of, id);

	return NULL == e ? NULL : (tl_link_t *)e->p;
}

/* $register_link */
static int	tl_register_link(tl_t *t, zbx_uint64_t id, const char *type, zbx_uint64_t a, zbx_uint64_t b,
		const char *attrs_text)
{
	zbx_jv_t	*attrs = zbx_jv_parse_obj(attrs_text), *ack, *sup;
	tl_link_t	*l = (tl_link_t *)zbx_calloc(NULL, 1, sizeof(tl_link_t));
	pent_t		*e;

	l->id = id;
	l->device_level = 0 == strcmp(type, "device_link");
	l->a = a;
	l->b = b;
	l->key = l->device_level ? tl_dev_key(a, b) : tl_pair_key(a, b);
	l->occ[0] = a;
	l->occ[1] = b;
	l->n_occ = l->device_level ? 1 : 2;
	l->manual = 0 == strcmp(zbx_jv_get_str(attrs, "discovered_via", "manual"), "manual");
	l->seen = zbx_jv_get_int(attrs, "last_seen", 0);
	ack = zbx_jv_get(attrs, "shadow_ack");
	l->acknowledged = NULL != ack && (ZBX_JV_ARR == zbx_jv_type(ack) || ZBX_JV_OBJ == zbx_jv_type(ack) ?
			0 < zbx_jv_len(ack) : 0 != zbx_jv_as_bool(ack, 0));
	sup = zbx_jv_get(attrs, "superseded_at");
	if (0 == zbx_jv_is_null(sup))
	{
		l->has_sup = 1;
		l->sup = zbx_jv_as_int(sup, 0);
	}
	zbx_jv_free(attrs);

	zbx_vector_ptr_append(&t->links, l);
	e = pmap_put(&t->link_of, id, NULL);
	e->p = l;
	for (int i = 0; i < l->n_occ; i++)
		zbx_vector_uint64_append(pmap_vec(&t->by_port, l->occ[i]), id);
	smap_put(&t->link_by_key, l->key, NULL)->i = (zbx_int64_t)id;
	return SUCCEED;
}

/* $far_device_from: the Device at the far end of a link read from `port` (0 = PHP null) */
static zbx_uint64_t	tl_far_device_from(tl_t *t, const tl_link_t *l, zbx_uint64_t port)
{
	if (0 != l->device_level)
		return l->a == port ? l->b : 0;
	return tl_device_of(t, l->a == port ? l->b : l->a);
}

/* $refinable */
static int	tl_refinable(tl_t *t, zbx_uint64_t claim_dev, zbx_uint64_t claim_a, zbx_uint64_t claim_b,
		const tl_link_t *l)
{
	if (0 != claim_dev || 0 == l->device_level || 0 != l->acknowledged)
		return 0;
	return (l->a == claim_a && l->b == tl_device_of(t, claim_b)) ||
			(l->a == claim_b && l->b == tl_device_of(t, claim_a));
}

static void	tl_res_set(tl_t *t, int i, const char *outcome, zbx_uint64_t edge_id)
{
	t->res[i].outcome = outcome;
	t->res[i].edge_id = edge_id;
	t->res[i].lower = 0;
	t->res[i].set = 1;
}

static int	tl_port_name(tl_t *t, zbx_uint64_t id, char **name)
{
	zbx_jv_t	*attrs = zbx_topology_store_node_attrs(t->run, id);

	*name = zbx_strdup(NULL, zbx_jv_get_str(attrs, "name", ""));
	zbx_jv_free(attrs);
	return SUCCEED;
}

/* "$by_port[...]" removal as array_values(array_diff()) */
static void	tl_by_port_remove(tl_t *t, zbx_uint64_t port, zbx_uint64_t id)
{
	zbx_vector_uint64_t	*v = pmap_vec_get(&t->by_port, port);
	int			i;

	if (NULL == v)
		return;
	while (FAIL != (i = zbx_vector_uint64_search(v, id, ZBX_DEFAULT_UINT64_COMPARE_FUNC)))
		zbx_vector_uint64_remove(v, i);
}

/* ------------------------------------------------------------------------------------------------------------------ */
/* refine: topology-1-model.md "Refinement: device-level -> port-level"                                               */
/* ------------------------------------------------------------------------------------------------------------------ */

static int	tl_refine(tl_t *t, const tl_claim_t *claim)
{
	tl_link_t	*forward = NULL, *reverse = NULL, *converted, *absorbed, *gone[2];
	zbx_uint64_t	existing_id = 0, src_port, other_port, new_src, new_dst, ports[2];
	zbx_jv_t	*attrs = NULL, *nw = NULL, *into = NULL, *tmp;
	zbx_int64_t	side_of_local, other_side, side_new_src, side_new_dst;
	sent_t		*lk;
	int		ret = FAIL;

	ports[0] = claim->a;
	ports[1] = claim->b;
	for (int p = 0; p < 2; p++)
	{
		zbx_vector_uint64_t	*v = pmap_vec_get(&t->by_port, ports[p]);

		for (int k = 0; NULL != v && k < v->values_num; k++)
		{
			tl_link_t	*l = tl_link_get(t, v->values[k]);

			if (NULL == l || 0 != l->has_sup || 0 == tl_refinable(t, claim->dev, claim->a, claim->b, l))
				continue;
			if (l->a == claim->a)
			{
				if (NULL == forward)
					forward = l;
			}
			else if (NULL == reverse)
				reverse = l;
		}
	}
	if (NULL == (converted = NULL != forward ? forward : reverse))
		return SUCCEED;
	absorbed = NULL != forward ? reverse : NULL;

	if (NULL != (lk = smap_get(&t->link_by_key, claim->key)))
		existing_id = (zbx_uint64_t)lk->i;

	attrs = tl_edge_attrs(t, converted->id);
	side_of_local = zbx_jv_get_int(attrs, "last_seen_src", 0);
	other_side = zbx_jv_get_int(attrs, "last_seen_dst", 0);
	if (NULL != absorbed)
	{
		tmp = tl_edge_attrs(t, absorbed->id);
		other_side = tl_max(other_side, zbx_jv_get_int(tmp, "last_seen_src", 0));
		zbx_jv_free(tmp);
	}
	src_port = converted->a;
	other_port = src_port == claim->a ? claim->b : claim->a;
	new_src = src_port < other_port ? src_port : other_port;
	new_dst = src_port < other_port ? other_port : src_port;

	nw = zbx_jv_obj();
	zbx_jv_set(nw, "discovered_via", zbx_jv_str(0 != converted->manual ?
			t->cands[claim->indexes.values[0]].source : zbx_jv_get_str(attrs, "discovered_via", "lldp")));
	side_new_src = new_src == src_port ? side_of_local : other_side;
	side_new_dst = new_dst == src_port ? side_of_local : other_side;
	if (0 < side_new_src)
		zbx_jv_set(nw, "last_seen_src", zbx_jv_int(side_new_src));
	if (0 < side_new_dst)
		zbx_jv_set(nw, "last_seen_dst", zbx_jv_int(side_new_dst));
	zbx_jv_set(nw, "last_seen", zbx_jv_int(tl_max(tl_max(side_new_src, side_new_dst),
			zbx_jv_get_int(attrs, "last_seen", 0))));
	zbx_topology_replacement_carry(attrs, nw);	/* superseded_at and its cause (2.159) */

	if (0 != existing_id)
	{
		const char	*fields[2] = {"last_seen_src", "last_seen_dst"};

		into = tl_edge_attrs(t, existing_id);
		for (int f = 0; f < 2; f++)
		{
			if (NULL != zbx_jv_get(nw, fields[f]) && 0 == zbx_jv_is_null(zbx_jv_get(nw, fields[f])))
			{
				zbx_jv_set(into, fields[f], zbx_jv_int(tl_max(zbx_jv_get_int(into, fields[f], 0),
						zbx_jv_get_int(nw, fields[f], 0))));
			}
		}
		zbx_jv_set(into, "last_seen", zbx_jv_int(tl_max(zbx_jv_get_int(into, "last_seen_src", 0),
				zbx_jv_get_int(into, "last_seen_dst", 0))));
		if (SUCCEED != tl_set_attrs(t, existing_id, into) || SUCCEED != tl_delete_edge(t, converted->id))
			goto out;
	}
	else
	{
		char	*error = NULL, *json, *esc;
		int	r;

		if (SUCCEED != zbx_topology_store_validate_edge(t->run, "physical_link", new_src, new_dst, NULL, &error))
		{
			zabbix_log(LOG_LEVEL_WARNING, "topology: %s", ZBX_NULL2STR(error));
			zbx_free(error);
			goto out;
		}
		json = zbx_jv_dump(nw);
		esc = zbx_dbconn_dyn_escape_string(t->db, json);
		r = zbx_dbconn_execute(t->db, "update topo_edges set type='physical_link',src_id=" ZBX_FS_UI64
				",dst_id=" ZBX_FS_UI64 ",attrs='%s' where id=" ZBX_FS_UI64, new_src, new_dst, esc,
				converted->id);
		zbx_free(esc);
		zbx_free(json);
		if (ZBX_DB_OK > r)
			goto out;
	}
	if (NULL != absorbed && SUCCEED != tl_delete_edge(t, absorbed->id))
		goto out;

	/* keep the in-memory picture in step: the converted / absorbed device_links are gone as such */
	gone[0] = converted;
	gone[1] = absorbed;
	for (int g = 0; g < 2; g++)
	{
		if (NULL == gone[g])
			continue;
		smap_del(&t->link_by_key, gone[g]->key);
		for (int k = 0; k < gone[g]->n_occ; k++)
			tl_by_port_remove(t, gone[g]->occ[k], gone[g]->id);
		gone[g]->deleted = 1;
		/* PHP unset($links[id]): the link_of lookup goes too */
		{
			pent_t	*e = pmap_get(&t->link_of, gone[g]->id);

			if (NULL != e)
				zbx_hashset_remove_direct(&t->link_of.set, e);
		}
	}
	if (0 == existing_id)
	{
		tl_link_t	*l = (tl_link_t *)zbx_calloc(NULL, 1, sizeof(tl_link_t));
		pent_t		*e;

		l->id = converted->id;
		l->device_level = 0;
		l->a = new_src;
		l->b = new_dst;
		l->key = zbx_strdup(NULL, claim->key);
		l->n_occ = 2;
		l->occ[0] = new_src;
		l->occ[1] = new_dst;
		l->manual = 0;
		l->seen = zbx_jv_get_int(nw, "last_seen", 0);
		l->acknowledged = 0;
		if (zbx_jv_has(nw, "superseded_at") && 0 == zbx_jv_is_null(zbx_jv_get(nw, "superseded_at")))
		{
			l->has_sup = 1;
			l->sup = zbx_jv_get_int(nw, "superseded_at", 0);
		}
		zbx_vector_ptr_append(&t->links, l);
		e = pmap_put(&t->link_of, l->id, NULL);
		e->p = l;
		zbx_vector_uint64_append(pmap_vec(&t->by_port, new_src), l->id);
		zbx_vector_uint64_append(pmap_vec(&t->by_port, new_dst), l->id);
		smap_put(&t->link_by_key, claim->key, NULL)->i = (zbx_int64_t)l->id;
	}
	zbx_jv_inc(t->summary, "links_refined", 1);
	ret = SUCCEED;
out:
	zbx_jv_free(attrs);
	zbx_jv_free(nw);
	zbx_jv_free(into);
	return ret;
}

/* in a phase of tl_resolve_*: the heartbeat of the run; a stop ends the phases with the status SUCCEED, a failed step with FAIL */
#define TL_TICK()								\
	do									\
	{									\
		if (1 != zbx_topology_run_tick(ctx->run))			\
		{								\
			ctx->ret = SUCCEED;					\
			return 0;						\
		}								\
		if (0 != ctx->t.failed)						\
			return 0;						\
	}									\
	while (0)

/* CTopologyReplacement (2.159): the cause that a supersede writes next to superseded_at, and that a revival clears with it */
static const char	*tl_repl_fields[] = {"superseded_by", "superseded_run", "superseded_reporter", "superseded_user", NULL};

/* CTopologyReplacement::carry */
void	zbx_topology_replacement_carry(const zbx_jv_t *from, zbx_jv_t *to)
{
	if (zbx_jv_has(from, "superseded_at"))
		zbx_jv_set(to, "superseded_at", zbx_jv_clone(zbx_jv_get(from, "superseded_at")));
	for (int i = 0; NULL != tl_repl_fields[i]; i++)
	{
		if (zbx_jv_has(from, tl_repl_fields[i]))
			zbx_jv_set(to, tl_repl_fields[i], zbx_jv_clone(zbx_jv_get(from, tl_repl_fields[i])));
	}
}

static int	tl_is_lldp_or_cdp(const char *source)
{
	return 0 == strcmp(source, "lldp") || 0 == strcmp(source, "cdp");
}

static void	tl_pair_free(void *p)
{
	tl_pair_t	*pr = (tl_pair_t *)p;

	zbx_vector_uint64_destroy(&pr->lldp_idx);
	zbx_vector_uint64_destroy(&pr->cdp_idx);
	zbx_free(pr);
}

/* the state of one resolve run that the phases share (it was the locals of one function) */
typedef struct
{
	zbx_topology_run_t		*run;
	const zbx_vector_uint64_t	*frozen_edges;
	tl_t				t;
	int				ret, n;
	zbx_jv_t			*empty_attrs;
	zbx_db_result_t			result;
	zbx_db_row_t			row;
	smap_t				by_pair;
	zbx_vector_ptr_t		ordered;
	pmap_t				touched;
}
tl_resolve_t;

/* 0. classify candidates (far port) */
static int	tl_resolve_classify(tl_resolve_t *ctx)
{
	zbx_topology_run_t	*run = ctx->run;

	/* 0. classify candidates (far port) */
	if (SUCCEED != zbx_topology_farport_classify_candidates(run, run->link_candidates))
		return 0;

	/* the candidates as C structs (the tree of run->link_candidates stays as it is) */
	ctx->n = NULL == run->link_candidates ? 0 : zbx_jv_len(run->link_candidates);
	ctx->t.cands = (tl_cand_t *)zbx_calloc(NULL, (size_t)(0 < ctx->n ? ctx->n : 1), sizeof(tl_cand_t));
	ctx->t.res = (tl_res_t *)zbx_calloc(NULL, (size_t)(0 < ctx->n ? ctx->n : 1), sizeof(tl_res_t));
	ctx->t.cands_num = ctx->n;
	for (int i = 0; i < ctx->n; i++)
	{
		zbx_jv_t	*jv = zbx_jv_val_at(run->link_candidates, i);
		tl_cand_t	*c = &ctx->t.cands[i];
		const zbx_jv_t	*hint;

		c->jv = jv;
		c->itemid = (zbx_uint64_t)zbx_jv_get_int(jv, "itemid", 0);
		c->hostid = (zbx_uint64_t)zbx_jv_get_int(jv, "hostid", 0);
		c->clock = zbx_jv_get_int(jv, "clock", 0);
		c->source = zbx_jv_get_str(jv, "source", "");
		c->local_port_ref = zbx_jv_get_str(jv, "local_port_ref", "");
		c->row_id = (zbx_uint64_t)zbx_jv_get_int(jv, "row_id", 0);
		c->claim_row_id = (zbx_uint64_t)zbx_jv_get_int(jv, "claim_row_id", 0);
		c->local_port_id = (zbx_uint64_t)zbx_jv_get_int(jv, "local_port_id", 0);
		c->remote_device_id = (zbx_uint64_t)zbx_jv_get_int(jv, "remote_device_id", 0);
		c->remote_key = zbx_jv_get_str(jv, "remote_key", "");
		c->remote_attrs = zbx_jv_get(jv, "remote_attrs");
		if (NULL == c->remote_attrs || ZBX_JV_OBJ != zbx_jv_type(c->remote_attrs))
			c->remote_attrs = ctx->empty_attrs;
		c->pre_outcome = zbx_jv_get_str(jv, "pre_outcome", NULL);
		c->device_level = 0 == strcmp(zbx_jv_get_str(jv, "level", "port"), "device");
		c->far_port_reason = zbx_jv_get_str(jv, "far_port_reason", NULL);
		hint = zbx_jv_get(jv, "far_port_hint");
		c->hint = NULL != hint && 0 < zbx_jv_len(hint) ? hint : NULL;
		c->remote_port_id = (zbx_uint64_t)zbx_jv_get_int(jv, "remote_port_id", 0);
		c->unresolved_reason = zbx_jv_get_str(jv, "unresolved_reason", NULL);
	}


	return 1;
}

/* 1. existing links of both types, by port */
static int	tl_resolve_existing(tl_resolve_t *ctx)
{
	zbx_topology_run_t	*run = ctx->run;
	const zbx_vector_uint64_t	*frozen_edges = ctx->frozen_edges;

	/* 1. existing links of both types, by port */
	if (NULL == (ctx->result = zbx_dbconn_select(ctx->t.db, "select id,type,src_id,dst_id,attrs from topo_edges"
			" where type in ('physical_link','device_link') order by id")))
		return 0;
	while (NULL != (ctx->row = zbx_db_fetch(ctx->result)))
	{
		zbx_uint64_t	id, a, b;

		ZBX_STR2UINT64(id, ctx->row[0]);
		ZBX_STR2UINT64(a, ctx->row[2]);
		ZBX_STR2UINT64(b, ctx->row[3]);
		if (1 != zbx_topology_run_tick(run))
		{
			zbx_db_free_result(ctx->result);
			ctx->ret = SUCCEED;
			return 0;
		}
		(void)tl_register_link(&ctx->t, id, ctx->row[1], a, b, ctx->row[4]);
	}
	zbx_db_free_result(ctx->result);

	if (NULL != frozen_edges)
	{
		for (int i = 0; i < frozen_edges->values_num; i++)
		{
			tl_link_t	*l = tl_link_get(&ctx->t, frozen_edges->values[i]);

			if (NULL != l)
				smap_put(&ctx->t.frozen, l->key, NULL);
		}
	}


	return 1;
}

/* 2a. 2.104: the LLDP and the CDP rows of one local port name different remote ports of the same far Device */
static int	tl_resolve_snapshots(tl_resolve_t *ctx)
{
	/* 2a. 2.104: the LLDP and the CDP rows of one local port name different remote ports of the same far Device */
	for (int i = 0; i < ctx->n; i++)
	{
		tl_cand_t	*c = &ctx->t.cands[i];
		zbx_uint64_t	far_device;
		char		*pk;
		sent_t		*e;
		int		created;
		tl_pair_t	*pr;
		int		lldp;

		if (NULL != c->pre_outcome || 0 != c->device_level || 0 == c->local_port_id || 0 == c->remote_port_id ||
				0 == tl_is_lldp_or_cdp(c->source) || 0 == (far_device = tl_device_of(&ctx->t, c->remote_port_id)))
			continue;
		pk = zbx_dsprintf(NULL, ZBX_FS_UI64 "|" ZBX_FS_UI64, c->local_port_id, far_device);
		e = smap_put(&ctx->by_pair, pk, &created);
		zbx_free(pk);
		if (1 == created)
		{
			pr = (tl_pair_t *)zbx_calloc(NULL, 1, sizeof(tl_pair_t));
			pr->local = c->local_port_id;
			pr->far = far_device;
			zbx_vector_uint64_create(&pr->lldp_idx);
			zbx_vector_uint64_create(&pr->cdp_idx);
			e->p = pr;
		}
		pr = (tl_pair_t *)e->p;
		lldp = 0 == strcmp(c->source, "lldp");
		if (0 != lldp)
		{
			if (0 == pr->lldp_idx.values_num)
				pr->lldp_port = c->remote_port_id;
			else if (pr->lldp_port != c->remote_port_id)
				pr->lldp_multi = 1;
			zbx_vector_uint64_append(&pr->lldp_idx, (zbx_uint64_t)i);
		}
		else
		{
			if (0 == pr->cdp_idx.values_num)
				pr->cdp_port = c->remote_port_id;
			else if (pr->cdp_port != c->remote_port_id)
				pr->cdp_multi = 1;
			zbx_vector_uint64_append(&pr->cdp_idx, (zbx_uint64_t)i);
		}
	}
	zbx_vector_ptr_clear(&ctx->ordered);
	smap_ordered(&ctx->by_pair, &ctx->ordered);
	for (int p = 0; p < ctx->ordered.values_num; p++)
	{
		tl_pair_t	*pr = (tl_pair_t *)((sent_t *)ctx->ordered.values[p])->p;
		zbx_jv_t	*hint;
		char		*lldp_name = NULL, *cdp_name = NULL;

		if (0 == pr->lldp_idx.values_num || 0 == pr->cdp_idx.values_num || 0 != pr->lldp_multi ||
				0 != pr->cdp_multi || pr->lldp_port == pr->cdp_port)
			continue;

		if (SUCCEED != tl_port_name(&ctx->t, pr->lldp_port, &lldp_name) ||
				SUCCEED != tl_port_name(&ctx->t, pr->cdp_port, &cdp_name))
		{
			zbx_free(lldp_name);
			zbx_free(cdp_name);
			return 0;
		}
		hint = zbx_jv_obj();
		zbx_jv_set(hint, "lldp", zbx_jv_str(lldp_name));
		zbx_jv_set(hint, "cdp", zbx_jv_str(cdp_name));
		zbx_free(lldp_name);
		zbx_free(cdp_name);
		zbx_vector_ptr_append(&ctx->t.hints, hint);

		for (int side = 0; side < 2; side++)
		{
			const zbx_vector_uint64_t	*idx = 0 == side ? &pr->lldp_idx : &pr->cdp_idx;

			for (int k = 0; k < idx->values_num; k++)
			{
				tl_cand_t	*c = &ctx->t.cands[idx->values[k]];

				c->device_level = 1;
				c->remote_device_id = pr->far;
				c->remote_port_id = 0;
				c->far_port_reason = "lldp_cdp_ports_differ";
				c->hint = hint;
			}
		}
		zbx_jv_inc(ctx->t.summary, "links_ports_differ", 1);
	}

	/* the entities of the final candidates */
	for (int i = 0; i < ctx->n; i++)
		tl_cand_entity(&ctx->t.cands[i]);

	return 1;
}

/* ------------------------------------------------------------------------------------------------------------------ */
/* D235 (trial): the links that are not manual are made from the neighbor rows in each run; the stored links decide    */
/* nothing                                                                                                            */
/* ------------------------------------------------------------------------------------------------------------------ */

typedef struct
{
	zbx_uint64_t	row_id;
	zbx_uint64_t	hostid;
	zbx_uint64_t	port;
	zbx_uint64_t	dev;
	zbx_uint64_t	rport;		/* 0 = the row names no far Port */
	const char	*source;
	const char	*reason;	/* why there is no far Port */
	const zbx_jv_t	*hint;
	zbx_int64_t	clock;
	zbx_int64_t	appeared;	/* first_seen of the row: a poll does not change it */
	int		cand;		/* -1 for a row that is only in the stored results */
	int		limit;		/* a row over the port limit: a neighbor without a Device */
	const char	*outcome;
	zbx_uint64_t	edge_id;
	zbx_uint64_t	blocker;	/* conflict: the Port whose link holds */
	int		lower;
	int		link;		/* index of its wanted link, -1 */
}
tlr_row_t;

typedef struct
{
	zbx_uint64_t		port;
	zbx_uint64_t		dev;
	zbx_uint64_t		rport;
	int			junction;
	zbx_vector_ptr_t	rows;
	zbx_int64_t		appeared;	/* of the row that appeared last among those that name rport */
	int			overruled;	/* the far end named this Port later; its own row names another one */
}
tlr_port_t;

typedef struct
{
	char			*key;
	int			device_level;
	int			faded;
	zbx_uint64_t		a;
	zbx_uint64_t		b;
	zbx_uint64_t		edge_id;
	zbx_vector_ptr_t	rows;
}
tlr_link_t;

typedef struct
{
	zbx_vector_ptr_t	rows;		/* all rows, owned */
	zbx_vector_ptr_t	links;		/* tlr_link_t *, owned */
	smap_t			link_of_key;	/* key => i = index + 1 */
	pmap_t			link_of_port;	/* port => i = index + 1 */
	pmap_t			taken;		/* ports with a current row or a link: closed for gone rows */
	zbx_vector_ptr_t	gone;		/* the rows that are only stored results */
	zbx_vector_ptr_t	jvs;		/* owned texts of the stored rows */
}
tlr_t;

static void	tlr_port_free(void *p)
{
	tlr_port_t	*ps = (tlr_port_t *)p;

	zbx_vector_ptr_destroy(&ps->rows);
	zbx_free(ps);
}

static int	tlr_link_cmp(const void *a, const void *b)
{
	return strcmp((*(const tlr_link_t * const *)a)->key, (*(const tlr_link_t * const *)b)->key);
}

static void	tlr_set(tlr_row_t *r, const char *outcome, zbx_uint64_t edge_id)
{
	r->outcome = outcome;
	r->edge_id = edge_id;
}

/* the manual link on a Port, the one with the smallest id */
static tl_link_t	*tlr_manual(tl_t *t, zbx_uint64_t port)
{
	zbx_vector_uint64_t	*bp = 0 == port ? NULL : pmap_vec_get(&t->by_port, port);
	tl_link_t		*found = NULL;

	for (int k = 0; NULL != bp && k < bp->values_num; k++)
	{
		tl_link_t	*l = tl_link_get(t, bp->values[k]);

		if (NULL != l && 0 != l->manual && (NULL == found || l->id < found->id))
			found = l;
	}
	return found;
}

/* a link of a reporter that the run leaves out stays as it is and holds its Ports */
static tl_link_t	*tlr_frozen(tl_t *t, zbx_uint64_t port)
{
	zbx_vector_uint64_t	*bp = 0 == port ? NULL : pmap_vec_get(&t->by_port, port);

	for (int k = 0; NULL != bp && k < bp->values_num; k++)
	{
		tl_link_t	*l = tl_link_get(t, bp->values[k]);

		if (NULL != l && 0 == l->manual && NULL != smap_get(&t->frozen, l->key))
			return l;
	}
	return NULL;
}

static char	*tlr_row_key(const tlr_row_t *r)
{
	return 0 != r->rport ? tl_pair_key(r->port, r->rport) : tl_dev_key(r->port, r->dev);
}

/* the wanted link of a row */
static void	tlr_want(tlr_t *rs, tlr_row_t *r, zbx_uint64_t rport, int faded)
{
	char		*key = 0 != rport ? tl_pair_key(r->port, rport) : tl_dev_key(r->port, r->dev);
	int		created;
	sent_t		*e = smap_put(&rs->link_of_key, key, &created);
	tlr_link_t	*l;

	if (1 == created)
	{
		l = (tlr_link_t *)zbx_calloc(NULL, 1, sizeof(tlr_link_t));
		l->key = zbx_strdup(NULL, key);
		l->device_level = 0 == rport;
		l->faded = faded;
		l->a = 0 == rport || r->port < rport ? r->port : rport;
		l->b = 0 == rport ? r->dev : (r->port < rport ? rport : r->port);
		zbx_vector_ptr_create(&l->rows);
		zbx_vector_ptr_append(&rs->links, l);
		e->i = rs->links.values_num;
	}
	l = (tlr_link_t *)rs->links.values[e->i - 1];
	zbx_vector_ptr_append(&l->rows, r);
	r->link = (int)e->i - 1;
	pmap_put(&rs->link_of_port, r->port, NULL)->i = e->i;
	pmap_put(&rs->taken, r->port, NULL);
	if (0 != rport)
	{
		pmap_put(&rs->link_of_port, rport, NULL)->i = e->i;
		pmap_put(&rs->taken, rport, NULL);
	}
	zbx_free(key);
}

static void	tlr_newest(pmap_t *m, zbx_uint64_t key, zbx_int64_t clock)
{
	int	created;
	pent_t	*e = pmap_put(m, key, &created);

	if (1 == created || e->i < clock)
		e->i = clock;
}

/* rules 1 to 3 of D235 over one set of rows: the current ones, or the gone ones */
static int	tlr_resolve(tl_resolve_t *ctx, tlr_t *rs, const zbx_vector_ptr_t *rows, int gone)
{
	pmap_t			ports, claimants, newest_local, newest_far;
	zbx_vector_uint64_t	ids, devices;
	pent_t			*e;
	int			ret = 0;

	pmap_create(&ports, tlr_port_free);
	pmap_create(&claimants, NULL);
	pmap_create(&newest_local, NULL);
	pmap_create(&newest_far, NULL);
	zbx_vector_uint64_create(&ids);
	zbx_vector_uint64_create(&devices);

	/* of the gone rows of one local Port only those with the newest last_seen count, and likewise of the gone rows   */
	/* that name one remote Port (or, without a far Port, one Device)                                                */
	for (int i = 0; 0 != gone && i < rows->values_num; i++)
	{
		const tlr_row_t	*r = (const tlr_row_t *)rows->values[i];

		if (0 == r->port)
			continue;
		tlr_newest(&newest_local, r->port, r->clock);
		tlr_newest(&newest_far, 0 != r->rport ? r->rport : r->dev, r->clock);
	}

	for (int i = 0; i < rows->values_num; i++)
	{
		tlr_row_t	*r = (tlr_row_t *)rows->values[i];
		tlr_port_t	*ps;
		int		created;

		if (0 == r->port || (0 != gone && NULL != pmap_get(&rs->taken, r->port)))
			continue;
		if (0 != gone && (r->clock != pmap_get(&newest_local, r->port)->i ||
				r->clock != pmap_get(&newest_far, 0 != r->rport ? r->rport : r->dev)->i))
		{
			continue;
		}
		e = pmap_put(&ports, r->port, &created);
		if (1 == created)
		{
			ps = (tlr_port_t *)zbx_calloc(NULL, 1, sizeof(tlr_port_t));
			ps->port = r->port;
			zbx_vector_ptr_create(&ps->rows);
			e->p = ps;
		}
		zbx_vector_ptr_append(&((tlr_port_t *)e->p)->rows, r);
	}
	pmap_keys_sorted(&ports, &ids);

	/* 1. one Port from its rows */
	for (int p = 0; p < ids.values_num; p++)
	{
		tlr_port_t		*ps = (tlr_port_t *)pmap_get(&ports, ids.values[p])->p;
		int			limited = 0;
		zbx_vector_uint64_t	rports;

		TL_TICK();
		zbx_vector_uint64_clear(&devices);
		zbx_vector_uint64_create(&rports);
		for (int i = 0; i < ps->rows.values_num; i++)
		{
			const tlr_row_t	*r = (const tlr_row_t *)ps->rows.values[i];

			if (0 != r->limit)
			{
				limited++;
				continue;
			}
			vec_add_unique(&devices, r->dev);
			if (0 != r->rport && r->rport != r->port)
				vec_add_unique(&rports, r->rport);
		}
		/* two far Ports of one Device from one source (LLDP against CDP is solved before): no choice, as before */
		ps->junction = 2 <= devices.values_num + limited || 2 <= rports.values_num;
		ps->dev = 1 == devices.values_num ? devices.values[0] : 0;
		ps->rport = 1 == rports.values_num ? rports.values[0] : 0;
		zbx_vector_uint64_destroy(&rports);
		for (int i = 0; 0 != ps->rport && i < ps->rows.values_num; i++)
		{
			const tlr_row_t	*r = (const tlr_row_t *)ps->rows.values[i];

			if (r->rport == ps->rport)
				ps->appeared = tl_max(ps->appeared, r->appeared);
		}
		if (0 == ps->junction && 0 != ps->rport)
			pmap_put(&claimants, ps->rport, NULL)->i++;
		if (0 == gone)
			pmap_put(&rs->taken, ps->port, NULL);
	}

	/* Two Ports of two Devices: P names R, and R names the Device of P but another Port Q. The rows alone don't say */
	/* which is right (a cable that was moved, and only one end polled since): the row that appeared last does; if    */
	/* both appeared at once, a Port knows its own neighbor best                                                     */
	for (int p = 0; p < ids.values_num; p++)
	{
		tlr_port_t	*ps = (tlr_port_t *)pmap_get(&ports, ids.values[p])->p, *other;
		pent_t		*oe;

		if (0 != ps->junction || 0 == ps->rport || NULL == (oe = pmap_get(&ports, ps->rport)))
			continue;
		other = (tlr_port_t *)oe->p;
		if (0 == other->junction && 0 != other->rport && other->rport != ps->port && ps->appeared > other->appeared &&
				other->dev == tl_device_of(&ctx->t, ps->port) &&
				ps->dev == tl_device_of(&ctx->t, other->port) && 0 == other->overruled)
		{
			other->overruled = 1;
			pmap_put(&claimants, other->rport, NULL)->i--;
		}
	}

	/* 2 and 3. the two ends: port-level claims first, so that a claim without a far Port can join the link */
	for (int pass = 0; pass < 2; pass++)
	{
		for (int p = 0; p < ids.values_num; p++)
		{
			tlr_port_t	*ps = (tlr_port_t *)pmap_get(&ports, ids.values[p])->p, *other = NULL;
			tl_link_t	*manual, *frozen, *shadow = NULL;
			const char	*outcome = NULL;
			zbx_uint64_t	blocker = 0;

			TL_TICK();
			if (0 == pass && 1 == ps->junction)
			{
				/* a manual link that is one of the neighbors: its rows confirm it (D134) */
				zbx_uint64_t	far_device;

				manual = tlr_manual(&ctx->t, ps->port);
				far_device = NULL == manual ? 0 : tl_far_device_from(&ctx->t, manual, ps->port);
				if (0 == gone)
					zbx_jv_inc(ctx->t.summary, "ports_ambiguous", 1);
				for (int i = 0; i < ps->rows.values_num; i++)
				{
					tlr_row_t	*r = (tlr_row_t *)ps->rows.values[i];

					if (0 != r->limit)
						continue;
					if (0 != gone)
						continue;
					if (0 != far_device && r->dev == far_device)
					{
						char	*key = tlr_row_key(r);

						tlr_set(r, "applied", manual->id);
						if (0 == strcmp(key, manual->key))
							tlr_want(rs, r, r->rport, 0);
						zbx_free(key);
					}
					else
						tlr_set(r, "ambiguous", 0);
				}
				continue;
			}
			if (0 != ps->junction || 0 == ps->dev || (0 == pass) != (0 != ps->rport))
				continue;

			frozen = tlr_frozen(&ctx->t, ps->port);
			if (NULL == frozen)
				frozen = tlr_frozen(&ctx->t, ps->rport);

			/* manual wins */
			for (int s = 0; s < 2; s++)
			{
				zbx_uint64_t		port = 0 == s ? ps->port : ps->rport;
				zbx_vector_uint64_t	*bp = 0 == port ? NULL : pmap_vec_get(&ctx->t.by_port, port);
				char			*key = 0 != ps->rport ? tl_pair_key(ps->port, ps->rport) :
						tl_dev_key(ps->port, ps->dev);

				for (int k = 0; NULL != bp && k < bp->values_num; k++)
				{
					tl_link_t	*l = tl_link_get(&ctx->t, bp->values[k]);

					if (NULL != l && 0 != l->manual && 0 != strcmp(l->key, key) &&
							0 == tl_refinable(&ctx->t, 0 != ps->rport ? 0 : ps->dev, ps->port,
							ps->rport, l) && (NULL == shadow || l->id < shadow->id))
						shadow = l;
				}
				zbx_free(key);
			}

			if (NULL != shadow)
				outcome = "shadowed";
			else if (0 != ps->overruled)
			{
				outcome = "conflict";
				blocker = ps->rport;
			}
			else if (0 != ps->rport)
			{
				pent_t	*oe = pmap_get(&ports, ps->rport);

				other = NULL == oe ? NULL : (tlr_port_t *)oe->p;
				if (0 != gone && NULL != pmap_get(&rs->taken, ps->rport))
					continue;
				if (NULL != other)
				{
					if (0 != other->junction)
						outcome = "ambiguous";
					else if (other->dev != tl_device_of(&ctx->t, ps->port) ||
							(0 != other->rport && other->rport != ps->port &&
							0 == other->overruled))
					{
						outcome = "conflict";
						blocker = ps->rport;
					}
					else if ((0 == other->rport || 0 != other->overruled) &&
							2 <= pmap_get(&claimants, ps->rport)->i)
						outcome = "ambiguous";
				}
				else if (2 <= pmap_get(&claimants, ps->rport)->i)
					outcome = "ambiguous";
			}

			for (int i = 0; i < ps->rows.values_num; i++)
			{
				tlr_row_t	*r = (tlr_row_t *)ps->rows.values[i];
				pent_t		*lp;

				if (0 != r->limit)
					continue;
				if (NULL != outcome)
				{
					tlr_set(r, outcome, NULL != shadow ? shadow->id : 0);
					r->blocker = blocker;
					continue;
				}
				if (NULL != frozen)
				{
					char	*key = tlr_row_key(r);

					tlr_set(r, 0 == strcmp(key, frozen->key) ? "applied" : "conflict", frozen->id);
					zbx_free(key);
					continue;
				}
				tlr_set(r, "applied", 0);
				if (0 != pass && NULL != (lp = pmap_get(&rs->link_of_port, ps->port)))
				{
					tlr_link_t	*l = (tlr_link_t *)rs->links.values[lp->i - 1];

					/* the same cable is known at port level */
					if (0 == l->device_level && tl_device_of(&ctx->t, l->a == ps->port ? l->b : l->a) == ps->dev)
					{
						zbx_vector_ptr_append(&l->rows, r);
						r->link = (int)lp->i - 1;
						r->lower = 1;
						continue;
					}
				}
				tlr_want(rs, r, ps->rport, gone);
			}
		}
	}
	ret = 1;

	pmap_clear(&ports);
	pmap_clear(&claimants);
	pmap_clear(&newest_local);
	pmap_clear(&newest_far);
	zbx_vector_uint64_destroy(&ids);
	zbx_vector_uint64_destroy(&devices);
	return ret;
}

/* the stored results of the rows that the current candidates don't give: rows that are lost, of an old snapshot, or of a rule or host that the run does not read */
static int	tlr_load_gone(tl_resolve_t *ctx, tlr_t *rs, const pmap_t *current)
{
	zbx_topology_run_t	*run = ctx->run;

	if (NULL == (ctx->result = zbx_dbconn_select(ctx->t.db, "select o.row_id,o.local_port_id,o.device_id,o.remote_attrs,"
			"o.far_port_reason,o.last_seen,r.row_json,r.itemid,i.hostid,r.first_seen from topo_link_state o"
			" join topo_lld_row r on r.topo_lld_rowid=o.row_id join items i on i.itemid=r.itemid"
			" where r.disabled=0 and o.local_port_id is not null and o.device_id is not null order by o.row_id")))
		return 0;

	while (NULL != (ctx->row = zbx_db_fetch(ctx->result)))
	{
		tlr_row_t	*r;
		zbx_uint64_t	row_id, rport;
		zbx_jv_t	*attrs, *json;
		const char	*reason;

		ZBX_STR2UINT64(row_id, ctx->row[0]);
		if (NULL != pmap_get((pmap_t *)current, row_id) ||
				(NULL != run->frozen_itemids && zbx_jv_has(run->frozen_itemids, ctx->row[7])))
			continue;
		r = (tlr_row_t *)zbx_calloc(NULL, 1, sizeof(tlr_row_t));
		r->row_id = row_id;
		r->cand = -1;
		r->link = -1;
		ZBX_STR2UINT64(r->port, ctx->row[1]);
		ZBX_STR2UINT64(r->dev, ctx->row[2]);
		ZBX_STR2UINT64(r->hostid, ctx->row[8]);
		r->clock = atoi(ctx->row[5]);
		r->appeared = atoi(ctx->row[9]);
		attrs = zbx_jv_parse_obj(ctx->row[3]);
		json = zbx_jv_parse_obj(ctx->row[6]);
		rport = (zbx_uint64_t)zbx_jv_get_int(attrs, "_rport", 0);
		zbx_jv_free(attrs);
		zbx_vector_ptr_append(&rs->jvs, json);
		r->source = zbx_jv_get_str(json, "source", "lldp");
		if ('\0' == *r->source)
			r->source = "lldp";
		if (0 != rport && tl_device_of(&ctx->t, rport) == r->dev)
			r->rport = rport;
		if (0 == r->rport)
		{
			reason = SUCCEED == zbx_db_is_null(ctx->row[4]) ? "port_not_advertised" : ctx->row[4];
			zbx_vector_ptr_append(&rs->jvs, zbx_jv_str(reason));
			r->reason = zbx_jv_as_str((zbx_jv_t *)rs->jvs.values[rs->jvs.values_num - 1], "port_not_advertised");
		}
		r->outcome = "old_snapshot";
		zbx_vector_ptr_append(&rs->rows, r);
		zbx_vector_ptr_append(&rs->gone, r);
	}
	zbx_db_free_result(ctx->result);
	return 1;
}

/* discovered_via: the first source of the rows of a link, lldp, cdp, then the others by name */
static int	tl_source_rank(const char *source)
{
	return 0 == strcmp(source, "lldp") ? 0 : (0 == strcmp(source, "cdp") ? 1 : 2);
}

static zbx_jv_t	*tlr_attrs(tl_resolve_t *ctx, const tlr_link_t *l)
{
	zbx_jv_t	*attrs = zbx_jv_obj();
	const char	*via = NULL, *reason = NULL;
	const zbx_jv_t	*hint = NULL;
	zbx_int64_t	src = 0, dst = 0, port_seen = 0;

	for (int i = 0; i < l->rows.values_num; i++)
	{
		const tlr_row_t	*r = (const tlr_row_t *)l->rows.values[i];

		if (NULL == via || tl_source_rank(r->source) < tl_source_rank(via) ||
				(tl_source_rank(r->source) == tl_source_rank(via) && 0 > strcmp(r->source, via)))
			via = r->source;
		if (0 != l->device_level || r->port == l->a)
			src = tl_max(src, r->clock);
		else
			dst = tl_max(dst, r->clock);
		if (0 == r->lower)
			port_seen = tl_max(port_seen, r->clock);
		/* LLDP and CDP of one end name different far Ports, the other end names the Port: the link says so */
		else if (NULL != r->hint && 0 != r->reason && 0 == strcmp(r->reason, "lldp_cdp_ports_differ") &&
				NULL == zbx_jv_get(attrs, "ports_differ"))
		{
			zbx_jv_set(attrs, "ports_differ", zbx_jv_clone(r->hint));
		}
		if (0 != l->device_level && NULL == reason)
		{
			reason = r->reason;
			hint = r->hint;
		}
	}
	zbx_jv_set(attrs, "discovered_via", zbx_jv_str(via));
	if (0 != l->device_level)
	{
		/* the far Device's own reporter names the local Device */
		zbx_uint64_t	local = tl_device_of(&ctx->t, l->a);

		for (int i = 0; 0 != local && 0 == l->faded && i < ctx->n; i++)
		{
			const tl_cand_t	*c = &ctx->t.cands[i];

			if (c->remote_device_id == local && 0 != c->local_port_id && tl_device_of(&ctx->t, c->local_port_id) == l->b)
				dst = tl_max(dst, c->clock);
		}
		zbx_jv_set(attrs, "far_port_reason", zbx_jv_str(ZBX_NULL2EMPTY_STR(reason)));
		if (NULL != hint && 0 < zbx_jv_len(hint))
			zbx_jv_set(attrs, "far_port_hint", zbx_jv_clone(hint));
	}
	else
		zbx_jv_set(attrs, "last_seen_port", zbx_jv_int(port_seen));
	if (0 != src)
		zbx_jv_set(attrs, "last_seen_src", zbx_jv_int(src));
	if (0 != dst)
		zbx_jv_set(attrs, "last_seen_dst", zbx_jv_int(dst));
	zbx_jv_set(attrs, "last_seen", zbx_jv_int(tl_max(src, dst)));
	if (0 != l->faded)
		zbx_jv_set(attrs, "faded", zbx_jv_bool(1));
	return attrs;
}

/* the wanted links against the stored ones: equal ends keep their id, new ones are inserted, the others are deleted */
static int	tlr_write(tl_resolve_t *ctx, tlr_t *rs)
{
	zbx_vector_ptr_t	order;
	int			ret = 0;

	zbx_vector_ptr_create(&order);
	zbx_vector_ptr_append_array(&order, rs->links.values, rs->links.values_num);
	zbx_vector_ptr_sort(&order, tlr_link_cmp);

	for (int i = 0; i < ctx->t.links.values_num; i++)
	{
		tl_link_t	*l = (tl_link_t *)ctx->t.links.values[i];

		TL_TICK();
		if (0 != l->manual || NULL != smap_get(&ctx->t.frozen, l->key) || NULL != smap_get(&rs->link_of_key, l->key))
			continue;
		if (SUCCEED != tl_delete_edge(&ctx->t, l->id))
			goto out;
		l->deleted = 1;
		zbx_jv_inc(ctx->t.summary, "links_removed", 1);
	}
	for (int k = 0; k < order.values_num; k++)
	{
		tlr_link_t	*l = (tlr_link_t *)order.values[k];
		const char	*type = 0 != l->device_level ? "device_link" : "physical_link";
		sent_t		*lk = smap_get(&ctx->t.link_by_key, l->key);
		tl_link_t	*existing = NULL == lk ? NULL : tl_link_get(&ctx->t, (zbx_uint64_t)lk->i);
		zbx_jv_t	*attrs;
		char		*error = NULL;

		TL_TICK();
		if (NULL != existing && (0 != existing->deleted))
			existing = NULL;
		if (NULL != existing && 0 != existing->manual)
		{
			/* what discovery does to a manual link does not change */
			int	keep_manual = NULL != pmap_get(&ctx->t.shadowing_manual, existing->id) || 0 != existing->acknowledged;

			for (int i = 0; 0 == l->faded && i < l->rows.values_num; i++)
			{
				const tlr_row_t	*r = (const tlr_row_t *)l->rows.values[i];

				if (0 != l->device_level)
				{
					if (0 == tl_device_link(&ctx->t, r->port, r->dev, r->source, ZBX_NULL2EMPTY_STR(r->reason),
							r->hint, r->clock, keep_manual))
						goto out;
				}
				else if (0 == r->lower && 0 == tl_link(&ctx->t, r->port, r->port == l->a ? l->b : l->a,
						r->source, r->port, r->clock, keep_manual))
					goto out;
			}
			l->edge_id = existing->id;
			continue;
		}
		if (NULL == existing && 0 == l->device_level && 0 == l->faded)
		{
			tl_claim_t	claim;
			const tlr_row_t	*first = (const tlr_row_t *)l->rows.values[0];
			tl_link_t	*m = tlr_manual(&ctx->t, l->a);

			if (NULL == m)
				m = tlr_manual(&ctx->t, l->b);
			/* a manual device link that this cable refines */
			if (NULL != m && 0 <= first->cand && 0 != tl_refinable(&ctx->t, 0, l->a, l->b, m))
			{
				int	r;

				memset(&claim, 0, sizeof(claim));
				claim.key = l->key;
				claim.a = l->a;
				claim.b = l->b;
				zbx_vector_uint64_create(&claim.indexes);
				zbx_vector_uint64_append(&claim.indexes, (zbx_uint64_t)first->cand);
				r = tl_refine(&ctx->t, &claim);
				zbx_vector_uint64_destroy(&claim.indexes);
				if (SUCCEED != r)
					goto out;
				lk = smap_get(&ctx->t.link_by_key, l->key);
				existing = NULL == lk ? NULL : tl_link_get(&ctx->t, (zbx_uint64_t)lk->i);
			}
		}
		attrs = tlr_attrs(ctx, l);
		if (NULL != existing)
		{
			zbx_jv_t	*before = tl_edge_attrs(&ctx->t, existing->id);
			int		r = SUCCEED;

			if (0 == zbx_jv_equal(attrs, before))
				r = tl_set_attrs(&ctx->t, existing->id, attrs);
			zbx_jv_free(before);
			zbx_jv_free(attrs);
			if (SUCCEED != r)
				goto out;
			l->edge_id = existing->id;
			continue;
		}
		if (SUCCEED != zbx_topology_store_validate_edge(ctx->run, type, l->a, l->b,
				0 != l->device_level ? attrs : NULL, &error))
		{
			zabbix_log(LOG_LEVEL_WARNING, "topology: %s", ZBX_NULL2STR(error));
			zbx_free(error);
		}
		else
		{
			if (0 == (l->edge_id = tl_insert_edge(&ctx->t, type, l->a, l->b, attrs)))
			{
				zbx_jv_free(attrs);
				goto out;
			}
			zbx_jv_inc(ctx->t.summary, "links_created", 1);
		}
		zbx_jv_free(attrs);
	}
	ret = 1;
out:
	zbx_vector_ptr_destroy(&order);
	return ret;
}

/* the results of the gone rows: not current, and the faded link that they hold */
static int	tlr_write_gone(tl_resolve_t *ctx, const tlr_t *rs)
{
	for (int i = 0; i < rs->gone.values_num; i++)
	{
		const tlr_row_t	*r = (const tlr_row_t *)rs->gone.values[i];
		char		edge[32];

		TL_TICK();
		if (0 != r->edge_id)
			zbx_snprintf(edge, sizeof(edge), ZBX_FS_UI64, r->edge_id);
		else
			zbx_strlcpy(edge, "null", sizeof(edge));
		if (ZBX_DB_OK > zbx_dbconn_execute(ctx->t.db, "update topo_link_state set outcome='old_snapshot',edge_id=%s,"
				"precision_lower=0,claim_row_id=null where row_id=" ZBX_FS_UI64 " and (outcome<>'old_snapshot'"
				" or coalesce(edge_id,0)<>" ZBX_FS_UI64 " or precision_lower<>0 or claim_row_id is not null)",
				edge, r->row_id, r->edge_id))
			return 0;
		zbx_topology_store_forget_observations(ctx->run, 0);
	}
	return 1;
}

/* first_seen of the rows of the candidates */
static int	tlr_load_appeared(tl_resolve_t *ctx, pmap_t *appeared)
{
	if (NULL == (ctx->result = zbx_dbconn_select(ctx->t.db, "select topo_lld_rowid,first_seen from topo_lld_row"
			" where disabled=0")))
		return 0;

	while (NULL != (ctx->row = zbx_db_fetch(ctx->result)))
	{
		zbx_uint64_t	row_id;

		ZBX_STR2UINT64(row_id, ctx->row[0]);
		pmap_put(appeared, row_id, NULL)->i = atoi(ctx->row[1]);
	}
	zbx_db_free_result(ctx->result);
	return 1;
}

static int	tl_resolve_links(tl_resolve_t *ctx)
{
	tlr_t		rs;
	pmap_t		current, appeared;
	zbx_vector_ptr_t	now;
	int		ret = 0;

	zbx_vector_ptr_create(&rs.rows);
	zbx_vector_ptr_create(&rs.links);
	zbx_vector_ptr_create(&rs.gone);
	zbx_vector_ptr_create(&rs.jvs);
	zbx_vector_ptr_create(&now);
	smap_create(&rs.link_of_key, NULL);
	pmap_create(&rs.link_of_port, NULL);
	pmap_create(&rs.taken, NULL);
	pmap_create(&current, NULL);
	pmap_create(&appeared, NULL);
	if (0 == tlr_load_appeared(ctx, &appeared))
		goto out;

	for (int i = 0; i < ctx->n; i++)
	{
		tl_cand_t	*c = &ctx->t.cands[i];
		tlr_row_t	*r;
		int		limit = NULL != c->pre_outcome && 0 == strcmp(c->pre_outcome, "port_limit");

		if (NULL != c->pre_outcome)
			tl_res_set(&ctx->t, i, c->pre_outcome, 0);
		else if (NULL == c->ekey)
			tl_res_set(&ctx->t, i, "device_only", 0);
		if (NULL != c->pre_outcome && 0 == strcmp(c->pre_outcome, "old_snapshot"))
			continue;	/* a gone row: it comes from the stored results */
		pmap_put(&current, c->row_id, NULL);
		if (0 == c->local_port_id || (0 == limit && (NULL != c->pre_outcome || NULL == c->ekey)))
			continue;
		r = (tlr_row_t *)zbx_calloc(NULL, 1, sizeof(tlr_row_t));
		r->row_id = c->row_id;
		r->hostid = c->hostid;
		r->port = c->local_port_id;
		r->dev = c->remote_device_id;
		r->rport = 0 != c->device_level ? 0 : c->remote_port_id;
		r->source = c->source;
		r->reason = 0 != c->device_level ? c->far_port_reason : NULL;
		r->hint = c->hint;
		r->clock = c->clock;
		if (NULL != pmap_get(&appeared, c->row_id))
			r->appeared = pmap_get(&appeared, c->row_id)->i;
		r->cand = i;
		r->limit = limit;
		r->link = -1;
		zbx_vector_ptr_append(&rs.rows, r);
		zbx_vector_ptr_append(&now, r);
	}
	if (0 == tlr_load_gone(ctx, &rs, &current))
		goto out;

	/* a frozen link holds its Ports */
	for (int i = 0; i < ctx->t.links.values_num; i++)
	{
		tl_link_t	*l = (tl_link_t *)ctx->t.links.values[i];

		for (int k = 0; (0 != l->manual || NULL != smap_get(&ctx->t.frozen, l->key)) && k < l->n_occ; k++)
			pmap_put(&rs.taken, l->occ[k], NULL);
	}
	if (0 == tlr_resolve(ctx, &rs, &now, 0) || 0 == tlr_resolve(ctx, &rs, &rs.gone, 1))
		goto out;

	for (int i = 0; i < now.values_num; i++)
	{
		const tlr_row_t	*r = (const tlr_row_t *)now.values[i];

		if (NULL != r->outcome && 0 == strcmp(r->outcome, "shadowed"))
			pmap_put(&ctx->t.shadowing_manual, r->edge_id, NULL);
	}
	if (0 == tlr_write(ctx, &rs))
		goto out;

	/* the results of the rows */
	for (int i = 0; i < rs.rows.values_num; i++)
	{
		tlr_row_t	*r = (tlr_row_t *)rs.rows.values[i];
		pent_t		*lp;

		if (0 <= r->link)
			r->edge_id = ((tlr_link_t *)rs.links.values[r->link])->edge_id;
		else if (0 != r->blocker && NULL != (lp = pmap_get(&rs.link_of_port, r->blocker)))
			r->edge_id = ((tlr_link_t *)rs.links.values[lp->i - 1])->edge_id;
		if (0 <= r->cand && 0 == r->limit && NULL != r->outcome)
		{
			tl_res_set(&ctx->t, r->cand, r->outcome, r->edge_id);
			ctx->t.res[r->cand].lower = r->lower;
		}
	}
	/* a row of an old snapshot is a candidate too: its result holds the faded link */
	for (int i = 0; i < ctx->n; i++)
	{
		const tl_cand_t	*c = &ctx->t.cands[i];

		if (NULL == c->pre_outcome || 0 != strcmp(c->pre_outcome, "old_snapshot"))
			continue;
		for (int k = 0; k < rs.gone.values_num; k++)
		{
			const tlr_row_t	*r = (const tlr_row_t *)rs.gone.values[k];

			if (r->row_id == c->row_id)
			{
				ctx->t.res[i].edge_id = r->edge_id;
				break;
			}
		}
	}
	if (0 == tlr_write_gone(ctx, &rs))
		goto out;
	ret = 1;
out:
	for (int i = 0; i < rs.links.values_num; i++)
	{
		tlr_link_t	*l = (tlr_link_t *)rs.links.values[i];

		zbx_free(l->key);
		zbx_vector_ptr_destroy(&l->rows);
		zbx_free(l);
	}
	for (int i = 0; i < rs.rows.values_num; i++)
		zbx_free(rs.rows.values[i]);
	for (int i = 0; i < rs.jvs.values_num; i++)
		zbx_jv_free((zbx_jv_t *)rs.jvs.values[i]);
	zbx_vector_ptr_destroy(&rs.rows);
	zbx_vector_ptr_destroy(&rs.links);
	zbx_vector_ptr_destroy(&rs.gone);
	zbx_vector_ptr_destroy(&rs.jvs);
	zbx_vector_ptr_destroy(&now);
	smap_clear(&rs.link_of_key);
	pmap_clear(&rs.link_of_port);
	pmap_clear(&rs.taken);
	pmap_clear(&current);
	pmap_clear(&appeared);
	return ret;
}

/* 8. observations mirror the snapshot */
static int	tl_resolve_observations(tl_resolve_t *ctx)
{
	zbx_topology_run_t	*run = ctx->run;

	/* 8. observations mirror the snapshot */
	for (int i = 0; i < ctx->n; i++)
	{
		const tl_cand_t	*c = &ctx->t.cands[i];
		const char	*outcome = ctx->t.res[i].outcome, *precision, *reason;
		zbx_uint64_t	oid;
		zbx_jv_t	*kept;

		TL_TICK();
		precision = NULL != c->pre_outcome ? NULL : (0 != c->device_level ? "device" : "port");
		if (NULL != c->pre_outcome && 0 == strcmp(c->pre_outcome, "local_port_unresolved"))
			reason = c->unresolved_reason;
		else
			reason = 0 != c->device_level ? c->far_port_reason : NULL;
		kept = zbx_jv_clone(c->remote_attrs);
		if (0 == c->device_level && 0 != c->remote_port_id)
			zbx_jv_set(kept, "_rport", zbx_jv_int((zbx_int64_t)c->remote_port_id));
		oid = zbx_topology_store_observation(run, c->itemid, c->local_port_ref, c->local_port_id,
				c->remote_key, kept, outcome, ctx->t.res[i].edge_id, c->remote_device_id,
				(int)c->clock, precision, reason, ctx->t.res[i].lower, c->row_id, c->claim_row_id);
		zbx_jv_free(kept);
		if (0 == oid)
		{
			/* task 160 (D45 item 2): the rule was deleted in Zabbix while the run worked */
			zbx_db_result_t	r2 = zbx_dbconn_select(ctx->t.db, "select 1 from items where itemid=" ZBX_FS_UI64,
					c->itemid);
			int		exists;

			if (NULL == r2)
				return 0;
			exists = NULL != zbx_db_fetch(r2);
			zbx_db_free_result(r2);
			if (0 != exists)
				return 0;
			zbx_jv_inc(ctx->t.summary, "observations_rule_deleted", 1);
			continue;
		}
		zbx_vector_uint64_append(pmap_vec(&ctx->touched, c->itemid), oid);
		zbx_jv_inc(zbx_jv_obj_at(ctx->t.summary, "neighbors"), outcome, 1);
	}
	if (NULL != run->neighbor_snapshots)
	{
		for (int k = 0; k < zbx_jv_len(run->neighbor_snapshots); k++)
		{
			zbx_uint64_t		itemid;
			zbx_vector_uint64_t	stale, *tv;

			TL_TICK();
			ZBX_STR2UINT64(itemid, zbx_jv_key_at(run->neighbor_snapshots, k));
			if (NULL == (ctx->result = zbx_dbconn_select(ctx->t.db, "select o.row_id from topo_link_state o join topo_lld_row r on r.topo_lld_rowid=o.row_id"
					" where r.itemid=" ZBX_FS_UI64 " and (r.status=0 or o.device_id is null"
					" or o.local_port_id is null) order by o.row_id", itemid)))
				return 0;
			zbx_vector_uint64_create(&stale);
			tv = pmap_vec_get(&ctx->touched, itemid);
			while (NULL != (ctx->row = zbx_db_fetch(ctx->result)))
			{
				zbx_uint64_t	oid;

				ZBX_STR2UINT64(oid, ctx->row[0]);
				if (NULL == tv || FAIL == zbx_vector_uint64_search(tv, oid, ZBX_DEFAULT_UINT64_COMPARE_FUNC))
					zbx_vector_uint64_append(&stale, oid);
			}
			zbx_db_free_result(ctx->result);
			for (int s = 0; s < stale.values_num; s += 500)
			{
				char	*sql = NULL;
				size_t	sql_alloc = 0, sql_offset = 0;
				int	cnt = stale.values_num - s < 500 ? stale.values_num - s : 500, r;

				if (1 != zbx_topology_run_tick(run))
				{
					zbx_vector_uint64_destroy(&stale);
					ctx->ret = SUCCEED;
					return 0;
				}
				zbx_strcpy_alloc(&sql, &sql_alloc, &sql_offset, "delete from topo_link_state where");
				zbx_db_add_condition_alloc(&sql, &sql_alloc, &sql_offset, "row_id", stale.values + s, cnt);
				r = zbx_dbconn_execute(ctx->t.db, "%s", sql);
				zbx_topology_store_forget_observations(run, 0);
				zbx_free(sql);
				if (ZBX_DB_OK > r)
				{
					zbx_vector_uint64_destroy(&stale);
					return 0;
				}
			}
			zbx_vector_uint64_destroy(&stale);
		}
	}


	return 1;
}

/* 9. diagnostics */
static int	tl_resolve_diagnostics(tl_resolve_t *ctx)
{
	zbx_topology_run_t	*run = ctx->run;

	/* 9. diagnostics */
	zbx_jv_set(ctx->t.summary, "links_device_level", zbx_jv_int(0));
	zbx_jv_set(ctx->t.summary, "device_level_reasons", zbx_jv_arr());	/* PHP `[]` until a reason is counted */
	if (NULL == (ctx->result = zbx_dbconn_select(ctx->t.db, "select attrs from topo_edges where type='device_link'")))
		return 0;
	while (NULL != (ctx->row = zbx_db_fetch(ctx->result)))
	{
		zbx_jv_t	*attrs, *reasons;
		const char	*reason;

		if (1 != zbx_topology_run_tick(run))
		{
			zbx_db_free_result(ctx->result);
			ctx->ret = SUCCEED;
			return 0;
		}
		attrs = zbx_jv_parse_obj(ctx->row[0]);
		if (0 == zbx_jv_is_null(zbx_jv_get(attrs, "superseded_at")))
		{
			zbx_jv_free(attrs);
			continue;
		}
		zbx_jv_inc(ctx->t.summary, "links_device_level", 1);
		reason = zbx_jv_get_str(attrs, "far_port_reason", "unknown");
		reasons = zbx_jv_get(ctx->t.summary, "device_level_reasons");
		if (ZBX_JV_OBJ != zbx_jv_type(reasons))
			reasons = zbx_jv_set(ctx->t.summary, "device_level_reasons", zbx_jv_obj());
		zbx_jv_inc(reasons, reason, 1);
		zbx_jv_free(attrs);
	}
	zbx_db_free_result(ctx->result);


	return 1;
}

/* ------------------------------------------------------------------------------------------------------------------ */
/* IngestLinks::resolveLinks                                                                                          */
/* ------------------------------------------------------------------------------------------------------------------ */
int	zbx_topology_links_resolve(zbx_topology_run_t *run, const zbx_vector_uint64_t *frozen_edges)
{
	tl_resolve_t	resolve, *ctx = &resolve;

	memset(&resolve, 0, sizeof(resolve));
	ctx->run = run;
	ctx->frozen_edges = frozen_edges;
	ctx->ret = FAIL;
	ctx->empty_attrs = zbx_jv_obj();

	tl_init(&ctx->t, run);
	smap_create(&ctx->by_pair, tl_pair_free);
	pmap_create(&ctx->touched, tl_vec_free);
	zbx_vector_ptr_create(&ctx->ordered);


	if (0 == tl_resolve_classify(ctx))
		goto out;

	if (0 == tl_resolve_existing(ctx))
		goto out;

	if (0 == tl_resolve_snapshots(ctx))
		goto out;

	if (0 == tl_resolve_links(ctx))
		goto out;

	if (0 == tl_resolve_observations(ctx))
		goto out;

	if (0 == tl_resolve_diagnostics(ctx))
		goto out;

	ctx->ret = SUCCEED;
out:
	if (SUCCEED != ctx->ret || 0 != ctx->t.failed)
		ctx->ret = FAIL;
	if (0 != run->stopped)
		ctx->ret = SUCCEED;
	smap_clear(&ctx->by_pair);
	pmap_clear(&ctx->touched);
	zbx_vector_ptr_destroy(&ctx->ordered);
	zbx_jv_free(ctx->empty_attrs);
	tl_clear(&ctx->t);
	return ctx->ret;
}

/* ------------------------------------------------------------------------------------------------------------------ */
/* countContradictedManualLinks                                                                                       */
/* ------------------------------------------------------------------------------------------------------------------ */

typedef struct
{
	zbx_vector_uint64_t	ack;
	zbx_vector_uint64_t	end_ports;
	zbx_vector_uint64_t	end_devices;
}
tl_manual_t;

static void	tl_manual_free(void *p)
{
	tl_manual_t	*m = (tl_manual_t *)p;

	zbx_vector_uint64_destroy(&m->ack);
	zbx_vector_uint64_destroy(&m->end_ports);
	zbx_vector_uint64_destroy(&m->end_devices);
	zbx_free(m);
}

typedef enum { TL_HN_HIDDEN, TL_HN_OWN, TL_HN_UNKNOWN } tl_hn_kind_t;

/* topo_hidden_neighbor() of CTopologyContradiction::hiddenNeighbor(); 0 ids are PHP null */
static tl_hn_kind_t	tl_hidden_neighbor(zbx_uint64_t local_port_id, zbx_uint64_t local_device_id,
		zbx_uint64_t remote_device_id, const zbx_vector_uint64_t *end_ports,
		const zbx_vector_uint64_t *end_devices, zbx_uint64_t *device_id)
{
	if (FAIL == zbx_vector_uint64_search(end_ports, local_port_id, ZBX_DEFAULT_UINT64_COMPARE_FUNC) &&
			0 != local_device_id &&
			FAIL == zbx_vector_uint64_search(end_devices, local_device_id, ZBX_DEFAULT_UINT64_COMPARE_FUNC))
	{
		*device_id = local_device_id;
		return TL_HN_HIDDEN;
	}
	if (0 == remote_device_id)
	{
		*device_id = 0;
		return TL_HN_UNKNOWN;
	}
	*device_id = remote_device_id;
	if (FAIL != zbx_vector_uint64_search(end_devices, remote_device_id, ZBX_DEFAULT_UINT64_COMPARE_FUNC))
		return TL_HN_OWN;
	return TL_HN_HIDDEN;
}

/* PHP IngestLinks::countContradictedManualLinks. Returns the count, -1 when a statement failed. */
int	zbx_topology_links_count_contradicted_manual(zbx_topology_run_t *run)
{
	pmap_t			manuals, contradicted;
	zbx_db_result_t		result;
	zbx_db_row_t		row;
	int			count = -1;

	pmap_create(&manuals, tl_manual_free);
	pmap_create(&contradicted, NULL);

	if (NULL == (result = zbx_dbconn_select(run->db, "select id,type,src_id,dst_id,attrs from topo_edges"
			" where type in ('physical_link','device_link')")))
		goto out;
	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_jv_t	*attrs;
		zbx_uint64_t	id, src, dst;
		tl_manual_t	*m;
		zbx_jv_t	*ack;

		if (1 != zbx_topology_run_tick(run))
		{
			zbx_db_free_result(result);
			count = 0;
			goto out;
		}
		attrs = zbx_jv_parse_obj(row[4]);
		if (0 != strcmp(zbx_jv_get_str(attrs, "discovered_via", "manual"), "manual"))
		{
			zbx_jv_free(attrs);
			continue;
		}
		ZBX_STR2UINT64(id, row[0]);
		ZBX_STR2UINT64(src, row[2]);
		ZBX_STR2UINT64(dst, row[3]);
		m = (tl_manual_t *)zbx_malloc(NULL, sizeof(tl_manual_t));
		zbx_vector_uint64_create(&m->ack);
		zbx_vector_uint64_create(&m->end_ports);
		zbx_vector_uint64_create(&m->end_devices);
		ack = zbx_jv_get(attrs, "shadow_ack");
		for (int k = 0; NULL != ack && (ZBX_JV_ARR == zbx_jv_type(ack) || ZBX_JV_OBJ == zbx_jv_type(ack)) &&
				k < zbx_jv_len(ack); k++)
		{
			const zbx_jv_t	*d = zbx_jv_get(zbx_jv_val_at(ack, k), "device_id");

			if (NULL != d && 0 == zbx_jv_is_null(d))
				zbx_vector_uint64_append(&m->ack, (zbx_uint64_t)zbx_jv_as_int(d, 0));
		}
		/* the Ports and Devices the manual link itself joins (device ids of ports are read after the loop) */
		zbx_vector_uint64_append(&m->end_ports, src);
		if (0 == strcmp(row[1], "device_link"))
			zbx_vector_uint64_append(&m->end_devices, dst);
		else
			zbx_vector_uint64_append(&m->end_ports, dst);
		pmap_put(&manuals, id, NULL)->p = m;
		zbx_jv_free(attrs);
	}
	zbx_db_free_result(result);

	/* the Device of every end Port: PHP appends it to the end devices in the order of the ends (src first) */
	{
		zbx_hashset_iter_t	iter;
		pent_t			*e;

		zbx_hashset_iter_reset(&manuals.set, &iter);
		while (NULL != (e = (pent_t *)zbx_hashset_iter_next(&iter)))
		{
			tl_manual_t	*m = (tl_manual_t *)e->p;

			for (int k = 0; k < m->end_ports.values_num; k++)
			{
				zbx_uint64_t	device = 0;

				if (NULL == (result = zbx_dbconn_select(run->db, "select device_id from topo_nodes"
						" where id=" ZBX_FS_UI64 " and type='port'", m->end_ports.values[k])))
					goto out;
				if (NULL != (row = zbx_db_fetch(result)) && SUCCEED != zbx_db_is_null(row[0]))
					ZBX_STR2UINT64(device, row[0]);
				zbx_db_free_result(result);
				if (0 != device)
					zbx_vector_uint64_append(&m->end_devices, device);
			}
		}
	}

	if (NULL == (result = zbx_dbconn_select(run->db, "select o.edge_id,o.device_id,o.local_port_id,"
			"p.device_id from topo_link_state o join topo_lld_row r on r.topo_lld_rowid=o.row_id"
			" join items i on i.itemid=r.itemid and i.status=0"
			" join hosts h on h.hostid=i.hostid and h.status=0"
			" join topo_lld_snapshot s on s.itemid=r.itemid"
			" and exists (select null from topology_prototype tp where tp.itemid=i.itemid)"
			" left join topo_nodes p on p.id=o.local_port_id"
			" where o.outcome='shadowed' and o.edge_id is not null")))
		goto out;
	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_uint64_t	edge_id, remote_device = 0, local_port = 0, local_device = 0, hidden;
		pent_t		*me;
		tl_manual_t	*m;
		tl_hn_kind_t	kind;

		if (1 != zbx_topology_run_tick(run))
		{
			zbx_db_free_result(result);
			count = 0;
			goto out;
		}
		ZBX_STR2UINT64(edge_id, row[0]);
		if (NULL == (me = pmap_get(&manuals, edge_id)))
			continue;
		m = (tl_manual_t *)me->p;
		if (SUCCEED != zbx_db_is_null(row[1]))
			ZBX_STR2UINT64(remote_device, row[1]);
		if (SUCCEED != zbx_db_is_null(row[2]))
			ZBX_STR2UINT64(local_port, row[2]);
		if (SUCCEED != zbx_db_is_null(row[3]))
			ZBX_STR2UINT64(local_device, row[3]);
		kind = tl_hidden_neighbor(local_port, local_device, remote_device, &m->end_ports, &m->end_devices,
				&hidden);
		if (TL_HN_UNKNOWN == kind || (TL_HN_HIDDEN == kind &&
				FAIL == zbx_vector_uint64_search(&m->ack, hidden, ZBX_DEFAULT_UINT64_COMPARE_FUNC)))
			pmap_put(&contradicted, edge_id, NULL);
	}
	zbx_db_free_result(result);
	count = (int)contradicted.set.num_data;
out:
	pmap_clear(&manuals);
	pmap_clear(&contradicted);
	return count;
}
