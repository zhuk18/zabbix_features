"""The read of the targets of a topology-mode discovery rule against a database fixture (server/029 D115, D114 item 7): zbx_topology_targets_read() built from the tree and run
against the lab database `zabbix`. The fixture rows are its own (subnet 10.215.0.0/24) and are removed by their ids. It needs a built tree, the database, and a stand in it: an
observation needs an `topo_lld_row` row, and it borrows rows that have none (R1 up). Skipped without them."""
import glob
import json
import os
import shutil
import subprocess
import time

import pytest

from labsim import db, model
import topo_ids

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..', '..', '..'))
TOPO = os.path.join(ROOT, 'src/zabbix_server/topology')
SOURCES = ['topology_targets_read.c', 'topology_targets_filter.c', 'topology_jv.c', 'topology_address.c', 'topology_normalize.c']
def build(exe, test_c='targets_db_test.c', extra=()):
    # every static library of the tree in one group (which of them the sources need differs between builds) and the database library of the build's own Makefile (MySQL or MariaDB)
    libs = sorted(glob.glob(os.path.join(ROOT, 'src/libs/*/lib*.a')))
    # the age of a snapshot that the targets read asks for (model 8.7) is in the run modules: the rest of them from the built library of the manager
    libs += sorted(glob.glob(os.path.join(TOPO, 'libzbx_topology.a')))
    makefile = os.path.join(ROOT, 'Makefile')
    if shutil.which('gcc') is None or not libs or not os.path.exists(makefile):
        pytest.skip('the tree is not built')
    with open(makefile) as f:
        settings = dict(line.rstrip('\n').split(' = ', 1) for line in f if ' = ' in line)
    cmd = ['gcc', '-Wall', '-I' + os.path.join(ROOT, 'include'), '-I' + os.path.join(ROOT, 'include', 'common'), '-I' + ROOT, '-I' + TOPO, '-I/usr/include/libxml2', '-o', exe,
           os.path.join(HERE, 'c_targets', test_c)] + [os.path.join(TOPO, s) for s in list(SOURCES) + list(extra)]
    cmd += ['-Wl,--start-group'] + libs + ['-Wl,--end-group'] + settings.get('SERVER_LDFLAGS', '').split() + settings.get('DB_LIBS', '-lmysqlclient').split()
    cmd += ['-lz', '-lssl', '-lcrypto', '-lresolv', '-lm', '-lpcre2-8', '-levent', '-levent_pthreads', '-lpthread']
    built = subprocess.run(cmd, capture_output=True, text=True)
    assert built.returncode == 0, built.stderr[-4000:]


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

    def no_host(self, key):
        decisionid = topo_ids.reserve(self.sql, 'topo_decision')
        self.sql("INSERT INTO topo_decision (decisionid, kind, key_a, created_at) VALUES (%s, 'no_host', %s, %s)", (decisionid, key, self.now))
        self.decisions.append(decisionid)

    def close(self):
        for table, column, ids in (('topo_decision', 'decisionid', self.decisions), ('topo_link_state', 'row_id', self.observations), ('topo_nodes', 'id', self.nodes[::-1])):
            for i in ids:
                self.sql('DELETE FROM %s WHERE %s = %%s' % (table, column), (i,))


def test_targets_read(tmp_path):
    exe = str(tmp_path / 'targets_db_test')
    build(exe)
    settings = model.load_lab(None).settings
    try:
        conn = db.connect(settings)
    except Exception as e:      # no database on this machine
        pytest.skip('no lab database: %s' % type(e).__name__)
    conn.autocommit = True
    f = Fixture(conn)
    if len(f.spare) < 9:
        pytest.skip('no stand in the database (no free topo_lld_row rows)')
    try:
        hostid = f.sql("SELECT hostid FROM hosts WHERE status IN (0, 1) AND hostid NOT IN (SELECT host_ref FROM topo_nodes WHERE host_ref IS NOT NULL) ORDER BY hostid LIMIT 1")[0][0]
        host_node = f.node('host', {}, host_ref=hostid)
        mac = 'chassis:mac:a2:d1:15:00:00:%02x'
        f.device(1, 'd115-plain', [(mac % 1, 0)])
        hosted = f.device(2, 'd115-hosted', [(mac % 2, 0)], represented_by_node_id=host_node)
        f.device(3, 'd115-deleted', [(mac % 3, 0)])
        f.no_host(mac % 3)
        f.no_host(mac % 99)      # finds no Device
        f.device(4, 'd115-replaced', [(mac % 4, 0), (mac % 5, 1)])
        f.no_host(mac % 5)      # a replaced key finds nothing
        port = f.node('port', {'name': 'p1'}, device_id=hosted)
        f.device(5, 'e5', attrs={'scope_ports': [port]})      # no identity key: the record names the reporter port
        f.no_host('port:%d:p1:e5' % hostid)
        f.device(6, 'd115-twin-a', [(mac % 6, 0)])
        f.device(7, 'd115-twin-b', [(mac % 6, 0)])
        f.no_host(mac % 6)      # finds two Devices: nothing
        env = dict(os.environ, TARGETS_DB_PASSWORD=str(settings.get('db_password', '')))
        run = subprocess.run([exe, settings.get('db_user', 'zabbix'), settings['db_socket'], '10.215.0.0/24'], capture_output=True, text=True, env=env, timeout=60)
        assert run.returncode == 0, run.stderr[-2000:]
        got = sorted(run.stdout.split())
        assert got == ['10.215.0.%d' % i for i in (1, 4, 6, 7)]
    finally:
        f.close()


def test_crawl_target_table(tmp_path):
    """server/055 part 1 (model 2.195 6.12): topo_crawl_target after a run holds one row for every Device with the reason of the table; the rows with reason `target` are exactly the
    targets that the discoverer reads, and a second run replaces the rows of the rule (not a history)."""
    exe = str(tmp_path / 'targets_db_test')
    build(exe)
    settings = model.load_lab(None).settings
    try:
        conn = db.connect(settings)
    except Exception as e:
        pytest.skip('no lab database: %s' % type(e).__name__)
    conn.autocommit = True
    f = Fixture(conn)
    if len(f.spare) < 14:
        pytest.skip('no stand in the database (no free topo_lld_row rows)')
    druleid = 9055001
    f.sql("DELETE FROM drules WHERE druleid = %s", (druleid,))
    f.sql("INSERT INTO drules (druleid, name, iprange, status, target_type) VALUES (%s, 'd055-crawl-target', '10.215.0.0/24', 1, 1)", (druleid,))
    ifaceid = 9055001
    try:
        hostid = f.sql("SELECT hostid FROM hosts WHERE status IN (0, 1) AND hostid NOT IN (SELECT host_ref FROM topo_nodes WHERE host_ref IS NOT NULL) ORDER BY hostid LIMIT 1")[0][0]
        host_node = f.node('host', {}, host_ref=hostid)
        mac = 'chassis:mac:a2:d1:15:00:01:%02x'
        want = {}
        want[f.device(1, 'd055-plain', [(mac % 1, 0)])] = ('target', '10.215.0.1')
        want[f.device(2, 'd055-hosted', [(mac % 2, 0)], represented_by_node_id=host_node)] = ('has_host', '10.215.0.2')
        want[f.device(3, 'd055-deleted', [(mac % 3, 0)])] = ('no_host', '10.215.0.3')
        f.no_host(mac % 3)
        want[f.device(4, 'd055-dup', [(mac % 4, 0)], attrs={'duplicate_candidates': [1]})] = ('duplicate', '10.215.0.4')
        want[f.device(5, 'd055-noaddr', [(mac % 5, 0)], attrs={'mgmt_ip': ''})] = ('no_address', None)
        want[f.device(6, 'd055-linklocal', [(mac % 6, 0)], attrs={'mgmt_ip': '169.254.3.3'})] = ('not_routable', None)
        want[f.device(7, 'd055-outside', [(mac % 7, 0)], attrs={'mgmt_ip': '10.216.0.7'})] = ('outside', '10.216.0.7')
        f.sql("INSERT INTO interface (interfaceid, hostid, main, type, useip, ip) VALUES (%s, %s, 0, 1, 1, '10.215.0.8')", (ifaceid, hostid))
        want[f.device(8, 'd055-inuse', [(mac % 8, 0)])] = ('in_use', '10.215.0.8')
        want[f.device(9, 'd055-stale', [(mac % 9, 0)], outcome='old_snapshot')] = ('other', '10.215.0.9')      # no current row names it (model 8.7)
        want[f.device(10, 'd055-nocap', [(mac % 10, 0)], cap='station')] = ('other', '10.215.0.10')
        want[f.device(11, 'd055-twin', [(mac % 11, 0)], attrs={'mgmt_ip': '10.215.0.1'})] = ('other', '10.215.0.1')      # the address is taken by the Device before it
        env = dict(os.environ, TARGETS_DB_PASSWORD=str(settings.get('db_password', '')), TARGETS_RECORD_DRULE=str(druleid))
        args = [exe, settings.get('db_user', 'zabbix'), settings['db_socket'], '10.215.0.0/24']
        for attempt in range(2):
            run = subprocess.run(args, capture_output=True, text=True, env=env, timeout=60)
            assert run.returncode == 0, run.stderr[-2000:]
            rows = f.sql('SELECT deviceid, reason, address FROM topo_crawl_target WHERE druleid = %s', (druleid,))
            got = {r[0]: (r[1], r[2]) for r in rows if r[0] in want}
            assert got == want
            # the rows with `target` are the targets that the discoverer reads, for every Device of the scope (the stand's own Devices included)
            targets = sorted(r[2] for r in rows if r[1] == 'target')
            assert targets == sorted(run.stdout.split())
            assert len(rows) == f.sql('SELECT COUNT(*) FROM topo_nodes WHERE type = %s', ('device',))[0][0]
            f.sql("UPDATE topo_crawl_target SET reason = 'other' WHERE druleid = %s", (druleid,))      # the next run must replace it
        # the rule is removed: its rows go with it (cascade)
        f.sql('DELETE FROM drules WHERE druleid = %s', (druleid,))
        assert f.sql('SELECT COUNT(*) FROM topo_crawl_target WHERE druleid = %s', (druleid,))[0][0] == 0
    finally:
        f.sql('DELETE FROM interface WHERE interfaceid = %s', (ifaceid,))
        f.sql('DELETE FROM drules WHERE druleid = %s', (druleid,))
        f.close()
