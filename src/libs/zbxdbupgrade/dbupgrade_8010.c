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
#include "zbxdbschema.h"
#include "zbxnum.h"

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

static int	DBpatch_8010001(void)
{
	const zbx_db_field_t	field = {"name", "", NULL, NULL, 128, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0};

	return DBmodify_field_type("usrgrp", &field, NULL);
}

static int	DBpatch_8010002(void)
{
	const zbx_db_field_t	field = {"name", "", NULL, NULL, 128, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0};

	return DBmodify_field_type("scim_group", &field, NULL);
}

/* network topology: its tables, as in schema.tmpl, one statement per patch */
static int	DBpatch_8010003(void)
{
	const zbx_db_table_t	table =
			{"topo_nodes", "id", 0,
				{
					{"id", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"type", NULL, NULL, NULL, 32, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{"host_ref", NULL, NULL, NULL, 0, ZBX_TYPE_ID, 0, 0},
					{"proxy_ref", NULL, NULL, NULL, 0, ZBX_TYPE_ID, 0, 0},
					{"device_id", NULL, NULL, NULL, 0, ZBX_TYPE_ID, 0, 0},
					{"lag_id", NULL, NULL, NULL, 0, ZBX_TYPE_ID, 0, 0},
					{"represented_by_node_id", NULL, NULL, NULL, 0, ZBX_TYPE_ID, 0, 0},
					{"represented_by_matched_by", NULL, NULL, NULL, 16, ZBX_TYPE_CHAR, 0, 0},
					{"represented_by_at", NULL, NULL, NULL, 0, ZBX_TYPE_INT, 0, 0},
					{"attrs", NULL, NULL, NULL, 0, ZBX_TYPE_JSON, ZBX_NOTNULL, 0},
					{"created_at", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"updated_at", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{0}
				},
				NULL
			};

	return DBcreate_table(&table);
}

static int	DBpatch_8010004(void)
{
	return DBcreate_index("topo_nodes", "topo_nodes_1", "type", 0);
}

static int	DBpatch_8010005(void)
{
	return DBcreate_index("topo_nodes", "topo_nodes_2", "host_ref", 1);
}

static int	DBpatch_8010006(void)
{
	return DBcreate_index("topo_nodes", "topo_nodes_3", "proxy_ref", 1);
}

static int	DBpatch_8010007(void)
{
	return DBcreate_index("topo_nodes", "topo_nodes_4", "represented_by_node_id", 1);
}

static int	DBpatch_8010008(void)
{
	return DBcreate_index("topo_nodes", "topo_nodes_5", "device_id", 0);
}

static int	DBpatch_8010009(void)
{
	return DBcreate_index("topo_nodes", "topo_nodes_6", "lag_id", 0);
}

static int	DBpatch_8010010(void)
{
	const zbx_db_field_t	field = {"host_ref", NULL, "hosts", "hostid", 0, 0, 0, ZBX_FK_CASCADE_DELETE};

	return DBadd_foreign_key("topo_nodes", 1, &field);
}

static int	DBpatch_8010011(void)
{
	const zbx_db_field_t	field = {"proxy_ref", NULL, "proxy", "proxyid", 0, 0, 0, ZBX_FK_CASCADE_DELETE};

	return DBadd_foreign_key("topo_nodes", 2, &field);
}

static int	DBpatch_8010012(void)
{
	const zbx_db_field_t	field = {"device_id", NULL, "topo_nodes", "id", 0, 0, 0, ZBX_FK_CASCADE_DELETE};

	return DBadd_foreign_key("topo_nodes", 3, &field);
}

static int	DBpatch_8010013(void)
{
	const zbx_db_field_t	field = {"lag_id", NULL, "topo_nodes", "id", 0, 0, 0, ZBX_FK_SET_NULL};

	return DBadd_foreign_key("topo_nodes", 4, &field);
}

static int	DBpatch_8010014(void)
{
	const zbx_db_field_t	field = {"represented_by_node_id", NULL, "topo_nodes", "id", 0, 0, 0, ZBX_FK_SET_NULL};

	return DBadd_foreign_key("topo_nodes", 5, &field);
}

static int	DBpatch_8010015(void)
{
	const zbx_db_table_t	table =
			{"topo_edges", "id", 0,
				{
					{"id", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"type", NULL, NULL, NULL, 32, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{"src_id", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"dst_id", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"attrs", NULL, NULL, NULL, 0, ZBX_TYPE_JSON, ZBX_NOTNULL, 0},
					{"created_at", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{0}
				},
				NULL
			};

	return DBcreate_table(&table);
}

static int	DBpatch_8010016(void)
{
	return DBcreate_index("topo_edges", "topo_edges_1", "src_id,dst_id", 1);
}

static int	DBpatch_8010017(void)
{
	return DBcreate_index("topo_edges", "topo_edges_2", "src_id,type", 0);
}

static int	DBpatch_8010018(void)
{
	return DBcreate_index("topo_edges", "topo_edges_3", "dst_id,type", 0);
}

static int	DBpatch_8010019(void)
{
	const zbx_db_field_t	field = {"src_id", NULL, "topo_nodes", "id", 0, 0, 0, ZBX_FK_CASCADE_DELETE};

	return DBadd_foreign_key("topo_edges", 1, &field);
}

static int	DBpatch_8010020(void)
{
	const zbx_db_field_t	field = {"dst_id", NULL, "topo_nodes", "id", 0, 0, 0, ZBX_FK_CASCADE_DELETE};

	return DBadd_foreign_key("topo_edges", 2, &field);
}

static int	DBpatch_8010021(void)
{
	const zbx_db_table_t	table =
			{"topo_identity_keys", "device_id,key_", 0,
				{
					{"device_id", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"key_", NULL, NULL, NULL, 300, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{"kind", NULL, NULL, NULL, 16, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{"first_seen", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"replaced", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{0}
				},
				NULL
			};

	return DBcreate_table(&table);
}

static int	DBpatch_8010022(void)
{
	return DBcreate_index("topo_identity_keys", "topo_identity_keys_1", "key_", 0);
}

static int	DBpatch_8010023(void)
{
	const zbx_db_field_t	field = {"device_id", NULL, "topo_nodes", "id", 0, 0, 0, ZBX_FK_CASCADE_DELETE};

	return DBadd_foreign_key("topo_identity_keys", 1, &field);
}

static int	DBpatch_8010024(void)
{
	const zbx_db_table_t	table =
			{"topo_decision", "decisionid", 0,
				{
					{"decisionid", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"kind", NULL, NULL, NULL, 16, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{"key_a", NULL, NULL, NULL, 255, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{"key_b", NULL, NULL, NULL, 255, ZBX_TYPE_CHAR, 0, 0},
					{"hostid", NULL, NULL, NULL, 0, ZBX_TYPE_ID, 0, 0},
					{"proxyid", NULL, NULL, NULL, 0, ZBX_TYPE_ID, 0, 0},
					{"keys_b", NULL, NULL, NULL, 0, ZBX_TYPE_TEXT, 0, 0},
					{"created_at", NULL, NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"created_by", NULL, NULL, NULL, 0, ZBX_TYPE_ID, 0, 0},
					{0}
				},
				NULL
			};

	return DBcreate_table(&table);
}

static int	DBpatch_8010025(void)
{
	return DBcreate_index("topo_decision", "topo_decision_1", "kind", 0);
}

static int	DBpatch_8010026(void)
{
	return DBcreate_index("topo_decision", "topo_decision_2", "key_a", 0);
}

static int	DBpatch_8010027(void)
{
	return DBcreate_index("topo_decision", "topo_decision_3", "hostid", 0);
}

static int	DBpatch_8010028(void)
{
	return DBcreate_index("topo_decision", "topo_decision_4", "proxyid", 0);
}

static int	DBpatch_8010029(void)
{
	const zbx_db_field_t	field = {"hostid", NULL, "hosts", "hostid", 0, 0, 0, ZBX_FK_CASCADE_DELETE};

	return DBadd_foreign_key("topo_decision", 1, &field);
}

static int	DBpatch_8010030(void)
{
	const zbx_db_field_t	field = {"proxyid", NULL, "proxy", "proxyid", 0, 0, 0, ZBX_FK_CASCADE_DELETE};

	return DBadd_foreign_key("topo_decision", 2, &field);
}

static int	DBpatch_8010031(void)
{
	const zbx_db_table_t	table =
			{"topo_lld_snapshot", "itemid", 0,
				{
					{"itemid", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"hostid", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"unit", "", NULL, NULL, 255, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{"clock", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"rows_hash", "", NULL, NULL, 64, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{"rows_total", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"rows_valid", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"rows_received", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"generation", "0", NULL, NULL, 0, ZBX_TYPE_UINT, ZBX_NOTNULL, 0},
					{"rows_lost", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"ignored_clock", NULL, NULL, NULL, 0, ZBX_TYPE_INT, 0, 0},
					{"ignored_reason", NULL, NULL, NULL, 16, ZBX_TYPE_CHAR, 0, 0},
					{0}
				},
				NULL
			};

	return DBcreate_table(&table);
}

static int	DBpatch_8010032(void)
{
	return DBcreate_index("topo_lld_snapshot", "topo_lld_snapshot_1", "hostid", 0);
}

static int	DBpatch_8010033(void)
{
	const zbx_db_field_t	field = {"itemid", NULL, "items", "itemid", 0, 0, 0, ZBX_FK_CASCADE_DELETE};

	return DBadd_foreign_key("topo_lld_snapshot", 1, &field);
}

static int	DBpatch_8010034(void)
{
	const zbx_db_field_t	field = {"hostid", NULL, "hosts", "hostid", 0, 0, 0, ZBX_FK_CASCADE_DELETE};

	return DBadd_foreign_key("topo_lld_snapshot", 2, &field);
}

static int	DBpatch_8010035(void)
{
	const zbx_db_table_t	table =
			{"topo_lld_source", "itemid,source", 0,
				{
					{"itemid", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"source", "", NULL, NULL, 16, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{"mib_state", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"rows_dropped", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{0}
				},
				NULL
			};

	return DBcreate_table(&table);
}

static int	DBpatch_8010036(void)
{
	const zbx_db_field_t	field = {"itemid", NULL, "topo_lld_snapshot", "itemid", 0, 0, 0, ZBX_FK_CASCADE_DELETE};

	return DBadd_foreign_key("topo_lld_source", 1, &field);
}

static int	DBpatch_8010037(void)
{
	const zbx_db_table_t	table =
			{"topology_prototype", "topology_prototypeid", 0,
				{
					{"topology_prototypeid", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"itemid", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"templateid", NULL, NULL, NULL, 0, ZBX_TYPE_ID, 0, 0},
					{"discover", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"uuid", "", NULL, NULL, 32, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{"description", "", NULL, NULL, 0, ZBX_TYPE_TEXT, ZBX_NOTNULL, 0},
					{0}
				},
				NULL
			};

	return DBcreate_table(&table);
}

static int	DBpatch_8010038(void)
{
	return DBcreate_index("topology_prototype", "topology_prototype_1", "itemid", 1);
}

static int	DBpatch_8010039(void)
{
	return DBcreate_index("topology_prototype", "topology_prototype_2", "templateid", 0);
}

static int	DBpatch_8010040(void)
{
	const zbx_db_field_t	field = {"itemid", NULL, "items", "itemid", 0, 0, 0, ZBX_FK_CASCADE_DELETE};

	return DBadd_foreign_key("topology_prototype", 1, &field);
}

static int	DBpatch_8010041(void)
{
	const zbx_db_field_t	field = {"templateid", NULL, "topology_prototype", "topology_prototypeid", 0, 0, 0, ZBX_FK_CASCADE_DELETE};

	return DBadd_foreign_key("topology_prototype", 2, &field);
}

static int	DBpatch_8010042(void)
{
	const zbx_db_table_t	table =
			{"topology_prototype_section", "topology_prototype_sectionid", 0,
				{
					{"topology_prototype_sectionid", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"topology_prototypeid", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"section", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"source", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"source_macro", "", NULL, NULL, 255, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{"name_template", "", NULL, NULL, 255, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{"key_template", "", NULL, NULL, 255, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{0}
				},
				NULL
			};

	return DBcreate_table(&table);
}

static int	DBpatch_8010043(void)
{
	return DBcreate_index("topology_prototype_section",
			"topology_prototype_section_1", "topology_prototypeid,section", 1);
}

static int	DBpatch_8010044(void)
{
	const zbx_db_field_t	field = {"topology_prototypeid", NULL, "topology_prototype", "topology_prototypeid", 0, 0, 0, ZBX_FK_CASCADE_DELETE};

	return DBadd_foreign_key("topology_prototype_section", 1, &field);
}

static int	DBpatch_8010045(void)
{
	const zbx_db_table_t	table =
			{"topology_prototype_field", "topology_prototype_fieldid", 0,
				{
					{"topology_prototype_fieldid", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"topology_prototype_sectionid", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"name", "", NULL, NULL, 64, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{"value", "", NULL, NULL, 2048, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{0}
				},
				NULL
			};

	return DBcreate_table(&table);
}

static int	DBpatch_8010046(void)
{
	return DBcreate_index("topology_prototype_field",
			"topology_prototype_field_1", "topology_prototype_sectionid,name", 1);
}

static int	DBpatch_8010047(void)
{
	const zbx_db_field_t	field = {"topology_prototype_sectionid", NULL, "topology_prototype_section", "topology_prototype_sectionid", 0, 0, 0, ZBX_FK_CASCADE_DELETE};

	return DBadd_foreign_key("topology_prototype_field", 1, &field);
}

static int	DBpatch_8010048(void)
{
	const zbx_db_table_t	table =
			{"topo_lld_row", "topo_lld_rowid", 0,
				{
					{"topo_lld_rowid", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"itemid", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"topology_prototypeid", NULL, NULL, NULL, 0, ZBX_TYPE_ID, 0, 0},
					{"raw_key", "", NULL, NULL, 400, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{"section", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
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

	return DBcreate_table(&table);
}

static int	DBpatch_8010049(void)
{
	return DBcreate_index("topo_lld_row", "topo_lld_row_1", "itemid,section,raw_key", 1);
}

static int	DBpatch_8010050(void)
{
	return DBcreate_index("topo_lld_row", "topo_lld_row_2", "topology_prototypeid", 0);
}

static int	DBpatch_8010051(void)
{
	const zbx_db_field_t	field = {"itemid", NULL, "items", "itemid", 0, 0, 0, ZBX_FK_CASCADE_DELETE};

	return DBadd_foreign_key("topo_lld_row", 1, &field);
}

static int	DBpatch_8010052(void)
{
	const zbx_db_field_t	field = {"topology_prototypeid", NULL, "topology_prototype", "topology_prototypeid", 0, 0, 0, ZBX_FK_CASCADE_DELETE};

	return DBadd_foreign_key("topo_lld_row", 2, &field);
}

static int	DBpatch_8010053(void)
{
	const zbx_db_table_t	table =
			{"topo_observations", "id", 0,
				{
					{"id", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"itemid", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"row_id", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"claim_row_id", NULL, NULL, NULL, 0, ZBX_TYPE_ID, 0, 0},
					{"local_port_ref", NULL, NULL, NULL, 64, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{"local_port_id", NULL, NULL, NULL, 0, ZBX_TYPE_ID, 0, 0},
					{"remote_key", NULL, NULL, NULL, 300, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{"remote_attrs", NULL, NULL, NULL, 0, ZBX_TYPE_JSON, ZBX_NOTNULL, 0},
					{"outcome", NULL, NULL, NULL, 32, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{"edge_id", NULL, NULL, NULL, 0, ZBX_TYPE_ID, 0, 0},
					{"device_id", NULL, NULL, NULL, 0, ZBX_TYPE_ID, 0, 0},
					{"link_precision", NULL, NULL, NULL, 8, ZBX_TYPE_CHAR, 0, 0},
					{"far_port_reason", NULL, NULL, NULL, 32, ZBX_TYPE_CHAR, 0, 0},
					{"precision_lower", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"first_seen", NULL, NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"last_seen", NULL, NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{0}
				},
				NULL
			};

	return DBcreate_table(&table);
}

static int	DBpatch_8010054(void)
{
	return DBcreate_index("topo_observations", "topo_observations_1", "row_id", 1);
}

static int	DBpatch_8010055(void)
{
	return DBcreate_index("topo_observations", "topo_observations_2", "outcome", 0);
}

static int	DBpatch_8010056(void)
{
	return DBcreate_index("topo_observations", "topo_observations_3", "local_port_id", 0);
}

static int	DBpatch_8010057(void)
{
	return DBcreate_index("topo_observations", "topo_observations_4", "edge_id", 0);
}

static int	DBpatch_8010058(void)
{
	return DBcreate_index("topo_observations", "topo_observations_5", "device_id", 0);
}

static int	DBpatch_8010059(void)
{
	return DBcreate_index("topo_observations", "topo_observations_6", "claim_row_id", 0);
}

static int	DBpatch_8010060(void)
{
	return DBcreate_index("topo_observations", "topo_observations_7", "itemid,local_port_ref,remote_key", 0);
}

static int	DBpatch_8010061(void)
{
	const zbx_db_field_t	field = {"itemid", NULL, "items", "itemid", 0, 0, 0, ZBX_FK_CASCADE_DELETE};

	return DBadd_foreign_key("topo_observations", 1, &field);
}

static int	DBpatch_8010062(void)
{
	const zbx_db_field_t	field = {"local_port_id", NULL, "topo_nodes", "id", 0, 0, 0, ZBX_FK_CASCADE_DELETE};

	return DBadd_foreign_key("topo_observations", 2, &field);
}

static int	DBpatch_8010063(void)
{
	const zbx_db_field_t	field = {"edge_id", NULL, "topo_edges", "id", 0, 0, 0, ZBX_FK_SET_NULL};

	return DBadd_foreign_key("topo_observations", 3, &field);
}

static int	DBpatch_8010064(void)
{
	const zbx_db_field_t	field = {"device_id", NULL, "topo_nodes", "id", 0, 0, 0, ZBX_FK_SET_NULL};

	return DBadd_foreign_key("topo_observations", 4, &field);
}

static int	DBpatch_8010065(void)
{
	const zbx_db_field_t	field = {"row_id", NULL, "topo_lld_row", "topo_lld_rowid", 0, 0, 0, ZBX_FK_CASCADE_DELETE};

	return DBadd_foreign_key("topo_observations", 5, &field);
}

static int	DBpatch_8010066(void)
{
	const zbx_db_field_t	field = {"claim_row_id", NULL, "topo_lld_row", "topo_lld_rowid", 0, 0, 0, ZBX_FK_SET_NULL};

	return DBadd_foreign_key("topo_observations", 6, &field);
}

static int	DBpatch_8010067(void)
{
	const zbx_db_table_t	table =
			{"topo_run", "id", 0,
				{
					{"id", NULL, NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"status", "idle", NULL, NULL, 16, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{"owner", "", NULL, NULL, 190, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{"heartbeat", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"executor_seen_at", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"requested_at", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"requested_by", "", NULL, NULL, 100, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{"requested_reason", "", NULL, NULL, 16, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{"started_at", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"finished_at", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"started_by", "", NULL, NULL, 100, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{"started_reason", "", NULL, NULL, 16, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{"automatic_runs_stopped", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"crash_mark", NULL, NULL, NULL, 0, ZBX_TYPE_LONGTEXT, 0, 0},
					{"run_id", "", NULL, NULL, 32, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{"error", NULL, NULL, NULL, 0, ZBX_TYPE_TEXT, 0, 0},
					{"summary", NULL, NULL, NULL, 0, ZBX_TYPE_LONGTEXT, 0, 0},
					{"norm_version", "1", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{0}
				},
				NULL
			};

	return DBcreate_table(&table);
}

static int	DBpatch_8010068(void)
{
	const zbx_db_table_t	table =
			{"topo_run_input", "itemid", 0,
				{
					{"itemid", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"rows_hash", "", NULL, NULL, 64, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{0}
				},
				NULL
			};

	return DBcreate_table(&table);
}

static int	DBpatch_8010069(void)
{
	const zbx_db_field_t	field = {"itemid", NULL, "items", "itemid", 0, 0, 0, ZBX_FK_CASCADE_DELETE};

	return DBadd_foreign_key("topo_run_input", 1, &field);
}

static int	DBpatch_8010070(void)
{
	const zbx_db_table_t	table =
			{"topo_run_mark", "id", 0,
				{
					{"id", NULL, NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{"crash_mark", NULL, NULL, NULL, 0, ZBX_TYPE_LONGTEXT, 0, 0},
					{"owner", "", NULL, NULL, 190, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{0}
				},
				NULL
			};

	return DBcreate_table(&table);
}

static int	DBpatch_8010071(void)
{
	const zbx_db_table_t	table =
			{"topo_crawl_target", "druleid,deviceid", 0,
				{
					{"druleid", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"deviceid", NULL, NULL, NULL, 0, ZBX_TYPE_ID, ZBX_NOTNULL, 0},
					{"address", NULL, NULL, NULL, 255, ZBX_TYPE_CHAR, 0, 0},
					{"reason", NULL, NULL, NULL, 16, ZBX_TYPE_CHAR, ZBX_NOTNULL, 0},
					{"clock", NULL, NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0},
					{0}
				},
				NULL
			};

	return DBcreate_table(&table);
}

static int	DBpatch_8010072(void)
{
	return DBcreate_index("topo_crawl_target", "topo_crawl_target_1", "deviceid", 0);
}

static int	DBpatch_8010073(void)
{
	return DBcreate_index("topo_crawl_target", "topo_crawl_target_2", "druleid,reason", 0);
}

static int	DBpatch_8010074(void)
{
	const zbx_db_field_t	field = {"druleid", NULL, "drules", "druleid", 0, 0, 0, ZBX_FK_CASCADE_DELETE};

	return DBadd_foreign_key("topo_crawl_target", 1, &field);
}

static int	DBpatch_8010075(void)
{
	const zbx_db_field_t	field = {"deviceid", NULL, "topo_nodes", "id", 0, 0, 0, ZBX_FK_CASCADE_DELETE};

	return DBadd_foreign_key("topo_crawl_target", 2, &field);
}

static int	DBpatch_8010076(void)
{
	const zbx_db_field_t	field = {"target_type", "0", NULL, NULL, 0, ZBX_TYPE_INT, ZBX_NOTNULL, 0};

	return DBadd_field("drules", &field);
}

static int	DBpatch_8010077(void)
{
	if (0 == (DBget_program_type() & ZBX_PROGRAM_TYPE_SERVER))
		return SUCCEED;

	if (ZBX_DB_OK > zbx_db_execute("insert into topo_run (id) values (1)"))
		return FAIL;

	if (ZBX_DB_OK > zbx_db_execute("insert into topo_run_mark (id) values (1)"))
		return FAIL;

	return SUCCEED;
}

static int	DBpatch_8010078(void)
{
	if (0 == (DBget_program_type() & ZBX_PROGRAM_TYPE_SERVER))
		return SUCCEED;

	if (ZBX_DB_OK > zbx_db_execute("insert into settings (name,type,value_str,value_int)"
			" values ('hk_topology_mode',%d,'',1)", ZBX_SETTING_TYPE_INT))
	{
		return FAIL;
	}

	if (ZBX_DB_OK > zbx_db_execute("insert into settings (name,type,value_str) values ('hk_topology',%d,'31d')",
			ZBX_SETTING_TYPE_STR))
	{
		return FAIL;
	}

	return SUCCEED;
}

static int	DBpatch_8010079(void)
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
		result = zbx_db_select("select roleid from role where type in (2,3) order by roleid");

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

static int	DBpatch_8010080(void)
{
	if (0 == (DBget_program_type() & ZBX_PROGRAM_TYPE_SERVER))
		return SUCCEED;

	if (ZBX_DB_OK > zbx_db_execute("insert into settings (name,type,value_str)"
			" values ('topology_link_stale_period',%d,'7d')", ZBX_SETTING_TYPE_STR))
	{
		return FAIL;
	}

	if (ZBX_DB_OK > zbx_db_execute("insert into settings (name,type,value_str,value_int)"
			" values ('topology_max_port_neighbors',%d,'',32)", ZBX_SETTING_TYPE_INT))
	{
		return FAIL;
	}

	return SUCCEED;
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
DBPATCH_ADD(8010023, 0, 1)
DBPATCH_ADD(8010024, 0, 1)
DBPATCH_ADD(8010025, 0, 1)
DBPATCH_ADD(8010026, 0, 1)
DBPATCH_ADD(8010027, 0, 1)
DBPATCH_ADD(8010028, 0, 1)
DBPATCH_ADD(8010029, 0, 1)
DBPATCH_ADD(8010030, 0, 1)
DBPATCH_ADD(8010031, 0, 1)
DBPATCH_ADD(8010032, 0, 1)
DBPATCH_ADD(8010033, 0, 1)
DBPATCH_ADD(8010034, 0, 1)
DBPATCH_ADD(8010035, 0, 1)
DBPATCH_ADD(8010036, 0, 1)
DBPATCH_ADD(8010037, 0, 1)
DBPATCH_ADD(8010038, 0, 1)
DBPATCH_ADD(8010039, 0, 1)
DBPATCH_ADD(8010040, 0, 1)
DBPATCH_ADD(8010041, 0, 1)
DBPATCH_ADD(8010042, 0, 1)
DBPATCH_ADD(8010043, 0, 1)
DBPATCH_ADD(8010044, 0, 1)
DBPATCH_ADD(8010045, 0, 1)
DBPATCH_ADD(8010046, 0, 1)
DBPATCH_ADD(8010047, 0, 1)
DBPATCH_ADD(8010048, 0, 1)
DBPATCH_ADD(8010049, 0, 1)
DBPATCH_ADD(8010050, 0, 1)
DBPATCH_ADD(8010051, 0, 1)
DBPATCH_ADD(8010052, 0, 1)
DBPATCH_ADD(8010053, 0, 1)
DBPATCH_ADD(8010054, 0, 1)
DBPATCH_ADD(8010055, 0, 1)
DBPATCH_ADD(8010056, 0, 1)
DBPATCH_ADD(8010057, 0, 1)
DBPATCH_ADD(8010058, 0, 1)
DBPATCH_ADD(8010059, 0, 1)
DBPATCH_ADD(8010060, 0, 1)
DBPATCH_ADD(8010061, 0, 1)
DBPATCH_ADD(8010062, 0, 1)
DBPATCH_ADD(8010063, 0, 1)
DBPATCH_ADD(8010064, 0, 1)
DBPATCH_ADD(8010065, 0, 1)
DBPATCH_ADD(8010066, 0, 1)
DBPATCH_ADD(8010067, 0, 1)
DBPATCH_ADD(8010068, 0, 1)
DBPATCH_ADD(8010069, 0, 1)
DBPATCH_ADD(8010070, 0, 1)
DBPATCH_ADD(8010071, 0, 1)
DBPATCH_ADD(8010072, 0, 1)
DBPATCH_ADD(8010073, 0, 1)
DBPATCH_ADD(8010074, 0, 1)
DBPATCH_ADD(8010075, 0, 1)
DBPATCH_ADD(8010076, 0, 1)
DBPATCH_ADD(8010077, 0, 1)
DBPATCH_ADD(8010078, 0, 1)
DBPATCH_ADD(8010079, 0, 1)
DBPATCH_ADD(8010080, 0, 1)

DBPATCH_END()

