"""same_address in the scope of each address (server/043 part 2, model 2.187, D138): close_duplicates() of topology_close.c on fixture rows of the lab database.
Cases: (a) a Device with a MAC chassis and mgmt_ip A in `server`, and a Device without a chassis seen at A by a reporter in `server`: marked both ways; (b) the same with the address
of the first in another scope (a reporter behind a proxy): not marked; (c) two Devices with MAC chassis and one address: not marked; (d) a mgmt_ip without mgmt_ip_scope: not marked;
(e) a Device without a chassis with scope_ports and mgmt_ip in `server`, and another without a chassis at the same address: marked. server/054 (model 2.194, D149): (f) a Device with the scope and no
mgmt_ip (missing, null, empty) loses the scope in the run; (g) a Device with an address keeps its scope, and (a) to (e) are unchanged. The fixture rows are removed at the end."""
import glob
import json
import os
import shutil
import subprocess
import time

import pytest

from labsim import db, model
import topo_ids
from test_topology_targets_db import Fixture, ROOT, TOPO

HERE = os.path.dirname(os.path.abspath(__file__))


def build(exe):
    # the libraries of the link line of zabbix_server (a group of every library of the tree pulls in the agent's)
    server = os.path.join(ROOT, 'src/zabbix_server')
    if shutil.which('gcc') is None or not os.path.exists(os.path.join(ROOT, 'Makefile')):
        pytest.skip('the tree is not built')
    out = subprocess.run('make -n -W server.c zabbix_server 2>/dev/null | grep -E "^gcc.* -o zabbix_server" | tail -1', shell=True, cwd=server, capture_output=True, text=True).stdout
    if not out.strip():
        pytest.skip('the tree is not built')
    words = out.split()
    libs = [os.path.join(server, w) for w in words if w.endswith('.a')]
    syslibs = sorted({w for w in words if w.startswith('-l')})
    sources = [s for s in sorted(glob.glob(os.path.join(TOPO, 'topology_*.c'))) if os.path.basename(s) not in ('topology_close.c', 'topology_manager.c')]
    cmd = ['gcc', '-w', '-I' + os.path.join(ROOT, 'include'), '-I' + os.path.join(ROOT, 'include', 'common'), '-I' + ROOT, '-I' + TOPO, '-I/usr/include/libxml2', '-o', exe,
           os.path.join(HERE, 'c_targets', 'same_address_test.c')] + sources
    cmd += ['-Wl,--start-group'] + libs + ['-Wl,--end-group'] + syslibs
    built = subprocess.run(cmd, capture_output=True, text=True)
    assert built.returncode == 0, built.stderr[-4000:]


def test_same_address(tmp_path):
    exe = str(tmp_path / 'same_address_test')
    build(exe)
    settings = model.load_lab(None).settings
    try:
        conn = db.connect(settings)
    except Exception as e:
        pytest.skip('no lab database: %s' % type(e).__name__)
    conn.autocommit = True
    f = Fixture(conn)
    if len(f.spare) < 8:
        pytest.skip('no stand in the database (no free topo_lld_row rows)')
    now = f.now

    def device(attrs, mac=None):
        nodeid = f.node('device', dict({'last_seen': now, 'vendor': 'unknown'}, **attrs))
        if mac:
            f.sql("INSERT INTO topo_identity_keys (device_id, key_, kind, replaced) VALUES (%s, %s, 'chassis', 0)", (nodeid, 'chassis:mac:' + mac))
        return nodeid

    def seen_at(nodeid, address):
        rowid, itemid = f.spare.pop()
        observationid = topo_ids.reserve(f.sql, 'topo_observations')
        f.sql("INSERT INTO topo_observations (id, itemid, row_id, local_port_ref, remote_key, remote_attrs, outcome, device_id, first_seen, last_seen)"
                                    " VALUES (%s, %s, %s, 'num:1', %s, %s, 'applied', %s, %s, %s)", (observationid, itemid, rowid, 'sa-%d' % nodeid, json.dumps({'rem_mgmt_ip': address}), nodeid, now, now))
        f.observations.append(observationid)

    try:
        a_x = device({'sysname': 'sa-a-x', 'mgmt_ip': '10.243.0.1', 'mgmt_ip_scope': 'server'}, 'a2:43:00:00:00:01')
        a_y = device({'sysname': 'sa-a-y'})
        seen_at(a_y, '10.243.0.1')
        b_x = device({'sysname': 'sa-b-x', 'mgmt_ip': '10.243.0.2', 'mgmt_ip_scope': 'proxy:77'}, 'a2:43:00:00:00:02')
        b_y = device({'sysname': 'sa-b-y'})
        seen_at(b_y, '10.243.0.2')
        c_1 = device({'sysname': 'sa-c-1', 'mgmt_ip': '10.243.0.3', 'mgmt_ip_scope': 'server'}, 'a2:43:00:00:00:03')
        c_2 = device({'sysname': 'sa-c-2', 'mgmt_ip': '10.243.0.3', 'mgmt_ip_scope': 'server'}, 'a2:43:00:00:00:04')
        d_x = device({'sysname': 'sa-d-x', 'mgmt_ip': '10.243.0.5'}, 'a2:43:00:00:00:05')
        d_y = device({'sysname': 'sa-d-y'})
        seen_at(d_y, '10.243.0.5')
        e_z = device({'sysname': 'sa-e-z', 'mgmt_ip': '10.243.0.6', 'mgmt_ip_scope': 'server', 'scope_ports': [1]})
        e_w = device({'sysname': 'sa-e-w'})
        seen_at(e_w, '10.243.0.6')

        f_missing = device({'sysname': 'sa-f-missing', 'mgmt_ip_scope': 'server'})
        f_null = device({'sysname': 'sa-f-null', 'mgmt_ip': None, 'mgmt_ip_scope': 'server'})
        f_empty = device({'sysname': 'sa-f-empty', 'mgmt_ip': '', 'mgmt_ip_scope': 'proxy:77'})
        run = subprocess.run([exe, settings.get('db_user', 'zabbix'), settings['db_socket']], capture_output=True, text=True,
                             env=dict(os.environ, TARGETS_DB_PASSWORD=str(settings.get('db_password', ''))), timeout=120)
        assert run.returncode == 0 and 'close_duplicates ok' in run.stdout, run.stdout + run.stderr

        def candidates(nodeid):
            attrs = json.loads(f.sql('SELECT attrs FROM topo_nodes WHERE id = %s', (nodeid,))[0][0])
            return {(c['device_id'], c['reason']) for c in attrs.get('duplicate_candidates', []) if c['reason'] == 'same_address'}

        assert (a_y, 'same_address') in candidates(a_x) and (a_x, 'same_address') in candidates(a_y), 'a: marked both ways'
        assert not candidates(b_x) and not candidates(b_y), 'b: another scope, not marked'
        assert not candidates(c_1) and not candidates(c_2), 'c: two MAC chassis, not marked'
        assert not candidates(d_x) and not candidates(d_y), 'd: no mgmt_ip_scope, not compared'
        def attrs_of(nodeid):
            return json.loads(f.sql('SELECT attrs FROM topo_nodes WHERE id = %s', (nodeid,))[0][0])

        for nodeid in (f_missing, f_null, f_empty):
            assert 'mgmt_ip_scope' not in attrs_of(nodeid), 'f: the scope without an address is removed'
        assert attrs_of(f_empty).get('sysname') == 'sa-f-empty' and attrs_of(f_missing).get('last_seen') == now, 'f: nothing else of the Device changes'
        assert attrs_of(a_x).get('mgmt_ip_scope') == 'server' and attrs_of(b_x).get('mgmt_ip_scope') == 'proxy:77' and attrs_of(e_z).get('mgmt_ip_scope') == 'server', 'g: a Device with an address keeps its scope'
        assert (e_w, 'same_address') in candidates(e_z) and (e_z, 'same_address') in candidates(e_w), 'e: no chassis, marked'
    finally:
        f.close()
