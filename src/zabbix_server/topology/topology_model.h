/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software; you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

#ifndef ZABBIX_TOPOLOGY_MODEL_H
#define ZABBIX_TOPOLOGY_MODEL_H

#include "zbxcommon.h"
#include "zbxalgo.h"
#include "zbxdbhigh.h"

typedef struct
{
	zbx_uint64_t	id;
	zbx_uint64_t	host_ref;
	int		has_host_ref;
	char		*type;
	char		*attrs;
	zbx_uint64_t	device_id;
	int		has_device_id;
	zbx_uint64_t	lag_id;
	int		has_lag_id;
	zbx_uint64_t	represented_by_node_id;
	int		has_represented_by;
	char		*represented_by_matched_by;
}	zbx_topology_model_node_t;

typedef struct
{
	zbx_uint64_t	device_id;
	char		*kind;
	int		replaced;
}	zbx_topology_model_key_record_t;

typedef struct
{
	char		*key;
	zbx_vector_uint64_t	devices;
	zbx_vector_ptr_t	records;
}	zbx_topology_model_key_t;

typedef struct
{
	zbx_uint64_t	id;
	char		*kind;
	char		*key_a;
	char		*key_b;
	char		*keys_b;
	zbx_uint64_t	hostid;
	int		has_hostid;
	zbx_uint64_t	proxyid;
	int		has_proxyid;
}	zbx_topology_model_decision_t;

typedef struct
{
	zbx_uint64_t	itemid;
	int		topology_type;
	int		clock;
	char		*rows_hash;
	char		*rows_json;
	zbx_vector_str_t	rows;
	char		*item_name;
	int		rule_type;
	/* the load of the rows (PHP IngestSelf::loadReporters), counted for the run summary by zbx_topology_self_prepare */
	zbx_uint64_t	rows_total;		/* the elements of the JSON array before normalization */
	zbx_uint64_t	rows_identity_invalid;	/* rows skipped: not an object, or an identity that cannot be normalized */
	zbx_uint64_t	rows_chassis_invalid;	/* rows that kept the flag chassis_invalid (the flag is removed from the row) */
}	zbx_topology_model_snapshot_t;

typedef struct
{
	zbx_uint64_t	hostid;
	zbx_uint64_t	device_id;
	int		has_device_id;
	int		failed;
	char		*failed_step;
	char		*unit;
	char		*host;
	char		*name;
	zbx_vector_ptr_t	snapshots;
}	zbx_topology_model_reporter_t;

typedef struct
{
	zbx_uint64_t		device_id;
	zbx_vector_uint64_t	ports;
}	zbx_topology_model_device_ports_t;

typedef struct
{
	zbx_hashset_t	nodes_by_id;
	zbx_hashset_t	ports_by_device;	/* device id => ids of its port nodes (kept at load and at each add) */
	zbx_hashset_t	keys_by_natural_key;
	zbx_vector_ptr_t	decisions;
	zbx_vector_ptr_t	reporters;
	zbx_uint64_t	snapshots_count;
	/* what the run read from topo_lld_snapshot: snapshots of enabled rules and hosts whose type matches the rule */
	zbx_uint64_t	load_snapshots;
	zbx_uint64_t	load_snapshot_rows;
	zbx_uint64_t	load_snapshot_bytes;
	zbx_uint64_t	load_type_mismatch;	/* snapshots written for a topology type the rule no longer has */
	zbx_uint64_t	nodes_count;
	zbx_uint64_t	keys_count;
	zbx_uint64_t	decisions_count;
	int		initialized;
}	zbx_topology_model_t;

/* tick returns 1 while the run may continue, 0 when it was stopped, and -1 on lock loss. */
typedef int	(*zbx_topology_model_tick_f)(void *data);

int	zbx_topology_model_load(zbx_dbconn_t *db, zbx_topology_model_tick_f tick, void *tick_data,
		zbx_topology_model_t *model);
void	zbx_topology_model_clear(zbx_topology_model_t *model);
const zbx_topology_model_node_t	*zbx_topology_model_node(const zbx_topology_model_t *model,
		zbx_uint64_t id);
const zbx_topology_model_key_t	*zbx_topology_model_key(const zbx_topology_model_t *model, const char *key);
zbx_topology_model_node_t	*zbx_topology_model_host_node(const zbx_topology_model_t *model,
		zbx_uint64_t hostid);
const zbx_vector_uint64_t	*zbx_topology_model_device_ports(const zbx_topology_model_t *model, zbx_uint64_t device_id);
zbx_topology_model_node_t	*zbx_topology_model_add_node(zbx_topology_model_t *model, zbx_uint64_t id,
		const char *type, const char *attrs, zbx_uint64_t host_ref, zbx_uint64_t device_id,
		zbx_uint64_t represented_by_node_id, const char *matched_by);
void	zbx_topology_model_add_key(zbx_topology_model_t *model, zbx_uint64_t device_id,
		const char *key, const char *kind, int replaced);

#endif
