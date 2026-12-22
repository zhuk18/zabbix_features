"""mgmt_ip and link-local addresses (server/041 part 3, model 2.186 §6.7.1): the C rule of topology_linklocal.h."""
import os
import shutil
import subprocess

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '../../../..'))
TOPOLOGY = os.path.join(ROOT, 'src/zabbix_server/topology')


def test_link_local_rule(tmp_path):
    if shutil.which('gcc') is None:
        pytest.skip('no gcc')
    exe = str(tmp_path / 'linklocal_test')
    cmd = ['gcc', '-Wall', '-I' + TOPOLOGY, '-o', exe, os.path.join(ROOT, 'database/topology/lab/tests/c_targets/linklocal_test.c')]
    built = subprocess.run(cmd, capture_output=True, text=True)
    assert built.returncode == 0, built.stderr[-3000:]
    run = subprocess.run([exe], capture_output=True, text=True)
    assert run.returncode == 0, run.stdout
    assert '0 failures' in run.stdout
