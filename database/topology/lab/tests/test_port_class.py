"""Port class of an ifType (server/048 part 4, model 2.189 §6.6, D140): IANA 209 (the RouterOS bridge) is `virtual` in the table of the C run (topology_farport.c) and in the
constant of the PHP ingest. The C table is compiled with the test and linked as the server is; skipped where the tree is not built."""
import os
import re
import shutil
import subprocess

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..', '..'))
SRC = os.path.join(ROOT, 'src/zabbix_server')


def test_c_table(tmp_path):
    if shutil.which('gcc') is None or shutil.which('make') is None or not os.path.exists(os.path.join(SRC, 'Makefile')) or not os.path.exists(os.path.join(SRC, 'zabbix_server')):
        pytest.skip('the tree is not built')
    link = subprocess.run(['make', '-s', '--eval', 'print-link: ; @echo $(zabbix_server_LDFLAGS) $(zabbix_server_LDADD) $(LIBS)', 'print-link'], cwd=SRC, capture_output=True, text=True, check=True).stdout.split()
    exe = str(tmp_path / 'port_class_test')
    obj = exe + '.o'
    cmd = ['gcc', '-Wall', '-I' + os.path.join(ROOT, 'include'), '-I' + os.path.join(ROOT, 'include', 'common'), '-I' + ROOT, '-I/usr/include/libxml2', '-c', '-o', obj,
           os.path.join(ROOT, 'database/topology/lab/tests/c_targets/port_class_test.c')]
    built = subprocess.run(cmd, capture_output=True, text=True)
    assert built.returncode == 0, built.stderr[-4000:]
    cmd = ['gcc', '-rdynamic', '-o', exe, obj, '-Wl,--start-group'] + link + ['-Wl,--end-group']
    built = subprocess.run(cmd, cwd=SRC, capture_output=True, text=True)
    assert built.returncode == 0, built.stderr[-4000:]
    run = subprocess.run([exe], capture_output=True, text=True)
    assert run.returncode == 0, run.stdout
    assert '0 failures' in run.stdout


def test_php_table_is_the_c_table():
    with open(os.path.join(ROOT, 'database/topology/discovery/ingest.php')) as f:
        php = re.search(r'const TOPO_PORT_CLASS_VIRTUAL = \[([^\]]*)\]', f.read()).group(1)
    with open(os.path.join(SRC, 'topology/topology_farport.c')) as f:
        c = re.search(r'virtual_types\[\] = \{([^}]*)\}', f.read()).group(1)
    assert [int(x) for x in php.split(',')] == [int(x) for x in re.findall(r'"(\d+)"', c)]
    assert 209 in [int(x) for x in php.split(',')]
