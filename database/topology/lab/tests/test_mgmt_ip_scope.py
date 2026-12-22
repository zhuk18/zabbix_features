"""The scope belongs to the address (server/054, model 2.194, D149): a Device made from a claim has `mgmt_ip_scope` only with a value of `mgmt_ip` (zbx_topology_identify_device() of
topology_identify.c on the lab database). Cases: a neighbor claim with mgmt_ip null / empty / missing and a scope -> a Device without the scope (the code before wrote it); with an address -> the
scope as before. The Devices made are removed at the end. The removal of a stored scope without an address is checked in test_same_address.py."""
import glob
import json
import os
import shutil
import subprocess

import pytest

from labsim import db, model
from test_topology_targets_db import Fixture, ROOT, TOPO

HERE = os.path.dirname(os.path.abspath(__file__))


def build(exe):
    server = os.path.join(ROOT, 'src/zabbix_server')
    if shutil.which('gcc') is None or not os.path.exists(os.path.join(ROOT, 'Makefile')):
        pytest.skip('the tree is not built')
    out = subprocess.run('make -n -W server.c zabbix_server 2>/dev/null | grep -E "^gcc.* -o zabbix_server" | tail -1', shell=True, cwd=server, capture_output=True, text=True).stdout
    if not out.strip():
        pytest.skip('the tree is not built')
    words = out.split()
    libs = [os.path.join(server, w) for w in words if w.endswith('.a')]
    syslibs = sorted({w for w in words if w.startswith('-l')})
    sources = [s for s in sorted(glob.glob(os.path.join(TOPO, 'topology_*.c'))) if os.path.basename(s) not in ('topology_identify.c', 'topology_manager.c')]
    cmd = ['gcc', '-w', '-I' + os.path.join(ROOT, 'include'), '-I' + os.path.join(ROOT, 'include', 'common'), '-I' + ROOT, '-I' + TOPO, '-I/usr/include/libxml2', '-o', exe,
           os.path.join(HERE, 'c_targets', 'mgmt_ip_scope_test.c')] + sources
    cmd += ['-Wl,--start-group'] + libs + ['-Wl,--end-group'] + syslibs
    built = subprocess.run(cmd, capture_output=True, text=True)
    assert built.returncode == 0, built.stderr[-4000:]


def test_scope_with_address(tmp_path):
    exe = str(tmp_path / 'mgmt_ip_scope_test')
    build(exe)
    settings = model.load_lab(None).settings
    try:
        conn = db.connect(settings)
    except Exception as e:
        pytest.skip('no lab database: %s' % type(e).__name__)
    conn.autocommit = True
    f = Fixture(conn)
    made = []

    def make(name, **claim):
        claim = dict({'sysname': name, 'mgmt_ip_scope': 'server', 'chassis_key': 'chassis:mac:a2:54:00:00:00:%02x' % (len(made) + 1), 'chassis_raw': 'a2:54:00:00:00:%02x' % (len(made) + 1),
                      'chassis_id': 'a2:54:00:00:00:%02x' % (len(made) + 1), 'source': 'lldp'}, **claim)
        out = subprocess.run([exe, settings.get('db_user', 'zabbix'), settings['db_socket'], json.dumps(claim)], capture_output=True, text=True,
                             env=dict(os.environ, TARGETS_DB_PASSWORD=str(settings.get('db_password', ''))), timeout=120)
        assert out.returncode == 0 and 'identify ok' in out.stdout, out.stdout + out.stderr
        lines = out.stdout.splitlines()
        device_id = int(lines[0].split()[2])
        assert device_id, out.stdout
        made.append(device_id)
        return json.loads(lines[1])

    try:
        assert 'mgmt_ip_scope' not in make('ms-null', mgmt_ip=None), 'mgmt_ip null: no scope (D149)'
        assert 'mgmt_ip_scope' not in make('ms-empty', mgmt_ip=''), 'mgmt_ip empty: no scope'
        assert 'mgmt_ip_scope' not in make('ms-missing'), 'no mgmt_ip in the claim: no scope'
        with_address = make('ms-address', mgmt_ip='10.254.0.1')
        assert with_address.get('mgmt_ip') == '10.254.0.1' and with_address.get('mgmt_ip_scope') == 'server', 'an address: the scope with it, as before'
    finally:
        for device_id in made:
            f.sql('DELETE FROM topo_identity_keys WHERE device_id = %s', (device_id,))
            f.sql('DELETE FROM topo_nodes WHERE id = %s', (device_id,))
        f.close()
