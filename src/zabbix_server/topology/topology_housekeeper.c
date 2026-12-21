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

#include "topology_housekeeper.h"
#include "topology_targets.h"

#include "zbxcommon.h"
#include "zbxdb.h"
#include "zbxalgo.h"
#include "zbxnum.h"
#include "zbxstr.h"
#include "zbxtime.h"

#include <unistd.h>

/*
 * The three rules of model 8.10 "What it deletes" (P = the storage period, T = max(P, freshness threshold 8.8)):
 *  1. a Device without represented_by, without an operator decision about it and with `attrs.last_seen` older than T (its Ports, links and observations go by the foreign keys);
 *  2. a discovered link with `superseded_at` older than P;
 *  3. a Port of a reporter that is not in the latest usable PORTS snapshot of the reporter, has no link and was last seen longer ago than P.
 * Never: manual links, Devices with a host or proxy, operator decisions (a no_host record is none and stays).
 *
 * The cycle is a candidate of the run lock (topo_run.owner, a conditional update, no wait) and then the owner of the fence (topo_run_mark.owner, topology-10 section 2.5). Each delete is a
 * transaction that starts with the check of the fence, selects its rows again under the transaction and deletes only those.
 */

/* r.section=1 in the Port filter is TOPOLOGY_SECTION_PORT: the rows of a PORTS rule in topo_lld_row */

/* the rows of rule 1 (alias d; %d: T threshold clock) */
#define TOPOLOGY_HK_DEVICE_FILTER													\
	"d.type='device' and d.represented_by_node_id is null"									\
	" and greatest(coalesce(if(json_type(json_extract(d.attrs,'$.last_seen'))='INTEGER',"					\
	"json_extract(d.attrs,'$.last_seen'),null),0),d.created_at)<%d"								\
	/* a manual Device */														\
	" and not exists (select null from topo_identity_keys k where k.device_id=d.id and k.kind='manual')"			\
	/* a merge, `not the same`, chassis or association decision names one of its keys */					\
	" and not exists (select null from topo_identity_keys k join topo_decision x on x.kind<>'no_host'"			\
	" and (x.key_a=k.`key` or x.key_b=k.`key` or (x.keys_b is not null and"							\
	" case when json_valid(x.keys_b) then json_contains(x.keys_b,json_quote(k.`key`)) else 0 end))"			\
	" where k.device_id=d.id)"												\
	/* no key at all: a decision by a reporter port (`port:` key) may name it, so it stays while one exists */		\
	" and not (not exists (select null from topo_identity_keys k where k.device_id=d.id)"					\
	" and exists (select null from topo_decision x where x.kind<>'no_host' and x.key_a like 'port:%%'))"			\
	/* a manual link to it or to one of its Ports */										\
	" and not exists (select null from topo_edges e where json_unquote(json_extract(e.attrs,'$.discovered_via'))='manual'"	\
	" and (e.src_id=d.id or e.dst_id=d.id or e.src_id in (select p.id from topo_nodes p where p.device_id=d.id)"		\
	" or e.dst_id in (select p.id from topo_nodes p where p.device_id=d.id)))"						\
	/* an acknowledgement of a manual link that names it */									\
	" and not exists (select null from topo_edges e where json_extract(e.attrs,'$.shadow_ack[*].device_id') is not null"	\
	" and json_contains(json_extract(e.attrs,'$.shadow_ack[*].device_id'),cast(d.id as json)))"

/* the links of rule 2 (alias e; %d: P threshold clock) */
#define TOPOLOGY_HK_LINK_FILTER														\
	"coalesce(json_unquote(json_extract(e.attrs,'$.discovered_via')),'')<>'manual'"						\
	" and json_type(json_extract(e.attrs,'$.superseded_at'))='INTEGER'"							\
	" and json_extract(e.attrs,'$.superseded_at')<%d"

/* the Ports of rule 3 (alias p; %d: P threshold clock, %d: now - freshness threshold, the oldest usable PORTS snapshot) */
#define TOPOLOGY_HK_PORT_FILTER														\
	"p.type='port' and p.updated_at<%d and p.device_id is not null"								\
	" and not exists (select null from topo_edges e where e.src_id=p.id or e.dst_id=p.id)"					\
	" and exists (select null from topo_nodes d join topo_nodes h on h.id=d.represented_by_node_id and h.type='host'"	\
	" where d.id=p.device_id"												\
	/* the reporter has a usable PORTS snapshot with rows, and the Port is not one of them */				\
	" and exists (select null from topo_lld_snapshot s join topo_lld_row r on r.itemid=s.itemid and r.section=1 where s.hostid=h.host_ref and s.clock>=%d)"						\
	" and not exists (select null from topo_lld_snapshot s join topo_lld_row r on r.itemid=s.itemid and r.section=1 where s.hostid=h.host_ref and s.clock>=%d"						\
	" and r.if_index=coalesce(json_extract(p.attrs,'$.if_index'),-1)))"

typedef struct
{
	const char	*token;
	int		now;
	int		batch;
	const zbx_topology_hk_hooks_t	*hooks;
}
topology_hk_t;

static int	topology_hk_table_exists(void)
{
	zbx_db_result_t	result;
	int		ret = SUCCEED;

	if (NULL == (result = zbx_db_select("select 1 from topo_run_mark where id=1")))
		return FAIL;

	if (NULL == zbx_db_fetch(result))
		ret = FAIL;

	zbx_db_free_result(result);

	return ret;
}

/* the lease: one conditional update, no wait; a run, an action or a cycle that is not finished holds it */
static int	topology_hk_lease_take(const char *token, int now)
{
	return 0 < zbx_db_execute("update topo_run set owner='%s',heartbeat=%d where id=1 and owner=''", token, now) ?
			SUCCEED : FAIL;
}

static void	topology_hk_lease_release(const char *token)
{
	(void)zbx_db_execute("update topo_run set owner='',heartbeat=0 where id=1 and owner='%s'", token);
}


/* 1: the value of the first column of the select equals `expected`; the select never waits for a lock */
static int	topology_hk_owner_is(const char *sql, const char *expected)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	int		ret = FAIL;

	if (NULL == (result = zbx_db_select("%s", sql)))
		return FAIL;

	if (NULL != (row = zbx_db_fetch(result)) && 0 == strcmp(row[0], expected))
		ret = SUCCEED;

	zbx_db_free_result(result);

	return ret;
}

static int	topology_hk_lease_beat(const char *token, int now)
{
	/* an update that finds the same heartbeat changes no row: the owner is read to tell that the lease is still the cycle's */
	if (0 > zbx_db_execute("update topo_run set heartbeat=%d where id=1 and owner='%s'", now, token))
		return FAIL;

	return topology_hk_owner_is("select owner from topo_run where id=1", token);
}

/* the fence transaction of the cycle: the mark row first, then the run row; the owner of the run row must be the token; then the token is the owner of the mark (topology-10 section 2.5) */
static int	topology_hk_fence_take(const char *token)
{
	zbx_db_begin();

	/* the mark row exists by the schema; a lock held by a step of another owner makes the select fail (nowait) */
	if (SUCCEED != topology_hk_owner_is("select 'x' from topo_run_mark where id=1 for update nowait", "x") ||
			SUCCEED != topology_hk_owner_is("select owner from topo_run where id=1 for update nowait", token) ||
			0 > zbx_db_execute("update topo_run_mark set owner='%s',crash_mark=null where id=1", token))
	{
		zbx_db_rollback();
		return FAIL;
	}

	return ZBX_DB_OK == zbx_db_commit() ? SUCCEED : FAIL;
}

/* the first statement of every delete transaction: the fence is still the token's */
static int	topology_hk_begin(const char *token)
{
	zbx_db_begin();

	if (SUCCEED != topology_hk_owner_is("select owner from topo_run_mark where id=1 for update nowait", token))
	{
		zbx_db_rollback();
		return FAIL;
	}

	return SUCCEED;
}

static int	topology_hk_beat_and_begin(const topology_hk_t *hk)
{
	/* the lease is still the cycle's (a run that took it over after a timeout would have changed the owner) */
	if (SUCCEED != topology_hk_lease_beat(hk->token, (int)time(NULL)))
		return FAIL;

	return topology_hk_begin(hk->token);
}

static void	topology_hk_ids_free(zbx_vector_uint64_t *ids)
{
	zbx_vector_uint64_destroy(ids);
}

static void	topology_hk_select_ids(const char *sql, zbx_vector_uint64_t *ids)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;

	if (NULL == (result = zbx_db_select("%s", sql)))
		return;

	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_uint64_t	id;

		ZBX_STR2UINT64(id, row[0]);
		zbx_vector_uint64_append(ids, id);
	}

	zbx_db_free_result(result);
}

static char	*topology_hk_list(const zbx_vector_uint64_t *ids)
{
	char	*list = NULL;
	size_t	alloc = 0, offset = 0;

	for (int i = 0; i < ids->values_num; i++)
		zbx_snprintf_alloc(&list, &alloc, &offset, "%s" ZBX_FS_UI64, 0 == i ? "" : ",", ids->values[i]);

	return list;
}

static int	topology_hk_count(const char *sql)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	int		count = 0;

	if (NULL == (result = zbx_db_select("%s", sql)))
		return 0;

	if (NULL != (row = zbx_db_fetch(result)))
		count = atoi(row[0]);

	zbx_db_free_result(result);

	return count;
}

#define TOPOLOGY_HK_EDGES_OF_DEVICES													\
	"select count(distinct e.id) from topo_edges e where e.src_id in (%s) or e.dst_id in (%s)"					\
	" or e.src_id in (select id from topo_nodes where device_id in (%s))"							\
	" or e.dst_id in (select id from topo_nodes where device_id in (%s))"

/* one batch of one rule: 0 nothing eligible, 1 something deleted, -1 the batch stopped (fence lost or a database error) */
static int	topology_hk_batch(const topology_hk_t *hk, const char *rule, const char *candidate_sql, const char *id_table,
		const char *recheck_sql, zbx_topology_hk_result_t *result)
{
	zbx_vector_uint64_t	candidates, ids;
	char			*list, *sql = NULL;
	size_t			sql_alloc = 0, sql_offset = 0;
	int			ret = 0;

	if (NULL != hk->hooks && NULL != hk->hooks->before_batch)
		hk->hooks->before_batch(hk->hooks->data, rule);

	zbx_vector_uint64_create(&candidates);
	zbx_vector_uint64_create(&ids);
	topology_hk_select_ids(candidate_sql, &candidates);

	if (0 == candidates.values_num)
		goto out;

	if (SUCCEED != topology_hk_beat_and_begin(hk))
	{
		result->fence_lost = 1;
		ret = -1;
		goto out;
	}

	/* the rows are selected again under the transaction: only those that are still eligible are deleted */
	list = topology_hk_list(&candidates);
	zbx_snprintf_alloc(&sql, &sql_alloc, &sql_offset, "%s and %s.id in (%s)", recheck_sql, id_table, list);
	zbx_free(list);
	topology_hk_select_ids(sql, &ids);
	zbx_free(sql);

	if (0 == ids.values_num)
	{
		zbx_db_rollback();
		goto out;
	}

	list = topology_hk_list(&ids);

	if (0 == strcmp(rule, "devices"))
	{
		char	*count_sql = zbx_dsprintf(NULL, TOPOLOGY_HK_EDGES_OF_DEVICES, list, list, list, list);

		result->links += topology_hk_count(count_sql);
		zbx_free(count_sql);
		count_sql = zbx_dsprintf(NULL, "select count(*) from topo_nodes where type='port' and device_id in (%s)", list);
		result->ports += topology_hk_count(count_sql);
		zbx_free(count_sql);
		count_sql = zbx_dsprintf(NULL, "select count(*) from topo_observations where local_port_id in"
				" (select id from topo_nodes where type='port' and device_id in (%s))", list);
		result->observations += topology_hk_count(count_sql);
		zbx_free(count_sql);

		if (0 > zbx_db_execute("delete from topo_nodes where type='device' and id in (%s)", list))
			ret = -1;
		else
			result->devices += ids.values_num;
	}
	else if (0 == strcmp(rule, "links"))
	{
		if (0 > zbx_db_execute("delete from topo_edges where id in (%s)", list))
			ret = -1;
		else
		{
			result->links += ids.values_num;
			result->links_superseded += ids.values_num;
		}
	}
	else
	{
		char	*count_sql = zbx_dsprintf(NULL, "select count(*) from topo_observations where local_port_id in (%s)", list);

		result->observations += topology_hk_count(count_sql);
		zbx_free(count_sql);

		if (0 > zbx_db_execute("delete from topo_nodes where type='port' and id in (%s)", list))
			ret = -1;
		else
		{
			result->ports += ids.values_num;
			result->ports_orphan += ids.values_num;
		}
	}

	zbx_free(list);

	if (-1 == ret || ZBX_DB_OK != zbx_db_commit())
	{
		if (-1 != ret)
			ret = -1;
		else
			zbx_db_rollback();
	}
	else
		ret = 1;
out:
	topology_hk_ids_free(&candidates);
	topology_hk_ids_free(&ids);

	return ret;
}

static int	topology_hk_rule(const topology_hk_t *hk, const char *rule, const char *candidate_sql, const char *id_table,
		const char *recheck_sql, zbx_topology_hk_result_t *result)
{
	int	ret;

	/* a batch that deleted something is followed by the next, until nothing is eligible; `batch` limits each */
	while (1 == (ret = topology_hk_batch(hk, rule, candidate_sql, id_table, recheck_sql, result)))
		;

	return ret;
}

int	zbx_topology_housekeeping_deleted(const zbx_topology_hk_result_t *result)
{
	return result->devices + result->ports + result->links + result->observations;
}

/* one record "Topology" (resource 62) of the Zabbix server per cycle that deleted something (model 8.10 "Audit"): the counts */
static void	topology_hk_audit(const zbx_topology_hk_result_t *result, int now, int period)
{
	char	auditid[CUID_LEN], recordsetid[CUID_LEN], *details;

	zbx_new_cuid(auditid);
	zbx_new_cuid(recordsetid);
	details = zbx_dsprintf(NULL, "{\"topologyrun.name\":[\"add\",\"Housekeeper\"],\"topologyrun.period\":[\"add\",\"%d\"],"
			"\"topologyrun.devices_deleted\":[\"add\",\"%d\"],\"topologyrun.ports_deleted\":[\"add\",\"%d\"],"
			"\"topologyrun.links_deleted\":[\"add\",\"%d\"],\"topologyrun.links_superseded_deleted\":[\"add\",\"%d\"],"
			"\"topologyrun.ports_orphan_deleted\":[\"add\",\"%d\"],\"topologyrun.observations_deleted\":[\"add\",\"%d\"]}",
			period, result->devices, result->ports, result->links, result->links_superseded, result->ports_orphan,
			result->observations);
	(void)zbx_db_execute("insert into auditlog (auditid,userid,username,clock,action,ip,resourceid,resourcename,resourcetype,"
			"recordsetid,details) values ('%s',null,'Zabbix server',%d,%d,'',1,'Housekeeper',62,'%s','%s')",
			auditid, now, 2, recordsetid, details);
	zbx_free(details);
}

void	zbx_topology_housekeeping(int now, int period, int batch, const zbx_topology_hk_hooks_t *hooks,
		zbx_topology_hk_result_t *result)
{
	topology_hk_t	hk;
	char		token[64], *candidate, *recheck, limit[32] = "";
	int		fresh, device_clock, link_clock, port_clock, snapshot_clock;

	memset(result, 0, sizeof(*result));

	if (period < SEC_PER_DAY || SUCCEED != topology_hk_table_exists())
		return;

	zbx_snprintf(token, sizeof(token), "hk-%d-%d", (int)getpid(), now);
	hk.token = token;
	hk.now = now;
	hk.batch = batch;
	hk.hooks = hooks;

	if (SUCCEED != topology_hk_lease_take(token, now))
	{
		result->skipped = 1;
		return;
	}

	if (SUCCEED != topology_hk_fence_take(token))
	{
		topology_hk_lease_release(token);
		result->skipped = 1;
		zabbix_log(LOG_LEVEL_DEBUG, "topology housekeeping: the fence is not free, skipped");
		return;
	}

	fresh = zbx_topology_fresh_seconds();
	device_clock = now - (period > fresh ? period : fresh);
	link_clock = port_clock = now - period;
	snapshot_clock = now - fresh;

	if (0 < batch)
		zbx_snprintf(limit, sizeof(limit), " limit %d", batch);

	/* rule 1 */
	candidate = zbx_dsprintf(NULL, "select d.id from topo_nodes d where " TOPOLOGY_HK_DEVICE_FILTER " order by d.id%s", device_clock, limit);
	recheck = zbx_dsprintf(NULL, "select d.id from topo_nodes d where " TOPOLOGY_HK_DEVICE_FILTER, device_clock);
	(void)topology_hk_rule(&hk, "devices", candidate, "d", recheck, result);
	zbx_free(candidate);
	zbx_free(recheck);

	/* rule 2 */
	if (0 == result->fence_lost)
	{
		candidate = zbx_dsprintf(NULL, "select e.id from topo_edges e where " TOPOLOGY_HK_LINK_FILTER " order by e.id%s", link_clock, limit);
		recheck = zbx_dsprintf(NULL, "select e.id from topo_edges e where " TOPOLOGY_HK_LINK_FILTER, link_clock);
		(void)topology_hk_rule(&hk, "links", candidate, "e", recheck, result);
		zbx_free(candidate);
		zbx_free(recheck);
	}

	/* rule 3 */
	if (0 == result->fence_lost)
	{
		candidate = zbx_dsprintf(NULL, "select p.id from topo_nodes p where " TOPOLOGY_HK_PORT_FILTER " order by p.id%s", port_clock,
				snapshot_clock, snapshot_clock, limit);
		recheck = zbx_dsprintf(NULL, "select p.id from topo_nodes p where " TOPOLOGY_HK_PORT_FILTER, port_clock, snapshot_clock,
				snapshot_clock);
		(void)topology_hk_rule(&hk, "ports", candidate, "p", recheck, result);
		zbx_free(candidate);
		zbx_free(recheck);
	}

	if (0 != zbx_topology_housekeeping_deleted(result))
		topology_hk_audit(result, now, period);

	topology_hk_lease_release(token);
}
