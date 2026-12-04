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
#include "zbxdbhigh.h"
#include "zbxdb.h"
#include "zbxnum.h"

/*
 * 8.0 maintenance database patches
 */

#ifndef HAVE_SQLITE3

static int	DBpatch_8000000(void)
{
	return SUCCEED;
}

/* task 176 part 5 (D60 item 4): a database at 8000000 (8.0, made by its schema or upgraded to it) never ran the topology patches 7050210 to */
/* 7050216, which are below 8000000: it has neither items.topology_type nor topo_lld_snapshot, so this patch failed on the table and the  */
/* configuration sync of the server and of the proxy (dbsync.c reads items.topology_type) had no column. They are made here, as those      */
/* patches make them, when they are not there; a database that ran them is unchanged.                                                      */
static int	DBpatch_topology_base(void)
{
	const zbx_db_field_t	topology_type = {"topology_type", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0};
	const zbx_db_table_t	table =
			{"topo_lld_snapshot", "itemid", 0,
				{
					{"itemid", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"hostid", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"topology_type", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"clock", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"rows_hash", "", NULL, NULL, 64, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{"rows_json", "", NULL, NULL, 0, ZBX_TYPE_LONGTEXT, ZBX_NOTNULL, 0},
					{"rows_total", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"rows_valid", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{0}
				},
				NULL
			};
	const zbx_db_field_t	fk_item = {"itemid", NULL, "items", "itemid", 0, 0, 0, ZBX_FK_CASCADE_DELETE};
	const zbx_db_field_t	fk_host = {"hostid", NULL, "hosts", "hostid", 0, 0, 0, ZBX_FK_CASCADE_DELETE};

	if (SUCCEED != zbx_db_field_exists("items", "topology_type") && SUCCEED != DBadd_field("items", &topology_type))
		return FAIL;

	if (SUCCEED == zbx_db_table_exists("topo_lld_snapshot"))
		return SUCCEED;

	if (SUCCEED != DBcreate_table(&table) || SUCCEED != DBadd_foreign_key("topo_lld_snapshot", 1, &fk_item) ||
			SUCCEED != DBadd_foreign_key("topo_lld_snapshot", 2, &fk_host))
	{
		return FAIL;
	}

	return DBcreate_index("topo_lld_snapshot", "topo_lld_snapshot_1", "hostid", 0);
}

/* topology model 2.104 (FR-B D-19, D-20; FR-C V-18 part 3): the time and the reason of the latest value that a rule's snapshot did not use because of its time */
static int	DBpatch_8000001(void)
{
	const zbx_db_field_t	field = {"ignored_clock", NULL, NULL, NULL, 0, ZBX_TYPE_INT, 0, 0};

	if (SUCCEED != DBpatch_topology_base())
		return FAIL;

	return DBadd_field("topo_lld_snapshot", &field);
}

static int	DBpatch_8000002(void)
{
	const zbx_db_field_t	field = {"ignored_reason", NULL, NULL, NULL, 16, ZBX_TYPE_CHAR, 0, 0};

	return DBadd_field("topo_lld_snapshot", &field);
}

/* topology model 2.133 (FR-0 decision 13.4, FR-B D-15): the reporting unit; release 1 always '' (the server does not write it: the default applies) */
static int	DBpatch_8000003(void)
{
	const zbx_db_field_t	field = {"unit", "", NULL, NULL, 255, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0};

	return DBadd_field("topo_lld_snapshot", &field);
}

/* topology API stage 2 (API spec 0.16 section 7.2, D26 item 1, task 164): the role rules "Manage topology" and "Run topology reconciliation" are written, on, in every existing role of the types */
/* Admin (2) and Super admin (3); they do not follow actions.default_access of the role. A role that has the row already keeps it. */
static int	DBpatch_8000004(void)
{
	zbx_db_result_t	result;
	zbx_db_row_t	row;
	zbx_db_insert_t	db_insert;
	int		ret;
	const char	*rules[] = {"actions.manage_topology", "actions.run_topology_reconciliation"};

	if (0 == (DBget_program_type() & ZBX_PROGRAM_TYPE_SERVER))
		return SUCCEED;

	zbx_db_insert_prepare(&db_insert, "role_rule", "role_ruleid", "roleid", "type", "name", "value_int",
			(char *)NULL);

	for (size_t i = 0; i < ARRSIZE(rules); i++)
	{
		result = zbx_db_select("select roleid from role where type in (2,3)"
				" and not exists (select null from role_rule rr where rr.roleid=role.roleid"
				" and rr.name='%s')", rules[i]);

		while (NULL != (row = zbx_db_fetch(result)))
		{
			zbx_uint64_t	roleid;

			ZBX_STR2UINT64(roleid, row[0]);
			zbx_db_insert_add_values(&db_insert, __UINT64_C(0), roleid, 0, rules[i], 1);
		}
		zbx_db_free_result(result);
	}

	zbx_db_insert_autoincrement(&db_insert, "role_ruleid");
	ret = zbx_db_insert_execute(&db_insert);
	zbx_db_insert_clean(&db_insert);

	return ret;
}

/* topology model 2.156 section 5.4 (D56, FR-B D-58; LLD spec 2.25): the result of the collection kept with a snapshot: */
/* the state of the source table (0 unknown, 1 present, 2 absent), the rows the native step dropped, the rows before   */
/* the LLD filter. 0 for the existing snapshots: unknown until the rule's next value                                 */
static int	DBpatch_8000005(void)
{
	const zbx_db_field_t	field = {"source_state", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0};

	return DBadd_field("topo_lld_snapshot", &field);
}

static int	DBpatch_8000006(void)
{
	const zbx_db_field_t	field = {"rows_dropped", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0};

	return DBadd_field("topo_lld_snapshot", &field);
}

static int	DBpatch_8000007(void)
{
	const zbx_db_field_t	field = {"rows_received", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0};

	return DBadd_field("topo_lld_snapshot", &field);
}

#endif

DBPATCH_START(8000)

/* version, duplicates flag, mandatory flag */

DBPATCH_ADD(8000000, 0, 1)
DBPATCH_ADD(8000001, 0, 1)
DBPATCH_ADD(8000002, 0, 1)
DBPATCH_ADD(8000003, 0, 1)
DBPATCH_ADD(8000004, 0, 1)
DBPATCH_ADD(8000005, 0, 1)
DBPATCH_ADD(8000006, 0, 1)
DBPATCH_ADD(8000007, 0, 1)

DBPATCH_END()
