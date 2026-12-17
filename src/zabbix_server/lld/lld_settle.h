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

/* The settle timer of the topology data (server/033, D112 item 5): the LLD manager asks for a topology run when no rule has stored changed topology rows for `settle` seconds, */
/* or `max` seconds after the first change, whichever comes first. */
typedef struct
{
	int	first;	/* the time of the first change that no request covers, 0: none */
	int	last;	/* the time of the last one */
}
zbx_lld_settle_t;

void	zbx_lld_settle_change(zbx_lld_settle_t *st, int now);
int	zbx_lld_settle_due(zbx_lld_settle_t *st, int now, int settle, int max);

#endif
