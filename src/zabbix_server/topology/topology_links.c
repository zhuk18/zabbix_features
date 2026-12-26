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

static void	tl_vecptr_free(void *p)
{
	zbx_vector_ptr_destroy((zbx_vector_ptr_t *)p);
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

static zbx_int64_t	tl_min(zbx_int64_t a, zbx_int64_t b)
{
	return a < b ? a : b;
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
	char	*key;
	int	is_link;
}
tl_blk_t;

typedef struct
{
	char			*key;
	zbx_uint64_t		a;
	zbx_uint64_t		b;
	zbx_uint64_t		dev;
	int			n_occ;
	zbx_uint64_t		occ[2];
	zbx_int64_t		T;
	zbx_vector_uint64_t	indexes;
	zbx_vector_ptr_t	blockers;
	int			removed;
	int			win;
}
tl_claim_t;

typedef struct
{
	zbx_uint64_t		itemid;
	zbx_vector_str_t	tokens;
}
tl_rt_t;

typedef struct
{
	zbx_vector_str_t	groups;
	zbx_vector_ptr_t	rules;	/* tl_rt_t * */
}
tl_pinfo_t;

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
	int				full_run;

	pmap_t				device_cache;	/* port => i = device */
	int				devices_loaded;	/* the Devices of all Ports are in device_cache (one read) */

	zbx_vector_ptr_t		links;		/* tl_link_t *, PHP $links order */
	pmap_t				link_of;	/* id => p = link */
	pmap_t				by_port;	/* port => vector of link ids */
	smap_t				link_by_key;	/* key => i = id */
	smap_t				frozen;

	smap_t				units;		/* "rule|source" => i = the number of the unit (model 2.177 §8.4) */
	smap_t				rules;		/* key => p = vector of unit numbers, i = support clock */
	pmap_t				pinfos;		/* port => p = tl_pinfo_t */
	pmap_t				device_cands;	/* port => vector of candidate indexes */
	pmap_t				limit_on;

	tl_cand_t			*cands;
	int				cands_num;
	tl_res_t			*res;
	zbx_vector_ptr_t		hints;		/* owned zbx_jv_t * of 2.104 */

	smap_t				claims;		/* key => p = tl_claim_t * (removed ones stay, see claim->removed) */
	zbx_vector_ptr_t		claims_ord;	/* tl_claim_t *, ksorted */
	smap_t				lower_of;	/* key => i = link id, p = claim key (owned) */
	smap_t				superseded;	/* key => i = T */
	smap_t				superseded_by;	/* key => p = zbx_vector_ptr_t * of claim keys (borrowed) */
	smap_t				cause;		/* link key => i = host id of the reporter (0 none), p = key of the claim that took the port (borrowed, NULL none); 2.159 */
	smap_t				after;		/* key => i = id */
	smap_t				confirming;	/* key => p = vector of candidate indexes */
	pmap_t				shadowing_manual;
	pmap_t				edge_attrs;	/* edge id => p = zbx_jv_t *, the attrs of edges this resolve wrote */

	zbx_vector_uint64_t		ports_differ_ids;
	zbx_vector_ptr_t		ports_differ_hints;	/* borrowed from rl->hints */
	const char			*run_id;	/* run->run_id: the cause of a supersede (2.159) */
}
tl_t;

static void	tl_free_link(tl_link_t *l)
{
	zbx_free(l->key);
	zbx_free(l);
}

static void	tl_free_claim(tl_claim_t *c)
{
	zbx_free(c->key);
	zbx_vector_uint64_destroy(&c->indexes);
	for (int i = 0; i < c->blockers.values_num; i++)
	{
		tl_blk_t	*b = (tl_blk_t *)c->blockers.values[i];

		zbx_free(b->key);
		zbx_free(b);
	}
	zbx_vector_ptr_destroy(&c->blockers);
	zbx_free(c);
}

static void	tl_pinfo_free(void *p)
{
	tl_pinfo_t	*pi = (tl_pinfo_t *)p;

	zbx_vector_str_clear_ext(&pi->groups, zbx_str_free);
	zbx_vector_str_destroy(&pi->groups);
	for (int i = 0; i < pi->rules.values_num; i++)
	{
		tl_rt_t	*rt = (tl_rt_t *)pi->rules.values[i];

		zbx_vector_str_clear_ext(&rt->tokens, zbx_str_free);
		zbx_vector_str_destroy(&rt->tokens);
		zbx_free(rt);
	}
	zbx_vector_ptr_destroy(&pi->rules);
	zbx_free(pi);
}

static void	tl_jv_free(void *p)
{
	zbx_jv_free((zbx_jv_t *)p);
}

static void	tl_init(tl_t *t, zbx_topology_run_t *run, int full_run)
{
	memset(t, 0, sizeof(*t));
	t->run_id = run->run_id;	/* after the memset: before it the run id was wiped and no superseded_run was written (server/014) */
	t->run = run;
	t->db = run->db;
	t->summary = run->summary;
	t->full_run = full_run;
	pmap_create(&t->device_cache, NULL);
	zbx_vector_ptr_create(&t->links);
	pmap_create(&t->link_of, NULL);
	pmap_create(&t->by_port, tl_vec_free);
	smap_create(&t->link_by_key, NULL);
	smap_create(&t->frozen, NULL);
	smap_create(&t->units, NULL);
	smap_create(&t->rules, tl_vec_free);
	pmap_create(&t->pinfos, tl_pinfo_free);
	pmap_create(&t->device_cands, tl_vec_free);
	pmap_create(&t->limit_on, tl_vec_free);
	zbx_vector_ptr_create(&t->hints);
	smap_create(&t->claims, NULL);
	zbx_vector_ptr_create(&t->claims_ord);
	smap_create(&t->lower_of, zbx_ptr_free);
	smap_create(&t->superseded, NULL);
	smap_create(&t->superseded_by, tl_vecptr_free);
	smap_create(&t->cause, NULL);
	smap_create(&t->after, NULL);
	smap_create(&t->confirming, tl_vec_free);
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
	for (int i = 0; i < t->claims_ord.values_num; i++)
		tl_free_claim((tl_claim_t *)t->claims_ord.values[i]);
	zbx_vector_ptr_destroy(&t->claims_ord);
	pmap_clear(&t->device_cache);
	pmap_clear(&t->link_of);
	pmap_clear(&t->by_port);
	smap_clear(&t->link_by_key);
	smap_clear(&t->frozen);
	smap_clear(&t->units);
	smap_clear(&t->rules);
	pmap_clear(&t->pinfos);
	pmap_clear(&t->device_cands);
	pmap_clear(&t->limit_on);
	pmap_clear(&t->edge_attrs);
	for (int i = 0; i < t->cands_num; i++)
		zbx_free(t->cands[i].ekey);
	zbx_free(t->cands);
	zbx_free(t->res);
	for (int i = 0; i < t->hints.values_num; i++)
		zbx_jv_free((zbx_jv_t *)t->hints.values[i]);
	zbx_vector_ptr_destroy(&t->hints);
	smap_clear(&t->claims);
	smap_clear(&t->lower_of);
	smap_clear(&t->superseded);
	smap_clear(&t->superseded_by);
	smap_clear(&t->cause);
	smap_clear(&t->after);
	smap_clear(&t->confirming);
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

static int	tl_is_active_discovered(const tl_link_t *l)
{
	return 0 == l->manual && 0 == l->has_sup;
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

/* The unit of evidence (model 2.177 §8.4, D121) is the rule together with the source of its neighbor rows: CDP supports a link that LLDP contradicts inside one rule, as two */
/* rules did before. The unit has a number of its own, used where the rule was. */
static zbx_uint64_t	tl_unit(tl_t *t, zbx_uint64_t itemid, const char *source)
{
	char	*key = zbx_dsprintf(NULL, ZBX_FS_UI64 "|%s", itemid, source);
	int	created;
	sent_t	*e = smap_put(&t->units, key, &created);

	zbx_free(key);

	if (1 == created)
		e->i = (zbx_int64_t)t->units.set.num_data;

	return (zbx_uint64_t)e->i;
}

/* the units of an entity: add one; clock >= 0 also moves the support clock */
static void	tl_rules_add(tl_t *t, const char *key, zbx_uint64_t itemid, zbx_int64_t clock)
{
	int		created;
	sent_t		*e = smap_put(&t->rules, key, &created);
	zbx_vector_uint64_t	*v;

	if (1 == created)
	{
		v = (zbx_vector_uint64_t *)zbx_malloc(NULL, sizeof(zbx_vector_uint64_t));
		zbx_vector_uint64_create(v);
		e->p = v;
	}
	v = (zbx_vector_uint64_t *)e->p;
	vec_add_unique(v, itemid);
	if (0 <= clock)
		e->i = tl_max(e->i, clock);
}

/* $held */
static int	tl_held(tl_t *t, const char *entity_key, const char *claim_key)
{
	sent_t			*e, *c;
	zbx_vector_uint64_t	*ev, *cv = NULL;

	if (NULL != smap_get(&t->frozen, entity_key))
		return 1;
	if (NULL == (e = smap_get(&t->rules, entity_key)))
		return 0;
	if (NULL != (c = smap_get(&t->rules, claim_key)))
		cv = (zbx_vector_uint64_t *)c->p;
	ev = (zbx_vector_uint64_t *)e->p;
	for (int i = 0; i < ev->values_num; i++)
	{
		if (NULL == cv || FAIL == zbx_vector_uint64_search(cv, ev->values[i], ZBX_DEFAULT_UINT64_COMPARE_FUNC))
			return 1;
	}
	return 0;
}

static tl_claim_t	*tl_claim_get(tl_t *t, const char *key)
{
	sent_t	*e = smap_get(&t->claims, key);

	return NULL == e ? NULL : (tl_claim_t *)e->p;
}

/* isset($claims[$key]) after unset(): a removed claim is not in the array any more */
static tl_claim_t	*tl_claim_live(tl_t *t, const char *key)
{
	tl_claim_t	*c = tl_claim_get(t, key);

	return NULL != c && 0 == c->removed ? c : NULL;
}

static void	tl_res_set(tl_t *t, int i, const char *outcome, zbx_uint64_t edge_id)
{
	t->res[i].outcome = outcome;
	t->res[i].edge_id = edge_id;
	t->res[i].lower = 0;
	t->res[i].set = 1;
}

/* the pinfo of a local port, created when absent */
static tl_pinfo_t	*tl_pinfo(tl_t *t, zbx_uint64_t port)
{
	int		created;
	pent_t		*e = pmap_put(&t->pinfos, port, &created);
	tl_pinfo_t	*pi;

	if (1 == created)
	{
		pi = (tl_pinfo_t *)zbx_malloc(NULL, sizeof(tl_pinfo_t));
		zbx_vector_str_create(&pi->groups);
		zbx_vector_ptr_create(&pi->rules);
		e->p = pi;
	}
	return (tl_pinfo_t *)e->p;
}

static int	tl_str_in(const zbx_vector_str_t *v, const char *s)
{
	for (int i = 0; i < v->values_num; i++)
	{
		if (0 == strcmp(v->values[i], s))
			return 1;
	}
	return 0;
}

/* $rule_tokens[$port][$itemid][$token] = true; $groups[$port][$token] = true */
static void	tl_add_token(tl_t *t, zbx_uint64_t port, zbx_uint64_t itemid, const char *token)
{
	tl_pinfo_t	*pi = tl_pinfo(t, port);
	tl_rt_t		*rt = NULL;

	for (int i = 0; i < pi->rules.values_num; i++)
	{
		if (((tl_rt_t *)pi->rules.values[i])->itemid == itemid)
		{
			rt = (tl_rt_t *)pi->rules.values[i];
			break;
		}
	}
	if (NULL == rt)
	{
		rt = (tl_rt_t *)zbx_malloc(NULL, sizeof(tl_rt_t));
		rt->itemid = itemid;
		zbx_vector_str_create(&rt->tokens);
		zbx_vector_ptr_append(&pi->rules, rt);
	}
	if (0 == tl_str_in(&rt->tokens, token))
		zbx_vector_str_append(&rt->tokens, zbx_strdup(NULL, token));
	if (0 == tl_str_in(&pi->groups, token))
		zbx_vector_str_append(&pi->groups, zbx_strdup(NULL, token));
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

/* $write_link: returns the id of the last candidate written, 0 on failure */
static zbx_uint64_t	tl_write_link(tl_t *t, const char *key, const zbx_vector_uint64_t *indexes)
{
	zbx_uint64_t	id = 0;
	sent_t		*lk = smap_get(&t->link_by_key, key);
	tl_link_t	*existing = NULL == lk ? NULL : tl_link_get(t, (zbx_uint64_t)lk->i);
	int		keep_manual = NULL != existing && 0 != existing->manual &&
			(NULL != pmap_get(&t->shadowing_manual, existing->id) || 0 != existing->acknowledged);

	for (int k = 0; k < indexes->values_num; k++)
	{
		const tl_cand_t	*c = &t->cands[indexes->values[k]];

		if (0 != c->device_level)
		{
			id = tl_device_link(t, c->local_port_id, c->remote_device_id, c->source,
					ZBX_NULL2EMPTY_STR(c->far_port_reason), c->hint, c->clock, keep_manual);
		}
		else
		{
			id = tl_link(t, c->local_port_id, c->remote_port_id, c->source, c->local_port_id, c->clock,
					keep_manual);
		}
		if (0 == id)
			return 0;
	}
	return id;
}

static int	tl_blk_kind(const tl_claim_t *claim, const char *entity)
{
	for (int i = 0; i < claim->blockers.values_num; i++)
	{
		const tl_blk_t	*b = (const tl_blk_t *)claim->blockers.values[i];

		if (0 == strcmp(b->key, entity))
			return b->is_link ? 2 : 1;
	}
	return 0;
}

static void	tl_blk_add(tl_claim_t *claim, const char *entity, int is_link, int overwrite)
{
	tl_blk_t	*b;

	for (int i = 0; i < claim->blockers.values_num; i++)
	{
		b = (tl_blk_t *)claim->blockers.values[i];
		if (0 == strcmp(b->key, entity))
		{
			if (0 != overwrite)
				b->is_link = is_link;
			return;
		}
	}
	b = (tl_blk_t *)zbx_malloc(NULL, sizeof(tl_blk_t));
	b->key = zbx_strdup(NULL, entity);
	b->is_link = is_link;
	zbx_vector_ptr_append(&claim->blockers, b);
}

static int	tl_claim_cmp(const void *a, const void *b)
{
	const tl_claim_t	*x = *(const tl_claim_t * const *)a, *y = *(const tl_claim_t * const *)b;

	return strcmp(x->key, y->key);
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

/* the legacy order: [sy, seen_y, x] <=> [sx, seen_x, y] */
static int	tl_legacy_cmp(tl_t *t, zbx_uint64_t x, zbx_uint64_t y)
{
	tl_link_t	*lx = tl_link_get(t, x), *ly = tl_link_get(t, y);
	int		sx = NULL != smap_get(&t->rules, lx->key) ? 1 : 0;
	int		sy = NULL != smap_get(&t->rules, ly->key) ? 1 : 0;

	if (sy != sx)
		return sy < sx ? -1 : 1;
	if (ly->seen != lx->seen)
		return ly->seen < lx->seen ? -1 : 1;
	return x < y ? -1 : (x > y ? 1 : 0);
}

/* CTopologyReplacement (2.159): the cause that a supersede writes next to superseded_at, and that a revival clears with it */
static const char	*tl_repl_fields[] = {"superseded_by", "superseded_run", "superseded_reporter", "superseded_user", NULL};

/* CTopologyReplacement::clear */
static void	tl_repl_clear(zbx_jv_t *attrs)
{
	zbx_jv_del(attrs, "superseded_at");
	for (int i = 0; NULL != tl_repl_fields[i]; i++)
		zbx_jv_del(attrs, tl_repl_fields[i]);
}

/* CTopologyReplacement::supersede: by 0, run NULL/"" and reporter 0 are not written */
static void	tl_repl_supersede(zbx_jv_t *attrs, zbx_int64_t at, zbx_uint64_t by, const char *run, zbx_uint64_t reporter)
{
	tl_repl_clear(attrs);
	zbx_jv_set(attrs, "superseded_at", zbx_jv_int(at));
	if (0 != by)
		zbx_jv_set(attrs, "superseded_by", zbx_jv_int((zbx_int64_t)by));
	if (NULL != run && '\0' != *run)
		zbx_jv_set(attrs, "superseded_run", zbx_jv_str(run));
	if (0 != reporter)
		zbx_jv_set(attrs, "superseded_reporter", zbx_jv_int((zbx_int64_t)reporter));
}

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

/* by: the link that keeps the port (the kept discovered link, or the manual link); the run is this run, no reporter */
static int	tl_supersede_legacy(tl_t *t, tl_link_t *l, zbx_int64_t at, zbx_uint64_t by)
{
	zbx_jv_t	*attrs;
	int		ret;

	if (NULL != smap_get(&t->frozen, l->key))
		return SUCCEED;
	attrs = tl_edge_attrs(t, l->id);
	tl_repl_supersede(attrs, at, by, t->run_id, 0);
	ret = tl_set_attrs(t, l->id, attrs);
	zbx_jv_free(attrs);
	if (SUCCEED != ret)
		return FAIL;
	l->has_sup = 1;
	l->sup = at;
	zbx_jv_inc(t->summary, "links_superseded", 1);
	return SUCCEED;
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
	int				full_run;
	const zbx_vector_uint64_t	*frozen_edges;
	tl_t				t;
	int				ret, n;
	zbx_jv_t			*empty_attrs;
	zbx_db_result_t			result;
	zbx_db_row_t			row;
	smap_t				by_pair;
	zbx_vector_ptr_t		ordered;
	zbx_vector_uint64_t		ports, tmpv;
	pmap_t				counted_groups, claimants_counted, claims_by_port, claimants_of, port_candidates;
	pmap_t				touched;
	zbx_vector_ptr_t		claim_vec;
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
		tl_link_t	*holder = NULL;
		zbx_vector_uint64_t	*bp;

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

		bp = pmap_vec_get(&ctx->t.by_port, pr->local);
		for (int k = 0; NULL != bp && k < bp->values_num; k++)
		{
			tl_link_t	*l = tl_link_get(&ctx->t, bp->values[k]);

			if (NULL != l && 0 == l->device_level && 0 != tl_is_active_discovered(l) &&
					tl_far_device_from(&ctx->t, l, pr->local) == pr->far)
			{
				holder = l;
				break;
			}
		}
		if (NULL != holder)
		{
			zbx_uint64_t	kept = holder->a == pr->local ? holder->b : holder->a;
			int		pos;

			if (kept != pr->lldp_port && kept != pr->cdp_port)
				continue;
			for (int k = 0; k < pr->lldp_idx.values_num; k++)
				ctx->t.cands[pr->lldp_idx.values[k]].remote_port_id = kept;
			for (int k = 0; k < pr->cdp_idx.values_num; k++)
				ctx->t.cands[pr->cdp_idx.values[k]].remote_port_id = kept;
			/* $ports_differ_links[$holder['id']] = $hint (a replacement keeps the first position) */
			if (FAIL != (pos = zbx_vector_uint64_search(&ctx->t.ports_differ_ids, holder->id,
					ZBX_DEFAULT_UINT64_COMPARE_FUNC)))
				ctx->t.ports_differ_hints.values[pos] = hint;
			else
			{
				zbx_vector_uint64_append(&ctx->t.ports_differ_ids, holder->id);
				zbx_vector_ptr_append(&ctx->t.ports_differ_hints, hint);
			}
		}
		else
		{
			for (int s = 0; s < 2; s++)
			{
				const zbx_vector_uint64_t	*idx = 0 == s ? &pr->lldp_idx : &pr->cdp_idx;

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
	}

	/* the entities of the final candidates */
	for (int i = 0; i < ctx->n; i++)
		tl_cand_entity(&ctx->t.cands[i]);

	/* 2. what the latest snapshots say (rules per entity) */
	for (int i = 0; i < ctx->n; i++)
	{
		tl_cand_t	*c = &ctx->t.cands[i];
		char		*token;

		TL_TICK();
		if (NULL != c->pre_outcome && 0 == strcmp(c->pre_outcome, "port_limit") && 0 != c->local_port_id)
		{
			token = zbx_dsprintf(NULL, "limit:%d", i);
			zbx_vector_uint64_append(pmap_vec(&ctx->t.limit_on, c->local_port_id), (zbx_uint64_t)i);
			tl_add_token(&ctx->t, c->local_port_id, tl_unit(&ctx->t, c->itemid, c->source), token);
			zbx_free(token);
			continue;
		}
		if (NULL == c->ekey)
			continue;
		tl_rules_add(&ctx->t, c->ekey, tl_unit(&ctx->t, c->itemid, c->source), c->clock);
		if (0 != c->device_level)
			token = zbx_dsprintf(NULL, "d" ZBX_FS_UI64, c->remote_device_id);
		else
			token = zbx_dsprintf(NULL, ZBX_FS_UI64, c->remote_port_id);
		tl_add_token(&ctx->t, c->local_port_id, tl_unit(&ctx->t, c->itemid, c->source), token);
		zbx_free(token);
		if (0 != c->device_level)
			zbx_vector_uint64_append(pmap_vec(&ctx->t.device_cands, c->local_port_id), (zbx_uint64_t)i);
	}
	for (int li = 0; li < ctx->t.links.values_num; li++)
	{
		tl_link_t	*l = (tl_link_t *)ctx->t.links.values[li];
		zbx_uint64_t	pairs[2][2];
		int		np;

		TL_TICK();
		if (0 != l->deleted || 0 != l->device_level)
			continue;
		pairs[0][0] = l->a;
		pairs[0][1] = tl_device_of(&ctx->t, l->b);
		pairs[1][0] = l->b;
		pairs[1][1] = tl_device_of(&ctx->t, l->a);
		np = 2;
		for (int p = 0; p < np; p++)
		{
			zbx_vector_uint64_t	*dc = pmap_vec_get(&ctx->t.device_cands, pairs[p][0]);

			for (int k = 0; NULL != dc && k < dc->values_num; k++)
			{
				const tl_cand_t	*c = &ctx->t.cands[dc->values[k]];

				if (c->remote_device_id == pairs[p][1])
					tl_rules_add(&ctx->t, l->key, tl_unit(&ctx->t, c->itemid, c->source),
							c->clock);
			}
		}
	}


	return 1;
}

/* 3. legacy data */
static int	tl_resolve_legacy(tl_resolve_t *ctx)
{
	int			full_run = ctx->full_run;

	/* 3. legacy data */
	if (0 != full_run)
	{
		pmap_keys_sorted(&ctx->t.by_port, &ctx->ports);
		for (int pass = 0; pass < 2; pass++)
		{
			for (int pi = 0; pi < ctx->ports.values_num; pi++)
			{
				zbx_vector_uint64_t	*bp = pmap_vec_get(&ctx->t.by_port, ctx->ports.values[pi]), active;
				zbx_uint64_t		manual = 0;

				TL_TICK();
				if (NULL == bp)
					continue;
				zbx_vector_uint64_create(&active);
				if (0 == pass)
				{
					for (int k = 0; k < bp->values_num && 0 == manual; k++)
					{
						tl_link_t	*l = tl_link_get(&ctx->t, bp->values[k]);

						if (NULL != l && 0 != l->manual)
							manual = l->id;	/* the first manual link of the port (2.159) */
					}
					if (0 == manual)
					{
						zbx_vector_uint64_destroy(&active);
						continue;
					}
				}
				for (int k = 0; k < bp->values_num; k++)
				{
					tl_link_t	*l = tl_link_get(&ctx->t, bp->values[k]);

					if (NULL != l && 0 != tl_is_active_discovered(l))
						zbx_vector_uint64_append(&active, l->id);
				}
				if (0 == pass)
				{
					for (int k = 0; k < active.values_num; k++)
					{
						tl_link_t	*l = tl_link_get(&ctx->t, active.values[k]);
						sent_t		*rs = smap_get(&ctx->t.rules, l->key);

						if (SUCCEED != tl_supersede_legacy(&ctx->t, l, tl_max(l->seen,
								NULL == rs ? 0 : rs->i), manual))
						{
							zbx_vector_uint64_destroy(&active);
							return 0;
						}
					}
				}
				else if (2 <= active.values_num)
				{
					/* the link some snapshot still reports stays; then the newest; then the oldest id */
					for (int a = 1; a < active.values_num; a++)
					{
						zbx_uint64_t	v = active.values[a];
						int		b = a - 1;

						while (0 <= b && 0 < tl_legacy_cmp(&ctx->t, active.values[b], v))
						{
							active.values[b + 1] = active.values[b];
							b--;
						}
						active.values[b + 1] = v;
					}
					for (int k = 1; k < active.values_num; k++)
					{
						tl_link_t	*l = tl_link_get(&ctx->t, active.values[k]);
						sent_t		*rs = smap_get(&ctx->t.rules, l->key);

						if (SUCCEED != tl_supersede_legacy(&ctx->t, l, tl_max(l->seen,
								NULL == rs ? 0 : rs->i), active.values[0]))
						{
							zbx_vector_uint64_destroy(&active);
							return 0;
						}
					}
				}
				zbx_vector_uint64_destroy(&active);
			}
		}
	}


	return 1;
}

/* D134 task 233 part 4 (model 2.184 section 8.5, first bullet, "manual links included"): the active link `l` on `port` is "one of the neighbors" when its far Device is the Device of a row on the */
/* port, at any precision of that row (the token of the far Port, or "d<far Device>") */
static int	tl_link_is_one_of_rows(tl_t *t, const tl_link_t *l, zbx_uint64_t port, tl_pinfo_t *pi)
{
	char		*token;
	zbx_uint64_t	far_device;
	int		ret = 0;

	if (NULL == pi)
		return 0;
	if (0 != l->device_level)
	{
		if (l->a != port)
			return 0;
		token = zbx_dsprintf(NULL, "d" ZBX_FS_UI64, l->b);
		ret = tl_str_in(&pi->groups, token);
		zbx_free(token);
		return ret;
	}
	token = zbx_dsprintf(NULL, ZBX_FS_UI64, l->a == port ? l->b : l->a);
	ret = tl_str_in(&pi->groups, token);
	zbx_free(token);
	if (0 != ret)
		return 1;
	if (0 == (far_device = tl_far_device_from(t, l, port)))
		return 0;
	token = zbx_dsprintf(NULL, "d" ZBX_FS_UI64, far_device);
	ret = tl_str_in(&pi->groups, token);
	zbx_free(token);

	return ret;
}

/* 4. classify every candidate */
static int	tl_resolve_candidates(tl_resolve_t *ctx)
{
	/* 4. classify every candidate */
	for (int i = 0; i < ctx->n; i++)
	{
		tl_cand_t	*c = &ctx->t.cands[i];
		zbx_uint64_t	port, as_dev, as_a, as_b, manual_min = 0;
		int		several = 0, have_manual = 0;
		tl_claim_t	*cl;
		pent_t		*pe;
		tl_pinfo_t	*pi;
		int		created;
		sent_t		*ce;

		TL_TICK();
		if (NULL != c->pre_outcome)
		{
			tl_res_set(&ctx->t, i, c->pre_outcome, 0);
			continue;
		}
		if (NULL == c->ekey)
		{
			tl_res_set(&ctx->t, i, "device_only", 0);
			continue;
		}
		port = c->local_port_id;
		as_dev = 0 != c->device_level ? c->remote_device_id : 0;
		as_a = port;
		as_b = 0 != c->device_level ? 0 : c->remote_port_id;

		/* several neighbors or claims on one port (computed first: a manual link that is one of the neighbors does not shadow them, D134) */
		if (NULL != (pe = pmap_get(&ctx->t.pinfos, port)))
		{
			pi = (tl_pinfo_t *)pe->p;
			for (int k = 0; k < pi->rules.values_num; k++)
				several = several || 2 <= ((tl_rt_t *)pi->rules.values[k])->tokens.values_num;
		}
		else
			pi = NULL;

		/* manual wins */
		for (int k = 0; k < c->n_occ; k++)
		{
			zbx_vector_uint64_t	*bp = pmap_vec_get(&ctx->t.by_port, c->occ[k]);

			for (int q = 0; NULL != bp && q < bp->values_num; q++)
			{
				tl_link_t	*l = tl_link_get(&ctx->t, bp->values[q]);

				if (NULL != l && 0 != l->manual && 0 != strcmp(l->key, c->ekey) &&
						0 == tl_refinable(&ctx->t, as_dev, as_a, as_b, l) &&
						!(0 != several && c->occ[k] == port && 0 != tl_link_is_one_of_rows(&ctx->t, l, port, pi)))
				{
					if (0 == have_manual || l->id < manual_min)
						manual_min = l->id;
					have_manual = 1;
				}
			}
		}
		if (0 != have_manual)
		{
			tl_res_set(&ctx->t, i, "shadowed", manual_min);
			continue;
		}

		if (0 != several)
		{
			tl_link_t		*holder = NULL;
			zbx_vector_uint64_t	*bp;

			if (NULL == pmap_get(&ctx->counted_groups, port))
			{
				pmap_put(&ctx->counted_groups, port, NULL);
				zbx_jv_inc(ctx->t.summary, "ports_ambiguous", 1);
			}
			bp = pmap_vec_get(&ctx->t.by_port, port);
			for (int k = 0; NULL != bp && k < bp->values_num; k++)
			{
				tl_link_t	*l = tl_link_get(&ctx->t, bp->values[k]);
				char		*token = NULL;

				if (NULL == l)
					continue;
				if (0 != l->device_level)
				{
					if (l->a == port)
						token = zbx_dsprintf(NULL, "d" ZBX_FS_UI64, l->b);
				}
				else
					token = zbx_dsprintf(NULL, ZBX_FS_UI64, l->a == port ? l->b : l->a);
				if (NULL != token && (0 != tl_is_active_discovered(l) || 0 != l->manual) && NULL != pi &&
						0 != tl_str_in(&pi->groups, token) && NULL == holder)
					holder = l;
				zbx_free(token);

				/* D131 item 6 (model 2.183 §8.5, first bullet): the active link is "one of the neighbors" when its far Device is the Device of a row, at any precision of that row: */
				/* a port-level link, and a row that names that Device only (token "d<Device>") */
				if (NULL == holder && 0 == l->device_level && (0 != tl_is_active_discovered(l) || 0 != l->manual) && NULL != pi)
				{
					zbx_uint64_t	far_device = tl_far_device_from(&ctx->t, l, port);

					if (0 != far_device)
					{
						token = zbx_dsprintf(NULL, "d" ZBX_FS_UI64, far_device);

						if (0 != tl_str_in(&pi->groups, token))
							holder = l;

						zbx_free(token);
					}
				}
			}
			if (NULL != holder && 0 == strcmp(holder->key, c->ekey))
			{
				zbx_vector_uint64_t	*cv;
				sent_t			*cf = smap_put(&ctx->t.confirming, c->ekey, &created);

				tl_res_set(&ctx->t, i, "applied", holder->id);
				if (1 == created)
				{
					cv = (zbx_vector_uint64_t *)zbx_malloc(NULL, sizeof(zbx_vector_uint64_t));
					zbx_vector_uint64_create(cv);
					cf->p = cv;
				}
				zbx_vector_uint64_append((zbx_vector_uint64_t *)cf->p, (zbx_uint64_t)i);
				continue;
			}
			if (!(NULL != holder && 0 == holder->device_level && 0 != c->device_level &&
					tl_far_device_from(&ctx->t, holder, port) == c->remote_device_id))
			{
				tl_res_set(&ctx->t, i, "ambiguous", 0);
				continue;
			}
		}

		ce = smap_put(&ctx->t.claims, c->ekey, &created);
		if (1 == created)
		{
			cl = (tl_claim_t *)zbx_calloc(NULL, 1, sizeof(tl_claim_t));
			cl->key = zbx_strdup(NULL, c->ekey);
			cl->a = port;
			cl->b = 0 != c->device_level ? 0 : c->remote_port_id;
			cl->dev = 0 != c->device_level ? c->remote_device_id : 0;
			cl->n_occ = c->n_occ;
			cl->occ[0] = c->occ[0];
			cl->occ[1] = c->occ[1];
			zbx_vector_uint64_create(&cl->indexes);
			zbx_vector_ptr_create(&cl->blockers);
			ce->p = cl;
			zbx_vector_ptr_append(&ctx->t.claims_ord, cl);
		}
		cl = (tl_claim_t *)ce->p;
		cl->T = tl_max(cl->T, c->clock);
		zbx_vector_uint64_append(&cl->indexes, (zbx_uint64_t)i);
	}
	zbx_vector_ptr_sort(&ctx->t.claims_ord, tl_claim_cmp);	/* ksort($claims) */


	return 1;
}

/* 4a. the same cable at two precisions */
/* $note_newest: the newest clock of the rows on a port, and the reporter of the newest one (the smallest host id at an equal clock) */
static void	tl_note_newest(const tl_cand_t *c, zbx_int64_t *newest, zbx_uint64_t *newest_host)
{
	if (c->clock > *newest || (c->clock == *newest && (0 == *newest_host || c->hostid < *newest_host)))
		*newest_host = c->hostid;
	*newest = tl_max(*newest, c->clock);
}

static int	tl_resolve_claims(tl_resolve_t *ctx)
{
	int			full_run = ctx->full_run;

	/* 4a. the same cable at two precisions */
	zbx_vector_ptr_clear(&ctx->claim_vec);	/* the device-level claims that are lower, in order */
	for (int ci = 0; ci < ctx->t.claims_ord.values_num; ci++)
	{
		tl_claim_t	*cl = (tl_claim_t *)ctx->t.claims_ord.values[ci];
		int		found = 0;
		zbx_uint64_t	target_link = 0;
		const char	*target_claim = NULL;
		sent_t		*le;

		TL_TICK();
		if (0 == cl->dev)
			continue;
		for (int oi = 0; oi < ctx->t.claims_ord.values_num; oi++)
		{
			tl_claim_t	*o = (tl_claim_t *)ctx->t.claims_ord.values[oi];

			if (0 != o->dev)
				continue;
			if ((o->a == cl->a && tl_device_of(&ctx->t, o->b) == cl->dev) ||
					(o->b == cl->a && tl_device_of(&ctx->t, o->a) == cl->dev))
			{
				target_claim = o->key;
				found = 1;
				break;
			}
		}
		if (0 == found)
		{
			zbx_vector_uint64_t	*bp = pmap_vec_get(&ctx->t.by_port, cl->a);

			for (int k = 0; NULL != bp && k < bp->values_num; k++)
			{
				tl_link_t	*l = tl_link_get(&ctx->t, bp->values[k]);

				if (NULL != l && 0 == l->device_level && (0 != tl_is_active_discovered(l) || 0 != l->manual) &&
						tl_far_device_from(&ctx->t, l, cl->a) == cl->dev)
				{
					target_link = l->id;
					found = 1;
					break;
				}
			}
		}
		if (0 == found)
			continue;
		le = smap_put(&ctx->t.lower_of, cl->key, NULL);
		le->i = (zbx_int64_t)target_link;
		le->p = NULL != target_claim ? zbx_strdup(NULL, target_claim) : NULL;
		zbx_vector_ptr_append(&ctx->claim_vec, cl);
	}
	for (int k = 0; k < ctx->claim_vec.values_num; k++)
	{
		tl_claim_t	*cl = (tl_claim_t *)ctx->claim_vec.values[k];
		sent_t		*le = smap_get(&ctx->t.lower_of, cl->key);

		TL_TICK();
		if (NULL != le->p)
		{
			sent_t	*re = smap_get(&ctx->t.rules, cl->key);

			if (NULL != re)
			{
				zbx_vector_uint64_t	*rv = (zbx_vector_uint64_t *)re->p;

				for (int q = 0; q < rv->values_num; q++)
					tl_rules_add(&ctx->t, (const char *)le->p, rv->values[q], -1);
			}
		}
		cl->removed = 1;
	}

	/* 4b. competing new claims */
	for (int ci = 0; ci < ctx->t.claims_ord.values_num; ci++)
	{
		tl_claim_t	*cl = (tl_claim_t *)ctx->t.claims_ord.values[ci];

		TL_TICK();
		if (0 != cl->removed)
			continue;
		for (int k = 0; k < cl->n_occ; k++)
		{
			int		created;
			pent_t		*e = pmap_put(&ctx->claimants_of, cl->occ[k], &created);

			if (1 == created)
			{
				e->p = zbx_malloc(NULL, sizeof(zbx_vector_ptr_t));
				zbx_vector_ptr_create((zbx_vector_ptr_t *)e->p);
			}
			zbx_vector_ptr_append((zbx_vector_ptr_t *)e->p, cl);
		}
	}
	zbx_vector_uint64_clear(&ctx->ports);
	pmap_keys_sorted(&ctx->claimants_of, &ctx->ports);
	zbx_vector_ptr_clear(&ctx->claim_vec);	/* the competing claims */
	for (int pi = 0; pi < ctx->ports.values_num; pi++)
	{
		zbx_vector_ptr_t	*keys = (zbx_vector_ptr_t *)pmap_get(&ctx->claimants_of, ctx->ports.values[pi])->p;
		zbx_vector_uint64_t	*bp;
		int			skip = 0;

		if (2 > keys->values_num)
			continue;
		bp = pmap_vec_get(&ctx->t.by_port, ctx->ports.values[pi]);
		for (int k = 0; NULL != bp && k < bp->values_num; k++)
		{
			tl_link_t	*l = tl_link_get(&ctx->t, bp->values[k]);

			if (NULL != l && (0 != l->manual || 0 != tl_is_active_discovered(l)))
			{
				skip = 1;
				break;
			}
		}
		if (0 != skip)
			continue;
		for (int k = 0; k < keys->values_num; k++)
		{
			tl_claim_t	*cl = (tl_claim_t *)keys->values[k];

			if (FAIL == zbx_vector_ptr_search(&ctx->claim_vec, cl, ZBX_DEFAULT_PTR_COMPARE_FUNC))
				zbx_vector_ptr_append(&ctx->claim_vec, cl);
		}
		zbx_jv_inc(ctx->t.summary, "ports_ambiguous", 1);
	}
	for (int k = 0; k < ctx->claim_vec.values_num; k++)
	{
		tl_claim_t	*cl = (tl_claim_t *)ctx->claim_vec.values[k];

		for (int q = 0; q < cl->indexes.values_num; q++)
			tl_res_set(&ctx->t, (int)cl->indexes.values[q], "ambiguous", 0);
		cl->removed = 1;
	}

	/* 4c. a port with an active discovered link whose claims resolve to two or more Devices */
	for (int i = 0; i < ctx->n; i++)
	{
		tl_cand_t	*c = &ctx->t.cands[i];

		TL_TICK();
		if (NULL == c->pre_outcome && NULL != c->ekey && (0 == ctx->t.res[i].set ||
				0 == strcmp(ctx->t.res[i].outcome, "ambiguous")))
			zbx_vector_uint64_append(pmap_vec(&ctx->port_candidates, c->local_port_id), (zbx_uint64_t)i);
	}
	{
		zbx_hashset_iter_t	iter;
		pent_t			*e;

		zbx_hashset_iter_reset(&ctx->t.limit_on.set, &iter);
		while (NULL != (e = (pent_t *)zbx_hashset_iter_next(&iter)))
			(void)pmap_vec(&ctx->port_candidates, e->key);
	}
	zbx_vector_uint64_clear(&ctx->ports);
	pmap_keys_sorted(&ctx->port_candidates, &ctx->ports);
	for (int pi = 0; pi < ctx->ports.values_num; pi++)
	{
		zbx_uint64_t		port = ctx->ports.values[pi];
		zbx_vector_uint64_t	*indexes = pmap_vec_get(&ctx->port_candidates, port), *bp, *limit_rows;
		tl_link_t		*link = NULL;
		int			active = 0, shows_link = 0;
		zbx_int64_t		newest = 0;
		zbx_uint64_t		newest_host = 0;

		TL_TICK();
		bp = pmap_vec_get(&ctx->t.by_port, port);
		for (int k = 0; NULL != bp && k < bp->values_num; k++)
		{
			tl_link_t	*l = tl_link_get(&ctx->t, bp->values[k]);

			if (NULL != l && 0 != tl_is_active_discovered(l))
			{
				active++;
				if (NULL == link)
					link = l;
			}
		}
		if (1 != active)
			continue;
		zbx_vector_uint64_clear(&ctx->tmpv);
		for (int k = 0; k < indexes->values_num; k++)
		{
			const tl_cand_t	*c = &ctx->t.cands[indexes->values[k]];

			vec_add_unique(&ctx->tmpv, c->remote_device_id);
			if (0 == strcmp(c->ekey, link->key) || (0 != c->device_level && 0 == link->device_level &&
					tl_far_device_from(&ctx->t, link, port) == c->remote_device_id))
				shows_link = 1;
		}
		limit_rows = pmap_vec_get(&ctx->t.limit_on, port);
		if (0 != shows_link || ctx->tmpv.values_num + (NULL == limit_rows ? 0 : limit_rows->values_num) < 2)
			continue;
		if (NULL == pmap_get(&ctx->counted_groups, port) && NULL == pmap_get(&ctx->claimants_counted, port))
		{
			pmap_put(&ctx->claimants_counted, port, NULL);
			zbx_jv_inc(ctx->t.summary, "ports_ambiguous", 1);
		}
		for (int k = 0; NULL != limit_rows && k < limit_rows->values_num; k++)
			tl_note_newest(&ctx->t.cands[limit_rows->values[k]], &newest, &newest_host);
		for (int k = 0; k < indexes->values_num; k++)
		{
			int		i = (int)indexes->values[k];
			tl_claim_t	*cl;

			tl_res_set(&ctx->t, i, "ambiguous", 0);
			tl_note_newest(&ctx->t.cands[i], &newest, &newest_host);
			if (NULL != (cl = tl_claim_live(&ctx->t, ctx->t.cands[i].ekey)))
			{
				for (int q = 0; q < cl->indexes.values_num; q++)
					tl_res_set(&ctx->t, (int)cl->indexes.values[q], "ambiguous", 0);
				cl->removed = 1;
			}
		}
		if (NULL == smap_get(&ctx->t.frozen, link->key) && NULL == smap_get(&ctx->t.rules, link->key) && 0 != full_run)
		{
			int	created;
			sent_t	*se = smap_put(&ctx->t.superseded, link->key, &created);

			if (1 == created || newest < se->i)
			{
				/* the earliest contradiction wins; the first one of an equal clock stays (2.159) */
				sent_t	*ce = smap_put(&ctx->t.cause, link->key, NULL);

				se->i = newest;
				ce->i = (zbx_int64_t)newest_host;
				ce->p = NULL;
			}
		}
	}


	return 1;
}

/* 5. which claims win */
static int	tl_resolve_winners(tl_resolve_t *ctx)
{
	int			full_run = ctx->full_run;

	/* 5. which claims win */
	for (int ci = 0; ci < ctx->t.claims_ord.values_num; ci++)
	{
		tl_claim_t	*cl = (tl_claim_t *)ctx->t.claims_ord.values[ci];

		TL_TICK();
		if (0 != cl->removed)
			continue;
		for (int k = 0; k < cl->n_occ; k++)
		{
			int		created;
			pent_t		*e = pmap_put(&ctx->claims_by_port, cl->occ[k], &created);

			if (1 == created)
			{
				e->p = zbx_malloc(NULL, sizeof(zbx_vector_ptr_t));
				zbx_vector_ptr_create((zbx_vector_ptr_t *)e->p);
			}
			zbx_vector_ptr_append((zbx_vector_ptr_t *)e->p, cl);
		}
	}
	for (int ci = 0; ci < ctx->t.claims_ord.values_num; ci++)
	{
		tl_claim_t	*cl = (tl_claim_t *)ctx->t.claims_ord.values[ci];
		int		ok = 1;

		TL_TICK();
		if (0 != cl->removed)
			continue;
		for (int k = 0; k < cl->n_occ; k++)
		{
			zbx_vector_uint64_t	*bp = pmap_vec_get(&ctx->t.by_port, cl->occ[k]);
			zbx_vector_ptr_t	*cp;

			for (int q = 0; NULL != bp && q < bp->values_num; q++)
			{
				tl_link_t	*l = tl_link_get(&ctx->t, bp->values[q]);

				if (NULL != l && 0 != strcmp(l->key, cl->key) && 0 != tl_is_active_discovered(l) &&
						0 == tl_refinable(&ctx->t, cl->dev, cl->a, cl->b, l))
					tl_blk_add(cl, l->key, 1, 1);
			}
			cp = NULL == pmap_get(&ctx->claims_by_port, cl->occ[k]) ? NULL :
					(zbx_vector_ptr_t *)pmap_get(&ctx->claims_by_port, cl->occ[k])->p;
			for (int q = 0; NULL != cp && q < cp->values_num; q++)
			{
				const tl_claim_t	*o = (const tl_claim_t *)cp->values[q];

				if (0 != strcmp(o->key, cl->key))
					tl_blk_add(cl, o->key, 0, 0);
			}
		}
		for (int k = 0; k < cl->blockers.values_num; k++)
		{
			const tl_blk_t	*b = (const tl_blk_t *)cl->blockers.values[k];

			if (0 != tl_held(&ctx->t, b->key, cl->key))
				ok = 0;
			if (0 != b->is_link && 0 == full_run)
				ok = 0;
		}
		cl->win = ok;
	}
	for (int ci = 0; ci < ctx->t.claims_ord.values_num; ci++)
	{
		tl_claim_t	*cl = (tl_claim_t *)ctx->t.claims_ord.values[ci];

		TL_TICK();
		if (0 != cl->removed || 0 == cl->win)
			continue;
		for (int k = 0; k < cl->blockers.values_num; k++)
		{
			const tl_blk_t	*b = (const tl_blk_t *)cl->blockers.values[k];

			if (0 != b->is_link && NULL != smap_get(&ctx->t.link_by_key, b->key))
			{
				int		created;
				sent_t		*se = smap_put(&ctx->t.superseded, b->key, &created), *sb;

				if (1 == created || cl->T < se->i)
				{
					/* 2.159: the claim that gives T took the port; the reporter of its newest row */
					zbx_uint64_t	reporter = 0;
					sent_t		*ce = smap_put(&ctx->t.cause, b->key, NULL);

					for (int q = 0; q < cl->indexes.values_num; q++)
					{
						const tl_cand_t	*cc = &ctx->t.cands[cl->indexes.values[q]];

						if (cc->clock == cl->T && (0 == reporter || cc->hostid < reporter))
							reporter = cc->hostid;
					}
					ce->i = (zbx_int64_t)reporter;
					ce->p = cl->key;
				}
				se->i = 1 == created ? cl->T : tl_min(se->i, cl->T);
				sb = smap_put(&ctx->t.superseded_by, b->key, &created);
				if (1 == created)
				{
					sb->p = zbx_malloc(NULL, sizeof(zbx_vector_ptr_t));
					zbx_vector_ptr_create((zbx_vector_ptr_t *)sb->p);
				}
				zbx_vector_ptr_append((zbx_vector_ptr_t *)sb->p, cl->key);
			}
		}
	}


	return 1;
}

/* 6. write links */
static int	tl_resolve_write(tl_resolve_t *ctx)
{
	/* 6. write links */
	for (int i = 0; i < ctx->n; i++)
	{
		if (0 != ctx->t.res[i].set && 0 == strcmp(ctx->t.res[i].outcome, "shadowed"))
			pmap_put(&ctx->t.shadowing_manual, ctx->t.res[i].edge_id, NULL);
	}
	for (int ci = 0; ci < ctx->t.claims_ord.values_num; ci++)
	{
		tl_claim_t	*cl = (tl_claim_t *)ctx->t.claims_ord.values[ci];
		sent_t		*lk;
		tl_link_t	*existing;
		int		stays;
		zbx_uint64_t	id;

		TL_TICK();
		if (0 != cl->removed)
			continue;
		lk = smap_get(&ctx->t.link_by_key, cl->key);
		existing = NULL == lk ? NULL : tl_link_get(&ctx->t, (zbx_uint64_t)lk->i);
		stays = NULL != existing && (0 != existing->manual || 0 == existing->has_sup) &&
				NULL == smap_get(&ctx->t.superseded, cl->key);
		if (0 == cl->win && 0 == stays)
			continue;
		if (0 == cl->dev)
		{
			if (SUCCEED != tl_refine(&ctx->t, cl))
				return 0;
			lk = smap_get(&ctx->t.link_by_key, cl->key);
			existing = NULL == lk ? NULL : tl_link_get(&ctx->t, (zbx_uint64_t)lk->i);
		}
		if (0 == (id = tl_write_link(&ctx->t, cl->key, &cl->indexes)))
			return 0;
		if (NULL != existing && 0 != existing->has_sup && 0 != cl->win)
		{
			zbx_jv_t	*attrs = tl_edge_attrs(&ctx->t, id);
			int		r;

			tl_repl_clear(attrs);	/* the cause goes with superseded_at (2.159) */
			r = tl_set_attrs(&ctx->t, id, attrs);
			zbx_jv_free(attrs);
			if (SUCCEED != r)
				return 0;
			zbx_jv_inc(ctx->t.summary, "links_revived", 1);
		}
		smap_put(&ctx->t.after, cl->key, NULL)->i = (zbx_int64_t)id;
	}
	zbx_vector_ptr_clear(&ctx->ordered);
	smap_ordered(&ctx->t.confirming, &ctx->ordered);
	for (int k = 0; k < ctx->ordered.values_num; k++)
	{
		sent_t		*e = (sent_t *)ctx->ordered.values[k];
		zbx_uint64_t	id;

		if (0 == (id = tl_write_link(&ctx->t, e->key, (zbx_vector_uint64_t *)e->p)))
			return 0;
		smap_put(&ctx->t.after, e->key, NULL)->i = (zbx_int64_t)id;
	}
	zbx_vector_ptr_clear(&ctx->ordered);
	smap_ordered(&ctx->t.superseded, &ctx->ordered);
	for (int k = 0; k < ctx->ordered.values_num; k++)
	{
		sent_t		*e = (sent_t *)ctx->ordered.values[k], *lk = smap_get(&ctx->t.link_by_key, e->key);
		zbx_jv_t	*attrs;
		int		r;

		if (NULL == lk)		/* PHP would fail on the missing id: a device_link refined away meanwhile */
			continue;
		const sent_t	*ce = smap_get(&ctx->t.cause, e->key);
		const sent_t	*bc = NULL == ce || NULL == ce->p ? NULL : smap_get(&ctx->t.after, (const char *)ce->p);

		attrs = tl_edge_attrs(&ctx->t, (zbx_uint64_t)lk->i);
		tl_repl_supersede(attrs, e->i, NULL == bc ? 0 : (zbx_uint64_t)bc->i, ctx->t.run_id,
				NULL == ce ? 0 : (zbx_uint64_t)ce->i);
		r = tl_set_attrs(&ctx->t, (zbx_uint64_t)lk->i, attrs);
		zbx_jv_free(attrs);
		if (SUCCEED != r)
			return 0;
		zbx_jv_inc(ctx->t.summary, "links_superseded", 1);
	}
	for (int li = 0; li < ctx->t.links.values_num; li++)
	{
		tl_link_t	*l = (tl_link_t *)ctx->t.links.values[li];
		int		created;
		sent_t		*e;

		if (0 != l->deleted)
			continue;
		if ((0 != l->manual || 0 == l->has_sup) && NULL == smap_get(&ctx->t.superseded, l->key))
		{
			e = smap_put(&ctx->t.after, l->key, &created);
			if (1 == created)
				e->i = (zbx_int64_t)l->id;
		}
	}


	return 1;
}

/* 7. outcomes of the claims */
static int	tl_resolve_outcomes(tl_resolve_t *ctx)
{
	zbx_topology_run_t	*run = ctx->run;
	int			full_run = ctx->full_run;

	/* 7. outcomes of the claims */
	for (int ci = 0; ci < ctx->t.claims_ord.values_num; ci++)
	{
		tl_claim_t		*cl = (tl_claim_t *)ctx->t.claims_ord.values[ci];
		sent_t			*ae, *sbe;
		zbx_vector_ptr_t	*sb;
		zbx_vector_uint64_t	holding;
		zbx_uint64_t		edge_id = 0;

		TL_TICK();
		if (0 != cl->removed)
			continue;
		if (NULL != (ae = smap_get(&ctx->t.after, cl->key)))
		{
			for (int k = 0; k < cl->indexes.values_num; k++)
				tl_res_set(&ctx->t, (int)cl->indexes.values[k], "applied", (zbx_uint64_t)ae->i);
			continue;
		}
		sbe = smap_get(&ctx->t.superseded_by, cl->key);
		sb = NULL == sbe ? NULL : (zbx_vector_ptr_t *)sbe->p;
		zbx_vector_uint64_create(&holding);
		for (int k = 0; k < cl->blockers.values_num + (NULL == sb ? 0 : sb->values_num); k++)
		{
			const char	*entity;
			int		in_sb = 0;

			if (k < cl->blockers.values_num)
				entity = ((const tl_blk_t *)cl->blockers.values[k])->key;
			else
				entity = (const char *)sb->values[k - cl->blockers.values_num];
			for (int q = 0; NULL != sb && q < sb->values_num; q++)
			{
				if (0 == strcmp((const char *)sb->values[q], entity))
					in_sb = 1;
			}
			if (NULL != (ae = smap_get(&ctx->t.after, entity)) && (0 != tl_held(&ctx->t, entity, cl->key) ||
					0 != in_sb || (0 == full_run && 2 == tl_blk_kind(cl, entity))))
				zbx_vector_uint64_append(&holding, (zbx_uint64_t)ae->i);
		}
		for (int k = 0; NULL != sb && k < sb->values_num; k++)
		{
			if (NULL != (ae = smap_get(&ctx->t.after, (const char *)sb->values[k])))
				zbx_vector_uint64_append(&holding, (zbx_uint64_t)ae->i);
		}
		if (0 < holding.values_num)
		{
			zbx_vector_uint64_sort(&holding, ZBX_DEFAULT_UINT64_COMPARE_FUNC);
			edge_id = holding.values[0];
		}
		else
		{
			sent_t	*lk = smap_get(&ctx->t.link_by_key, cl->key);

			if (NULL != lk)
				edge_id = (zbx_uint64_t)lk->i;
		}
		zbx_vector_uint64_destroy(&holding);
		for (int k = 0; k < cl->indexes.values_num; k++)
			tl_res_set(&ctx->t, (int)cl->indexes.values[k], "conflict", edge_id);
	}

	/* 7b. device-level sightings of a cable known at port level take the outcome of that cable */
	for (int i = 0; i < ctx->n; i++)
	{
		const tl_cand_t	*c = &ctx->t.cands[i];
		sent_t		*le;
		tl_claim_t	*tc;

		TL_TICK();
		if (NULL == c->ekey || 0 == c->device_level || NULL == (le = smap_get(&ctx->t.lower_of, c->ekey)))
			continue;
		if (NULL != le->p)
		{
			int	first;

			tc = tl_claim_get(&ctx->t, (const char *)le->p);
			if (NULL == tc || 0 == tc->indexes.values_num)
				continue;
			first = (int)tc->indexes.values[0];
			ctx->t.res[i].outcome = ctx->t.res[first].outcome;
			ctx->t.res[i].edge_id = ctx->t.res[first].edge_id;
			ctx->t.res[i].lower = 1;
			ctx->t.res[i].set = 1;
			continue;
		}
		tl_res_set(&ctx->t, i, "applied", (zbx_uint64_t)le->i);
		ctx->t.res[i].lower = 1;
		tl_edge_attrs_forget(&ctx->t, (zbx_uint64_t)le->i);
		if (SUCCEED != zbx_topology_store_confirm_lower(run, (zbx_uint64_t)le->i, c->local_port_id, (int)c->clock))
			return 0;
	}

	/* 7d. attrs.ports_differ */
	for (int k = 0; k < ctx->t.ports_differ_ids.values_num; k++)
	{
		zbx_jv_t	*attrs = tl_edge_attrs(&ctx->t, ctx->t.ports_differ_ids.values[k]);
		const zbx_jv_t	*hint = (const zbx_jv_t *)ctx->t.ports_differ_hints.values[k];
		int		r = SUCCEED;

		if (0 == zbx_jv_equal(zbx_jv_get(attrs, "ports_differ"), hint))
		{
			zbx_jv_set(attrs, "ports_differ", zbx_jv_clone(hint));
			r = tl_set_attrs(&ctx->t, ctx->t.ports_differ_ids.values[k], attrs);
		}
		zbx_jv_free(attrs);
		if (SUCCEED != r)
			return 0;
		zbx_jv_inc(ctx->t.summary, "links_ports_differ", 1);
	}
	for (int li = 0; li < ctx->t.links.values_num; li++)
	{
		tl_link_t	*l = (tl_link_t *)ctx->t.links.values[li];

		if (0 != l->deleted || 0 != l->device_level || 0 == tl_is_active_discovered(l) ||
				NULL == smap_get(&ctx->t.rules, l->key) ||
				FAIL != zbx_vector_uint64_search(&ctx->t.ports_differ_ids, l->id, ZBX_DEFAULT_UINT64_COMPARE_FUNC))
			continue;
		{
			zbx_jv_t	*attrs = tl_edge_attrs(&ctx->t, l->id);
			int		r = SUCCEED;

			if (0 == zbx_jv_is_null(zbx_jv_get(attrs, "ports_differ")))
			{
				zbx_jv_del(attrs, "ports_differ");
				r = tl_set_attrs(&ctx->t, l->id, attrs);
			}
			zbx_jv_free(attrs);
			if (SUCCEED != r)
				return 0;
		}
	}

	/* 7c. last_seen_dst of a device_link: the far Device's own reporter names the local Device on some port */
	if (NULL == (ctx->result = zbx_dbconn_select(ctx->t.db, "select id,src_id,dst_id,attrs from topo_edges"
			" where type='device_link'")))
		return 0;
	{
		zbx_vector_ptr_t	edges;	/* char *[4] rows, copied: other statements run in the loop */
		int			failed = 0;

		zbx_vector_ptr_create(&edges);
		while (NULL != (ctx->row = zbx_db_fetch(ctx->result)))
		{
			char	**r = (char **)zbx_malloc(NULL, sizeof(char *) * 4);

			for (int k = 0; k < 4; k++)
				r[k] = zbx_strdup(NULL, ctx->row[k]);
			zbx_vector_ptr_append(&edges, r);
		}
		zbx_db_free_result(ctx->result);
		for (int k = 0; 0 == failed && k < edges.values_num; k++)
		{
			char		**r = (char **)edges.values[k];
			zbx_uint64_t	id, src, dst, local_device;
			zbx_int64_t	reply = 0;
			zbx_jv_t	*attrs;

			ZBX_STR2UINT64(id, r[0]);
			ZBX_STR2UINT64(src, r[1]);
			ZBX_STR2UINT64(dst, r[2]);
			local_device = tl_device_of(&ctx->t, src);
			if (0 != local_device)
			{
				for (int i = 0; i < ctx->n; i++)
				{
					const tl_cand_t	*c = &ctx->t.cands[i];

					if (c->remote_device_id == local_device && 0 != c->local_port_id &&
							tl_device_of(&ctx->t, c->local_port_id) == dst)
						reply = tl_max(reply, c->clock);
				}
			}
			attrs = zbx_jv_parse_obj(r[3]);
			if (reply > zbx_jv_get_int(attrs, "last_seen_dst", 0))
			{
				zbx_jv_set(attrs, "last_seen_dst", zbx_jv_int(reply));
				zbx_jv_set(attrs, "last_seen", zbx_jv_int(tl_max(zbx_jv_get_int(attrs, "last_seen_src",
						0), reply)));
				if (SUCCEED != tl_set_attrs(&ctx->t, id, attrs))
					failed = 1;
			}
			zbx_jv_free(attrs);
		}
		for (int q = 0; q < edges.values_num; q++)
		{
			for (int w = 0; w < 4; w++)
				zbx_free(((char **)edges.values[q])[w]);
			zbx_free(edges.values[q]);
		}
		zbx_vector_ptr_destroy(&edges);
		if (0 != failed)
			return 0;
	}


	return 1;
}

/* 8. observations mirror the snapshot */
static int	tl_resolve_observations(tl_resolve_t *ctx)
{
	zbx_topology_run_t	*run = ctx->run;
	int			full_run = ctx->full_run;

	/* 8. observations mirror the snapshot */
	for (int i = 0; i < ctx->n; i++)
	{
		const tl_cand_t	*c = &ctx->t.cands[i];
		const char	*outcome = ctx->t.res[i].outcome, *precision, *reason;
		zbx_uint64_t	oid;

		TL_TICK();
		precision = NULL != c->pre_outcome ? NULL : (0 != c->device_level ? "device" : "port");
		if (NULL != c->pre_outcome && 0 == strcmp(c->pre_outcome, "local_port_unresolved"))
			reason = c->unresolved_reason;
		else
			reason = 0 != c->device_level ? c->far_port_reason : NULL;
		oid = zbx_topology_store_observation(run, c->itemid, c->local_port_ref, c->local_port_id,
				c->remote_key, c->remote_attrs, outcome, ctx->t.res[i].edge_id, c->remote_device_id,
				(int)c->clock, precision, reason, ctx->t.res[i].lower, c->row_id, c->claim_row_id);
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
		zbx_jv_inc(zbx_jv_obj_at(ctx->t.summary, "observations"), outcome, 1);
	}
	if (0 != full_run && NULL != run->neighbor_snapshots)
	{
		for (int k = 0; k < zbx_jv_len(run->neighbor_snapshots); k++)
		{
			zbx_uint64_t		itemid;
			zbx_vector_uint64_t	stale, *tv;

			TL_TICK();
			ZBX_STR2UINT64(itemid, zbx_jv_key_at(run->neighbor_snapshots, k));
			if (NULL == (ctx->result = zbx_dbconn_select(ctx->t.db, "select o.row_id from topo_link_state o join topo_lld_row r on r.topo_lld_rowid=o.row_id"
					" where r.itemid=" ZBX_FS_UI64 " order by o.row_id", itemid)))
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

/* 8a. discovered_via of a discovered link (model 4.2 2.172, D114): the first source, in the order lldp, cdp, then the others by name, of the link's current    */
/* applied observations, so it follows the input and not the order of the rules or of the runs. This pass has the last word over the value that the writers of  */
/* a link gave it above. A link with no current applied observation keeps its value; a manual link does not change.                                            */
static int	tl_source_rank(const char *source)
{
	return 0 == strcmp(source, "lldp") ? 0 : (0 == strcmp(source, "cdp") ? 1 : 2);
}

static void	tl_str_free(void *p)
{
	zbx_free(p);
}

static int	tl_resolve_via(tl_resolve_t *ctx)
{
	zbx_topology_run_t	*run = ctx->run;
	pmap_t			via;
	zbx_vector_uint64_t	ids;
	int			ret = 0;

	/* "current" as for the read side of the observations (7.3): a usable snapshot of an enabled rule of an enabled host, the row neither lost nor disabled */
	if (NULL == (ctx->result = zbx_dbconn_select(ctx->t.db, "select o.edge_id,r.row_json from topo_link_state o join topo_lld_row r on r.topo_lld_rowid=o.row_id and r.status=0 and r.disabled=0"
			" join items i on i.itemid=r.itemid and i.status=0"
			" join hosts h on h.hostid=i.hostid and h.status=0"
			" join topo_lld_snapshot s on s.itemid=r.itemid"
			" and exists (select null from topology_prototype tp where tp.itemid=i.itemid)"
			" where o.outcome='applied' and o.edge_id is not null order by o.edge_id")))
		return 0;

	pmap_create(&via, tl_str_free);
	zbx_vector_uint64_create(&ids);

	while (NULL != (ctx->row = zbx_db_fetch(ctx->result)))
	{
		zbx_jv_t	*row;
		const char	*source;
		zbx_uint64_t	edge_id;
		pent_t		*e;
		int		created, rank;

		if (1 != zbx_topology_run_tick(run))
		{
			zbx_db_free_result(ctx->result);
			ctx->ret = SUCCEED;
			goto out;
		}
		ZBX_STR2UINT64(edge_id, ctx->row[0]);
		row = zbx_jv_parse_obj(ctx->row[1]);
		source = zbx_jv_get_str(row, "source", "lldp");
		if ('\0' == *source)
			source = "lldp";
		rank = tl_source_rank(source);
		e = pmap_put(&via, edge_id, &created);
		if (1 == created)
			zbx_vector_uint64_append(&ids, edge_id);
		if (1 == created || rank < tl_source_rank((const char *)e->p) ||
				(rank == tl_source_rank((const char *)e->p) && 0 > strcmp(source, (const char *)e->p)))
		{
			e->p = zbx_strdup((char *)e->p, source);
		}
		zbx_jv_free(row);
	}
	zbx_db_free_result(ctx->result);

	for (int i = 0; i < ids.values_num; i++)
	{
		const char	*source = (const char *)pmap_get(&via, ids.values[i])->p, *stored;
		zbx_jv_t	*attrs;
		int		r = SUCCEED;

		if (1 != zbx_topology_run_tick(run))
		{
			ctx->ret = SUCCEED;
			goto out;
		}
		attrs = tl_edge_attrs(&ctx->t, ids.values[i]);
		stored = zbx_jv_get_str(attrs, "discovered_via", "manual");
		if (0 != strcmp(stored, "manual") && 0 != strcmp(stored, source))
		{
			zbx_jv_set(attrs, "discovered_via", zbx_jv_str(source));
			r = tl_set_attrs(&ctx->t, ids.values[i], attrs);
		}
		zbx_jv_free(attrs);
		if (SUCCEED != r || 0 != ctx->t.failed)
			goto out;
	}
	ret = 1;
out:
	zbx_vector_uint64_destroy(&ids);
	pmap_clear(&via);

	return ret;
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
int	zbx_topology_links_resolve(zbx_topology_run_t *run, int full_run, const zbx_vector_uint64_t *frozen_edges)
{
	tl_resolve_t	resolve, *ctx = &resolve;

	memset(&resolve, 0, sizeof(resolve));
	ctx->run = run;
	ctx->full_run = full_run;
	ctx->frozen_edges = frozen_edges;
	ctx->ret = FAIL;
	ctx->empty_attrs = zbx_jv_obj();

	tl_init(&ctx->t, run, full_run);
	smap_create(&ctx->by_pair, tl_pair_free);
	pmap_create(&ctx->counted_groups, NULL);
	pmap_create(&ctx->claimants_counted, NULL);
	pmap_create(&ctx->claims_by_port, tl_vecptr_free);
	pmap_create(&ctx->claimants_of, tl_vecptr_free);
	pmap_create(&ctx->port_candidates, tl_vec_free);
	pmap_create(&ctx->touched, tl_vec_free);
	zbx_vector_ptr_create(&ctx->ordered);
	zbx_vector_ptr_create(&ctx->claim_vec);
	zbx_vector_uint64_create(&ctx->ports);
	zbx_vector_uint64_create(&ctx->tmpv);


	if (0 == tl_resolve_classify(ctx))
		goto out;

	if (0 == tl_resolve_existing(ctx))
		goto out;

	if (0 == tl_resolve_snapshots(ctx))
		goto out;

	if (0 == tl_resolve_legacy(ctx))
		goto out;

	if (0 == tl_resolve_candidates(ctx))
		goto out;

	if (0 == tl_resolve_claims(ctx))
		goto out;

	if (0 == tl_resolve_winners(ctx))
		goto out;

	if (0 == tl_resolve_write(ctx))
		goto out;

	if (0 == tl_resolve_outcomes(ctx))
		goto out;

	if (0 == tl_resolve_observations(ctx))
		goto out;

	if (0 == tl_resolve_via(ctx))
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
	pmap_clear(&ctx->counted_groups);
	pmap_clear(&ctx->claimants_counted);
	pmap_clear(&ctx->claims_by_port);
	pmap_clear(&ctx->claimants_of);
	pmap_clear(&ctx->port_candidates);
	pmap_clear(&ctx->touched);
	zbx_vector_ptr_destroy(&ctx->ordered);
	zbx_vector_ptr_destroy(&ctx->claim_vec);
	zbx_vector_uint64_destroy(&ctx->ports);
	zbx_vector_uint64_destroy(&ctx->tmpv);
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
