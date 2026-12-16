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
#include "zbxcrypto.h"
#include "zbxnum.h"
#include "zbx_host_constants.h"
#include "zbx_item_constants.h"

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

/* task 213 part 1: observations as rows (reviews/observations-as-objects-2026-12-14.md, variant H as corrected). topo_lld_snapshot stays as the header of a rule (and gets a generation counter */
/* and the count of its lost rows); the rows of a rule are objects of their own, written by LLD only: topo_lld_row. The column rows_json stays (written empty). */
static int	DBpatch_8010010(void)
{
	const zbx_db_field_t	field = {"generation", "0", NULL, NULL, 0, ZBX_TYPE_UINT, ZBX_NOTNULL, 0};

	if (SUCCEED == zbx_db_field_exists("topo_lld_snapshot", "generation"))
		return SUCCEED;

	return DBadd_field("topo_lld_snapshot", &field);
}

static int	DBpatch_8010011(void)
{
	const zbx_db_field_t	field = {"rows_lost", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0};

	if (SUCCEED == zbx_db_field_exists("topo_lld_snapshot", "rows_lost"))
		return SUCCEED;

	return DBadd_field("topo_lld_snapshot", &field);
}

static int	DBpatch_8010012(void)
{
	const zbx_db_table_t	table =
			{"topo_lld_row", "topo_lld_rowid", 0,
				{
					{"topo_lld_rowid", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"itemid", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"topology_prototypeid", NULL, NULL, NULL, 0, ZBX_TYPE_ID, 0, 0},
					{"raw_key", "", NULL, NULL, 400, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{"kind", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"name", "", NULL, NULL, 255, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{"row_json", "", NULL, NULL, 0, ZBX_TYPE_TEXT, ZBX_NOTNULL, 0},
					{"if_index", "0", NULL, NULL, 0, ZBX_TYPE_UINT, ZBX_NOTNULL, 0},
					{"status", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"first_seen", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"last_seen", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"ts_delete", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"disabled", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{0}
				},
				NULL
			};

	if (SUCCEED == zbx_db_table_exists("topo_lld_row"))
		return SUCCEED;

	return DBcreate_table(&table);
}

static int	DBpatch_8010013(void)
{
	return DBcreate_index("topo_lld_row", "topo_lld_row_1", "itemid,raw_key", 1);
}

static int	DBpatch_8010014(void)
{
	return DBcreate_index("topo_lld_row", "topo_lld_row_2", "topology_prototypeid", 0);
}

static int	DBpatch_8010015(void)
{
	const zbx_db_field_t	field = {"itemid", NULL, "items", "itemid", 0, 0, 0, ZBX_FK_CASCADE_DELETE};

	return DBadd_foreign_key("topo_lld_row", 1, &field);
}

static int	DBpatch_8010016(void)
{
	const zbx_db_field_t	field = {"topology_prototypeid", NULL, "topology_prototype", "topology_prototypeid", 0, 0,
			0, ZBX_FK_CASCADE_DELETE};

	return DBadd_foreign_key("topo_lld_row", 2, &field);
}

/* The conversion of the snapshots that are there: the rows are not converted from rows_json (the sorted JSON array), they are written by the next value of each rule: the empty hash */
/* makes that value a change (rows_hash is what "same data" compares). Until then the header has no rows: the run sees an empty snapshot. */
static int	DBpatch_8010017(void)
{
	if (0 == (DBget_program_type() & ZBX_PROGRAM_TYPE_SERVER))
		return SUCCEED;

	if (ZBX_DB_OK > zbx_db_execute("update topo_lld_snapshot set rows_hash='' where topology_type<>0"))
		return FAIL;

	return SUCCEED;
}

/* task 213 part 4: the name and the key of an observation that a topology prototype creates, as templates with LLD macros ('' = the default of the kind) */
static int	DBpatch_8010018(void)
{
	const zbx_db_field_t	field = {"name_template", "", NULL, NULL, 255, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0};

	if (SUCCEED == zbx_db_field_exists("topology_prototype", "name_template"))
		return SUCCEED;

	return DBadd_field("topology_prototype", &field);
}

static int	DBpatch_8010019(void)
{
	const zbx_db_field_t	field = {"key_template", "", NULL, NULL, 255, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0};

	if (SUCCEED == zbx_db_field_exists("topology_prototype", "key_template"))
		return SUCCEED;

	return DBadd_field("topology_prototype", &field);
}

/* task 214 part 1: the Topology type of a discovery rule goes; the kind lives on the topology prototype only (reviews/topology-configuration-options-2026-12-14.md 11.1). */
/* Every discovery rule (flags 1) with a Topology type and no prototype gets one prototype of the same kind, the one that the implicit prototype was (no field mappings, */
/* the source of a Neighbors row stays the {#SOURCE} macro, discovered). A rule that has both keeps its prototype. A template rule gets a uuid from its own uuid, so that the */
/* same template converts to the same prototype in every database. The prototype of a rule that inherits is linked to the prototype of the parent rule. */
static int	DBpatch_8010020(void)
{
	zbx_db_result_t		result;
	zbx_db_row_t		row;
	zbx_db_insert_t		db_insert;
	int			ret = SUCCEED, both = 0, other_flags = 0, inserted = 0;

	if (0 == (DBget_program_type() & ZBX_PROGRAM_TYPE_SERVER) || SUCCEED != zbx_db_field_exists("items", "topology_type"))
		return SUCCEED;

	result = zbx_db_select("select count(*) from items i where i.topology_type<>0 and i.flags<>1");

	if (NULL != (row = zbx_db_fetch(result)))
		other_flags = atoi(row[0]);

	zbx_db_free_result(result);

	if (0 != other_flags)
	{
		zabbix_log(LOG_LEVEL_WARNING, "%d discovery rule prototypes or discovered rules had a Topology type; "
				"it is dropped (they have no topology prototype)", other_flags);
	}

	result = zbx_db_select("select count(*) from items i where i.topology_type<>0 and i.flags=1 and exists"
			" (select null from topology_prototype tp where tp.itemid=i.itemid)");

	if (NULL != (row = zbx_db_fetch(result)))
		both = atoi(row[0]);

	zbx_db_free_result(result);

	if (0 != both)
		zabbix_log(LOG_LEVEL_WARNING, "%d discovery rules have a Topology type and a topology prototype: the prototype is kept", both);

	result = zbx_db_select("select i.itemid,i.topology_type,i.uuid,h.status from items i join hosts h on h.hostid=i.hostid"
			" where i.topology_type<>0 and i.flags=1 and not exists"
			" (select null from topology_prototype tp where tp.itemid=i.itemid) order by i.itemid");

	zbx_db_insert_prepare(&db_insert, "topology_prototype", "topology_prototypeid", "itemid", "kind", "source",
			"source_macro", "discover", "uuid", "name_template", "key_template", (char *)NULL);

	while (NULL != (row = zbx_db_fetch(result)))
	{
		zbx_uint64_t	itemid, id;
		char		*uuid = NULL;

		ZBX_STR2UINT64(itemid, row[0]);
		id = zbx_db_get_maxid_num("topology_prototype", 1);

		if (HOST_STATUS_TEMPLATE == atoi(row[3]))
			uuid = zbx_gen_uuid4(row[2]);

		zbx_db_insert_add_values(&db_insert, id, itemid, atoi(row[1]), 0, "", 0, NULL != uuid ? uuid : "", "", "");
		inserted++;
		zbx_free(uuid);
	}

	zbx_db_free_result(result);

	if (0 != inserted)
		ret = zbx_db_insert_execute(&db_insert);

	zbx_db_insert_clean(&db_insert);

	if (SUCCEED != ret)
		return FAIL;

	zabbix_log(LOG_LEVEL_WARNING, "%d discovery rules got a topology prototype of their Topology type", inserted);

	/* the templateid of an inheriting prototype: the prototype of the parent rule */
	result = zbx_db_select("select c.topology_prototypeid,p.topology_prototypeid from topology_prototype c"
			" join items ci on ci.itemid=c.itemid join topology_prototype p on p.itemid=ci.templateid"
			" where c.templateid is null");

	while (SUCCEED == ret && NULL != (row = zbx_db_fetch(result)))
	{
		if (ZBX_DB_OK > zbx_db_execute("update topology_prototype set templateid=%s where topology_prototypeid=%s",
				row[1], row[0]))
		{
			ret = FAIL;
		}
	}

	zbx_db_free_result(result);

	return ret;
}

static int	DBpatch_8010022(void)
{
	const zbx_db_field_t	field = {"target_type", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0};

	if (SUCCEED == zbx_db_field_exists("drules", "target_type"))
		return SUCCEED;

	return DBadd_field("drules", &field);
}

static int	DBpatch_8010021(void)
{
	if (SUCCEED != zbx_db_field_exists("items", "topology_type"))
		return SUCCEED;

	return DBdrop_field("items", "topology_type");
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
DBPATCH_ADD(8010010, 0, 1)
DBPATCH_ADD(8010011, 0, 1)
DBPATCH_ADD(8010012, 0, 1)
DBPATCH_ADD(8010013, 0, 1)
DBPATCH_ADD(8010014, 0, 1)
DBPATCH_ADD(8010015, 0, 1)
DBPATCH_ADD(8010016, 0, 1)
DBPATCH_ADD(8010017, 0, 1)
DBPATCH_ADD(8010018, 0, 1)
DBPATCH_ADD(8010019, 0, 1)
DBPATCH_ADD(8010020, 0, 1)
DBPATCH_ADD(8010021, 0, 1)
DBPATCH_ADD(8010022, 0, 1)

DBPATCH_END()

