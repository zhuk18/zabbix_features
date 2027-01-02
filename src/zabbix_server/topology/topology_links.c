/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software; you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

/*
 * The links of a run (model 8, D236): a discovered link is a result of the neighbor rows; and
 * countContradictedManualLinks() with topo_hidden_neighbor()
 * (ui/include/classes/topology/CTopologyContradiction.php).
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
	zbx_uint64_t	local_port_id;
	zbx_uint64_t	remote_device_id;
	const char	*remote_key;
	const zbx_jv_t	*remote_attrs;
	const char	*pre_outcome;
	int		device_level;
	int		gone;		/* model 8.4: a lost row, or one of an old snapshot */
	int		unknown;	/* a gone row whose key is on several Devices */
	const char	*rem_port;	/* the remote port as the row writes it */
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
	int		set;
}
tl_res_t;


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

	pmap_t				edge_attrs;	/* edge id => p = zbx_jv_t *, the attrs of edges this resolve wrote */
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
	pmap_create(&t->edge_attrs, tl_jv_free);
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
}

/* ------------------------------------------------------------------------------------------------------------------ */
/* SQL helpers (the reads PHP did through IngestData)                                                                 */
/* ------------------------------------------------------------------------------------------------------------------ */

/* IngestData::edgeAttrsById: the attrs object of an edge (empty when none) */
static zbx_jv_t	*tl_edge_attrs(tl_t *t, zbx_uint64_t id)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	zbx_jv_t	*attrs;
	pent_t		*cached = pmap_get(&t->edge_attrs, id);

	if (NULL != cached)
		return zbx_jv_clone((zbx_jv_t *)cached->p);

	if (NULL == (result = zbx_dbconn_select(t->db, "select " ZBX_TOPOLOGY_LINK_FIELDS " from topo_link"
			" where topo_linkid=" ZBX_FS_UI64, id)))
	{
		t->failed = 1;
		return zbx_jv_obj();
	}
	attrs = NULL != (row = zbx_db_fetch(result)) ? zbx_topology_link_attrs(row) : zbx_jv_obj();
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

/* the values of a stored link that the run writes; the ends stay */
static int	tl_set_attrs(tl_t *t, zbx_uint64_t id, const zbx_jv_t *attrs, int far_known)
{
	char	*set = zbx_topology_link_set(t->db, attrs, far_known);
	int	ret;

	ret = zbx_dbconn_execute(t->db, "update topo_link set %s,updated_at=%d where topo_linkid=" ZBX_FS_UI64, set,
			t->run->now, id);
	zbx_free(set);
	tl_edge_attrs_forget(t, id);
	return ZBX_DB_OK > ret ? FAIL : SUCCEED;
}

static zbx_uint64_t	tl_insert_edge(tl_t *t, zbx_uint64_t src, zbx_uint64_t dst_device, zbx_uint64_t dst_port,
		const zbx_jv_t *attrs)
{
	zbx_uint64_t	id = zbx_topology_next_id(t->run, ZBX_TOPOLOGY_IDS_LINKS);

	if (SUCCEED != zbx_topology_link_insert(t->run, id, src, dst_device, dst_port, attrs))
		return 0;

	pmap_put(&t->edge_attrs, id, NULL)->p = zbx_topology_link_canonical(attrs, 0 != dst_port);
	return id;
}

static int	tl_delete_edge(tl_t *t, zbx_uint64_t id)
{
	zbx_topology_store_forget_observations(t->run, 0);	/* the edge of an observation goes away (ON DELETE SET NULL) */
	tl_edge_attrs_forget(t, id);

	return ZBX_DB_OK > zbx_dbconn_execute(t->db, "delete from topo_link where topo_linkid=" ZBX_FS_UI64, id) ? FAIL :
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
/* linkReporterSelf                                                                                                   */
/* ------------------------------------------------------------------------------------------------------------------ */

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
static int	tl_register_link(tl_t *t, zbx_uint64_t id, int device_level, zbx_uint64_t a, zbx_uint64_t b,
		zbx_jv_t *attrs)
{
	tl_link_t	*l = (tl_link_t *)zbx_calloc(NULL, 1, sizeof(tl_link_t));
	pent_t		*e;

	l->id = id;
	l->device_level = device_level;
	l->a = a;
	l->b = b;
	l->key = l->device_level ? tl_dev_key(a, b) : tl_pair_key(a, b);
	l->occ[0] = a;
	l->occ[1] = b;
	l->n_occ = l->device_level ? 1 : 2;
	l->manual = 0 == strcmp(zbx_jv_get_str(attrs, "discovered_via", "manual"), "manual");
	/* the attributes of every link are read once, here */
	pmap_put(&t->edge_attrs, id, NULL)->p = attrs;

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

static void	tl_res_set(tl_t *t, int i, const char *outcome, zbx_uint64_t edge_id)
{
	t->res[i].outcome = outcome;
	t->res[i].edge_id = edge_id;
	t->res[i].set = 1;
}

static int	tl_port_name(tl_t *t, zbx_uint64_t id, char **name)
{
	zbx_jv_t	*attrs = zbx_topology_store_node_attrs(t->run, id);

	*name = zbx_strdup(NULL, zbx_jv_get_str(attrs, "name", ""));
	zbx_jv_free(attrs);
	return SUCCEED;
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
		c->local_port_id = (zbx_uint64_t)zbx_jv_get_int(jv, "local_port_id", 0);
		c->remote_device_id = (zbx_uint64_t)zbx_jv_get_int(jv, "remote_device_id", 0);
		c->remote_key = zbx_jv_get_str(jv, "remote_key", "");
		c->remote_attrs = zbx_jv_get(jv, "remote_attrs");
		if (NULL == c->remote_attrs || ZBX_JV_OBJ != zbx_jv_type(c->remote_attrs))
			c->remote_attrs = ctx->empty_attrs;
		c->pre_outcome = zbx_jv_get_str(jv, "pre_outcome", NULL);
		c->gone = zbx_jv_has(jv, "gone");
		c->unknown = zbx_jv_has(jv, "unknown");
		c->rem_port = zbx_jv_get_str(jv, "rem_port", "");
		if ('\0' == *c->rem_port)
			c->rem_port = zbx_jv_get_str(jv, "rem_port_desc", "");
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
	if (NULL == (ctx->result = zbx_dbconn_select(ctx->t.db, "select " ZBX_TOPOLOGY_LINK_FIELDS " from topo_link"
			" order by topo_linkid")))
		return 0;
	while (NULL != (ctx->row = zbx_db_fetch(ctx->result)))
	{
		zbx_uint64_t	id, a, b;
		int		device_level = SUCCEED == zbx_db_is_null(ctx->row[3]);

		ZBX_STR2UINT64(id, ctx->row[0]);
		ZBX_STR2UINT64(a, ctx->row[1]);
		ZBX_STR2UINT64(b, ctx->row[0 != device_level ? 2 : 3]);
		if (1 != zbx_topology_run_tick(run))
		{
			zbx_db_free_result(ctx->result);
			ctx->ret = SUCCEED;
			return 0;
		}
		(void)tl_register_link(&ctx->t, id, device_level, a, b, zbx_topology_link_attrs(ctx->row));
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

		if ((NULL != c->pre_outcome && 0 == c->gone) || 0 != c->device_level || 0 == c->local_port_id || 0 == c->remote_port_id ||
				0 == tl_is_lldp_or_cdp(c->source) || 0 == (far_device = tl_device_of(&ctx->t, c->remote_port_id)))
			continue;
		pk = zbx_dsprintf(NULL, ZBX_FS_UI64 "|" ZBX_FS_UI64 "|%d", c->local_port_id, far_device, c->gone);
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
/* model 8: a discovered link is a result of the neighbor rows. Each run makes all of them again; the stored links    */
/* decide nothing                                                                                                     */
/* ------------------------------------------------------------------------------------------------------------------ */

typedef struct
{
	zbx_uint64_t	port;
	zbx_uint64_t	dev;		/* 0 = a neighbor whose Device is not known */
	zbx_uint64_t	rport;		/* 0 = no far Port */
	const char	*source;
	const char	*reason;	/* why there is no far Port */
	const zbx_jv_t	*hint;
	char		*far;		/* the far end: the far Port, else the Device and the remote port as the row writes it */
	zbx_int64_t	clock;		/* of the snapshot that had the row last */
	zbx_int64_t	appeared;	/* first_seen of the row: a poll does not change it */
	int		cand;
	int		unknown;	/* a row over the port limit, or with a key on several Devices: one more Device (model 8) */
	int		held;		/* it names an end of a manual link from a third party: a neighbor of its Port, never a claim (8.5) */
	int		gone;
	const char	*outcome;
	zbx_uint64_t	edge_id;
	zbx_uint64_t	blocker;	/* conflict: the Port whose link holds */
	int		link;		/* index of its wanted link, -1 */
}
tlr_row_t;

typedef struct tlr_port_s
{
	zbx_uint64_t		port;
	zbx_uint64_t		dev;
	zbx_uint64_t		rport;
	zbx_uint64_t		device;		/* of the Port itself */
	int			junction;
	int			several;	/* 8.2 (D239): one Device with several far Ports, no far Port is claimed */
	int			namers;		/* Ports of that Device that name this one */
	zbx_uint64_t		namer;		/* one of them, the only one when namers is 1 */
	int			namer_several;	/* it shows several far Ports itself */
	zbx_uint64_t		crowded;	/* a Port with several namers that this one of several far Ports names */
	int			fits;		/* 8.3: the junctions that this Port fits as their forwarding neighbor */
	int			stands;		/* both ends name the link */
	int			lost;		/* the ends disagree and the other claim won */
	struct tlr_port_s	*forward;	/* 8.3: the forwarding neighbor, on both sides */
	zbx_vector_ptr_t	rows;
	zbx_int64_t		appeared;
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
	smap_t			manual_seen;	/* key of a manual link => i = the newest clock of the rows that confirm it */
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

/* the newest first; the same first_seen: by Port, so that the order of the reporters does not matter */
static int	tlr_appeared_cmp(const void *a, const void *b)
{
	const tlr_port_t	*x = *(const tlr_port_t * const *)a, *y = *(const tlr_port_t * const *)b;

	if (x->appeared != y->appeared)
		return x->appeared > y->appeared ? -1 : 1;
	return x->port < y->port ? -1 : (x->port > y->port ? 1 : 0);
}

static void	tlr_set(tlr_row_t *r, const char *outcome, zbx_uint64_t edge_id)
{
	r->outcome = outcome;
	r->edge_id = edge_id;
}

/* the link of a kind on a Port, the one with the smallest id: a manual one, or one of a reporter that the run leaves out */
static tl_link_t	*tlr_holder(tl_t *t, zbx_uint64_t port, int manual)
{
	zbx_vector_uint64_t	*bp = 0 == port ? NULL : pmap_vec_get(&t->by_port, port);
	tl_link_t		*found = NULL;

	for (int k = 0; NULL != bp && k < bp->values_num; k++)
	{
		tl_link_t	*l = tl_link_get(t, bp->values[k]);

		if (NULL != l && manual == l->manual && (0 != manual || NULL != smap_get(&t->frozen, l->key)) &&
				(NULL == found || l->id < found->id))
		{
			found = l;
		}
	}
	return found;
}

/* model 9.3: does the row on an end Port of the manual link name the other end */
static int	tlr_confirms(tl_t *t, const tl_link_t *l, const tlr_row_t *r)
{
	zbx_uint64_t	far_port;

	if (0 != r->unknown || 0 == r->dev || r->dev != tl_far_device_from(t, l, r->port))
		return 0;
	if (0 != l->device_level)
		return 1;
	far_port = l->a == r->port ? l->b : l->a;
	return 0 == r->rport || r->rport == far_port;
}

/* model 8.5, 9.3: the current rows on or to a Port of a manual link make no link; their results are set here */
static void	tlr_manual_rows(tl_t *t, tlr_t *rs, const zbx_vector_ptr_t *rows, zbx_vector_ptr_t *rest)
{
	pmap_t	devices;		/* Port of a manual link => i = the Device of its first row, p = non-NULL when a second one */

	pmap_create(&devices, NULL);
	for (int i = 0; i < rows->values_num; i++)
	{
		const tlr_row_t	*r = (const tlr_row_t *)rows->values[i];
		int		created;
		pent_t		*e;

		if (0 == r->port || NULL == tlr_holder(t, r->port, 1))
			continue;
		e = pmap_put(&devices, r->port, &created);
		if (1 == created)
			e->i = (zbx_int64_t)r->dev;
		else if (e->i != (zbx_int64_t)r->dev || 0 != r->unknown)
			e->p = e;
	}

	for (int i = 0; i < rows->values_num; i++)
	{
		tlr_row_t	*r = (tlr_row_t *)rows->values[i];
		tl_link_t	*l = tlr_holder(t, r->port, 1);

		if (NULL != l)
		{
			if (0 != tlr_confirms(t, l, r))
			{
				sent_t	*s = smap_put(&rs->manual_seen, l->key, NULL);

				s->i = tl_max(s->i, r->clock);
				tlr_set(r, "applied", l->id);
			}
			/* on a Port with several neighbors the others are not shadowed (2.184, 2.189) */
			else if (NULL != pmap_get(&devices, r->port)->p)
				tlr_set(r, "ambiguous", 0);
			else
				tlr_set(r, "shadowed", l->id);
		}
		else if (0 != r->port && NULL != (l = tlr_holder(t, r->rport, 1)))
		{
			tlr_set(r, "shadowed", l->id);	/* a third party names an end of the manual link (9.4) */
			r->held = (int)1;
			zbx_vector_ptr_append(rest, r);
		}
		else
			zbx_vector_ptr_append(rest, r);
	}
	pmap_clear(&devices);
}

static char	*tlr_row_key(const tlr_row_t *r)
{
	return 0 != r->rport ? tl_pair_key(r->port, r->rport) : tl_dev_key(r->port, r->dev);
}

/* the wanted link of a row */
static void	tlr_want(tlr_t *rs, tlr_row_t *r, zbx_uint64_t rport)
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
		l->faded = r->gone;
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

/* 8.3: the row of the junction Q that names the Port of P */
static int	tlr_names_port(const tlr_row_t *r, const tlr_port_t *p)
{
	return 0 == r->unknown && 0 == r->held && r->dev == p->device && (0 == r->rport || r->rport == p->port);
}

/* 8.3 "A forwarding neighbor" (D237): a junction Q and the one Port P that shows only the Device of Q */
static void	tlr_forwarding(pmap_t *ports, const zbx_vector_uint64_t *ids)
{
	zbx_vector_ptr_t	junctions, fit;

	zbx_vector_ptr_create(&junctions);
	zbx_vector_ptr_create(&fit);
	for (int p = 0; p < ids->values_num; p++)
	{
		tlr_port_t	*q = (tlr_port_t *)pmap_get(ports, ids->values[p])->p;

		if (0 != q->junction && 0 != q->device)
			zbx_vector_ptr_append(&junctions, q);
	}
	/* first the number of junctions that each Port fits: a Port that fits two of them can't be matched */
	for (int pass = 0; 0 != junctions.values_num && pass < 2; pass++)
	{
		for (int j = 0; j < junctions.values_num; j++)
		{
			tlr_port_t	*q = (tlr_port_t *)junctions.values[j];
			int		num = 0;
			tlr_port_t	*one = NULL;

			for (int k = 0; k < q->rows.values_num; k++)
			{
				const tlr_row_t	*r = (const tlr_row_t *)q->rows.values[k];

				if (0 != r->unknown || 0 != r->held)
					continue;
				zbx_vector_ptr_clear(&fit);
				for (int p = 0; p < ids->values_num; p++)
				{
					tlr_port_t	*ps = (tlr_port_t *)pmap_get(ports, ids->values[p])->p;

					if (0 == ps->junction && 0 == ps->several && ps->dev == q->device &&
							(0 == ps->rport || ps->rport == q->port) &&
							0 != tlr_names_port(r, ps))
					{
						zbx_vector_ptr_append(&fit, ps);
					}
				}
				for (int f = 0; f < fit.values_num; f++)
				{
					if (fit.values[f] != one)
					{
						num++;
						one = (tlr_port_t *)fit.values[f];
					}
				}
			}
			if (1 != num)
				continue;
			if (0 == pass)
				one->fits++;
			else if (1 == one->fits)
			{
				one->forward = q;
				q->forward = one;
				one->rport = q->port;
			}
		}
	}
	zbx_vector_ptr_destroy(&junctions);
	zbx_vector_ptr_destroy(&fit);
}

/* does the claim of Q say the same as the claim of P, which names Q */
static int	tlr_agree(const tlr_port_t *p, const tlr_port_t *q)
{
	if (NULL != p->forward && p->forward == q)
		return 1;
	return 0 == q->junction && q->dev == p->device && (0 == q->rport || q->rport == p->port);
}

/* 8.3 "The ends disagree": a link that both ends name stands; else the claim that appeared last wins; the same        */
/* first_seen: the own row of the far Port. The claims are compared from the newest, a lost one blocks no other       */
static void	tlr_disagree(pmap_t *ports, const zbx_vector_uint64_t *ids)
{
	zbx_vector_ptr_t	claims;

	zbx_vector_ptr_create(&claims);
	for (int p = 0; p < ids->values_num; p++)
	{
		tlr_port_t	*ps = (tlr_port_t *)pmap_get(ports, ids->values[p])->p;
		pent_t		*oe;

		if (0 != ps->junction || 0 == ps->rport)
			continue;
		zbx_vector_ptr_append(&claims, ps);
		if (NULL != (oe = pmap_get(ports, ps->rport)) && 0 != tlr_agree(ps, (tlr_port_t *)oe->p))
		{
			ps->stands = 1;
			((tlr_port_t *)oe->p)->stands = 1;
		}
	}
	zbx_vector_ptr_sort(&claims, tlr_appeared_cmp);

	for (int i = 0; i < claims.values_num; i++)
	{
		tlr_port_t	*ps = (tlr_port_t *)claims.values[i], *q;
		pent_t		*oe;

		if (0 != ps->lost || NULL == (oe = pmap_get(ports, ps->rport)))
			continue;
		q = (tlr_port_t *)oe->p;
		if (0 != q->junction || 0 != q->lost || 0 != tlr_agree(ps, q))
			continue;
		if (0 == q->stands && (0 != ps->stands || ps->appeared > q->appeared))
			q->lost = 1;
		else
			ps->lost = 1;
	}
	zbx_vector_ptr_destroy(&claims);
}

/* model 8.1 (D239): the rows of one Port name several Ports of one Device: a link to the Device, the names of the  */
/* Ports, sorted, in far_port_hint                                                                                  */
static int	tlr_several_far_ports(tl_resolve_t *ctx, const tlr_port_t *ps, const zbx_vector_uint64_t *rports)
{
	zbx_vector_str_t	names;
	zbx_jv_t		*hint;
	char			*list = NULL;
	size_t			list_alloc = 0, list_offset = 0;
	int			ret = 0;

	zbx_vector_str_create(&names);
	for (int i = 0; i < rports->values_num; i++)
	{
		char	*name = NULL;

		if (SUCCEED != tl_port_name(&ctx->t, rports->values[i], &name))
		{
			zbx_free(name);
			goto out;
		}
		zbx_vector_str_append(&names, name);
	}
	zbx_vector_str_sort(&names, ZBX_DEFAULT_STR_COMPARE_FUNC);
	for (int i = 0; i < names.values_num; i++)
		zbx_snprintf_alloc(&list, &list_alloc, &list_offset, "%s%s", 0 == i ? "" : ", ", names.values[i]);
	hint = zbx_jv_obj();
	zbx_jv_set(hint, "rem_port", zbx_jv_str(ZBX_NULL2EMPTY_STR(list)));
	zbx_vector_ptr_append(&ctx->t.hints, hint);

	for (int i = 0; i < ps->rows.values_num; i++)
	{
		tlr_row_t	*r = (tlr_row_t *)ps->rows.values[i];

		r->reason = "several_far_ports";
		r->hint = hint;
		if (0 == r->gone)	/* the result of the row says the same */
		{
			ctx->t.cands[r->cand].device_level = 1;
			ctx->t.cands[r->cand].far_port_reason = "several_far_ports";
		}
	}
	ret = 1;
out:
	zbx_free(list);
	zbx_vector_str_clear_ext(&names, zbx_str_free);
	zbx_vector_str_destroy(&names);
	return ret;
}

/* the far Ports that a Port names: its one far Port, else those of its rows when it shows several */
static void	tlr_named_ports(const tlr_port_t *ps, zbx_vector_uint64_t *rports)
{
	if (0 != ps->rport)
	{
		vec_add_unique(rports, ps->rport);
		return;
	}
	if (0 == ps->several)
		return;
	for (int i = 0; i < ps->rows.values_num; i++)
	{
		const tlr_row_t	*r = (const tlr_row_t *)ps->rows.values[i];

		if (0 == r->unknown && 0 != r->rport && r->rport != r->port)
			vec_add_unique(rports, r->rport);
	}
}

/* 8.2 to 8.4 over one set of rows: the current ones, or the gone ones */
static int	tlr_resolve(tl_resolve_t *ctx, tlr_t *rs, const zbx_vector_ptr_t *rows, int gone)
{
	pmap_t			ports, claimants, newest_local;
	smap_t			newest_far;
	zbx_vector_uint64_t	ids, devices, rports;
	pent_t			*e;
	int			ret = 0;

	pmap_create(&ports, tlr_port_free);
	pmap_create(&claimants, NULL);
	pmap_create(&newest_local, NULL);
	smap_create(&newest_far, NULL);
	zbx_vector_uint64_create(&ids);
	zbx_vector_uint64_create(&devices);
	zbx_vector_uint64_create(&rports);

	/* 8.4: of the gone rows of one Port only the newest count, and of all rows that name one far end only the      */
	/* newest; a current row is newer than any gone one                                                             */
	for (int i = 0; 0 != gone && i < rs->rows.values_num; i++)
	{
		const tlr_row_t	*r = (const tlr_row_t *)rs->rows.values[i];
		sent_t		*s;
		zbx_int64_t	clock = 0 != r->gone ? r->clock : TL_I64_MAX;

		if (0 == r->port || (0 == r->dev && 0 == r->unknown))
			continue;
		s = smap_put(&newest_far, r->far, NULL);
		s->i = tl_max(s->i, clock);
		if (0 != r->gone)
		{
			e = pmap_put(&newest_local, r->port, NULL);
			e->i = tl_max(e->i, clock);
		}
	}

	for (int i = 0; i < rows->values_num; i++)
	{
		tlr_row_t	*r = (tlr_row_t *)rows->values[i];
		tlr_port_t	*ps;
		int		created;

		if (0 == r->port || (0 == r->dev && 0 == r->unknown))
			continue;
		if (0 != gone && (NULL != pmap_get(&rs->taken, r->port) || r->clock != pmap_get(&newest_local, r->port)->i ||
				r->clock != smap_get(&newest_far, r->far)->i))
		{
			continue;
		}
		e = pmap_put(&ports, r->port, &created);
		if (1 == created)
		{
			ps = (tlr_port_t *)zbx_calloc(NULL, 1, sizeof(tlr_port_t));
			ps->port = r->port;
			ps->device = tl_device_of(&ctx->t, r->port);
			zbx_vector_ptr_create(&ps->rows);
			e->p = ps;
		}
		zbx_vector_ptr_append(&((tlr_port_t *)e->p)->rows, r);
	}
	pmap_keys_sorted(&ports, &ids);

	/* 8.2: one Port from its rows */
	for (int p = 0; p < ids.values_num; p++)
	{
		tlr_port_t	*ps = (tlr_port_t *)pmap_get(&ports, ids.values[p])->p;
		int		unknown = 0, held = 0;

		TL_TICK();
		zbx_vector_uint64_clear(&devices);
		zbx_vector_uint64_clear(&rports);
		for (int i = 0; i < ps->rows.values_num; i++)
		{
			const tlr_row_t	*r = (const tlr_row_t *)ps->rows.values[i];

			ps->appeared = tl_max(ps->appeared, r->appeared);
			if (0 != r->unknown)
			{
				unknown++;
				continue;
			}
			vec_add_unique(&devices, r->dev);
			if (0 != r->held)
			{
				held = 1;
				continue;
			}
			if (0 != r->rport && r->rport != r->port)
				vec_add_unique(&rports, r->rport);
		}
		/* a Port that shows only unknown Devices has several neighbors too (model 8 "Terms") */
		ps->junction = 2 <= devices.values_num + unknown || (0 == devices.values_num && 0 != unknown);
		ps->dev = 1 == devices.values_num && 0 == held ? devices.values[0] : 0;
		ps->rport = 0 == ps->junction && 0 == held && 1 == rports.values_num ? rports.values[0] : 0;
		ps->several = 0 == ps->junction && 0 == held && 2 <= rports.values_num;
		/* one Device, named there by a third party's end of a manual link: its other rows of the Port go with it */
		for (int i = 0; 0 == gone && 0 != held && 0 == ps->junction && i < ps->rows.values_num; i++)
		{
			tlr_row_t	*r = (tlr_row_t *)ps->rows.values[i];

			for (int k = 0; 0 == r->held && k < ps->rows.values_num; k++)
			{
				const tlr_row_t	*h = (const tlr_row_t *)ps->rows.values[k];

				if (0 != h->held)
					tlr_set(r, "shadowed", h->edge_id);
			}
		}
		if (0 == gone)
			pmap_put(&rs->taken, ps->port, NULL);
	}

	/* 8.2: the Ports of the far Device that name a Port with several far Ports: when exactly one does, it is the far */
	/* Port (8.1); else the link is to the Device. A Port names another when any of its rows does, also when it    */
	/* shows several far Ports itself; all of them are counted before any Port is decided                          */
	for (int p = 0; p < ids.values_num; p++)
	{
		tlr_port_t	*x = (tlr_port_t *)pmap_get(&ports, ids.values[p])->p;

		TL_TICK();
		zbx_vector_uint64_clear(&rports);
		tlr_named_ports(x, &rports);
		for (int i = 0; i < rports.values_num; i++)
		{
			const pent_t	*oe = pmap_get(&ports, rports.values[i]);
			tlr_port_t	*t;

			if (NULL == oe)
				continue;
			t = (tlr_port_t *)oe->p;
			if (0 != t->several && x->device == t->dev)
			{
				t->namers++;
				t->namer = x->port;
				t->namer_several = x->several;
			}
		}
	}
	/* a Port that shows several far Ports, has no single namer and names a Port that two or more name: it makes  */
	/* no second link (its far Port is that one, and 8.3 below gives its rows ambiguous)                           */
	for (int p = 0; p < ids.values_num; p++)
	{
		tlr_port_t	*ps = (tlr_port_t *)pmap_get(&ports, ids.values[p])->p;

		TL_TICK();
		if (0 == ps->several || 0 != ps->namers)
			continue;
		zbx_vector_uint64_clear(&rports);
		tlr_named_ports(ps, &rports);
		for (int i = 0; 0 == ps->crowded && i < rports.values_num; i++)
		{
			const pent_t		*oe = pmap_get(&ports, rports.values[i]);
			const tlr_port_t	*q = NULL == oe ? NULL : (const tlr_port_t *)oe->p;

			if (NULL != q && 0 != q->several && 2 <= q->namers && ps->device == q->dev &&
					ps->dev == q->device)
			{
				ps->crowded = q->port;
			}
		}
	}
	for (int p = 0; p < ids.values_num; p++)
	{
		tlr_port_t	*ps = (tlr_port_t *)pmap_get(&ports, ids.values[p])->p;

		TL_TICK();
		if (0 == ps->several)
			continue;
		/* the only namer: with one far Port its own claim makes the link and this Port's rows join it; with     */
		/* several it makes no claim by itself, so this Port names it                                            */
		if (1 == ps->namers || 0 != ps->crowded)
		{
			ps->several = 0;
			if (0 != ps->crowded)
				ps->rport = ps->crowded;
			else if (0 != ps->namer_several)
				ps->rport = ps->namer;
			continue;
		}
		zbx_vector_uint64_clear(&rports);
		tlr_named_ports(ps, &rports);
		if (0 == tlr_several_far_ports(ctx, ps, &rports))
			goto out;
	}

	tlr_forwarding(&ports, &ids);
	tlr_disagree(&ports, &ids);
	for (int p = 0; p < ids.values_num; p++)
	{
		const tlr_port_t	*ps = (const tlr_port_t *)pmap_get(&ports, ids.values[p])->p;

		if (0 == ps->junction && 0 != ps->rport && 0 == ps->lost)
			pmap_put(&claimants, ps->rport, NULL)->i++;
	}

	/* 8.3: the two ends; port-level claims first, so that a claim without a far Port can join the link */
	for (int pass = 0; pass < 2; pass++)
	{
		for (int p = 0; p < ids.values_num; p++)
		{
			tlr_port_t	*ps = (tlr_port_t *)pmap_get(&ports, ids.values[p])->p, *q = NULL;
			tl_link_t	*frozen;
			const char	*outcome = NULL;
			zbx_uint64_t	blocker = 0;
			pent_t		*oe;

			TL_TICK();
			if (0 != ps->junction)
			{
				if (0 != pass)
					continue;
				if (0 == gone)
					zbx_jv_inc(ctx->t.summary, "ports_ambiguous", 1);
				for (int i = 0; 0 == gone && i < ps->rows.values_num; i++)
				{
					tlr_row_t	*r = (tlr_row_t *)ps->rows.values[i];

					/* the row that names the forwarding neighbor gets the link from that end */
					if (0 == r->unknown && 0 == r->held &&
							(NULL == ps->forward || 0 == tlr_names_port(r, ps->forward)))
						tlr_set(r, "ambiguous", 0);
				}
				continue;
			}
			if (0 == ps->dev || (0 == pass) != (0 != ps->rport))
				continue;

			if (0 != ps->lost)
			{
				outcome = "conflict";
				blocker = ps->rport;
			}
			else if (0 != ps->rport)
			{
				q = NULL == (oe = pmap_get(&ports, ps->rport)) ? NULL : (tlr_port_t *)oe->p;
				/* a taken far Port makes no faded link, but the other end of the same one adds its rows */
				if (0 != gone && NULL != pmap_get(&rs->taken, ps->rport))
				{
					const tlr_link_t	*l = NULL;

					if (NULL != (oe = pmap_get(&rs->link_of_port, ps->port)))
						l = (const tlr_link_t *)rs->links.values[oe->i - 1];

					if (NULL == l || 0 == l->faded || 0 != l->device_level ||
							(l->a != ps->rport && l->b != ps->rport))
					{
						continue;
					}
				}
				/* 8.2 (D239): a Port that the far Port names among several makes no second link */
				if (NULL != q && 0 != q->several && ps->device == q->dev && ps->dev == q->device)
				{
					outcome = "ambiguous";
				}
				else if (NULL != q && 0 != q->junction)
				{
					if (q->forward != ps)
						outcome = "ambiguous";
				}
				else if ((NULL == q || 0 == q->rport || 0 != q->lost) &&
						2 <= pmap_get(&claimants, ps->rport)->i)
				{
					outcome = "ambiguous";
				}
			}

			frozen = tlr_holder(&ctx->t, ps->port, 0);
			if (NULL == frozen)
				frozen = tlr_holder(&ctx->t, ps->rport, 0);

			for (int i = 0; i < ps->rows.values_num; i++)
			{
				tlr_row_t	*r = (tlr_row_t *)ps->rows.values[i];

				if (NULL != outcome)
				{
					if (0 == gone)
					{
						tlr_set(r, outcome, 0);
						r->blocker = blocker;
					}
					continue;
				}
				if (NULL != frozen)
				{
					char	*key = tlr_row_key(r);

					tlr_set(r, 0 == strcmp(key, frozen->key) ? "applied" : "conflict", frozen->id);
					zbx_free(key);
					continue;
				}
				if (0 == gone)
					tlr_set(r, "applied", 0);
				if (0 != pass && NULL != (oe = pmap_get(&rs->link_of_port, ps->port)))
				{
					tlr_link_t	*l = (tlr_link_t *)rs->links.values[oe->i - 1];

					/* the other end names this Port: the link is port-level */
					if (0 == l->device_level && tl_device_of(&ctx->t, l->a == ps->port ? l->b : l->a) == ps->dev)
					{
						zbx_vector_ptr_append(&l->rows, r);
						r->link = (int)oe->i - 1;
						continue;
					}
				}
				tlr_want(rs, r, ps->rport);
			}
			/* the row of the junction at the far end that names this Port */
			if (NULL == outcome && NULL == frozen && NULL != q && 0 != q->junction)
			{
				for (int i = 0; i < q->rows.values_num; i++)
				{
					tlr_row_t	*r = (tlr_row_t *)q->rows.values[i];
					oe = pmap_get(&rs->link_of_port, ps->port);

					if (0 == tlr_names_port(r, ps) || NULL == oe)
						continue;
					if (0 == gone)
						tlr_set(r, "applied", 0);
					zbx_vector_ptr_append(&((tlr_link_t *)rs->links.values[oe->i - 1])->rows, r);
					r->link = (int)oe->i - 1;
				}
			}
		}
	}
	ret = 1;
out:
	pmap_clear(&ports);
	pmap_clear(&claimants);
	pmap_clear(&newest_local);
	smap_clear(&newest_far);
	zbx_vector_uint64_destroy(&ids);
	zbx_vector_uint64_destroy(&devices);
	zbx_vector_uint64_destroy(&rports);
	return ret;
}

/* discovered_via: the first source of the rows of a link, lldp, cdp, then the others by name */
static int	tl_source_rank(const char *source)
{
	return 0 == strcmp(source, "lldp") ? 0 : (0 == strcmp(source, "cdp") ? 1 : 2);
}

static zbx_jv_t	*tlr_attrs(const tlr_link_t *l)
{
	zbx_jv_t	*attrs = zbx_jv_obj();
	const char	*via = NULL, *reason = NULL;
	const zbx_jv_t	*hint = NULL;
	zbx_int64_t	seen = 0;

	for (int i = 0; i < l->rows.values_num; i++)
	{
		const tlr_row_t	*r = (const tlr_row_t *)l->rows.values[i];

		if (NULL == via || tl_source_rank(r->source) < tl_source_rank(via) ||
				(tl_source_rank(r->source) == tl_source_rank(via) && 0 > strcmp(r->source, via)))
			via = r->source;
		seen = tl_max(seen, r->clock);
		if (0 != l->device_level && NULL == reason)
		{
			reason = r->reason;
			hint = r->hint;
		}
		/* LLDP and CDP of one end name different far Ports, the other end names the Port: the link says so (8.1) */
		else if (0 == l->device_level && NULL != r->hint && NULL != r->reason &&
				0 == strcmp(r->reason, "lldp_cdp_ports_differ") && NULL == zbx_jv_get(attrs, "ports_differ"))
		{
			zbx_jv_set(attrs, "ports_differ", zbx_jv_clone(r->hint));
		}
	}
	zbx_jv_set(attrs, "discovered_via", zbx_jv_str(via));
	if (0 != l->device_level)
	{
		zbx_jv_set(attrs, "far_port_reason", zbx_jv_str(ZBX_NULL2EMPTY_STR(reason)));
		if (NULL != hint && 0 < zbx_jv_len(hint))
			zbx_jv_set(attrs, "far_port_hint", zbx_jv_clone(hint));
	}
	zbx_jv_set(attrs, "last_seen", zbx_jv_int(seen));
	if (0 != l->faded)
		zbx_jv_set(attrs, "faded", zbx_jv_bool(1));
	return attrs;
}

/* 8.6: a stored discovered link that a wanted link of the other precision takes over: the same near Port and far */
/* Device, one of the two without a far Port; 0 = none                                                            */
static zbx_uint64_t	tlr_reused(tl_resolve_t *ctx, const tlr_t *rs, const tlr_link_t *l, pmap_t *taken)
{
	zbx_uint64_t	id = 0, device;

	if (NULL != smap_get(&ctx->t.link_by_key, l->key))
	{
		const tl_link_t	*exact = tl_link_get(&ctx->t, (zbx_uint64_t)smap_get(&ctx->t.link_by_key, l->key)->i);

		if (NULL != exact && 0 == exact->manual && 0 == exact->deleted)
			return 0;
	}

	for (int side = 0; side < (0 != l->device_level ? 1 : 2); side++)
	{
		zbx_uint64_t			port = 0 == side ? l->a : l->b;
		const zbx_vector_uint64_t	*bp = pmap_vec_get(&ctx->t.by_port, port);

		/* the Device that a link with `port` as its near Port goes to */
		device = 0 != l->device_level ? l->b : tl_device_of(&ctx->t, 0 == side ? l->b : l->a);

		for (int i = 0; NULL != bp && i < bp->values_num; i++)
		{
			const tl_link_t	*o = tl_link_get(&ctx->t, bp->values[i]);
			int		same;

			if (NULL == o || 0 != o->manual || 0 != o->deleted || o->device_level == l->device_level ||
					NULL != smap_get(&ctx->t.frozen, o->key) ||
					NULL != smap_get((smap_t *)&rs->link_of_key, o->key) || NULL != pmap_get(taken, o->id))
			{
				continue;
			}
			if (0 != l->device_level)
				same = device == tl_device_of(&ctx->t, o->a == port ? o->b : o->a);
			else
				same = o->a == port && o->b == device;
			if (0 != same && (0 == id || o->id < id))
				id = o->id;
		}
	}

	if (0 != id)
		pmap_put(taken, id, NULL);

	return id;
}

/* the stored link gets new ends and values; its id and acknowledgments stay */
static int	tlr_move(tl_resolve_t *ctx, zbx_uint64_t id, zbx_uint64_t src, zbx_uint64_t dst_device,
		zbx_uint64_t dst_port, const zbx_jv_t *attrs)
{
	tl_link_t	*o = tl_link_get(&ctx->t, id);
	char		*set = zbx_topology_link_set(ctx->t.db, attrs, 0 != dst_port), port[32];
	int		ret;

	if (0 == dst_port)
		zbx_strlcpy(port, "null", sizeof(port));
	else
		zbx_snprintf(port, sizeof(port), ZBX_FS_UI64, dst_port);
	zbx_topology_store_forget_observations(ctx->run, 0);
	ret = zbx_dbconn_execute(ctx->t.db, "update topo_link set src_portid=" ZBX_FS_UI64 ",dst_deviceid=" ZBX_FS_UI64
			",dst_portid=%s,%s,updated_at=%d where topo_linkid=" ZBX_FS_UI64, src, dst_device, port, set,
			ctx->run->now, id);
	zbx_free(set);
	tl_edge_attrs_forget(&ctx->t, id);

	o->device_level = 0 == dst_port;
	o->a = src;
	o->b = 0 == dst_port ? dst_device : dst_port;
	zbx_free(o->key);
	o->key = 0 != o->device_level ? tl_dev_key(o->a, o->b) : tl_pair_key(o->a, o->b);
	o->occ[0] = o->a;
	o->occ[1] = o->b;
	o->n_occ = 0 != o->device_level ? 1 : 2;

	return ZBX_DB_OK > ret ? FAIL : SUCCEED;
}

/* as TL_TICK(), where the caller has lists to free: the run that is interrupted leaves through `out` */
#define TLR_TICK_OUT()								\
	do									\
	{									\
		if (1 != zbx_topology_run_tick(ctx->run))			\
		{								\
			ctx->ret = SUCCEED;					\
			goto out;						\
		}								\
		if (0 != ctx->t.failed)						\
			goto out;						\
	}									\
	while (0)

/* 8.6: the wanted links against the stored ones: equal ends keep their id, new ones are inserted, others deleted */
static int	tlr_write(tl_resolve_t *ctx, tlr_t *rs)
{
	zbx_vector_ptr_t	order;
	pmap_t			taken;		/* stored links that a wanted link of the other precision takes over */
	zbx_vector_uint64_t	reuse;		/* by the position in `order`: the id of that link, 0 = none */
	int			ret = 0;

	zbx_vector_ptr_create(&order);
	pmap_create(&taken, NULL);
	zbx_vector_uint64_create(&reuse);

	zbx_vector_ptr_append_array(&order, rs->links.values, rs->links.values_num);
	zbx_vector_ptr_sort(&order, tlr_link_cmp);
	/* 8.6: the far Port becomes known or is not known any more: the same near Port and Device, one of the two */
	/* without a far Port. It is the same link, so it is found before anything is deleted                      */
	for (int k = 0; k < order.values_num; k++)
	{
		TLR_TICK_OUT();
		zbx_vector_uint64_append(&reuse, tlr_reused(ctx, rs, (const tlr_link_t *)order.values[k], &taken));
	}

	for (int i = 0; i < ctx->t.links.values_num; i++)
	{
		tl_link_t	*l = (tl_link_t *)ctx->t.links.values[i];

		TLR_TICK_OUT();
		if (0 != l->manual)
		{
			/* 8.9: the last time a row named the other end; none: the link is not reported */
			zbx_jv_t	*attrs = tl_edge_attrs(&ctx->t, l->id);
			sent_t		*s = smap_get(&rs->manual_seen, l->key);
			int		changed = 0, r = SUCCEED;

			if (NULL != s && zbx_jv_get_int(attrs, "last_seen", 0) != s->i)
			{
				zbx_jv_set(attrs, "last_seen", zbx_jv_int(s->i));
				changed = 1;
			}
			else if (NULL == s && zbx_jv_has(attrs, "last_seen"))
			{
				zbx_jv_del(attrs, "last_seen");
				changed = 1;
			}
			if (0 != changed)
				r = tl_set_attrs(&ctx->t, l->id, attrs, 0 == l->device_level);
			zbx_jv_free(attrs);
			if (SUCCEED != r)
				goto out;
			continue;
		}
		if (NULL != smap_get(&ctx->t.frozen, l->key) || NULL != smap_get(&rs->link_of_key, l->key) ||
				NULL != pmap_get(&taken, l->id))
		{
			continue;
		}
		if (SUCCEED != tl_delete_edge(&ctx->t, l->id))
			goto out;
		l->deleted = 1;
		zbx_jv_inc(ctx->t.summary, "links_removed", 1);
	}
	/* 8.6, the order of the unique keys: deleted above; then the far Ports that become unknown, the other */
	/* updates, the new links                                                                              */
	for (int pass = 0; pass < 3; pass++)
	{
		for (int k = 0; k < order.values_num; k++)
		{
			tlr_link_t	*l = (tlr_link_t *)order.values[k];
			sent_t		*lk = smap_get(&ctx->t.link_by_key, l->key);
			tl_link_t	*existing = NULL == lk ? NULL : tl_link_get(&ctx->t, (zbx_uint64_t)lk->i);
			zbx_uint64_t	dst_device, dst_port = 0 != l->device_level ? 0 : l->b;
			zbx_jv_t	*attrs, *wanted;
			char		*error = NULL;
			int		moved = 0;

			TLR_TICK_OUT();
			/* a manual link holds its Ports, so no wanted link has its ends */
			if (NULL != existing && (0 != existing->deleted || 0 != existing->manual))
				existing = NULL;
			if (NULL == existing && 0 != reuse.values[k])
			{
				existing = tl_link_get(&ctx->t, reuse.values[k]);
				moved = 1;
			}
			if ((0 == pass && (0 == moved || 0 == l->device_level)) ||
					(1 == pass && (NULL == existing || (0 != moved && 0 != l->device_level))) ||
					(2 == pass && NULL != existing))
			{
				continue;
			}
			dst_device = 0 != l->device_level ? l->b : tl_device_of(&ctx->t, l->b);
			attrs = tlr_attrs(l);
			wanted = zbx_topology_link_canonical(attrs, 0 == l->device_level);
			if (NULL != existing)
			{
				zbx_jv_t	*before = tl_edge_attrs(&ctx->t, existing->id);
				int		r = SUCCEED;

				if (0 != l->faded && 0 == zbx_jv_has(before, "faded"))
					zbx_jv_inc(ctx->t.summary, "links_faded", 1);
				if (0 != moved)
					r = tlr_move(ctx, existing->id, l->a, dst_device, dst_port, wanted);
				else if (0 == zbx_jv_equal(wanted, before))
					r = tl_set_attrs(&ctx->t, existing->id, wanted, 0 == l->device_level);
				zbx_jv_free(before);
				zbx_jv_free(attrs);
				zbx_jv_free(wanted);
				if (SUCCEED != r)
					goto out;
				l->edge_id = existing->id;
				continue;
			}
			if (SUCCEED != zbx_topology_store_validate_link(ctx->run, l->a, dst_device, dst_port, attrs, &error))
			{
				zabbix_log(LOG_LEVEL_WARNING, "topology: %s", ZBX_NULL2STR(error));
				zbx_free(error);
			}
			else
			{
				if (0 == (l->edge_id = tl_insert_edge(&ctx->t, l->a, dst_device, dst_port, wanted)))
				{
					zbx_jv_free(attrs);
					zbx_jv_free(wanted);
					goto out;
				}
				zbx_jv_inc(ctx->t.summary, "links_created", 1);
				if (0 != l->faded)
					zbx_jv_inc(ctx->t.summary, "links_faded", 1);
			}
			zbx_jv_free(attrs);
			zbx_jv_free(wanted);
		}
	}
	ret = 1;
out:
	zbx_vector_ptr_destroy(&order);
	zbx_vector_uint64_destroy(&reuse);
	pmap_clear(&taken);
	return ret;
}

/* first_seen of the rows of the candidates */
static int	tlr_load_appeared(tl_resolve_t *ctx, pmap_t *appeared)
{
	if (NULL == (ctx->result = zbx_dbconn_select(ctx->t.db, "select topo_lld_rowid,first_seen from topo_lld_row"
			" where section=2 and disabled=0")))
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
	tlr_t			rs;
	pmap_t			appeared;
	zbx_vector_ptr_t	now, past, rest;
	int			ret = 0;

	zbx_vector_ptr_create(&rs.rows);
	zbx_vector_ptr_create(&rs.links);
	zbx_vector_ptr_create(&now);
	zbx_vector_ptr_create(&past);
	zbx_vector_ptr_create(&rest);
	smap_create(&rs.link_of_key, NULL);
	smap_create(&rs.manual_seen, NULL);
	pmap_create(&rs.link_of_port, NULL);
	pmap_create(&rs.taken, NULL);
	pmap_create(&appeared, NULL);
	if (0 == tlr_load_appeared(ctx, &appeared))
		goto out;

	for (int i = 0; i < ctx->n; i++)
	{
		tl_cand_t	*c = &ctx->t.cands[i];
		tlr_row_t	*r;
		/* a neighbor whose Device is not known: over the port limit, or its key is on several Devices */
		int		unknown = 0 != c->gone ? c->unknown : (NULL != c->pre_outcome &&
					(0 == strcmp(c->pre_outcome, "port_limit") ||
					0 == strcmp(c->pre_outcome, "ambiguous")));

		if (NULL != c->pre_outcome)
			tl_res_set(&ctx->t, i, c->pre_outcome, 0);
		else if (NULL == c->ekey)
			tl_res_set(&ctx->t, i, "device_only", 0);
		if (0 == c->local_port_id || (0 == unknown && ((0 == c->gone && NULL != c->pre_outcome) ||
				NULL == c->ekey)))
		{
			continue;
		}
		r = (tlr_row_t *)zbx_calloc(NULL, 1, sizeof(tlr_row_t));
		r->port = c->local_port_id;
		r->dev = 0 != unknown ? 0 : c->remote_device_id;
		r->rport = 0 != c->device_level || 0 != unknown ? 0 : c->remote_port_id;
		r->source = c->source;
		r->reason = c->far_port_reason;
		r->hint = c->hint;
		r->clock = c->clock;
		r->gone = c->gone;
		if (NULL != pmap_get(&appeared, c->row_id))
			r->appeared = pmap_get(&appeared, c->row_id)->i;
		/* an unknown Device is no far end of another row */
		r->far = 0 != unknown ? zbx_dsprintf(NULL, "?%d", i) : (0 != r->rport ?
				zbx_dsprintf(NULL, ZBX_FS_UI64, r->rport) :
				zbx_dsprintf(NULL, ZBX_FS_UI64 "|%s", r->dev, c->rem_port));
		r->cand = i;
		r->unknown = unknown;
		r->link = -1;
		zbx_vector_ptr_append(&rs.rows, r);
		zbx_vector_ptr_append(0 != r->gone ? &past : &now, r);
	}

	/* a manual link (8.5) and a link of a reporter that the run leaves out (8.6) hold their Ports */
	for (int i = 0; i < ctx->t.links.values_num; i++)
	{
		tl_link_t	*l = (tl_link_t *)ctx->t.links.values[i];

		for (int k = 0; (0 != l->manual || NULL != smap_get(&ctx->t.frozen, l->key)) && k < l->n_occ; k++)
			pmap_put(&rs.taken, l->occ[k], NULL);
	}
	tlr_manual_rows(&ctx->t, &rs, &now, &rest);
	if (0 == tlr_resolve(ctx, &rs, &rest, 0) || 0 == tlr_resolve(ctx, &rs, &past, 1))
		goto out;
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
		if (0 != r->unknown)
			continue;
		if (0 != r->gone)
			ctx->t.res[r->cand].edge_id = r->edge_id;	/* the faded link that the row makes */
		else if (NULL != r->outcome)
			tl_res_set(&ctx->t, r->cand, r->outcome, r->edge_id);
	}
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
	{
		zbx_free(((tlr_row_t *)rs.rows.values[i])->far);
		zbx_free(rs.rows.values[i]);
	}
	zbx_vector_ptr_destroy(&rs.rows);
	zbx_vector_ptr_destroy(&rs.links);
	zbx_vector_ptr_destroy(&now);
	zbx_vector_ptr_destroy(&past);
	zbx_vector_ptr_destroy(&rest);
	smap_clear(&rs.link_of_key);
	smap_clear(&rs.manual_seen);
	pmap_clear(&rs.link_of_port);
	pmap_clear(&rs.taken);
	pmap_clear(&appeared);
	return ret;
}

/* 8. observations mirror the rows: one result per row that is not disabled, the gone rows included */
static int	tl_resolve_observations(tl_resolve_t *ctx)
{
	zbx_topology_run_t	*run = ctx->run;
	zbx_vector_uint64_t	touched, itemids, stale;

	zbx_vector_uint64_create(&touched);
	for (int i = 0; i < ctx->n; i++)
	{
		const tl_cand_t	*c = &ctx->t.cands[i];
		const char	*outcome = ctx->t.res[i].outcome, *precision, *reason;
		zbx_uint64_t	oid;

		if (1 != zbx_topology_run_tick(run))
		{
			zbx_vector_uint64_destroy(&touched);
			ctx->ret = SUCCEED;
			return 0;
		}
		precision = NULL != c->pre_outcome ? NULL : (0 != c->device_level ? "device" : "port");
		if (NULL != c->pre_outcome && 0 == strcmp(c->pre_outcome, "local_port_unresolved"))
			reason = c->unresolved_reason;
		else
			reason = 0 != c->device_level ? c->far_port_reason : NULL;
		oid = zbx_topology_store_observation(run, c->itemid, c->local_port_ref, c->local_port_id,
				c->remote_key, c->remote_attrs, outcome, ctx->t.res[i].edge_id, c->remote_device_id,
				(int)c->clock, precision, reason, c->row_id);
		if (0 == oid)
		{
			/* task 160 (D45 item 2): the rule was deleted in Zabbix while the run worked */
			zbx_db_result_t	r2 = zbx_dbconn_select(ctx->t.db, "select 1 from items where itemid=" ZBX_FS_UI64,
					c->itemid);
			int		exists;

			if (NULL == r2)
				goto fail;
			exists = NULL != zbx_db_fetch(r2);
			zbx_db_free_result(r2);
			if (0 != exists)
				goto fail;
			zbx_jv_inc(ctx->t.summary, "observations_rule_deleted", 1);
			continue;
		}
		zbx_vector_uint64_append(&touched, oid);
		zbx_jv_inc(zbx_jv_obj_at(ctx->t.summary, "neighbors"), outcome, 1);
	}
	zbx_vector_uint64_sort(&touched, ZBX_DEFAULT_UINT64_COMPARE_FUNC);

	/* the results of the rules of the run that no row gave: of disabled rows; one statement for all rules */
	zbx_vector_uint64_create(&itemids);
	zbx_vector_uint64_create(&stale);
	for (int k = 0; NULL != run->neighbor_snapshots && k < zbx_jv_len(run->neighbor_snapshots); k++)
	{
		zbx_uint64_t	itemid;

		ZBX_STR2UINT64(itemid, zbx_jv_key_at(run->neighbor_snapshots, k));
		zbx_vector_uint64_append(&itemids, itemid);
	}
	zbx_vector_uint64_sort(&itemids, ZBX_DEFAULT_UINT64_COMPARE_FUNC);
	if (0 != itemids.values_num)
	{
		char	*sql = NULL;
		size_t	sql_alloc = 0, sql_offset = 0;

		zbx_strcpy_alloc(&sql, &sql_alloc, &sql_offset, "select o.row_id from topo_link_state o"
				" join topo_lld_row r on r.topo_lld_rowid=o.row_id where");
		zbx_db_add_condition_alloc(&sql, &sql_alloc, &sql_offset, "r.itemid", itemids.values,
				itemids.values_num);
		ctx->result = zbx_dbconn_select(ctx->t.db, "%s order by o.row_id", sql);
		zbx_free(sql);
		if (NULL == ctx->result)
			goto fail2;
		while (NULL != (ctx->row = zbx_db_fetch(ctx->result)))
		{
			zbx_uint64_t	oid;

			ZBX_STR2UINT64(oid, ctx->row[0]);
			if (FAIL == zbx_vector_uint64_bsearch(&touched, oid, ZBX_DEFAULT_UINT64_COMPARE_FUNC))
				zbx_vector_uint64_append(&stale, oid);
		}
		zbx_db_free_result(ctx->result);
	}
	/* model 7.3, 8.7: a reporter that is skipped by its identity has no results; its rows are not read, so none   */
	/* was touched                                                                                                  */
	zbx_vector_uint64_clear(&itemids);
	{
		const zbx_jv_t	*skipped = zbx_jv_get(ctx->t.summary, "reporters_skipped_list");

		for (int k = 0; NULL != skipped && k < zbx_jv_len(skipped); k++)
		{
			const zbx_jv_t	*entry = zbx_jv_val_at(skipped, k);
			const char	*why = zbx_jv_get_str(entry, "reason", "");

			if (0 == strcmp(why, "identity_ambiguous") || 0 == strcmp(why, "identity_missing"))
				zbx_vector_uint64_append(&itemids, (zbx_uint64_t)zbx_jv_get_int(entry, "hostid", 0));
		}
	}
	zbx_vector_uint64_sort(&itemids, ZBX_DEFAULT_UINT64_COMPARE_FUNC);
	if (0 != itemids.values_num)	/* host IDs here */
	{
		char	*sql = NULL;
		size_t	sql_alloc = 0, sql_offset = 0;

		zbx_strcpy_alloc(&sql, &sql_alloc, &sql_offset, "select o.row_id from topo_link_state o"
				" join topo_lld_row r on r.topo_lld_rowid=o.row_id join items i on i.itemid=r.itemid"
				" where");
		zbx_db_add_condition_alloc(&sql, &sql_alloc, &sql_offset, "i.hostid", itemids.values,
				itemids.values_num);
		ctx->result = zbx_dbconn_select(ctx->t.db, "%s order by o.row_id", sql);
		zbx_free(sql);
		if (NULL == ctx->result)
			goto fail2;
		while (NULL != (ctx->row = zbx_db_fetch(ctx->result)))
		{
			zbx_uint64_t	oid;

			ZBX_STR2UINT64(oid, ctx->row[0]);
			zbx_vector_uint64_append(&stale, oid);
		}
		zbx_db_free_result(ctx->result);
	}
	zbx_vector_uint64_sort(&stale, ZBX_DEFAULT_UINT64_COMPARE_FUNC);
	zbx_vector_uint64_uniq(&stale, ZBX_DEFAULT_UINT64_COMPARE_FUNC);
	for (int s = 0; s < stale.values_num; s += 500)
	{
		char	*sql = NULL;
		size_t	sql_alloc = 0, sql_offset = 0;
		int	cnt = stale.values_num - s < 500 ? stale.values_num - s : 500, r;

		zbx_strcpy_alloc(&sql, &sql_alloc, &sql_offset, "delete from topo_link_state where");
		zbx_db_add_condition_alloc(&sql, &sql_alloc, &sql_offset, "row_id", stale.values + s, cnt);
		r = zbx_dbconn_execute(ctx->t.db, "%s", sql);
		zbx_topology_store_forget_observations(run, 0);
		zbx_free(sql);
		if (ZBX_DB_OK > r)
			goto fail2;
	}
	zbx_vector_uint64_destroy(&touched);
	zbx_vector_uint64_destroy(&itemids);
	zbx_vector_uint64_destroy(&stale);
	return 1;
fail2:
	zbx_vector_uint64_destroy(&itemids);
	zbx_vector_uint64_destroy(&stale);
fail:
	zbx_vector_uint64_destroy(&touched);
	return 0;
}

/* 9. diagnostics */
static int	tl_resolve_diagnostics(tl_resolve_t *ctx)
{
	zbx_topology_run_t	*run = ctx->run;

	/* 9. diagnostics */
	zbx_jv_set(ctx->t.summary, "links_port_unknown", zbx_jv_int(0));
	zbx_jv_set(ctx->t.summary, "port_unknown_reasons", zbx_jv_arr());	/* PHP `[]` until a reason is counted */
	if (NULL == (ctx->result = zbx_dbconn_select(ctx->t.db, "select " ZBX_TOPOLOGY_LINK_FIELDS " from topo_link"
			" where dst_portid is null")))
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
		attrs = zbx_topology_link_attrs(ctx->row);
		zbx_jv_inc(ctx->t.summary, "links_port_unknown", 1);
		reason = zbx_jv_get_str(attrs, "far_port_reason", "unknown");
		reasons = zbx_jv_get(ctx->t.summary, "port_unknown_reasons");
		if (ZBX_JV_OBJ != zbx_jv_type(reasons))
			reasons = zbx_jv_set(ctx->t.summary, "port_unknown_reasons", zbx_jv_obj());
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

	/* 8.7: what no row names any more goes, in the transaction of the links */
	if (0 == run->stopped && SUCCEED != zbx_topology_life_apply(run, ctx->t.db))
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

	if (NULL == (result = zbx_dbconn_select(run->db, "select " ZBX_TOPOLOGY_LINK_FIELDS " from topo_link"
			" where discovered_via='manual'")))
		goto out;
	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_uint64_t	id, src, dst;
		tl_manual_t	*m;

		if (1 != zbx_topology_run_tick(run))
		{
			zbx_db_free_result(result);
			count = 0;
			goto out;
		}
		ZBX_STR2UINT64(id, row[0]);
		ZBX_STR2UINT64(src, row[1]);
		m = (tl_manual_t *)zbx_malloc(NULL, sizeof(tl_manual_t));
		zbx_vector_uint64_create(&m->ack);
		zbx_vector_uint64_create(&m->end_ports);
		zbx_vector_uint64_create(&m->end_devices);
		/* the Ports and Devices the manual link itself joins (device ids of ports are read after the loop) */
		zbx_vector_uint64_append(&m->end_ports, src);
		ZBX_STR2UINT64(dst, row[2]);
		zbx_vector_uint64_append(&m->end_devices, dst);
		if (SUCCEED != zbx_db_is_null(row[3]))
		{
			ZBX_STR2UINT64(dst, row[3]);
			zbx_vector_uint64_append(&m->end_ports, dst);
		}
		pmap_put(&manuals, id, NULL)->p = m;
	}
	zbx_db_free_result(result);

	if (NULL == (result = zbx_dbconn_select(run->db, "select topo_linkid,topo_deviceid from topo_link_ack")))
		goto out;
	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_uint64_t	id, device;
		const pent_t	*e;

		ZBX_STR2UINT64(id, row[0]);
		ZBX_STR2UINT64(device, row[1]);
		if (NULL != (e = pmap_get(&manuals, id)))
			zbx_vector_uint64_append(&((tl_manual_t *)e->p)->ack, device);
	}
	zbx_db_free_result(result);

	/* the Device of every end Port, in one statement */
	{
		zbx_hashset_iter_t	iter;
		pent_t			*e;
		zbx_vector_uint64_t	ids;
		pmap_t			device_of;
		char			*sql = NULL;
		size_t			sql_alloc = 0, sql_offset = 0;

		zbx_vector_uint64_create(&ids);
		zbx_hashset_iter_reset(&manuals.set, &iter);
		while (NULL != (e = (pent_t *)zbx_hashset_iter_next(&iter)))
		{
			const tl_manual_t	*m = (const tl_manual_t *)e->p;

			for (int k = 0; k < m->end_ports.values_num; k++)
				zbx_vector_uint64_append(&ids, m->end_ports.values[k]);
		}
		if (0 != ids.values_num)
		{
			zbx_vector_uint64_sort(&ids, ZBX_DEFAULT_UINT64_COMPARE_FUNC);
			zbx_vector_uint64_uniq(&ids, ZBX_DEFAULT_UINT64_COMPARE_FUNC);
			zbx_strcpy_alloc(&sql, &sql_alloc, &sql_offset, "select id,device_id from topo_nodes"
					" where type='port' and device_id is not null and");
			zbx_db_add_condition_alloc(&sql, &sql_alloc, &sql_offset, "id", ids.values, ids.values_num);
			result = zbx_dbconn_select(run->db, "%s", sql);
			zbx_free(sql);
			if (NULL == result)
			{
				zbx_vector_uint64_destroy(&ids);
				goto out;
			}
			pmap_create(&device_of, NULL);
			while (NULL != (row = zbx_db_fetch(result)))
			{
				zbx_uint64_t	id;

				ZBX_STR2UINT64(id, row[0]);
				pmap_put(&device_of, id, NULL)->i = (zbx_int64_t)strtoull(row[1], NULL, 10);
			}
			zbx_db_free_result(result);

			zbx_hashset_iter_reset(&manuals.set, &iter);
			while (NULL != (e = (pent_t *)zbx_hashset_iter_next(&iter)))
			{
				tl_manual_t	*m = (tl_manual_t *)e->p;

				for (int k = 0; k < m->end_ports.values_num; k++)
				{
					const pent_t	*d = pmap_get(&device_of, m->end_ports.values[k]);

					if (NULL != d)
						zbx_vector_uint64_append(&m->end_devices, (zbx_uint64_t)d->i);
				}
			}
			pmap_clear(&device_of);
		}
		zbx_vector_uint64_destroy(&ids);
	}

	if (NULL == (result = zbx_dbconn_select(run->db, "select o.linkid,o.device_id,o.local_port_id,"
			"p.device_id from topo_link_state o join topo_lld_row r on r.topo_lld_rowid=o.row_id"
			" join items i on i.itemid=r.itemid and i.status=0"
			" join hosts h on h.hostid=i.hostid and h.status=0"
			" join topo_lld_snapshot s on s.itemid=r.itemid"
			" and exists (select null from topology_prototype tp where tp.itemid=i.itemid)"
			" left join topo_nodes p on p.id=o.local_port_id"
			" where o.outcome='shadowed' and o.linkid is not null")))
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
