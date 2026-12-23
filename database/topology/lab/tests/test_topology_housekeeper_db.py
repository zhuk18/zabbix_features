"""The housekeeping of topology data (server/056 part 3, model 2.197 8.10, D152): zbx_topology_housekeeping() built from the tree and run against the lab database `zabbix`.
The clock of the cycle is a fake `now` far in the past (1.5e9), so no real row of the stand is old enough to be touched: only the fixture rows, which carry their own old times.
Rows are removed by their ids; the run lock and the fence are put back. Needs a built tree, the database, a free host with an item and (for observations) free topo_lld_row rows."""
import json
import os
import subprocess

import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import topology_json as tj      # the SQL conditions on JSON attrs (model §18)
from labsim import db, model
import topo_ids
from test_topology_targets_db import Fixture, build

NOW = 1500000000
DAY = 86400
P = 31 * DAY
HOST_ITEM_ROW = 9056000000          # topo_lld_rowid of the fixture snapshot row


def run(exe, settings, period=P, batch=0, now=NOW, **env):
    e = dict(os.environ, TARGETS_DB_PASSWORD=str(settings.get('db_password', '')), HK_NOW=str(now), HK_PERIOD=str(period), HK_BATCH=str(batch))
    e.update({k: str(v) for k, v in env.items()})
    r = subprocess.run([exe, settings.get('db_user', 'zabbix'), settings['db_socket']], capture_output=True, text=True, env=e, timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    return {k: int(v) for k, v in (line.split('=') for line in r.stdout.split())}


class Hk(Fixture):
    def __init__(self, conn):
        super().__init__(conn)
        self.edges, self.snapshots, self.rows, self.audit = [], [], [], []

    def old(self, nodeid, last_seen=None, updated=None):
        sets, args = ['created_at=1'], []
        if updated is not None:
            sets.append('updated_at=%s')
            args.append(updated)
        self.sql('UPDATE topo_nodes SET %s WHERE id=%%s' % ','.join(sets), args + [nodeid])
        return nodeid

    def dev(self, name, last_seen, keys=(), kind='chassis', **more):
        nodeid = self.node('device', dict({'sysname': name, 'last_seen': last_seen}, **more.pop('attrs', {})), **more)
        for key in keys:
            self.sql("INSERT INTO topo_identity_keys (device_id, key_, kind, replaced) VALUES (%s, %s, %s, 0)", (nodeid, key, kind))
        return self.old(nodeid)

    def port(self, device, name, if_index=0, updated=1):
        nodeid = self.node('port', {'name': name, 'if_index': if_index}, device_id=device)
        return self.old(nodeid, updated=updated)

    def edge(self, a, b, **attrs):
        i = topo_ids.reserve(self.sql, 'topo_edges')
        self.sql("INSERT INTO topo_edges (id, type, src_id, dst_id, attrs, created_at) VALUES (%s, 'link', %s, %s, %s, 1)", (i, a, b, json.dumps(attrs)))
        self.edges.append(i)
        return i

    def decision(self, kind, a, b=None, keys_b=None):
        decisionid = topo_ids.reserve(self.sql, 'topo_decision')
        self.sql("INSERT INTO topo_decision (decisionid, kind, key_a, key_b, keys_b, created_at) VALUES (%s, %s, %s, %s, %s, 1)", (decisionid, kind, a, b, keys_b))
        self.decisions.append(decisionid)

    def observe(self, port, tag):
        rowid, itemid = self.spare.pop()
        observationid = topo_ids.reserve(self.sql, 'topo_observations')
        self.sql("INSERT INTO topo_observations (id, itemid, row_id, local_port_id, local_port_ref, remote_key, remote_attrs, outcome, first_seen, last_seen)"
                 " VALUES (%s, %s, %s, %s, 'num:1', %s, '{}', 'applied', 1, 1)", (observationid, itemid, rowid, port, tag))
        self.observations.append(observationid)

    def exists(self, table, ids):
        if not ids:
            return set()
        return {r[0] for r in self.sql('SELECT id FROM %s WHERE id IN (%s)' % (table, ','.join(str(i) for i in ids)))}

    def close(self):
        self.sql("DELETE FROM auditlog WHERE resourcetype = 62 AND clock = %s", (NOW,))
        for rowid in self.rows:
            self.sql('DELETE FROM topo_lld_row WHERE topo_lld_rowid = %s', (rowid,))
        for itemid in self.snapshots:
            self.sql('DELETE FROM topo_lld_snapshot WHERE itemid = %s', (itemid,))
        for i in self.edges:
            self.sql('DELETE FROM topo_edges WHERE id = %s', (i,))
        super().close()


def test_housekeeping(tmp_path):
    exe = str(tmp_path / 'housekeeper_db_test')
    build(exe, 'housekeeper_db_test.c', ('topology_housekeeper.c',))
    settings = model.load_lab(None).settings
    try:
        conn = db.connect(settings)
    except Exception as e:
        pytest.skip('no lab database: %s' % type(e).__name__)
    conn.autocommit = True
    f = Hk(conn)
    if len(f.spare) < 8 or not f.sql("SELECT 1 FROM information_schema.tables WHERE table_name = 'topo_run_mark'"):
        pytest.skip('no stand in the database')
    host = f.sql("SELECT h.hostid, (SELECT i.itemid FROM items i WHERE i.hostid = h.hostid AND i.itemid NOT IN (SELECT itemid FROM topo_lld_snapshot) LIMIT 1) FROM hosts h"
                 " WHERE h.status IN (0, 1) AND h.flags = 0 AND h.hostid NOT IN (SELECT host_ref FROM topo_nodes WHERE host_ref IS NOT NULL)"
                 " AND EXISTS (SELECT 1 FROM items i WHERE i.hostid = h.hostid AND i.itemid NOT IN (SELECT itemid FROM topo_lld_snapshot)) LIMIT 1")
    if not host:
        pytest.skip('no free host with an item')
    hostid, itemid = host[0]
    fresh = f.sql("SELECT value_str FROM settings WHERE name = 'topology_link_stale_period'")
    assert not fresh or fresh[0][0] == '7d', 'the test assumes the default "Link is stale after"'
    saved_run = f.sql('SELECT owner, heartbeat FROM topo_run WHERE id = 1')[0]
    saved_mark = f.sql('SELECT owner FROM topo_run_mark WHERE id = 1')[0][0]
    out, keep = NOW - P - 100, NOW - P + 100       # last seen: outside / inside the period
    mac = 'chassis:mac:a2:56:00:00:00:%02x'
    try:
        host_node = f.node('host', {}, host_ref=hostid)
        f.old(host_node)
        # ---- rule 1
        rep_dev = f.dev('d056-reporter', out, [mac % 20], represented_by_node_id=host_node)      # old, with a host: stays; the reporter of rule 3
        gone = f.dev('d056-old', out, [mac % 1])
        gone_port = f.port(gone, 'g1')
        f.observe(gone_port, 'd056-1')
        hosted_gone = f.dev('d056-gone-peer', NOW)
        hp = f.port(hosted_gone, 'peer')
        link_to_gone = f.edge(gone_port, hp, discovered_via='lldp')
        inside = f.dev('d056-inside', keep, [mac % 2])
        merged_a = f.dev('d056-merge-a', out, [mac % 4])
        merged_b = f.dev('d056-merge-b', out, [mac % 5])
        f.decision('merge', mac % 4, mac % 5)
        notsame = f.dev('d056-notsame', out, [mac % 6])
        f.decision('not_same', mac % 7, mac % 6)
        accept = f.dev('d056-accept', out, [mac % 8])
        f.decision('accept_chassis', mac % 8)
        in_keys_b = f.dev('d056-keys-b', out, [mac % 9])
        f.decision('merge', mac % 10, None, json.dumps([mac % 9, mac % 11]))
        manual_dev = f.dev('d056-manual', out, ['manual:d056'], kind='manual')
        manual_link_dev = f.dev('d056-manual-link', out, [mac % 12])
        mp = f.port(manual_link_dev, 'm1')
        f.edge(mp, hp, discovered_via='manual')
        acked = f.dev('d056-acked', out, [mac % 13])
        ack_edge_a = f.dev('d056-ack-a', NOW)
        ack_edge_p = f.port(ack_edge_a, 'a1')
        acked_p = f.port(acked, 'ak')      # a port, so a link may have it as its end; the acknowledgement names the Device
        f.edge(ack_edge_p, hp, discovered_via='manual', shadow_ack=[{'device_id': acked}])
        nohost = f.dev('d056-no-host', out, [mac % 14])
        f.decision('no_host', mac % 14)
        # a decision with a `port:` key keeps the Device without a key that it finds (name and reporter port) and no other
        kp = f.port(rep_dev, 'd242-Gi0/1', if_index=71, updated=NOW)
        kq = f.port(rep_dev, 'd242-Gi0/2', if_index=72, updated=NOW)
        kept_by_port = f.dev('d242-phone', out, attrs={'scope_ports': [kp]})
        other_port = f.dev('d242-phone', out, attrs={'scope_ports': [kq]})
        other_name = f.dev('d242-camera', out, attrs={'scope_ports': [kp]})
        f.decision('not_same', 'port:%d:d242-gi0/1:d242-phone' % hostid, mac % 30)
        f.decision('not_same', 'port:%d:d242-gi0/9:d242-phone' % hostid, mac % 30)      # finds no Device
        # ---- rule 2
        pa, pb, pc, pd, pe = (f.port(inside, 'l%d' % i) for i in range(5))
        peer = f.port(inside, 'peer')
        l_old = f.edge(pa, peer, discovered_via='lldp', superseded_at=NOW - P - 10)
        l_new = f.edge(pb, peer, discovered_via='lldp', superseded_at=NOW - P + 10)
        l_manual = f.edge(pc, peer, discovered_via='manual', superseded_at=NOW - P - 10)
        l_live = f.edge(pd, peer, discovered_via='lldp')
        # ---- rule 3: the reporter is the Device of host_node
        rep = rep_dev
        gone_p = f.port(rep, 'orphan', if_index=99, updated=NOW - P - 10)
        in_snap = f.port(rep, 'present', if_index=1, updated=NOW - P - 10)
        recent = f.port(rep, 'recent', if_index=98, updated=NOW - P + 10)
        linked = f.port(rep, 'linked', if_index=97, updated=NOW - P - 10)
        f.edge(linked, peer, discovered_via='lldp')
        stale_snap_clock = NOW - 30 * DAY
        f.sql("INSERT INTO topo_lld_snapshot (itemid, hostid, clock) VALUES (%s, %s, %s)", (itemid, hostid, stale_snap_clock))
        f.snapshots.append(itemid)
        f.sql("INSERT INTO topo_lld_row (topo_lld_rowid, itemid, section, raw_key, if_index, row_json) VALUES (%s, %s, 1, 'd056', 1, '{}')", (HOST_ITEM_ROW, itemid))
        f.rows.append(HOST_ITEM_ROW)

        # the period of a day or none, the lock held, the fence lost: nothing is deleted
        before = f.sql('SELECT COUNT(*) FROM topo_nodes')[0][0], f.sql('SELECT COUNT(*) FROM topo_edges')[0][0]
        assert run(exe, settings, period=0)['devices'] == 0
        f.sql("UPDATE topo_run SET owner = 'a-run-holds-it' WHERE id = 1")
        got = run(exe, settings)
        assert got['skipped'] == 1 and got['devices'] == 0
        f.sql("UPDATE topo_run SET owner = '' WHERE id = 1")
        got = run(exe, settings, HK_BREAK_FENCE=1)
        assert got['fence_lost'] == 1 and got['devices'] == 0 and got['links'] == 0
        assert (f.sql('SELECT COUNT(*) FROM topo_nodes')[0][0], f.sql('SELECT COUNT(*) FROM topo_edges')[0][0]) == before
        assert f.sql('SELECT owner FROM topo_run WHERE id = 1')[0][0] == '', 'the lock is given back after a lost fence'

        # a select that fails is not "nothing to delete": the cycle stops at it, deletes nothing and gives back the lock
        before = f.sql('SELECT COUNT(*) FROM topo_nodes')[0][0], f.sql('SELECT COUNT(*) FROM topo_edges')[0][0]
        got = run(exe, settings, HK_FAIL_SELECT=1)
        assert got['failed'] == 1 and got['batches'] == 1 and got['devices'] == 0 and got['links'] == 0, got
        assert (f.sql('SELECT COUNT(*) FROM topo_nodes')[0][0], f.sql('SELECT COUNT(*) FROM topo_edges')[0][0]) == before
        assert f.sql('SELECT owner FROM topo_run WHERE id = 1')[0][0] == ''

        # first cycle: the PORTS snapshot is older than the freshness threshold, so rule 3 deletes nothing
        got = run(exe, settings)
        assert got['skipped'] == 0 and got['fence_lost'] == 0
        assert got['failed'] == 0 and got['devices'] == 4 and got['links_superseded'] == 1 and got['ports_orphan'] == 0, got
        assert f.exists('topo_nodes', [gone, nohost, other_port, other_name]) == set()
        assert f.exists('topo_nodes', [kept_by_port]) == {kept_by_port}
        assert f.exists('topo_nodes', [gone_port]) == set()                  # the Port of a deleted Device goes by the foreign key
        assert f.exists('topo_edges', [link_to_gone, l_old]) == set()
        assert got['ports'] == 1 and got['links'] == 2 and got['observations'] == 1, got
        assert f.sql('SELECT COUNT(*) FROM topo_observations WHERE remote_key = %s', ('d056-1',))[0][0] == 0
        stays = [inside, merged_a, merged_b, notsame, accept, in_keys_b, manual_dev, manual_link_dev, acked, rep, hosted_gone, ack_edge_a, gone_p, in_snap, recent, linked]
        assert f.exists('topo_nodes', stays) == set(stays)
        assert f.exists('topo_edges', [l_new, l_manual, l_live]) == {l_new, l_manual, l_live}
        assert f.sql("SELECT COUNT(*) FROM topo_edges WHERE " + tj.text('attrs', '$.discovered_via') + " = 'manual' AND id IN (%s)" % ','.join(str(i) for i in f.edges))[0][0] == 3
        assert f.sql("SELECT COUNT(*) FROM topo_decision WHERE kind = 'no_host' AND key_a = %s", (mac % 14,))[0][0] == 1      # the record of a deleted Device stays
        audit = f.sql("SELECT details, username FROM auditlog WHERE resourcetype = 62 AND clock = %s", (NOW,))
        assert len(audit) == 1 and audit[0][1] == 'Zabbix server'
        d = json.loads(audit[0][0])
        assert d['topologyrun.devices_deleted'] == ['add', '4'] and d['topologyrun.links_superseded_deleted'] == ['add', '1']

        # second cycle: a usable snapshot (fresh) that lists if_index 1: only the Port that is neither in it, linked, nor recent goes
        f.sql('UPDATE topo_lld_snapshot SET clock = %s WHERE itemid = %s', (NOW, itemid))
        got = run(exe, settings)
        assert got['ports_orphan'] == 1 and got['ports'] == 1 and got['devices'] == 0 and got['links'] == 0, got
        assert f.exists('topo_nodes', [gone_p]) == set()
        assert f.exists('topo_nodes', [in_snap, recent, linked, rep]) == {in_snap, recent, linked, rep}

        # third cycle: nothing to delete, and no audit record for it
        f.sql("DELETE FROM auditlog WHERE resourcetype = 62 AND clock = %s", (NOW,))
        got = run(exe, settings)
        assert sum(got[k] for k in ('devices', 'ports', 'links', 'observations')) == 0
        assert f.sql("SELECT COUNT(*) FROM auditlog WHERE resourcetype = 62 AND clock = %s", (NOW,))[0][0] == 0

        # max(P, freshness threshold): with P of one day a Device seen 3 days ago stays (the threshold is 7), one seen 8 days ago goes
        d3 = f.dev('d056-3d', NOW - 3 * DAY)
        d8 = f.dev('d056-8d', NOW - 8 * DAY)
        got = run(exe, settings, period=DAY)
        assert got['devices'] == 1 and f.exists('topo_nodes', [d3]) == {d3} and f.exists('topo_nodes', [d8]) == set()

        # D180: the record is a system action, none while "Log system actions" or the audit log is off; the cycle deletes as before
        for name in ('auditlog_mode', 'auditlog_enabled'):
            saved = f.sql('SELECT value_int FROM settings WHERE name = %s', (name,))[0][0]
            quiet = f.dev('d058-' + name, out)
            f.sql("DELETE FROM auditlog WHERE resourcetype = 62 AND clock = %s", (NOW,))
            try:
                f.sql('UPDATE settings SET value_int = 0 WHERE name = %s', (name,))
                got = run(exe, settings)
            finally:
                f.sql('UPDATE settings SET value_int = %s WHERE name = %s', (saved, name))
            assert got['devices'] == 1 and f.exists('topo_nodes', [quiet]) == set()
            assert f.sql("SELECT COUNT(*) FROM auditlog WHERE resourcetype = 62 AND clock = %s", (NOW,))[0][0] == 0, name

        # the batch: three eligible Devices, a batch of 1 still takes them all in the cycle (one batch after another)
        extra = [f.dev('d056-b%d' % i, out) for i in range(3)]
        got = run(exe, settings, batch=1)
        assert got['devices'] == 3 and f.exists('topo_nodes', extra) == set()
    finally:
        f.sql('UPDATE topo_run SET owner = %s, heartbeat = %s WHERE id = 1', saved_run)
        f.sql('UPDATE topo_run_mark SET owner = %s WHERE id = 1', (saved_mark,))
        f.close()
