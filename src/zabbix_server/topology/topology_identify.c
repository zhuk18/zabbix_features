/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software; you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

/*
 * server/011: IngestIdentify (PHP IngestIdentify): the step "Identify the far
 * Device" (model section 6.0, 6.7.1, 6.7.4). IngestData (task 154) is not ported: what PHP asks of it is a SELECT.
 */

#include "zbxcommon.h"
#include "topology_linklocal.h"
#include "topology_dbq.h"
#include "zbxdb.h"
#include "zbxnum.h"
#include "zbxstr.h"
#include "zbxalgo.h"

#include "topology_run.h"
#include "topology_normalize.h"

#include <string.h>
#include <stdlib.h>

/* ---------------------------------------------------------------------------------------------------------------- */

/* the result of resolveDevice */
typedef enum { RESOLVE_NONE, RESOLVE_FOUND, RESOLVE_SHARED } resolve_kind_t;

typedef struct
{
	resolve_kind_t		kind;
	zbx_uint64_t		device_id;	/* RESOLVE_FOUND */
	const char		*matched_by;	/* RESOLVE_FOUND: "match", the kind, "replaced_chassis" (static or `kind` argument) */
	const char		*raw;		/* RESOLVE_SHARED */
	const char		*value;
	const char		*key_kind;
	zbx_vector_uint64_t	ids;		/* RESOLVE_SHARED, created by resolve_device */
}
resolve_t;

static int	vec_uint64_has(const zbx_vector_uint64_t *v, zbx_uint64_t id)
{
	return FAIL != zbx_vector_uint64_search(v, id, ZBX_DEFAULT_UINT64_COMPARE_FUNC);
}

static zbx_jv_t	*summary_of(zbx_topology_run_t *run)
{
	if (NULL == run->summary)
		run->summary = zbx_topology_summary_new();

	return run->summary;
}

/* IngestIdentify::resolveDevice; FAIL when a statement failed. The caller clears res->ids. */
static int	resolve_device(zbx_topology_run_t *run, const char *value, const char *raw, const char *kind,
		int for_reporter, const zbx_vector_uint64_t *exclude, resolve_t *res)
{
	zbx_vector_uint64_t	ids, kept, replaced;
	int			ret = FAIL;

	res->kind = RESOLVE_NONE;
	zbx_vector_uint64_create(&res->ids);
	zbx_vector_uint64_create(&ids);
	zbx_vector_uint64_create(&kept);
	zbx_vector_uint64_create(&replaced);

	if (NULL == value)
	{
		ret = SUCCEED;
		goto out;
	}

	if (SUCCEED != zbx_topology_keys_class_holders(run, value, 0, &ids))	/* 6.7.8: the keys of a merge class */
		goto out;

	if (0 != for_reporter || (NULL != exclude && 0 != exclude->values_num))
	{
		/* 6.4 step 5: a reporter never takes a Device that has another representation, nor one that another
		   reporter takes */
		for (int i = 0; i < ids.values_num; i++)
		{
			if (NULL != exclude && 0 != vec_uint64_has(exclude, ids.values[i]))
				continue;

			if (0 != for_reporter)
			{
				zbx_db_result_t	result;
				zbx_db_row_t	row;
				int		represented;

				if (NULL == (result = zbx_dbconn_select(run->db, "select represented_by_node_id from"
						" topo_nodes where id=" ZBX_FS_UI64, ids.values[i])))
					goto out;

				represented = NULL != (row = zbx_db_fetch(result)) && SUCCEED != zbx_db_is_null(row[0]);
				zbx_db_free_result(result);

				if (0 != represented)
					continue;
			}
			zbx_vector_uint64_append(&kept, ids.values[i]);
		}
	}
	else
		zbx_vector_uint64_append_array(&kept, ids.values, ids.values_num);

	if (1 < kept.values_num)
	{
		res->kind = RESOLVE_SHARED;
		res->key_kind = kind;
		res->raw = raw;
		res->value = value;
		zbx_vector_uint64_append_array(&res->ids, kept.values, kept.values_num);
		ret = SUCCEED;
		goto out;
	}

	if (1 == kept.values_num)
	{
		res->kind = RESOLVE_FOUND;
		res->device_id = kept.values[0];
		res->matched_by = kind;
		ret = SUCCEED;
		goto out;
	}

	/* 6.7.0 "Replaced chassis": a chassis key marked replaced on exactly one Device finds that Device, after the
	   lookup by the normal keys found nothing */
	if (SUCCEED != zbx_topology_keys_holders(run, value, 1, &replaced))
		goto out;

	if (1 == replaced.values_num)
	{
		res->kind = RESOLVE_FOUND;
		res->device_id = replaced.values[0];
		res->matched_by = "replaced_chassis";
	}
	ret = SUCCEED;
out:
	zbx_vector_uint64_destroy(&ids);
	zbx_vector_uint64_destroy(&kept);
	zbx_vector_uint64_destroy(&replaced);

	return ret;
}

/* IngestIdentify::portMacDevice (6.7.1 row 1, 2.169, D99): a claim with a `chassis:mac:` key that is in the port MACs of
 * exactly one reporter, not the claim's own, finds that reporter's Device. The normal lookup decides when a Device that has
 * a reporter holds the key (also as a replaced key) or an operator merge record names it. Returns the Device id or 0. */
zbx_uint64_t	zbx_topology_identify_port_mac_device(zbx_topology_run_t *run, const char *key, zbx_uint64_t own_hostid,
		int *failed)
{
	const zbx_jv_t	*hosts, *device;
	char		own[32];
	zbx_uint64_t	device_id = 0;

	*failed = 0;

	if (NULL == run->port_macs || 0 != strncmp(key, "chassis:mac:", 12))
		return 0;

	if (NULL == (hosts = zbx_jv_get(run->port_macs, key + 12)) || 1 != zbx_jv_len(hosts))
		return 0;

	zbx_snprintf(own, sizeof(own), ZBX_FS_UI64, own_hostid);
	if (0 != zbx_jv_has(hosts, own) || 0 != zbx_topology_decisions_names_key(run, key))
		return 0;

	for (int replaced = 0; replaced < 2; replaced++)
	{
		zbx_vector_uint64_t	holders;
		int			represented = 0;

		zbx_vector_uint64_create(&holders);
		if (SUCCEED != zbx_topology_keys_holders(run, key, replaced, &holders))
		{
			zbx_vector_uint64_destroy(&holders);
			*failed = 1;
			return 0;
		}

		for (int i = 0; i < holders.values_num && 0 == represented; i++)
		{
			zbx_db_result_t	result;
			zbx_db_row_t	row;

			if (NULL == (result = zbx_dbconn_select(run->db, "select represented_by_node_id from topo_nodes"
					" where id=" ZBX_FS_UI64, holders.values[i])))
			{
				zbx_vector_uint64_destroy(&holders);
				*failed = 1;
				return 0;
			}
			represented = NULL != (row = zbx_db_fetch(result)) && SUCCEED != zbx_db_is_null(row[0]);
			zbx_db_free_result(result);
		}
		zbx_vector_uint64_destroy(&holders);

		if (0 != represented)
			return 0;
	}

	if (NULL != (device = zbx_jv_get(run->reporter_device_of, zbx_jv_key_at(hosts, 0))))
		device_id = (zbx_uint64_t)zbx_jv_as_int(device, 0);

	return device_id;
}

/* IngestIdentify::noteShared */
void	zbx_topology_identify_note_shared(zbx_topology_run_t *run, const char *kind, const char *value,
		const zbx_vector_uint64_t *node_ids)
{
	zbx_jv_t	*shared = zbx_jv_obj_at(summary_of(run), "identity_keys_shared"), *list, *entry, *ids;

	list = zbx_jv_arr_at(shared, "list");

	for (int i = 0; i < zbx_jv_len(list); i++)
	{
		const zbx_jv_t	*e = zbx_jv_val_at(list, i);

		if (0 == strcmp(zbx_jv_get_str(e, "key", ""), kind) && 0 == strcmp(zbx_jv_get_str(e, "value", ""), value))
			return;
	}

	zbx_jv_inc(shared, "count", 1);

	if (200 > zbx_jv_len(list))
	{
		entry = zbx_jv_push(list, zbx_jv_obj());
		zbx_jv_set(entry, "key", zbx_jv_str(kind));
		zbx_jv_set(entry, "value", zbx_jv_str(value));
		ids = zbx_jv_set(entry, "node_ids", zbx_jv_arr());

		for (int i = 0; i < node_ids->values_num; i++)
			zbx_jv_push(ids, zbx_jv_int((zbx_int64_t)node_ids->values[i]));
	}
}

/* IngestIdentify::noteDuplicate; other = 0 is PHP null */
void	zbx_topology_identify_note_duplicate(zbx_topology_run_t *run, zbx_uint64_t on, zbx_uint64_t other,
		const char *reason, const char *key, const char *value)
{
	zbx_jv_t	*entries, *entry;
	char		idtext[32], *slot;

	if (NULL == run->duplicate_candidates)
		run->duplicate_candidates = zbx_jv_obj();

	zbx_snprintf(idtext, sizeof(idtext), ZBX_FS_UI64, on);
	entries = zbx_jv_obj_at(run->duplicate_candidates, idtext);

	slot = zbx_dsprintf(NULL, "%s|" ZBX_FS_UI64 "|%s|%s", reason, other, key, value);
	entry = zbx_jv_set(entries, slot, zbx_jv_obj());
	zbx_free(slot);

	zbx_jv_set(entry, "device_id", 0 != other ? zbx_jv_int((zbx_int64_t)other) : zbx_jv_null());
	zbx_jv_set(entry, "reason", zbx_jv_str(reason));
	zbx_jv_set(entry, "key", zbx_jv_str(key));
	zbx_jv_set(entry, "value", zbx_jv_str(value));
}

/* IngestIdentify::noteKeyShared */
void	zbx_topology_identify_note_key_shared(zbx_topology_run_t *run, const zbx_vector_uint64_t *device_ids,
		const char *key, const char *value)
{
	for (int i = 0; i < device_ids->values_num; i++)
	{
		for (int j = 0; j < device_ids->values_num; j++)
		{
			if (device_ids->values[i] != device_ids->values[j])
				zbx_topology_identify_note_duplicate(run, device_ids->values[i], device_ids->values[j],
						"key_shared", key, value);
		}
	}
}

/* IngestIdentify::noteChassisChange */
void	zbx_topology_identify_note_chassis_change(zbx_topology_run_t *run, zbx_uint64_t device_id, const char *chassis,
		const char *key)
{
	zbx_jv_t	*pair;
	char		idtext[32];

	if (NULL == run->chassis_changes)
		run->chassis_changes = zbx_jv_obj();

	zbx_snprintf(idtext, sizeof(idtext), ZBX_FS_UI64, device_id);
	pair = zbx_jv_set(run->chassis_changes, idtext, zbx_jv_arr());
	zbx_jv_push(pair, zbx_jv_str(chassis));
	zbx_jv_push(pair, zbx_jv_str(key));
}

/* ---------------------------------------------------------------------------------------------------------------- */
/* IngestIdentify::device                                                                                           */

/* the value of a member as PHP's `isset`: present and not null */
static const zbx_jv_t	*member(const zbx_jv_t *object, const char *key)
{
	const zbx_jv_t	*v = zbx_jv_get(object, key);

	return NULL == v || ZBX_JV_NULL == zbx_jv_type(v) ? NULL : v;
}

static int	member_is_empty_text(const zbx_jv_t *v)
{
	return ZBX_JV_STR == zbx_jv_type(v) && '\0' == *zbx_jv_as_str(v, "");
}

/* strict equality of two scalar values of attrs */
static int	scalar_same(const zbx_jv_t *a, const zbx_jv_t *b)
{
	return NULL != a && NULL != b && 0 != zbx_jv_equal(a, b);
}

/* ($before[$key] ?? '') === '' */
static int	stored_text_empty(const zbx_jv_t *before, const char *key)
{
	const zbx_jv_t	*v = member(before, key);

	return NULL == v || member_is_empty_text(v);
}

zbx_uint64_t	zbx_topology_identify_device(zbx_topology_run_t *run, const zbx_jv_t *incoming, zbx_uint64_t local_port_id,
		int seen_at, int for_reporter, const zbx_vector_uint64_t *exclude, int force_new, int *no_create_hit,
		int *failed)
{
	static const char	*const display_keys[] = {"mac", "chassis_id", "chassis_text", "mgmt_ip", "sysname", "vendor",
			"sys_desc"};
	resolve_t		match;
	const char		*lookup_value = NULL, *lookup_raw = NULL, *lookup_kind = "chassis_id";
	zbx_uint64_t		device_id = 0;
	int			have_match = 0, matched = 0;
	zbx_jv_t		*summary = summary_of(run);

	(void)local_port_id;
	*failed = 0;

	if (NULL != no_create_hit)
		*no_create_hit = 0;

	memset(&match, 0, sizeof(match));
	zbx_vector_uint64_create(&match.ids);

	if (NULL != member(incoming, "found_device_id"))
	{
		have_match = 1;
		matched = 1;
		match.kind = RESOLVE_FOUND;
		match.device_id = (zbx_uint64_t)zbx_jv_get_int(incoming, "found_device_id", 0);
		match.matched_by = "match";
	}
	else
	{
		const char	*k;

		/* 2.96: a reporter without a chassis finds its Device by its own CDP device ID key; a neighbor claim never
		   uses it */
		if (NULL != (k = zbx_jv_get_str(incoming, "chassis_key", NULL)))
		{
			lookup_value = k;
			lookup_raw = zbx_jv_get_str(incoming, "chassis_raw", k);
		}
		else if (NULL != (k = zbx_jv_get_str(incoming, "own_cdp_key", NULL)))
		{
			lookup_value = k;
			lookup_raw = zbx_jv_get_str(incoming, "own_cdp_raw", k);
			lookup_kind = "cdp_key";
		}

		if (0 == force_new)
		{
			zbx_vector_uint64_destroy(&match.ids);

			if (SUCCEED != resolve_device(run, lookup_value, lookup_raw, lookup_kind, for_reporter, exclude,
					&match))
			{
				*failed = 1;
				zbx_vector_uint64_destroy(&match.ids);
				return 0;
			}
			have_match = RESOLVE_NONE != match.kind;
			matched = RESOLVE_FOUND == match.kind;
		}
	}

	if (0 != have_match && RESOLVE_SHARED == match.kind)
	{
		zbx_topology_identify_note_shared(run, match.key_kind, match.raw, &match.ids);

		if (0 == for_reporter)
			/* 2.58 `key_shared`: the Devices that hold the key of a neighbor's claim are candidates of each other */
			zbx_topology_identify_note_key_shared(run, &match.ids, match.value, match.raw);

		zbx_vector_uint64_destroy(&match.ids);
		return 0;		/* "Shared identifier": nothing is created or changed */
	}

	zbx_vector_uint64_destroy(&match.ids);

	if (0 != matched)
	{
		zbx_jv_t	*before = NULL, *attrs = NULL, *value_source;
		zbx_db_result_t	result;
		zbx_db_row_t	row;
		int		has_reporter, written, ok = 0;
		const char	*row_source;

		device_id = match.device_id;

		/* ownerOf (task 154 from the structure, here a SELECT) */
		if (NULL == (result = zbx_dbconn_select(run->db, "select represented_by_node_id,"
				"represented_by_matched_by from topo_nodes where id=" ZBX_FS_UI64, device_id)))
		{
			*failed = 1;
			return 0;
		}

		row = zbx_db_fetch(result);
		has_reporter = NULL != row && SUCCEED != zbx_db_is_null(row[0]) && SUCCEED != zbx_db_is_null(row[1]) &&
				0 == strcmp(row[1], "reporter_self");
		zbx_db_free_result(result);

		/* The reporter's own data wins (6.7.1, 6.4 step 6): a neighbor row refreshes a Device without a reporter,
		   and on a reporter's Device it only fills what is empty. */
		before = zbx_topology_store_node_attrs(run, device_id);
		attrs = zbx_jv_clone(before);
		row_source = zbx_jv_get_str(incoming, "source", "lldp");
		value_source = member(before, "value_source") != NULL && ZBX_JV_OBJ == zbx_jv_type(zbx_jv_get(before,
				"value_source")) ? zbx_jv_clone(zbx_jv_get(before, "value_source")) : zbx_jv_obj();

		/* Source priority (6.7.1, 2.29), on a Device without a reporter: a value of a `lldp` row replaces the stored
		   one; a value of another source fills an empty attribute, and replaces a value that another non-lldp row
		   gave. */
		for (size_t k = 0; k < ARRSIZE(display_keys); k++)
		{
			const char	*key = display_keys[k];
			const zbx_jv_t	*in = member(incoming, key);
			int		stored_empty, routable_over_link_local;

			if (NULL == in || member_is_empty_text(in))
				continue;

			stored_empty = stored_text_empty(before, key) ||
					(0 == strcmp(key, "vendor") && 0 == strcmp(zbx_jv_get_str(before, key, ""), "unknown"));

			if (0 != has_reporter && 0 == stored_empty)
				continue;

			/* 2.186 (D136): for mgmt_ip the link-local rule comes before the source: a link-local address never replaces a stored
			   routable one, from any source; a routable one from any source replaces a stored link-local one (on a Device without a
			   reporter; the first line above keeps the stored value of a reporter's Device) */
			routable_over_link_local = 0;

			if (0 == strcmp(key, "mgmt_ip") && 0 == stored_empty)
			{
				int	verdict = topology_mgmt_ip_verdict(zbx_jv_get_str(before, key, ""), zbx_jv_as_str(in, ""));

				if (TOPOLOGY_IP_KEEP_STORED == verdict)
					continue;

				routable_over_link_local = TOPOLOGY_IP_REPLACE_STORED == verdict;
			}

			if (0 == has_reporter && 0 == stored_empty && 0 == routable_over_link_local &&
					0 != strcmp(row_source, "lldp") && NULL == member(value_source, key))
				continue;	/* a stored lldp value (or one of unknown source) stays */

			/* a stored stronger key is never replaced by a different value; the MAC follows the chassis id */
			if ((0 == strcmp(key, "chassis_id") || 0 == strcmp(key, "mac")) &&
					0 == stored_text_empty(before, "chassis_id") &&
					0 == scalar_same(member(incoming, "chassis_id"), zbx_jv_get(before, "chassis_id")))
				continue;

			zbx_jv_set(attrs, key, zbx_jv_clone(in));

			if (0 != strcmp(row_source, "lldp") && 0 == has_reporter && 0 == (0 == strcmp(key, "vendor") &&
					0 == strcmp(zbx_jv_as_str(in, ""), "unknown")))
				zbx_jv_set(value_source, key, zbx_jv_str(row_source));
			else
				zbx_jv_del(value_source, key);
		}

		/* 2.187 (D138): the scope follows the address: whenever the incoming mgmt_ip is the stored value after the rules above (written, or the same value again),
		   mgmt_ip_scope is the scope of the row's reporter. The reporter's Device has the scope of its host from its own rows (topology_self.c), a neighbor row does not move it. */
		if (0 == has_reporter && NULL != member(incoming, "mgmt_ip_scope") && NULL != member(incoming, "mgmt_ip") &&
				0 == member_is_empty_text(member(incoming, "mgmt_ip")) &&
				0 != scalar_same(member(incoming, "mgmt_ip"), zbx_jv_get(attrs, "mgmt_ip")))
			zbx_jv_set(attrs, "mgmt_ip_scope", zbx_jv_clone(member(incoming, "mgmt_ip_scope")));

		if (0 != zbx_jv_len(value_source))
			zbx_jv_set(attrs, "value_source", zbx_jv_clone(value_source));
		else
			zbx_jv_del(attrs, "value_source");

		zbx_jv_free(value_source);

		/* attrs.last_seen of an existing Device is not moved here: it is set once at the end of the run */
		if (SUCCEED != zbx_topology_store_write_attrs(run, device_id, attrs, before, &written))
			*failed = 1;
		else if (0 != written)
			zbx_jv_inc(summary, "devices_updated", 1);

		ok = 0 == *failed;
		zbx_jv_free(before);
		zbx_jv_free(attrs);

		if (0 == ok)
			return 0;

		if (SUCCEED != zbx_topology_keys_register(run, device_id, incoming, seen_at, 0) ||
				SUCCEED != zbx_topology_decisions_give_keys(run, device_id, seen_at))
		{
			*failed = 1;
			return 0;
		}

		return device_id;
	}
	else
	{
		zbx_jv_t	*attrs = zbx_jv_obj();
		const char	*source = zbx_jv_get_str(incoming, "source", "lldp");
		const zbx_jv_t	*v;
		const char	*ck, *cdp;
		zbx_uint64_t	created_id;

		v = member(incoming, "mac");
		zbx_jv_set(attrs, "mac", NULL != v ? zbx_jv_clone(v) : zbx_jv_null());
		v = member(incoming, "chassis_id");
		zbx_jv_set(attrs, "chassis_id", NULL != v ? zbx_jv_clone(v) : zbx_jv_null());
		v = member(incoming, "mgmt_ip");
		zbx_jv_set(attrs, "mgmt_ip", NULL != v ? zbx_jv_clone(v) : zbx_jv_null());
		/* 2.187, 2.194 (D149): the scope is written with a value of mgmt_ip, never without one (a missing or null mgmt_ip has no scope) */
		if (NULL != (v = member(incoming, "mgmt_ip_scope")) && NULL != member(incoming, "mgmt_ip") && 0 == member_is_empty_text(member(incoming, "mgmt_ip")))
			zbx_jv_set(attrs, "mgmt_ip_scope", zbx_jv_clone(v));
		v = member(incoming, "sysname");
		zbx_jv_set(attrs, "sysname", NULL != v ? zbx_jv_clone(v) : zbx_jv_str(""));
		v = member(incoming, "vendor");
		zbx_jv_set(attrs, "vendor", NULL != v ? zbx_jv_clone(v) : zbx_jv_str("unknown"));
		zbx_jv_set(attrs, "last_seen", zbx_jv_int(seen_at));

		if (NULL != (v = member(incoming, "chassis_text")))
			zbx_jv_set(attrs, "chassis_text", zbx_jv_clone(v));	/* not a hardware ID (2.60): an attribute, no key */

		if (NULL != (v = member(incoming, "sys_desc")))
			zbx_jv_set(attrs, "sys_desc", zbx_jv_clone(v));

		if (NULL != member(incoming, "scope_port"))
		{
			zbx_jv_t	*ports = zbx_jv_set(attrs, "scope_ports", zbx_jv_arr());

			zbx_jv_push(ports, zbx_jv_int(zbx_jv_get_int(incoming, "scope_port", 0)));
		}

		if (0 != strcmp(source, "lldp"))
		{
			static const char	*const noted[] = {"mac", "chassis_id", "mgmt_ip", "sysname",
					"sys_desc"};

			/* the values of a non-lldp row are noted as such: a later lldp row replaces them */
			for (size_t k = 0; k < ARRSIZE(noted); k++)
			{
				const zbx_jv_t	*a = member(attrs, noted[k]);

				if (NULL != a && 0 == member_is_empty_text(a))
					zbx_jv_set(zbx_jv_obj_at(attrs, "value_source"), noted[k], zbx_jv_str(source));
			}
		}

		if (0 != zbx_jv_as_bool(zbx_jv_get(incoming, "no_create"), 0))
		{
			zbx_jv_free(attrs);

			if (NULL != no_create_hit)
				*no_create_hit = 1;

			return 0;	/* 2.65 (6.7.7): the row of a limited port finds no Device and makes none */
		}

		created_id = zbx_topology_store_insert_node(run, "device", 0, 0, attrs);
		zbx_jv_free(attrs);

		if (0 == created_id)
		{
			*failed = 1;
			return 0;
		}

		zbx_jv_inc(summary, "devices_created", 1);

		if (NULL != (ck = zbx_jv_get_str(incoming, "chassis_key", NULL)))
		{
			if (SUCCEED != zbx_topology_keys_insert(run, created_id, ck, "chassis", seen_at, 0))
				*failed = 1;
		}
		else if (NULL != (cdp = zbx_jv_get_str(incoming, "cdp_key", NULL)))
		{
			if (SUCCEED != zbx_topology_keys_insert(run, created_id, cdp, "cdp", seen_at, 0))
				*failed = 1;
		}
		else if (NULL != (cdp = zbx_jv_get_str(incoming, "own_cdp_key", NULL)))
		{
			/* a CDP-only reporter's Device carries its own key (2.96) */
			if (SUCCEED != zbx_topology_keys_insert(run, created_id, cdp, "cdp", seen_at, 0))
				*failed = 1;
		}

		if (0 != *failed || SUCCEED != zbx_topology_decisions_give_keys(run, created_id, seen_at))	/* 6.7.8 */
		{
			*failed = 1;
			return 0;
		}

		return created_id;
	}
}

/* ---------------------------------------------------------------------------------------------------------------- */
/* port scope                                                                                                       */

typedef struct
{
	zbx_uint64_t		id;
	zbx_vector_uint64_t	ports;
}
known_t;

static void	add_scope_entry(zbx_jv_t *port_scope, zbx_uint64_t port, zbx_uint64_t device_id, const zbx_jv_t *addrs,
		const char *name)
{
	char		porttext[32], devtext[32];
	zbx_jv_t	*entry;

	zbx_snprintf(porttext, sizeof(porttext), ZBX_FS_UI64, port);
	zbx_snprintf(devtext, sizeof(devtext), ZBX_FS_UI64, device_id);
	entry = zbx_jv_set(zbx_jv_obj_at(port_scope, porttext), devtext, zbx_jv_obj());
	zbx_jv_set(entry, "addrs", zbx_jv_clone(addrs));
	zbx_jv_set(entry, "name", zbx_jv_str(name));
}

/* IngestIdentify::loadPortScope */
int	zbx_topology_identify_load_port_scope(zbx_topology_run_t *run)
{
	zbx_db_result_t		result;
	zbx_db_row_t		row;
	zbx_hashset_t		known;
	zbx_hashset_iter_t	iter;
	known_t			*k;
	int			ret = FAIL;

	if (NULL != run->port_scope)
		return SUCCEED;

	run->port_scope = zbx_jv_obj();
	zbx_hashset_create(&known, 64, ZBX_DEFAULT_UINT64_HASH_FUNC, ZBX_DEFAULT_UINT64_COMPARE_FUNC);

	if (NULL == (result = zbx_dbconn_select(run->db, "select d.id,d.attrs from topo_nodes d where d.type='device'"
			" and d.represented_by_node_id is null and not exists (select 1 from topo_identity_keys k"
			" where k.device_id=d.id and k.kind='chassis')")))
		goto out;

	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_jv_t		*attrs = zbx_jv_parse(row[1]), *addrs;
		zbx_vector_uint64_t	ports;
		zbx_uint64_t		id;
		const char		*mgmt;

		if (NULL == attrs || ZBX_JV_OBJ != zbx_jv_type(attrs))
		{
			zbx_jv_free(attrs);
			attrs = zbx_jv_obj();
		}

		ZBX_STR2UINT64(id, row[0]);
		zbx_vector_uint64_create(&ports);
		zbx_topology_addr_scope_ports(attrs, &ports);

		if (0 == stored_text_empty(attrs, "chassis_id") || 0 == ports.values_num)
		{
			zbx_vector_uint64_destroy(&ports);
			zbx_jv_free(attrs);
			continue;
		}

		addrs = zbx_jv_obj();

		if (NULL != (mgmt = zbx_jv_get_str(attrs, "mgmt_ip", NULL)))
		{
			char	*text;

			if (NULL != (text = zbx_topology_normalize_ip(mgmt)))
			{
				if (0 != zbx_topology_addr_counts_as_identity(text))
					zbx_jv_set(addrs, text, zbx_jv_bool(1));

				zbx_free(text);
			}
		}

		for (int i = 0; i < ports.values_num; i++)
			add_scope_entry(run->port_scope, ports.values[i], id, addrs, zbx_jv_get_str(attrs, "sysname", ""));

		{
			known_t	search;

			search.id = id;
			k = (known_t *)zbx_hashset_insert(&known, &search, sizeof(search));
		}
		zbx_vector_uint64_create(&k->ports);
		zbx_vector_uint64_append_array(&k->ports, ports.values, ports.values_num);

		zbx_jv_free(addrs);
		zbx_vector_uint64_destroy(&ports);
		zbx_jv_free(attrs);
	}
	zbx_db_free_result(result);

	if (0 != known.num_data)
	{
		if (NULL == (result = zbx_dbconn_select(run->db, "select o.device_id,o.remote_attrs from"
				" topo_link_state o join topo_nodes d on d.id=o.device_id and d.type='device'"
				" and d.represented_by_node_id is null where o.outcome<>'old_snapshot' and not exists"
				" (select 1 from topo_identity_keys k where k.device_id=d.id and k.kind='chassis')")))
			goto out;

		while (NULL != (row = zbx_db_fetch(result)))
		{
			zbx_uint64_t		id;
			zbx_jv_t		*remote;
			zbx_vector_str_t	addrs;

			ZBX_STR2UINT64(id, row[0]);

			if (NULL == (k = (known_t *)zbx_hashset_search(&known, &id)))
				continue;

			remote = NULL != row[1] ? zbx_jv_parse(row[1]) : NULL;

			if (NULL == remote || ZBX_JV_OBJ != zbx_jv_type(remote))
			{
				zbx_jv_free(remote);
				remote = zbx_jv_obj();
			}

			zbx_vector_str_create(&addrs);
			zbx_topology_addr_claim_addresses(remote, &addrs);

			for (int i = 0; i < addrs.values_num; i++)
			{
				for (int p = 0; p < k->ports.values_num; p++)
				{
					char		porttext[32], devtext[32];
					zbx_jv_t	*entry;

					zbx_snprintf(porttext, sizeof(porttext), ZBX_FS_UI64, k->ports.values[p]);
					zbx_snprintf(devtext, sizeof(devtext), ZBX_FS_UI64, id);
					entry = zbx_jv_get(zbx_jv_get(run->port_scope, porttext), devtext);

					if (NULL != entry)
						zbx_jv_set(zbx_jv_obj_at(entry, "addrs"), addrs.values[i], zbx_jv_bool(1));
				}
			}

			zbx_vector_str_clear_ext(&addrs, zbx_str_free);
			zbx_vector_str_destroy(&addrs);
			zbx_jv_free(remote);
		}
		zbx_db_free_result(result);
	}

	ret = SUCCEED;
out:
	zbx_hashset_iter_reset(&known, &iter);
	while (NULL != (k = (known_t *)zbx_hashset_iter_next(&iter)))
		zbx_vector_uint64_destroy(&k->ports);

	zbx_hashset_destroy(&known);

	if (SUCCEED != ret)
	{
		zbx_jv_free(run->port_scope);
		run->port_scope = NULL;
	}

	return ret;
}

/* IngestIdentify::registerPortDevice */
int	zbx_topology_identify_register_port_device(zbx_topology_run_t *run, zbx_uint64_t local_port_id,
		zbx_uint64_t device_id, const zbx_vector_str_t *addrs, const char *name)
{
	char		porttext[32], devtext[32];
	zbx_jv_t	*entry, *map;

	if (SUCCEED != zbx_topology_identify_load_port_scope(run))
		return FAIL;

	zbx_snprintf(porttext, sizeof(porttext), ZBX_FS_UI64, local_port_id);
	zbx_snprintf(devtext, sizeof(devtext), ZBX_FS_UI64, device_id);
	map = zbx_jv_obj_at(run->port_scope, porttext);

	if (NULL == (entry = zbx_jv_get(map, devtext)))
	{
		entry = zbx_jv_set(map, devtext, zbx_jv_obj());
		zbx_jv_set(entry, "addrs", zbx_jv_obj());
		zbx_jv_set(entry, "name", zbx_jv_str(""));
	}

	for (int i = 0; i < addrs->values_num; i++)
		zbx_jv_set(zbx_jv_obj_at(entry, "addrs"), addrs->values[i], zbx_jv_bool(1));

	if (NULL != name && '\0' != *name)
		zbx_jv_set(entry, "name", zbx_jv_str(name));

	return SUCCEED;
}

/* ---------------------------------------------------------------------------------------------------------------- */
/* IngestIdentify::findChassisless                                                                                  */

/* a claim object {addrs: [..], name} */
static zbx_jv_t	*make_claim(const zbx_vector_str_t *addrs, const char *name)
{
	zbx_jv_t	*claim = zbx_jv_obj(), *list = zbx_jv_set(claim, "addrs", zbx_jv_arr());

	for (int i = 0; i < addrs->values_num; i++)
		zbx_jv_push(list, zbx_jv_str(addrs->values[i]));

	zbx_jv_set(claim, "name", zbx_jv_str(name));
	return claim;
}

zbx_topology_chassisless_t	zbx_topology_identify_find_chassisless(zbx_topology_run_t *run, zbx_uint64_t hostid,
		const char *segment, zbx_uint64_t local_port_id, const zbx_jv_t *claim, int joins_only,
		zbx_uint64_t *device_id, int *by_class, int *failed)
{
	const zbx_jv_t			*claim_addrs = zbx_jv_get(claim, "addrs");
	const char			*claim_name = zbx_jv_get_str(claim, "name", "");
	zbx_vector_uint64_t		reporters, matching, found, holders;
	zbx_topology_chassisless_t	result = ZBX_TOPOLOGY_NEW;
	char				key[96], porttext[32];
	const zbx_jv_t			*by_addr;

	*failed = 0;
	*by_class = 0;
	zbx_vector_uint64_create(&reporters);
	zbx_vector_uint64_create(&matching);
	zbx_vector_uint64_create(&found);
	zbx_vector_uint64_create(&holders);

	/* the SNMP interface address of exactly one reporter in the segment of the claim's reporter, and the names do
	   not differ: the reporter has no name of its own to compare, so the address decides */
	by_addr = zbx_jv_get(run->reporter_by_address, segment);

	for (int i = 0; i < zbx_jv_len(claim_addrs); i++)
	{
		const char		*address = zbx_jv_as_str(zbx_jv_val_at(claim_addrs, i), "");
		const zbx_jv_t		*hosts = zbx_jv_get(by_addr, address);
		zbx_vector_str_t	one;
		zbx_jv_t		*single;
		int			match = 0;
		zbx_uint64_t		host;

		if (1 != zbx_jv_len(hosts))
			continue;

		host = (zbx_uint64_t)strtoull(zbx_jv_key_at(hosts, 0), NULL, 10);

		if (host == hostid)
			continue;

		zbx_vector_str_create(&one);
		zbx_vector_str_append(&one, zbx_strdup(NULL, address));
		single = make_claim(&one, "");
		match = zbx_topology_addr_claims_match(claim, single);
		zbx_jv_free(single);
		zbx_vector_str_clear_ext(&one, zbx_str_free);
		zbx_vector_str_destroy(&one);

		if (0 != match && 0 == vec_uint64_has(&reporters, host))
			zbx_vector_uint64_append(&reporters, host);
	}

	if (1 == reporters.values_num)
	{
		char	hosttext[32];
		const zbx_jv_t	*dev;

		zbx_snprintf(hosttext, sizeof(hosttext), ZBX_FS_UI64, reporters.values[0]);

		if (NULL != (dev = member(run->reporter_device_of, hosttext)))
		{
			*device_id = (zbx_uint64_t)zbx_jv_as_int(dev, 0);
			result = ZBX_TOPOLOGY_FOUND;
			goto out;
		}
	}

	/* the claims with a chassis on the same local port of the same reporter that match this claim resolve to exactly
	   one Device (2.50: a claim that matches two Devices takes neither: no guess) */
	zbx_snprintf(key, sizeof(key), ZBX_FS_UI64 "|" ZBX_FS_UI64, hostid, local_port_id);
	{
		const zbx_jv_t	*on_ports = zbx_jv_get(run->port_chassis_claims, key);

		for (int i = 0; i < zbx_jv_len(on_ports); i++)
		{
			const zbx_jv_t	*on_port = zbx_jv_val_at(on_ports, i), *dev = member(on_port, "device_id");

			if (NULL != dev && 0 != zbx_topology_addr_claims_match(claim, on_port))
			{
				zbx_uint64_t	id = (zbx_uint64_t)zbx_jv_as_int(dev, 0);

				if (0 == vec_uint64_has(&matching, id))
					zbx_vector_uint64_append(&matching, id);
			}
		}
	}

	if (1 == matching.values_num)
	{
		*device_id = matching.values[0];
		result = ZBX_TOPOLOGY_FOUND;
		goto out;
	}

	if (0 != joins_only)
	{
		result = ZBX_TOPOLOGY_SKIP;	/* pass B part 1 (2.56): only rows 4 and 5 */
		goto out;
	}

	/* the device id key (2.55): one Device with the key is the Device; several: ambiguous; none: a new Device with
	   the key */
	{
		const char	*cdp_key = zbx_jv_get_str(claim, "cdp_key", NULL);

		if (NULL != cdp_key)
		{
			if (SUCCEED != zbx_topology_keys_class_holders(run, cdp_key, 0, &holders))	/* 6.7.8 */
			{
				*failed = 1;
				goto out;
			}

			if (1 < holders.values_num)
				zbx_topology_identify_note_key_shared(run, &holders, cdp_key, claim_name);	/* 2.58 */

			if (1 == holders.values_num)
			{
				*device_id = holders.values[0];
				result = ZBX_TOPOLOGY_FOUND;
			}
			else
				result = 0 != holders.values_num ? ZBX_TOPOLOGY_AMBIGUOUS : ZBX_TOPOLOGY_NEW_KEY;
			goto out;
		}
	}

	/* exactly one Device without a chassis with this scope_port that matches */
	if (SUCCEED != zbx_topology_identify_load_port_scope(run))
	{
		*failed = 1;
		goto out;
	}

	zbx_snprintf(porttext, sizeof(porttext), ZBX_FS_UI64, local_port_id);
	{
		const zbx_jv_t	*devices = zbx_jv_get(run->port_scope, porttext);

		for (int i = 0; i < zbx_jv_len(devices); i++)
		{
			const zbx_jv_t		*dev = zbx_jv_val_at(devices, i), *addrs = zbx_jv_get(dev, "addrs");
			zbx_vector_str_t	list;
			zbx_jv_t		*other;
			int			match;

			zbx_vector_str_create(&list);

			for (int a = 0; a < zbx_jv_len(addrs); a++)
				zbx_vector_str_append(&list, zbx_strdup(NULL, zbx_jv_key_at(addrs, a)));

			other = make_claim(&list, zbx_jv_get_str(dev, "name", ""));
			match = zbx_topology_addr_claims_match(claim, other);
			zbx_jv_free(other);
			zbx_vector_str_clear_ext(&list, zbx_str_free);
			zbx_vector_str_destroy(&list);

			if (0 != match)
				zbx_vector_uint64_append(&found, (zbx_uint64_t)strtoull(zbx_jv_key_at(devices, i), NULL, 10));
		}
	}

	/* 2.126 (6.7.8): a `port:` merge of the operator: the Devices that the other reporter ports of the merge class
	   find join the Devices of this port */
	if (0 != zbx_topology_decisions_has_port_classes(run))
	{
		char	*own_key = zbx_topology_decisions_own_port_key(run, hostid, local_port_id, claim_name);

		if (NULL != own_key)
		{
			zbx_vector_uint64_t	class_found;

			zbx_vector_uint64_create(&class_found);
			zbx_topology_decisions_port_class_devices(run, own_key, &class_found);

			if (0 != class_found.values_num)
			{
				for (int i = 0; i < class_found.values_num; i++)
				{
					if (0 == vec_uint64_has(&found, class_found.values[i]))
					{
						*by_class = 1;
						zbx_vector_uint64_append(&found, class_found.values[i]);
					}
				}

				if (1 < found.values_num)
					zbx_topology_decisions_note_ambiguous(run, own_key, &found);
			}

			zbx_vector_uint64_destroy(&class_found);
			zbx_free(own_key);
		}
	}

	if (1 == found.values_num)
	{
		*device_id = found.values[0];
		result = ZBX_TOPOLOGY_FOUND;
	}
	else
	{
		*by_class = 0;
		result = 0 != found.values_num ? ZBX_TOPOLOGY_AMBIGUOUS : ZBX_TOPOLOGY_NEW;
	}
out:
	if (ZBX_TOPOLOGY_FOUND != result)
		*by_class = 0;

	zbx_vector_uint64_destroy(&reporters);
	zbx_vector_uint64_destroy(&matching);
	zbx_vector_uint64_destroy(&found);
	zbx_vector_uint64_destroy(&holders);

	return result;
}

/* model 8.4: the Device of a gone row: the one that holds the key, nothing is made or changed; 0 = none, or several (*shared) */
zbx_uint64_t	zbx_topology_identify_lookup(zbx_topology_run_t *run, const char *key, const char *raw, int *shared,
		int *failed)
{
	resolve_t	match;
	zbx_uint64_t	device_id = 0;

	*failed = 0;
	memset(&match, 0, sizeof(match));
	if (SUCCEED != resolve_device(run, key, raw, "chassis_id", 0, NULL, &match))
		*failed = 1;
	else if (RESOLVE_FOUND == match.kind)
		device_id = match.device_id;
	else if (RESOLVE_SHARED == match.kind)
		*shared = 1;
	zbx_vector_uint64_destroy(&match.ids);
	return device_id;
}
