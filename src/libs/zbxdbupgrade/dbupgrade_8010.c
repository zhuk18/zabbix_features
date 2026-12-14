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

/* task 210 part 1: topology prototypes (spec reviews/topology-configuration-options-2026-12-14.md section 5, step a): one prototype per discovery rule, and its field mappings. */
/* Additive: two new tables; items and topo_* are not changed. A database made from the schema of this tree has them already. */
static int	DBpatch_8010002(void)
{
	const zbx_db_table_t	table =
			{"topology_prototype", "topology_prototypeid", 0,
				{
					{"topology_prototypeid", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"itemid", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"templateid", NULL, NULL, NULL, 0, ZBX_TYPE_ID, 0, 0},
					{"kind", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"source", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"source_macro", "", NULL, NULL, 255, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{"discover", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"uuid", "", NULL, NULL, 32, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{0}
				},
				NULL
			};

	if (SUCCEED == zbx_db_table_exists("topology_prototype"))
		return SUCCEED;

	return DBcreate_table(&table);
}

static int	DBpatch_8010003(void)
{
	return DBcreate_index("topology_prototype", "topology_prototype_1", "itemid", 1);
}

static int	DBpatch_8010004(void)
{
	return DBcreate_index("topology_prototype", "topology_prototype_2", "templateid", 0);
}

static int	DBpatch_8010005(void)
{
	const zbx_db_field_t	field = {"itemid", NULL, "items", "itemid", 0, 0, 0, ZBX_FK_CASCADE_DELETE};

	return DBadd_foreign_key("topology_prototype", 1, &field);
}

static int	DBpatch_8010006(void)
{
	const zbx_db_field_t	field = {"templateid", NULL, "topology_prototype", "topology_prototypeid", 0, 0, 0,
			ZBX_FK_CASCADE_DELETE};

	return DBadd_foreign_key("topology_prototype", 2, &field);
}

static int	DBpatch_8010007(void)
{
	const zbx_db_table_t	table =
			{"topology_prototype_field", "topology_prototype_fieldid", 0,
				{
					{"topology_prototype_fieldid", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"topology_prototypeid", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"name", "", NULL, NULL, 64, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{"value", "", NULL, NULL, 2048, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{0}
				},
				NULL
			};

	if (SUCCEED == zbx_db_table_exists("topology_prototype_field"))
		return SUCCEED;

	return DBcreate_table(&table);
}

static int	DBpatch_8010008(void)
{
	return DBcreate_index("topology_prototype_field", "topology_prototype_field_1", "topology_prototypeid,name", 1);
}

static int	DBpatch_8010009(void)
{
	const zbx_db_field_t	field = {"topology_prototypeid", NULL, "topology_prototype", "topology_prototypeid", 0, 0,
			0, ZBX_FK_CASCADE_DELETE};

	return DBadd_foreign_key("topology_prototype_field", 1, &field);
}

#endif

DBPATCH_START(8010)

/* version, duplicates flag, mandatory flag */

DBPATCH_ADD(8010000, 0, 1)
DBPATCH_ADD(8010001, 0, 1)
DBPATCH_ADD(8010002, 0, 1)
DBPATCH_ADD(8010003, 0, 1)
DBPATCH_ADD(8010004, 0, 1)
DBPATCH_ADD(8010005, 0, 1)
DBPATCH_ADD(8010006, 0, 1)
DBPATCH_ADD(8010007, 0, 1)
DBPATCH_ADD(8010008, 0, 1)
DBPATCH_ADD(8010009, 0, 1)

DBPATCH_END()

