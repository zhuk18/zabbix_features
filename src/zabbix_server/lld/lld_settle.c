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

#include "lld_settle.h"

#include "zbxcommon.h"

void	zbx_lld_settle_change(zbx_lld_settle_t *st, int now)
{
	if (0 == st->first)
		st->first = now;

	st->last = now;
}

/******************************************************************************
 *                                                                            *
 * Purpose: is it time to ask for a topology run                              *
 *                                                                            *
 * Return value: SUCCEED - yes; the changes are now covered (cleared)         *
 *               FAIL    - no change waits, or it is too early                *
 *                                                                            *
 ******************************************************************************/
int	zbx_lld_settle_due(zbx_lld_settle_t *st, int now, int settle, int max)
{
	if (0 == st->first || (now - st->last < settle && now - st->first < max))
		return FAIL;

	st->first = 0;
	st->last = 0;

	return SUCCEED;
}

const char	*zbx_lld_settle_reason(const zbx_lld_settle_t *st, int now, int max)
{
	return 0 != st->first && now - st->first >= max ? "cap" : "quiet time";
}
