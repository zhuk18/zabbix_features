"""The bridge path of a RouterOS port id (server/050 part 1, model 2.190 §6.7.2, D141, corpus F25): zbx_topology_farport_classify_candidates() on fixture rows of the lab database.
A reporter Device (a host node of the host "Zabbix server", PORTS rows of its first item) with Ports bridge (ifType 209), ether1, bridge1 (209), ether6, Gi1/0/2; a Device without Ports.
Cases: `bridge/ether1` -> ether1; `bridge1/server-trunk/ether6` -> ether6 (port level); `Gi1/0/1` (no Port Gi1 of type 209) -> as before (unmatched); `ether1/ether6` (the first part is a Port of
type 6) -> as before; `bridge/ether9` (no such Port) -> as before: rem_port_desc, then port_unmatched; a Device that is not a reporter -> a pseudo Port (the name of it is the whole path: far_pseudo_name, not changed).
The cases with a path fail on the code before. The fixture rows are removed at the end."""
import json
import os
import subprocess

import pytest

from labsim import db, model
from test_topology_targets_db import Fixture, ROOT

HERE = os.path.dirname(os.path.abspath(__file__))
ROW_BASE = 9100000000500


def build(exe):
    import glob
    import shutil
    from test_topology_targets_db import TOPO
    server = os.path.join(ROOT, 'src/zabbix_server')
    if shutil.which('gcc') is None or not os.path.exists(os.path.join(ROOT, 'Makefile')):
        pytest.skip('the tree is not built')
    out = subprocess.run('make -n -W server.c zabbix_server 2>/dev/null | grep -E "^gcc.* -o zabbix_server" | tail -1', shell=True, cwd=server, capture_output=True, text=True).stdout
    if not out.strip():
        pytest.skip('the tree is not built')
    words = out.split()
    libs = [os.path.join(server, w) for w in words if w.endswith('.a')]
    syslibs = sorted({w for w in words if w.startswith('-l')})
    sources = [s for s in sorted(glob.glob(os.path.join(TOPO, 'topology_*.c'))) if os.path.basename(s) not in ('topology_farport.c', 'topology_manager.c')]
    cmd = ['gcc', '-w', '-I' + os.path.join(ROOT, 'include'), '-I' + os.path.join(ROOT, 'include', 'common'), '-I' + ROOT, '-I' + TOPO, '-I/usr/include/libxml2', '-o', exe,
           os.path.join(HERE, 'c_targets', 'bridge_path_test.c')] + sources
    cmd += ['-Wl,--start-group'] + libs + ['-Wl,--end-group'] + syslibs
    built = subprocess.run(cmd, capture_output=True, text=True)
    assert built.returncode == 0, built.stderr[-4000:]


def test_bridge_path(tmp_path):
    exe = str(tmp_path / 'bridge_path_test')
    build(exe)
    settings = model.load_lab(None).settings
    try:
        conn = db.connect(settings)
    except Exception as e:
        pytest.skip('no lab database: %s' % type(e).__name__)
    conn.autocommit = True
    f = Fixture(conn)
    host = f.sql("SELECT hostid FROM hosts WHERE host = 'Zabbix server'")
    item = f.sql('SELECT itemid FROM items WHERE hostid = %s ORDER BY itemid LIMIT 1', (host[0][0],)) if host else None
    if not host or not item:
        pytest.skip('no host "Zabbix server" with an item')
    hostid, itemid = host[0][0], item[0][0]
    if f.sql("SELECT id FROM topo_nodes WHERE type = 'host' AND host_ref = %s", (hostid,)):
        pytest.skip('the host of the fixture is a node already')
    rows = []
    try:
        host_node = f.node('host', {}, host_ref=hostid)
        reporter = f.node('device', {'sysname': 'bp-reporter', 'last_seen': f.now}, represented_by_node_id=host_node)
        names = [('bridge', '209'), ('ether1', '6'), ('bridge1', '209'), ('ether6', '6'), ('Gi1/0/2', '6')]
        ports = {}
        for index, (name, if_type) in enumerate(names, 1):
            ports[name] = f.node('port', {'name': name, 'if_index': index, 'pseudo': False, 'if_type': 'virtual' if if_type == '209' else 'physical'}, device_id=reporter)
            rowid = ROW_BASE + index
            f.sql("INSERT INTO topo_lld_row (topo_lld_rowid, itemid, raw_key, section, name, row_json, if_index, status, first_seen, last_seen)"
                  " VALUES (%s, %s, %s, 1, %s, %s, %s, 0, %s, %s)", (rowid, itemid, 'bp-%d' % index, name, json.dumps({'if_index': index, 'name': name, 'if_type': if_type}), index, f.now, f.now))
            rows.append(rowid)
        other = f.node('device', {'sysname': 'bp-not-a-reporter', 'last_seen': f.now})
        # 2.192 (D144): a second far reporter in the same run: Ports br2 (209) and ether3, in the map of the run like the first (no PORTS rows are read any more)
        reporter2 = f.node('device', {'sysname': 'bp-reporter-2', 'last_seen': f.now})
        ports2 = {name: f.node('port', {'name': name, 'if_index': i, 'pseudo': False, 'if_type': 'virtual' if name == 'br2' else 'physical'}, device_id=reporter2) for i, name in enumerate(['br2', 'ether3', 'ether1'], 1)}
        bridge_map = {str(reporter): ['bridge', 'bridge1'], str(reporter2): ['br2']}

        def candidate(device, rem_port, desc=None):
            c = {'remote_device_id': device, 'rem_port': rem_port, 'rem_port_type': 'interfaceName', 'source': 'lldp', 'pre_outcome': None}
            if desc:
                c['rem_port_desc'] = desc
            return c

        cases = [candidate(reporter, 'bridge/ether1'), candidate(reporter, 'bridge1/server-trunk/ether6'), candidate(reporter, 'Gi1/0/1'), candidate(reporter, 'ether1/ether6'),
                 candidate(reporter, 'bridge/ether9'), candidate(reporter, 'bridge/ether9', 'ether1'), candidate(other, 'bridge/ether1'),
                 candidate(reporter2, 'br2/ether3'), candidate(reporter2, 'bridge/ether1'), candidate(reporter, 'br2/ether3'), candidate(reporter2, 'br2/ether1')]
        run = subprocess.run([exe, settings.get('db_user', 'zabbix'), settings['db_socket'], json.dumps(cases), json.dumps(bridge_map)], capture_output=True, text=True,
                             env=dict(os.environ, TARGETS_DB_PASSWORD=str(settings.get('db_password', ''))), timeout=120)
        assert run.returncode == 0 and 'classify ok' in run.stdout, run.stdout + run.stderr
        out = json.loads(run.stdout.splitlines()[1])
        assert len(out) == len(cases)

        def far(i):
            return out[i].get('level'), out[i].get('remote_port_id'), out[i].get('far_port_reason')

        assert far(0) == ('port', ports['ether1'], None), 'bridge/ether1 -> ether1'
        assert far(1) == ('port', ports['ether6'], None), 'bridge1/server-trunk/ether6 -> ether6'
        assert far(2) == ('device', None, 'port_unmatched'), 'Gi1/0/1: no Port Gi1 of type 209: as before'
        assert far(3) == ('device', None, 'port_unmatched'), 'ether1/ether6: the first part is a Port of another type: as before'
        assert far(4) == ('device', None, 'port_unmatched'), 'bridge/ether9: the last part names no Port: as before'
        assert far(5) == ('port', ports['ether1'], None), 'bridge/ether9 with rem_port_desc ether1: the description, as before'
        # the pseudo Port is made in the transaction of the run (not committed by this program): its id, and none of the reporter's Ports
        assert far(6)[0] == 'port' and out[6]['remote_port_id'] and out[6]['remote_port_id'] not in ports.values(), 'a Device that is not a reporter: a pseudo Port, not a Port of the reporter'
        # two far reporters in one run: each uses its own Ports of type 209
        assert far(7) == ('port', ports2['ether3'], None), 'reporter 2: br2/ether3 -> its ether3'
        assert far(8) == ('device', None, 'port_unmatched'), 'reporter 2: bridge is no Port of it (the bridge of reporter 1)'
        assert far(9) == ('device', None, 'port_unmatched'), 'reporter 1: br2 is no Port of it'
        assert far(10) == ('port', ports2['ether1'], None), 'reporter 2: br2/ether1 -> its ether1 (not the ether1 of reporter 1)'
    finally:
        for rowid in rows:
            f.sql('DELETE FROM topo_lld_row WHERE topo_lld_rowid = %s', (rowid,))
        f.close()
