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
	zbx_uint64_t	itemid;
	unsigned int	sections;	/* model 2.177 §5.1: bit (1 << section) of each section of the rule's topology prototype */
	int		clock;
	char		*rows_hash;
	char		*rows_json;
	zbx_vector_str_t	rows;
	zbx_vector_uint64_t	row_sections;	/* the section of each element of rows */
	zbx_vector_uint64_t	element_sections;	/* the section of each element of rows_json */
	zbx_vector_uint64_t	row_ids;	/* task 213: the observation row (topo_lld_row) of each element of rows_json, in the same order */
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
	zbx_vector_ptr_t	reporters;
	/* what the run read from topo_lld_snapshot: snapshots of enabled rules and hosts whose type matches the rule */
	zbx_uint64_t	load_snapshots;
	zbx_uint64_t	load_snapshot_rows;
	zbx_uint64_t	load_snapshot_bytes;
	zbx_uint64_t	load_type_mismatch;	/* always 0 since model 2.177: a header has no type (a change of the prototype deletes it) */
	int		initialized;
}	zbx_topology_model_t;

/* 1 when the rule of the snapshot has the section */
#define ZBX_TOPOLOGY_HAS_SECTION(snapshot, section)	(0 != ((snapshot)->sections & (1u << (section))))

/* tick returns 1 while the run may continue, 0 when it was stopped, and -1 on lock loss. */
typedef int	(*zbx_topology_model_tick_f)(void *data);

int	zbx_topology_model_load(zbx_dbconn_t *db, zbx_topology_model_tick_f tick, void *tick_data,
		zbx_topology_model_t *model);
void	zbx_topology_model_clear(zbx_topology_model_t *model);

#endif
