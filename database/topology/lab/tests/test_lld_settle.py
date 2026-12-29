"""The settle timer of the topology data in the LLD manager (server/033, D112 item 5): the timer (src/zabbix_server/lld/lld_settle.c, compiled with the C test and run) and the limits of
TopologyUpdateDelay and TopologyUpdateMaxDelay (`zabbix_server -T`). Skipped where the tree is not built. "The same data gives no request" is in lab/run_request_check.py (it needs a server)."""
import os
import shutil
import subprocess

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..', '..'))
LLD = os.path.join(ROOT, 'src/zabbix_server/lld')
SERVER = os.path.join(ROOT, 'src/zabbix_server/zabbix_server')


def test_settle_timer(tmp_path):
    if shutil.which('gcc') is None or not os.path.exists(os.path.join(ROOT, 'include/common/config.h')):
        pytest.skip('the tree is not configured')
    exe = str(tmp_path / 'settle_test')
    cmd = ['gcc', '-Wall', '-I' + os.path.join(ROOT, 'include'), '-I' + os.path.join(ROOT, 'include', 'common'), '-I' + ROOT, '-I' + LLD, '-o', exe,
           os.path.join(ROOT, 'database/topology/lab/tests/c_targets/settle_test.c'), os.path.join(LLD, 'lld_settle.c')]
    built = subprocess.run(cmd, capture_output=True, text=True)
    assert built.returncode == 0, built.stderr[-3000:]
    run = subprocess.run([exe], capture_output=True, text=True)
    assert run.returncode == 0, run.stdout
    assert '0 failures' in run.stdout


def test_data_run_floor(tmp_path):
    if shutil.which('gcc') is None or not os.path.exists(os.path.join(ROOT, 'include/common/config.h')):
        pytest.skip('the tree is not configured')
    exe = str(tmp_path / 'floor_test')
    cmd = ['gcc', '-Wall', '-I' + os.path.join(ROOT, 'include'), '-I' + os.path.join(ROOT, 'include', 'common'), '-I' + ROOT, '-I' + LLD, '-o', exe,
           os.path.join(ROOT, 'database/topology/lab/tests/c_targets/floor_test.c')]
    built = subprocess.run(cmd, capture_output=True, text=True)
    assert built.returncode == 0, built.stderr[-3000:]
    run = subprocess.run([exe], capture_output=True, text=True)
    assert run.returncode == 0, run.stdout
    assert '0 failures' in run.stdout


def test_settle_limits(tmp_path):
    if not os.path.exists(SERVER):
        pytest.skip('the server is not built')
    cases = [
        ([], True),
        (['TopologyUpdateDelay=5', 'TopologyUpdateMaxDelay=5'], True),
        (['TopologyUpdateDelay=3600', 'TopologyUpdateMaxDelay=3600'], True),
        (['TopologyUpdateDelay=4'], False),
        (['TopologyUpdateDelay=3601'], False),
        (['TopologyUpdateMaxDelay=3601'], False),
        (['TopologyUpdateDelay=60', 'TopologyUpdateMaxDelay=59'], False),
        (['TopologyUpdateDelay=301'], False),        # above the default of TopologyUpdateMaxDelay
    ]
    conf = tmp_path / 'zabbix_server.conf'
    for lines, ok in cases:
        conf.write_text('\n'.join(['LogType=console', 'DBName=zabbix'] + lines) + '\n')
        run = subprocess.run([SERVER, '-T', '-c', str(conf)], capture_output=True, text=True, timeout=30)
        assert (run.returncode == 0) == ok, (lines, run.stdout + run.stderr)
        if not ok:
            assert 'TopologySettle' in run.stdout + run.stderr, (lines, run.stdout + run.stderr)
