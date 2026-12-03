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

/* topology model 2.104 (FR-B D-19, D-20; FR-C V-18 part 3): the time and the reason of the latest value that a rule's snapshot did not use because of its time */
static int	DBpatch_8000001(void)
{
	const zbx_db_field_t	field = {"ignored_clock", NULL, NULL, NULL, 0, ZBX_TYPE_INT, 0, 0};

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
