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

#ifndef ZABBIX_LLD_SETTLE_H
#define ZABBIX_LLD_SETTLE_H

#include <string.h>

#include "zbxcommon.h"

/* The settle timer of the topology data (server/033, D112 item 5): the LLD manager asks for a topology run when no rule has stored changed topology rows for `settle` seconds, */
/* or `max` seconds after the first change, whichever comes first. */
typedef struct
{
	int	first;	/* the time of the first change that no request covers, 0: none */
	int	last;	/* the time of the last one */
}
zbx_lld_settle_t;

/* the two times of the settle timer: constants, not parameters (D238) */
#define ZBX_TOPOLOGY_SETTLE_TIME	30
#define ZBX_TOPOLOGY_SETTLE_MAX		300

/* The floor between `data` runs (server/035, D122 item 5; topology-10 section 2.2): the topology processor takes a `data` request not sooner than this many seconds after the end of the last run */
/* (`topo_run.finished_at`: the end of a run of any reason, as it is the end of the work that the data of the next run must not overlap and the last moment the server was busy with a run). */
/* `timer` and `user` requests are not delayed. A constant, not a parameter. */
#define ZBX_TOPOLOGY_DATA_RUN_FLOOR	60

/* the seconds that a request of `reason` must still wait at `now`, the last run ended at `finished_at` (0: no run ended, or one is running); 0: take it now */
static inline int	zbx_topology_data_run_wait(const char *reason, int finished_at, int now)
{
	if (0 != strcmp(reason, "data") || 0 == finished_at || now - finished_at >= ZBX_TOPOLOGY_DATA_RUN_FLOOR)
		return 0;

	return finished_at + ZBX_TOPOLOGY_DATA_RUN_FLOOR - now;
}

/* Wake at the end of the floor (server/036, D130 item 3): the topology processor looks at the run row every `poll` seconds, and at once when the floor of a waiting `data` request ends (`wake_at`, */
/* the time written by the take that found the floor holding, 0: none), so a `data` run starts 60 s after the end of the last run and not at the next poll. */
static inline int	zbx_topology_processor_poll_due(int now, int last_poll, int poll, int wake_at)
{
	return now - last_poll >= poll || (0 != wake_at && now >= wake_at) ? SUCCEED : FAIL;
}

void	zbx_lld_settle_change(zbx_lld_settle_t *st, int now);
int	zbx_lld_settle_due(zbx_lld_settle_t *st, int now, int settle, int max);

/* why a request is due (server/037 part 4, D133 item 3): "cap" when the first change that no request covers is `max` seconds old, else "quiet time" (nothing changed for `settle` seconds); */
/* call it before zbx_lld_settle_due(), which clears the times */
const char	*zbx_lld_settle_reason(const zbx_lld_settle_t *st, int now, int max);

#endif
