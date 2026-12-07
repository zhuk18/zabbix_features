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

#include "dbupgrade.h"

#include "zbxdb.h"

/*
 * 8.2 development database patches
 */

#ifndef HAVE_SQLITE3

static int	DBpatch_8010000(void)
{
	if (0 == (DBget_program_type() & ZBX_PROGRAM_TYPE_SERVER))
		return SUCCEED;

	if (ZBX_DB_OK > zbx_db_execute("delete from role_rule where name='ui.administration.data_source'"))
		return FAIL;

	return SUCCEED;
}

/* topology model 2.167 (D81, task 179): the column topo_lld_snapshot.source_state is mib_state (0 not checked, 1 found, 2 not found; the values and the data stay). */
/* A database made from the schema of this tree has the new name already; one that ran the patch 8000005 (also a proxy: its table is made by 8000001) has the old. */
/* The number is the next free one of the prototype after 8010000 of master: a database that is already at 8010000 does not run a patch of the 8000 series. */
static int	DBpatch_8010001(void)
{
	const zbx_db_field_t	field = {"mib_state", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0};

	if (SUCCEED != zbx_db_table_exists("topo_lld_snapshot") || SUCCEED == zbx_db_field_exists("topo_lld_snapshot", "mib_state") ||
			SUCCEED != zbx_db_field_exists("topo_lld_snapshot", "source_state"))
	{
		return SUCCEED;
	}

	return DBrename_field("topo_lld_snapshot", "source_state", &field);
}

#endif

DBPATCH_START(8010)

/* version, duplicates flag, mandatory flag */

DBPATCH_ADD(8010000, 0, 1)
DBPATCH_ADD(8010001, 0, 1)

DBPATCH_END()

