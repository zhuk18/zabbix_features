/*
** Copyright (C) 2001-2026 Zabbix SIA
**
** This program is free software; you can redistribute it and/or modify it under the terms of
** the GNU Affero General Public License as published by the Free Software Foundation, version 3.
**/

#ifndef ZABBIX_TOPOLOGY_SELF_H
#define ZABBIX_TOPOLOGY_SELF_H

#include "topology_model.h"
#include "topology_run.h"

typedef int (*zbx_topology_self_tick_f)(void *data);

/* server/011: pass A feeds the run state (topology_run.h) as the PHP pass A does (summary counters, the notes of
 * duplicate candidates and chassis changes, the reporters_skipped list, reporter_device_of, reporter_by_address).
 * `run` is never NULL in the full run; pass A of 009 (c-pass-a) is gone. */
/* Before the first self step (PHP: the claims loop and the key_shared_hosts loop, ingest.php 748-800): computes what
 * the PHP code keeps in $reporter_own_of, $claimed_keys, $key_shared_hosts for every reporter and keeps it in
 * module-private state, reset by each call. Also reads reporter_seen. Returns SUCCEED/FAIL. */
int	zbx_topology_self_prepare(zbx_topology_run_t *run, zbx_dbconn_t *db, zbx_topology_model_t *model,
		zbx_topology_self_tick_f tick, void *tick_data);
/* One reporter's pass A step 1. On a "skip" result (PHP status not ok) the reporter is counted in
 * summary.reporters_skipped / reporters_skipped_list and left without a Device (reporter->has_device_id = 0); on an
 * error return FAIL as before (the manager rolls back and calls zbx_topology_self_note_failed). */
int	zbx_topology_self_identity(zbx_topology_run_t *run, zbx_dbconn_t *db, zbx_topology_model_t *model,
		zbx_topology_model_reporter_t *reporter, zbx_topology_self_tick_f tick, void *tick_data);
/* After the last identity step (PHP ingest.php 842-900, up to the end of the cross-reporter notes): fills
 * run->reporter_device_of, run->reporter_by_address (segment => address => {hostid: true}), the
 * reporters_share_key / reporter_key_shared / reporter_cdp_key notes (zbx_topology_identify_note_duplicate) and
 * identity_keys_shared (zbx_topology_identify_note_shared). `identified` = reporters that have a Device. */
int	zbx_topology_self_after_identity(zbx_topology_run_t *run, zbx_dbconn_t *db, zbx_topology_model_t *model,
		zbx_topology_self_tick_f tick, void *tick_data);
/* One reporter's pass A step 2 (PORTS, LAG, LEARNED_MACS), with the summary counters (ports_created, ...). */
int	zbx_topology_self_ports(zbx_topology_run_t *run, zbx_dbconn_t *db, zbx_topology_model_t *model,
		zbx_topology_model_reporter_t *reporter, zbx_topology_self_tick_f tick, void *tick_data);
/* PHP IngestSelf::noteFailedReporter: lists the reporter in summary.reporters_failed (list/count) with its step
 * ('identity', 'tables', 'neighbors') and message, sets run->failed_hosts and run->frozen_itemids (the itemids of the
 * reporter's NEIGHBORS snapshots, as PHP). */
void	zbx_topology_self_note_failed(zbx_topology_run_t *run, zbx_topology_model_t *model,
		zbx_topology_model_reporter_t *reporter, const char *step, const char *message);
/* The segment and Device id of an identified reporter, as PHP's $identified[hostid] ($result['segment'], ['device_id']) */
const char	*zbx_topology_self_segment(zbx_topology_run_t *run, const zbx_topology_model_reporter_t *reporter);

/* The Device of an identified reporter (SUCCEED + *device_id), kept by hostid in the module state of this run, so it
 * survives a reload of the model after a failed step. FAIL when the reporter has no Device (skipped or not yet done). */
int	zbx_topology_self_device_of(const zbx_topology_model_reporter_t *reporter, zbx_uint64_t *device_id);
/* Frees the module state of prepare (optional: the next prepare frees it too). */
void	zbx_topology_self_clear(void);

#endif
