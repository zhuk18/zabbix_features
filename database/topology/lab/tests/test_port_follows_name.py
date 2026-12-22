"""A port follows its name (server/052 part 2, model 2.65 §6.6, D144 item 2): follow_names() of topology_ports.c on a Device of the lab database, with the counter of the run summary.
Cases (a Device with Ports lo 1, eth0 2, wan 3, br-lan 7): the row `br-lan` has index 8 -> the same Port gets index 8 and `ports_index_followed` is 1 (the stand of server/050 part 4: it counted 0,
which this test did not reproduce: see the report); two Ports that exchange their indexes -> counted each; the row has the stored index -> 0. The program commits its writes. The fixture nodes are removed at the end."""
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
    sources = [s for s in sorted(glob.glob(os.path.join(TOPO, 'topology_*.c'))) if os.path.basename(s) not in ('topology_ports.c', 'topology_manager.c')]
    cmd = ['gcc', '-w', '-I' + os.path.join(ROOT, 'include'), '-I' + os.path.join(ROOT, 'include', 'common'), '-I' + ROOT, '-I' + TOPO, '-I/usr/include/libxml2', '-o', exe,
           os.path.join(HERE, 'c_targets', 'index_follow_test.c')] + sources
    cmd += ['-Wl,--start-group'] + libs + ['-Wl,--end-group'] + syslibs
    built = subprocess.run(cmd, capture_output=True, text=True)
    assert built.returncode == 0, built.stderr[-4000:]


def test_follow(tmp_path):
    exe = str(tmp_path / 'index_follow_test')
    build(exe)
    settings = model.load_lab(None).settings
    try:
        conn = db.connect(settings)
    except Exception as e:
        pytest.skip('no lab database: %s' % type(e).__name__)
    conn.autocommit = True
    f = Fixture(conn)
    try:
        device = f.node('device', {'sysname': 'pf-device', 'last_seen': f.now})
        ports = {}
        for name, index in [('lo', 1), ('eth0', 2), ('wan', 3), ('br-lan', 7)]:
            ports[name] = f.node('port', {'name': name, 'if_index': index, 'pseudo': False, 'if_type': 'physical'}, device_id=device)

        def run(rows):
            out = subprocess.run([exe, settings.get('db_user', 'zabbix'), settings['db_socket'], str(device), json.dumps(rows), ','.join(str(p) for p in ports.values())],
                                 capture_output=True, text=True, env=dict(os.environ, TARGETS_DB_PASSWORD=str(settings.get('db_password', ''))), timeout=120)
            assert out.returncode == 0 and 'follow ok' in out.stdout, out.stdout + out.stderr
            lines = out.stdout.splitlines()
            followed, dropped = [int(x) for x in lines[1].split()[1:]]
            index = {}
            for line in lines[2:]:
                _, pid, attrs = line.split(' ', 2)
                index[int(pid)] = json.loads(attrs).get('if_index')
            return followed, dropped, index

        row = lambda name, index: {'if_index': index, 'name': name}
        same = [row('lo', 1), row('eth0', 2), row('wan', 3), row('br-lan', 7)]
        followed, dropped, index = run(same)
        assert (followed, dropped) == (0, 0) and index[ports['br-lan']] == 7, 'the rows agree with the Ports: nothing to follow'
        followed, dropped, index = run([row('lo', 1), row('eth0', 2), row('wan', 3), row('br-lan', 8)])
        assert index[ports['br-lan']] == 8, 'br-lan 7 -> 8: the same Port gets the new index'
        assert followed == 1 and dropped == 0, 'one index followed: the summary says 1 (was 0 on the stand of server/050)'
        followed, dropped, index = run([row('lo', 1), row('eth0', 3), row('wan', 2), row('br-lan', 7)])
        # the program commits its writes: br-lan has 8 now, so the rows (br-lan 7) move it back too
        assert (index[ports['eth0']], index[ports['wan']], index[ports['br-lan']]) == (3, 2, 7) and followed == 3, 'two Ports exchange their indexes and br-lan goes back: all follow, together'
    finally:
        f.close()
