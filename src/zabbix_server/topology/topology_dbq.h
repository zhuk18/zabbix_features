/*
** Zabbix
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

#ifndef ZABBIX_TOPOLOGY_DBQ_H
#define ZABBIX_TOPOLOGY_DBQ_H

#include "zbxdb.h"

/* New rows of topo_nodes, topo_identity_keys, topo_edges and topo_observations wait in one multi-row INSERT each
 * (topology_store.c), written in that order (foreign keys). Every other statement of the
 * topology code writes it out first, so no statement ever sees the table without them; a rollback drops them. */
enum { ZBX_TOPOLOGY_ROWS_NODES, ZBX_TOPOLOGY_ROWS_KEYS, ZBX_TOPOLOGY_ROWS_EDGES, ZBX_TOPOLOGY_ROWS_OBSERVATIONS,
	ZBX_TOPOLOGY_ROWS_NUM };

int	zbx_topology_db_row(zbx_dbconn_t *db, int which, const char *fmt, ...) __zbx_attr_format_printf(3, 4);
int	zbx_topology_db_flush(void);
void	zbx_topology_db_discard(void);

#define zbx_dbconn_select(db, ...)	(SUCCEED != zbx_topology_db_flush() ? NULL : (zbx_dbconn_select)(db, __VA_ARGS__))
#define zbx_dbconn_select_uint64(db, sql, ids)	do { if (SUCCEED == zbx_topology_db_flush()) \
		(zbx_dbconn_select_uint64)(db, sql, ids); } while (0)
#define zbx_dbconn_execute(db, ...)	(SUCCEED != zbx_topology_db_flush() ? ZBX_DB_FAIL : \
		(zbx_dbconn_execute)(db, __VA_ARGS__))
#define zbx_dbconn_begin(db)		(SUCCEED != zbx_topology_db_flush() ? ZBX_DB_FAIL : (zbx_dbconn_begin)(db))
#define zbx_dbconn_commit(db)		(SUCCEED != zbx_topology_db_flush() ? ZBX_DB_FAIL : (zbx_dbconn_commit)(db))
#define zbx_dbconn_rollback(db)		(zbx_topology_db_discard(), (zbx_dbconn_rollback)(db))

#endif
