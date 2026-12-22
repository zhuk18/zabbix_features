"""The pure part of the targets of a topology-mode discovery rule (src/zabbix_server/topology/topology_targets_filter.c, server/026): compiled with the C test and run.
Skipped where the tree is not built (no libraries to link)."""
import glob
import os
import shutil
import subprocess

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..', '..'))
LIBS = ['src/libs/zbxip/libzbxip.a', 'src/libs/zbxalgo/libzbxalgo.a', 'src/libs/zbxnum/libzbxnum.a', 'src/libs/zbxstr/libzbxstr.a', 'src/libs/zbxcommon/libzbxcommon.a']


def test_targets_filter(tmp_path):
    libs = [os.path.join(ROOT, p) for p in LIBS]
    if shutil.which('gcc') is None or not all(os.path.exists(p) for p in libs):
        pytest.skip('the tree is not built')
    exe = str(tmp_path / 'targets_test')
    cmd = ['gcc', '-Wall', '-I' + os.path.join(ROOT, 'include'), '-I' + os.path.join(ROOT, 'include', 'common'), '-I' + ROOT,
           '-I' + os.path.join(ROOT, 'src/zabbix_server/topology'), '-o', exe,
           os.path.join(ROOT, 'database/topology/lab/tests/c_targets/targets_test.c'),
           os.path.join(ROOT, 'src/zabbix_server/topology/topology_targets_filter.c'),
           '-Wl,--start-group'] + libs + ['-Wl,--end-group', '-lpthread', '-lm', '-lpcre2-8']
    built = subprocess.run(cmd, capture_output=True, text=True)
    assert built.returncode == 0, built.stderr[-3000:]
    run = subprocess.run([exe], capture_output=True, text=True)
    assert run.returncode == 0, run.stdout
    assert '0 failures' in run.stdout
