"""The rows that a test of a topology read makes in the lab database `zabbix`, removed by their ids; it needs a stand (R1 up), as an observation borrows a `topo_lld_row` row."""
import json
import os
import time

import topo_ids

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', '..'))
TOPO = os.path.join(ROOT, 'src/zabbix_server/topology')


class Fixture:
    def __init__(self, conn):
        self.conn, self.nodes, self.observations, self.decisions = conn, [], [], []
        self.now = int(time.time())
        self.spare = self.sql('SELECT topo_lld_rowid, itemid FROM topo_lld_row WHERE topo_lld_rowid NOT IN (SELECT row_id FROM topo_link_state) ORDER BY topo_lld_rowid LIMIT 20')

    def sql(self, text, args=()):
        cur = self.conn.cursor()
        cur.execute(text, args)
        return cur.fetchall() if cur.with_rows else cur.lastrowid

    def node(self, kind, attrs, **columns):
        names = ['id', 'type', 'attrs'] + list(columns)
        nodeid = topo_ids.reserve(self.sql, 'topo_nodes')
        self.sql('INSERT INTO topo_nodes (%s) VALUES (%s)' % (', '.join(names), ', '.join(['%s'] * len(names))), [nodeid, kind, json.dumps(attrs)] + list(columns.values()))
        self.nodes.append(nodeid)
        return nodeid

    def device(self, octet, sysname, keys=(), **more):
        """A current Device with the management address 10.215.0.<octet> that reported the capability bridge; keys: (key, replaced)."""
        columns = {k: v for k, v in more.items() if k == 'represented_by_node_id'}
        nodeid = self.node('device', dict({'sysname': sysname, 'mgmt_ip': '10.215.0.%d' % octet, 'last_seen': self.now}, **more.get('attrs', {})), **columns)
        for key, replaced in keys:
            self.sql("INSERT INTO topo_identity_keys (device_id, key_, kind, replaced) VALUES (%s, %s, 'chassis', %s)", (nodeid, key, replaced))
        cap = more.get('cap', 'bridge')
        rowid = self.spare.pop()[0]
        self.sql("INSERT INTO topo_link_state (row_id, local_port_ref, remote_key, remote_attrs, outcome, device_id, first_seen, last_seen)"
                                          " VALUES (%s, 'num:1', %s, %s, %s, %s, %s, %s)",
                 (rowid, 'd115-%d' % octet, json.dumps({'rem_sys_cap': cap}), more.get('outcome', 'applied'), nodeid, self.now, self.now))
        self.observations.append(rowid)
        return nodeid

    def close(self):
        for table, column, ids in (('topo_decision', 'decisionid', self.decisions), ('topo_link_state', 'row_id', self.observations), ('topo_nodes', 'id', self.nodes[::-1])):
            for i in ids:
                self.sql('DELETE FROM %s WHERE %s = %%s' % (table, column), (i,))
