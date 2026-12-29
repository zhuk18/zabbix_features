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
 * The targets of a topology-mode network discovery rule, read from what the runs wrote (topo_nodes, topo_link_state), from the operator decisions (topo_decision) and from the host
 * interfaces. They are read from the database when the rule is due: the discoverer has no run of its own, and a run keeps nothing in memory after it ends. A file of its own, so that the
 * database test links it without the server (server/029, D114 item 7).
 */

#include "topology_targets.h"
#include "topology_jv.h"
#include "topology_run.h"
#include "topology_normalize.h"

#include "zbxcommon.h"
#include "zbxdb.h"
#include "zbxnum.h"
#include "zbxstr.h"
#include "zbxtime.h"
#include "zbx_item_constants.h"
#include "zbx_host_constants.h"

static void	topology_targets_cand_free(zbx_topo_target_cand_t *c)
{
	zbx_vector_str_clear_ext(&c->addresses, zbx_str_free);
	zbx_vector_str_destroy(&c->addresses);
	zbx_free(c);
}

static int	topology_targets_capable(const char *caps)
{
	const char	*p = caps;

	/* the capability names as received, separated by white space (CTopologyDeviceClass::bitsOf) */
	while ('\0' != *p)
	{
		const char	*e;

		while (' ' == *p || '\t' == *p || '\n' == *p)
			p++;

		for (e = p; '\0' != *e && ' ' != *e && '\t' != *e && '\n' != *e; e++)
			;

		if ((6 == e - p && 0 == strncmp(p, "bridge", 6)) || (6 == e - p && 0 == strncmp(p, "router", 6)))
			return SUCCEED;

		p = e;
	}

	return FAIL;
}

/* appends an address that can be probed (not hidden, not link-local) once; `unroutable` (may be NULL) is set when the address is left out for that reason */
static void	topology_targets_add_address(zbx_vector_str_t *addresses, const char *address, int *unroutable)
{
	char	*text;

	if (NULL == address || '\0' == *address || NULL == (text = zbx_topology_normalize_ip(address)))
		return;

	if (0 != zbx_topology_addr_counts_as_identity(text))
	{
		for (int i = 0; i < addresses->values_num; i++)
		{
			if (0 == strcmp(addresses->values[i], text))
			{
				zbx_free(text);
				return;
			}
		}

		zbx_vector_str_append(addresses, text);
		return;
	}

	if (NULL != unroutable)
		*unroutable = 1;

	zbx_free(text);
}

static int	topology_targets_cand_compare(const void *d1, const void *d2);

/* marks the candidate of the Device `deviceid`, when it is one */
static void	topology_targets_block(const zbx_vector_ptr_t *cands, zbx_uint64_t deviceid)
{
	zbx_topo_target_cand_t	key, *keyp = &key;
	int			i;

	key.deviceid = deviceid;

	if (FAIL != (i = zbx_vector_ptr_bsearch(cands, keyp, topology_targets_cand_compare)))
		((zbx_topo_target_cand_t *)cands->values[i])->no_host = 1;
}

/* the name key of the attribute `name` of an `attrs` text; allocated, may be empty */
static char	*topology_targets_name_key(const zbx_jv_t *attrs, const char *name)
{
	char	*key = zbx_topology_addr_name_key(zbx_jv_get_str(attrs, name, ""));

	return NULL != key ? key : zbx_strdup(NULL, "");
}

/*
 * The one Device that a `port:<hostid>:<port name key>:<name key>` record finds (model §6.7.8): a Device without an
 * identity key whose scope Port is a Port of that reporter with that port name key, and whose own name key is the
 * name key. 0 when there is none or there are several.
 */
static zbx_uint64_t	topology_targets_port_keyed(const char *record_key)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	zbx_uint64_t	found = 0;
	int		several = 0;

	if (NULL == (result = zbx_db_select("select d.id,d.attrs from topo_nodes d where d.type='device' and not exists"
			" (select null from topo_identity_keys k where k.device_id=d.id) order by d.id")))
		return 0;

	while (NULL != (row = zbx_db_fetch(result)) && 0 == several)
	{
		zbx_jv_t		*attrs;
		zbx_vector_uint64_t	ports;
		zbx_uint64_t		deviceid;
		char			*name_key;

		if (NULL == (attrs = zbx_jv_parse_obj(row[1])))
			continue;

		ZBX_STR2UINT64(deviceid, row[0]);
		name_key = topology_targets_name_key(attrs, "sysname");
		zbx_vector_uint64_create(&ports);
		zbx_topology_addr_scope_ports(attrs, &ports);

		for (int i = 0; i < ports.values_num && '\0' != *name_key && found != deviceid; i++)
		{
			zbx_db_result_t	port;
			zbx_db_row_t	port_row;

			if (NULL == (port = zbx_db_select("select p.attrs,h.host_ref from topo_nodes p"
					" join topo_nodes r on r.id=p.device_id"
					" join topo_nodes h on h.id=r.represented_by_node_id and h.type='host'"
					" where p.type='port' and p.id=" ZBX_FS_UI64, ports.values[i])))
				continue;

			if (NULL != (port_row = zbx_db_fetch(port)))
			{
				zbx_jv_t	*port_attrs;

				if (NULL != (port_attrs = zbx_jv_parse_obj(port_row[0])))
				{
					char	*port_key = topology_targets_name_key(port_attrs, "name"), *key;

					key = zbx_dsprintf(NULL, "port:%s:%s:%s", port_row[1], port_key, name_key);

					if ('\0' != *port_key && 0 == strcmp(key, record_key))
					{
						several = 0 != found;
						found = deviceid;
					}

					zbx_free(key);
					zbx_free(port_key);
					zbx_jv_free(port_attrs);
				}
			}

			zbx_db_free_result(port);
		}

		zbx_vector_uint64_destroy(&ports);
		zbx_free(name_key);
		zbx_jv_free(attrs);
	}

	zbx_db_free_result(result);

	return 0 != several ? 0 : found;
}

/*
 * The operator decision `no_host` (model §6.7.8, D115): the Device that a record finds by its current identity keys
 * (a replaced key does not count) is no target. A record that finds no Device or several does nothing.
 */
static void	topology_targets_no_host(const zbx_vector_ptr_t *cands)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;

	if (NULL == (result = zbx_db_select("select key_a from topo_decision where kind='no_host' order by decisionid")))
		return;

	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_db_result_t	holders;
		zbx_db_row_t	holder;
		zbx_uint64_t	deviceid = 0;
		char		*key_esc;
		int		num = 0;

		if (0 == strncmp(row[0], "port:", 5))
		{
			if (0 != (deviceid = topology_targets_port_keyed(row[0])))
				topology_targets_block(cands, deviceid);

			continue;
		}

		key_esc = zbx_db_dyn_escape_string(row[0]);

		if (NULL != (holders = zbx_db_select("select distinct device_id from topo_identity_keys where key_='%s'"
				" and replaced=0", key_esc)))
		{
			while (NULL != (holder = zbx_db_fetch(holders)))
			{
				ZBX_STR2UINT64(deviceid, holder[0]);
				num++;
			}

			zbx_db_free_result(holders);
		}

		zbx_free(key_esc);

		if (1 == num)
			topology_targets_block(cands, deviceid);
	}

	zbx_db_free_result(result);
}

/* IPv4 before IPv6, then the text */
static int	topology_targets_address_compare(const void *a, const void *b)
{
	const char	*s1 = *(const char * const *)a, *s2 = *(const char * const *)b;
	int		v6_1 = NULL != strchr(s1, ':'), v6_2 = NULL != strchr(s2, ':');

	return v6_1 != v6_2 ? v6_1 - v6_2 : strcmp(s1, s2);
}

static int	topology_targets_cand_compare(const void *d1, const void *d2)
{
	const zbx_topo_target_cand_t	*c1 = *(const zbx_topo_target_cand_t * const *)d1;
	const zbx_topo_target_cand_t	*c2 = *(const zbx_topo_target_cand_t * const *)d2;

	ZBX_RETURN_IF_NOT_EQUAL(c1->deviceid, c2->deviceid);

	return 0;
}

/*
 * The Devices with their addresses, in the order of their ids; without `with_hosts` only those without a host. FAIL
 * when the database cannot be read.
 */
/* the candidate of a Device; NULL when the Device is none. The candidates are sorted by Device. */
static zbx_topo_target_cand_t	*topology_targets_cand(zbx_vector_ptr_t *cands, const char *deviceid)
{
	zbx_topo_target_cand_t	key, *keyp = &key;
	int			i;

	ZBX_STR2UINT64(key.deviceid, deviceid);
	i = zbx_vector_ptr_bsearch(cands, keyp, topology_targets_cand_compare);

	return FAIL == i ? NULL : (zbx_topo_target_cand_t *)cands->values[i];
}

/* model 8.7: a Device is not seen (`stale`) when no current row names it and its own snapshot is not current */
static int	topology_targets_mark_stale(zbx_vector_ptr_t *cands, int with_hosts, int now)
{
	zbx_db_result_t		result;
	zbx_db_row_t		row;
	zbx_dbconn_t		*db = NULL;
	zbx_topology_run_t	run;
	int			ret = SUCCEED;

	for (int i = 0; i < cands->values_num; i++)
		((zbx_topo_target_cand_t *)cands->values[i])->stale = 1;

	if (NULL == (result = zbx_db_select("select distinct o.device_id from topo_link_state o"
			" join topo_lld_row r on r.topo_lld_rowid=o.row_id join items i on i.itemid=r.itemid"
			" join hosts h on h.hostid=i.hostid where o.device_id is not null and o.outcome<>'old_snapshot'"
			" and r.status=0 and r.disabled=0 and i.status=%d and h.status=%d", ITEM_STATUS_ACTIVE,
			HOST_STATUS_MONITORED)))
		return FAIL;

	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_topo_target_cand_t	*c;

		if (NULL != (c = topology_targets_cand(cands, row[0])))
			c->stale = 0;
	}
	zbx_db_free_result(result);

	if (0 == with_hosts)	/* a Device without a host gives no data itself */
		return SUCCEED;

	if (NULL == (result = zbx_db_select("select d.id,s.itemid,s.clock from topo_nodes d"
			" join topo_nodes n on n.id=d.represented_by_node_id and n.type='host'"
			" join topo_lld_snapshot s on s.hostid=n.host_ref join items i on i.itemid=s.itemid"
			" join hosts h on h.hostid=i.hostid where d.type='device' and i.status=%d and h.status=%d"
			" order by d.id,s.clock desc", ITEM_STATUS_ACTIVE, HOST_STATUS_MONITORED)))
		return FAIL;

	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_topo_target_cand_t	*c;
		zbx_uint64_t		itemid;
		int			age = now - atoi(row[2]);

		if (NULL == (c = topology_targets_cand(cands, row[0])) || 0 == c->stale)
			continue;

		/* no rule allows less than the minimum: the rule is read only for an older snapshot */
		if (age <= ZBX_TOPO_SNAPSHOT_AGE_MIN)
		{
			c->stale = 0;
			continue;
		}

		if (NULL == db)
		{
			db = zbx_dbconn_create();

			if (ZBX_DB_OK != zbx_dbconn_open(db))
			{
				zbx_dbconn_free(db);
				db = NULL;
				ret = FAIL;
				break;
			}

			zbx_topology_run_init(&run, db, now, NULL, NULL);
		}

		ZBX_STR2UINT64(itemid, row[1]);

		if (age <= zbx_topology_neighbors_allowed_age(&run, itemid))
			c->stale = 0;
	}
	zbx_db_free_result(result);

	if (NULL != db)
	{
		zbx_topology_run_clear(&run);
		zbx_dbconn_close(db);
		zbx_dbconn_free(db);
	}

	return ret;
}

static int	topology_targets_load(zbx_vector_ptr_t *cands, int with_hosts, int now)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;

	if (NULL == (result = zbx_db_select("select id,attrs,represented_by_node_id from topo_nodes where type='device'%s order by id",
			with_hosts ? "" : " and represented_by_node_id is null")))
		return FAIL;

	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_topo_target_cand_t	*c;
		zbx_jv_t		*attrs, *dups;

		c = (zbx_topo_target_cand_t *)zbx_malloc(NULL, sizeof(zbx_topo_target_cand_t));
		memset(c, 0, sizeof(*c));
		zbx_vector_str_create(&c->addresses);
		ZBX_STR2UINT64(c->deviceid, row[0]);
		c->has_host = SUCCEED != zbx_db_is_null(row[2]);

		if (NULL != (attrs = zbx_jv_parse_obj(row[1])))
		{
			dups = zbx_jv_get(attrs, "duplicate_candidates");
			c->duplicate = NULL != dups && 0 < zbx_jv_len(dups);
			/* the management address of the Device goes first */
			topology_targets_add_address(&c->addresses, zbx_jv_get_str(attrs, "mgmt_ip", NULL), &c->unroutable);
			zbx_jv_free(attrs);
		}

		zbx_vector_ptr_append(cands, c);
	}

	zbx_db_free_result(result);

	if (SUCCEED != topology_targets_mark_stale(cands, with_hosts, now))
		return FAIL;

	if (NULL != (result = zbx_db_select("select o.device_id,o.remote_attrs from topo_link_state o join topo_nodes d"
			" on d.id=o.device_id join topo_lld_row r on r.topo_lld_rowid=o.row_id and r.status=0%s order by o.row_id",
			with_hosts ? "" : " where d.represented_by_node_id is null")))
	{
		while (NULL != (row = zbx_db_fetch(result)))
		{
			zbx_topo_target_cand_t	key, *c, *keyp = &key;
			zbx_jv_t		*attrs;
			const char		*caps, *address;
			int			i;

			ZBX_STR2UINT64(key.deviceid, row[0]);

			if (FAIL == (i = zbx_vector_ptr_bsearch(cands, keyp, topology_targets_cand_compare)) ||
					NULL == (attrs = zbx_jv_parse_obj(row[1])))
			{
				continue;
			}

			c = (zbx_topo_target_cand_t *)cands->values[i];

			if (NULL != (caps = zbx_jv_get_str(attrs, "rem_sys_cap", NULL)) &&
					SUCCEED == topology_targets_capable(caps))
			{
				c->capable = 1;
			}

			if (NULL != (address = zbx_jv_get_str(attrs, "rem_mgmt_ip", NULL)))
				topology_targets_add_address(&c->addresses, address, &c->unroutable);

			zbx_jv_free(attrs);
		}

		zbx_db_free_result(result);
	}

	/* the order of preference: the management address of the Device (already first), then IPv4 before IPv6 */
	for (int i = 0; i < cands->values_num; i++)
	{
		zbx_topo_target_cand_t	*c = (zbx_topo_target_cand_t *)cands->values[i];

		if (1 < c->addresses.values_num)
		{
			qsort(c->addresses.values + 1, (size_t)c->addresses.values_num - 1, sizeof(char *),
					topology_targets_address_compare);
		}
	}

	return SUCCEED;
}

void	zbx_topology_targets_read(const zbx_iprange_t *allowed, int allowed_num, zbx_vector_str_t *out)
{
	zbx_db_result_t		result;
	zbx_db_row_t		row;
	zbx_vector_ptr_t	cands;
	zbx_vector_str_t	used, found;
	int			now = (int)time(NULL), *reasons;

	zbx_vector_ptr_create(&cands);
	zbx_vector_str_create(&used);
	zbx_vector_str_create(&found);

	if (SUCCEED != topology_targets_load(&cands, 0, now))
		goto out;

	topology_targets_no_host(&cands);

	if (NULL != (result = zbx_db_select("select distinct ip from interface where ip<>''")))
	{
		while (NULL != (row = zbx_db_fetch(result)))
			zbx_vector_str_append(&used, zbx_strdup(NULL, row[0]));

		zbx_db_free_result(result);
	}

	reasons = (int *)zbx_malloc(NULL, sizeof(int) * (size_t)(cands.values_num + 1));
	zbx_topology_targets_filter(&cands, &used, allowed, allowed_num, &found, reasons);

	for (int i = 0; i < cands.values_num; i++)
	{
		zbx_topo_target_cand_t	*c = (zbx_topo_target_cand_t *)cands.values[i];

		zabbix_log(LOG_LEVEL_DEBUG, "%s() device:" ZBX_FS_UI64 " reason:%d addresses:%d allowed:%d", __func__,
				c->deviceid, reasons[i], c->addresses.values_num, allowed_num);
	}

	zbx_free(reasons);

	for (int i = 0; i < found.values_num; i++)
		zbx_vector_str_append(out, zbx_strdup(NULL, found.values[i]));
out:
	zbx_vector_str_destroy(&found);
	zbx_vector_str_clear_ext(&used, zbx_str_free);
	zbx_vector_str_destroy(&used);
	zbx_vector_ptr_clear_ext(&cands, (zbx_ptr_free_func_t)topology_targets_cand_free);
	zbx_vector_ptr_destroy(&cands);
}

int	zbx_topology_targets_address_no_host(const char *ip)
{
	zbx_db_result_t		result;
	zbx_vector_ptr_t	cands;
	char			*address;
	int			ret = FAIL;

	/* without a record there is nothing to look for */
	if (NULL == (result = zbx_db_select("select null from topo_decision where kind='no_host'")))
		return FAIL;

	if (NULL == zbx_db_fetch(result))
	{
		zbx_db_free_result(result);
		return FAIL;
	}

	zbx_db_free_result(result);

	if (NULL == (address = zbx_topology_normalize_ip(ip)))
		return FAIL;

	zbx_vector_ptr_create(&cands);

	/* a Device that still has a host counts too: a deleted host can stay on its Device until the next run */
	if (SUCCEED == topology_targets_load(&cands, 1, 0))
	{
		topology_targets_no_host(&cands);

		for (int i = 0; i < cands.values_num && SUCCEED != ret; i++)
		{
			const zbx_topo_target_cand_t	*c = (const zbx_topo_target_cand_t *)cands.values[i];

			for (int j = 0; 0 != c->no_host && j < c->addresses.values_num; j++)
			{
				if (0 == strcmp(c->addresses.values[j], address))
				{
					ret = SUCCEED;
					break;
				}
			}
		}
	}

	zbx_vector_ptr_clear_ext(&cands, (zbx_ptr_free_func_t)topology_targets_cand_free);
	zbx_vector_ptr_destroy(&cands);
	zbx_free(address);

	return ret;
}

int	zbx_topology_targets_decide(const zbx_iprange_t *allowed, int allowed_num, zbx_vector_ptr_t *rows)
{
	zbx_db_result_t		result;
	zbx_db_row_t		row;
	zbx_vector_ptr_t	cands;
	zbx_vector_str_t	used;
	int			ret = FAIL;

	zbx_vector_ptr_create(&cands);
	zbx_vector_str_create(&used);

	if (SUCCEED != topology_targets_load(&cands, 1, (int)time(NULL)))
		goto out;

	topology_targets_no_host(&cands);

	if (NULL != (result = zbx_db_select("select distinct ip from interface where ip<>''")))
	{
		while (NULL != (row = zbx_db_fetch(result)))
			zbx_vector_str_append(&used, zbx_strdup(NULL, row[0]));

		zbx_db_free_result(result);
	}

	ret = zbx_topology_targets_classify(&cands, &used, allowed, allowed_num, rows);
out:
	zbx_vector_str_clear_ext(&used, zbx_str_free);
	zbx_vector_str_destroy(&used);
	zbx_vector_ptr_clear_ext(&cands, (zbx_ptr_free_func_t)topology_targets_cand_free);
	zbx_vector_ptr_destroy(&cands);

	return ret;
}

void	zbx_topology_targets_record(zbx_uint64_t druleid, const zbx_iprange_t *allowed, int allowed_num)
{
	zbx_vector_ptr_t	rows;
	int			now = (int)time(NULL);

	zbx_vector_ptr_create(&rows);

	if (SUCCEED != zbx_topology_targets_decide(allowed, allowed_num, &rows))
		goto out;

	/* a table that does not exist yet (the schema is not installed) is not an error of the run */
	zbx_db_begin();

	if (ZBX_DB_OK > zbx_db_execute("delete from topo_crawl_target where druleid=" ZBX_FS_UI64, druleid))
	{
		zbx_db_rollback();
		goto out;
	}

	for (int i = 0; i < rows.values_num; i++)
	{
		const zbx_topo_crawl_row_t	*r = (const zbx_topo_crawl_row_t *)rows.values[i];
		char				*address = NULL != r->address ? zbx_db_dyn_escape_string(r->address) : NULL;

		if (ZBX_DB_OK > zbx_db_execute("insert into topo_crawl_target (druleid,deviceid,address,reason,clock)"
				" values (" ZBX_FS_UI64 "," ZBX_FS_UI64 ",%s%s%s,'%s',%d)", druleid, r->deviceid,
				NULL != address ? "'" : "", NULL != address ? address : "null",
				NULL != address ? "'" : "", r->reason, now))
		{
			zbx_free(address);
			zbx_db_rollback();
			goto out;
		}

		zbx_free(address);
	}

	zbx_db_commit();
out:
	zbx_topology_crawl_rows_free(&rows);
	zbx_vector_ptr_destroy(&rows);
}
