#!/usr/bin/env python3
"""Task 176 part 5 (D60 item 4; LLD spec §3.7; FR-0 "a proxy needs no change"): the proxy of this tree on a proxy database made by the upgrade path.

dbsync.c, common to the server and the proxy, reads items.topology_type since task 173. The column comes from the topology patches 7050210 to 7050216, which are below 8000000: a database of 8.0
(the schema of the merge base of this branch with master, version 8000000; 8010001 of task 179 renames source_state to mib_state) never ran them, and the next patch, 8000001, failed on the missing table topo_lld_snapshot (found in task 176).
The check:
  1. the lab proxy database `zabbix_proxy` (setup/lab-proxy.sh) is made again from the MySQL schema of the merge base (create/bin/gen_schema.pl of that commit): version 8000000, no items.topology_type;
  2. the proxy of this tree (src/zabbix_proxy/zabbix_proxy) starts on it: the log says the upgrade completed, the version is that of this tree, items.topology_type and topo_lld_snapshot are there;
  3. the proxy loads its configuration from the server (the log of the configuration syncer, no failed query) and the server sees it (proxy.get lastaccess moves).
The monitoring of hosts with topology rules through this proxy is lab/proxy_check.py (task 128), run next on R1. The proxy is left stopped. Needs ZBX_TOKEN, the lab proxy object (setup/lab-proxy.sh
create), mysql as the zabbix user. Exit code 1 when a check fails."""
import json, os, re, subprocess, sys, tempfile, time
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
from zapi import Api   # noqa: E402

PROXY = os.path.join(HERE, 'setup', 'lab-proxy.sh')
LOG = '/tmp/zabbix_proxy.log'
api = Api(os.environ['ZBX_TOKEN'])
failed = 0


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)[:600]))
    failed += 0 if condition else 1


def sql(db, statement):
    return subprocess.run(['mysql', '-N', '-uzabbix', db, '-e', statement], capture_output=True, text=True).stdout.strip()


def git(*args):
    return subprocess.run(['git', '-C', REPO] + list(args), capture_output=True, text=True, check=True).stdout.strip()


base = git('merge-base', 'HEAD', 'master')
tree_version = re.search(r'DBPATCH_ADD\((\d+), 0, 1\)\s*\n\s*DBPATCH_END', open(os.path.join(REPO, 'src', 'libs', 'zbxdbupgrade', 'dbupgrade_8010.c')).read()).group(1)
print('=== 1. the proxy database from the schema of %s (the merge base with master) ===' % base[:11])
subprocess.run(['bash', PROXY, 'stop'], capture_output=True)
with tempfile.TemporaryDirectory() as tmp:
    subprocess.run('git -C %s archive %s create | tar -x -C %s' % (REPO, base, tmp), shell=True, check=True)
    schema = subprocess.run(['perl', os.path.join(tmp, 'create', 'bin', 'gen_schema.pl'), 'mysql'], capture_output=True, text=True, check=True).stdout
subprocess.run(['mysql', '-uzabbix', '-e', 'DROP DATABASE IF EXISTS zabbix_proxy; CREATE DATABASE zabbix_proxy CHARACTER SET utf8mb4 COLLATE utf8mb4_bin'], check=True)
subprocess.run(['mysql', '-uzabbix', 'zabbix_proxy'], input=schema, text=True, check=True)
version = sql('zabbix_proxy', 'select mandatory from dbversion')
column = sql('zabbix_proxy', "show columns from items like 'topology_type'")
check(version == '8000000' and column == '', 'version 8000000, no items.topology_type (8.0 as released)', [version, column])

print('=== 2. the proxy of this tree upgrades it ===')
open(LOG, 'w').close()
started = time.time()
out = subprocess.run(['bash', PROXY, 'start'], capture_output=True, text=True)
check(out.returncode == 0, 'the proxy starts', out.stdout + out.stderr)
log = ''
while time.time() - started < 120:
    log = open(LOG).read()
    if 'database upgrade fully completed' in log or 'database upgrade failed' in log:
        break
    time.sleep(2)
check('database upgrade fully completed' in log and 'failed' not in log, 'the log: "database upgrade fully completed", no failed patch', [l for l in log.splitlines() if 'upgrade' in l or 'failed' in l][-5:])
version = sql('zabbix_proxy', 'select mandatory from dbversion')
column = sql('zabbix_proxy', "show columns from items like 'topology_type'")
table = sql('zabbix_proxy', "show tables like 'topo_lld_snapshot'")
check(version == tree_version and column.startswith('topology_type') and table == 'topo_lld_snapshot', 'version %s of this tree, items.topology_type and topo_lld_snapshot are there' % tree_version, [version, column, table])
mib = sql('zabbix_proxy', "show columns from topo_lld_snapshot like '%_state'")
check(mib.startswith('mib_state') and 'source_state' not in mib, 'topo_lld_snapshot has mib_state, not source_state (patch 8010001 of task 179 renamed the column that patch 8000005 added)', mib)

print('=== 3. the proxy loads its configuration ===')
proxyid = api.call('proxy.get', {'output': ['proxyid'], 'filter': {'name': 'lab-proxy'}})[0]['proxyid']
seen = None
end = time.time() + 90
while time.time() < end:
    log = open(LOG).read()
    p = api.call('proxy.get', {'output': ['lastaccess', 'state'], 'proxyids': [proxyid]})[0]
    if int(p['lastaccess']) >= int(started) and 'received configuration data from server' in log:
        seen = p
        break
    time.sleep(3)
bad = [l for l in log.splitlines() if 'query failed' in l or 'Unknown column' in l or 'cannot sync' in l.lower()]
check('finished initial configuration cache synchronization' in log, 'the configuration cache of the proxy is synced from its database (dbsync.c with items.topology_type)', log.splitlines()[-8:])
check(seen is not None, 'the server sees the proxy (lastaccess after the start) and the proxy received its configuration', [seen, log.splitlines()[-8:]])
check(not bad, 'no failed query in the log of the proxy (dbsync.c reads items.topology_type)', bad[:5])
subprocess.run(['bash', PROXY, 'stop'], capture_output=True)
print('\n%s' % ('ALL OK' if not failed else '%d FAILED' % failed))
sys.exit(1 if failed else 0)
