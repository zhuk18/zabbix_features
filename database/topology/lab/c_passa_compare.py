#!/usr/bin/env python3
# D109 (task 215): a frozen tool of the PHP-run era. It compares the PHP pass A with the C pass A; ended at the freeze point (215 part 1). It stays as the record of how it was checked; it is not run any more and it is not changed (README rule 8).
"""Compare PHP full ingest with the server C executor through Pass A on one provisioned stand.

Usage: ZBX_TOKEN=... python3 database/topology/lab/c_passa_compare.py R1 OUTDIR
Only the zabbix database is accepted. The script starts each fingerprint run from empty topo_* data.
It requires a running server built from topology_server with StartTopologyManagers=1.
"""
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
from labsim import db, model
from zapi import Api

if len(sys.argv) != 3:
    raise SystemExit(__doc__)
STAND, OUT = sys.argv[1:]
os.makedirs(OUT, exist_ok=True)
if not os.environ.get('ZBX_TOKEN'):
    raise SystemExit('ZBX_TOKEN is required in the environment')
settings = model.load_lab(None).settings
conn = db.connect(settings)
os.environ.setdefault('ZBX_URL', 'http://localhost/zabbix/ui/api_jsonrpc.php')
api = Api(os.environ['ZBX_TOKEN'])
VOL_DEVICE = {'mac', 'last_seen', 'duplicate_candidates', 'duplicate_dismissed', 'scope_ports', 'scope_port'}
VOL_PORT = {'last_seen'}


def db_name():
    cur = conn.cursor()
    cur.execute('SELECT DATABASE()')
    return cur.fetchone()[0]


def wipe():
    if db_name() != 'zabbix':
        raise RuntimeError(f"safety guard: expected database 'zabbix', got {db_name()!r}")
    cur = conn.cursor()
    cur.execute("SELECT status,owner,requested_at FROM topo_run WHERE id=1")
    state = cur.fetchone()
    if state is None or state[1] or state[0] in ('requested', 'running'):
        raise RuntimeError(f'topo_run is not idle: {state!r}')
    cur.execute('SET FOREIGN_KEY_CHECKS=0')
    for table in ('topo_identity_keys', 'topo_observations', 'topo_edges', 'topo_nodes'):
        cur.execute(f'DELETE FROM {table}')
    for table in ('topo_observations', 'topo_edges', 'topo_nodes'):
        cur.execute(f'ALTER TABLE {table} AUTO_INCREMENT=1')
    cur.execute('SET FOREIGN_KEY_CHECKS=1')
    conn.commit()


def fingerprint():
    cur = conn.cursor()
    cur.execute("SELECT d.id,h.host_ref,d.attrs FROM topo_nodes d JOIN topo_nodes h ON h.id=d.represented_by_node_id "
                "WHERE d.type='device' AND d.represented_by_matched_by='reporter_self'")
    devices = cur.fetchall()
    result = {}
    for device_id, host_ref, attrs_raw in devices:
        attrs = json.loads(attrs_raw) if attrs_raw else {}
        cur.execute('SELECT `key`,kind,replaced FROM topo_identity_keys WHERE device_id=%s', (device_id,))
        keys = sorted([list(row) for row in cur.fetchall()])
        cur.execute("SELECT id,attrs,lag_id FROM topo_nodes WHERE type='port' AND device_id=%s", (device_id,))
        rows = cur.fetchall()
        if_index = {node_id: (json.loads(port_attrs) or {}).get('if_index') for node_id, port_attrs, _ in rows}
        ports = {}
        for node_id, attrs_raw, lag_id in rows:
            port_attrs = {k: v for k, v in (json.loads(attrs_raw) or {}).items() if k not in VOL_PORT}
            port_attrs['_lag'] = if_index.get(lag_id) if lag_id else None
            port_key = 'ix:' + str(port_attrs.get('if_index')) if 'if_index' in port_attrs else 'name:' + str(port_attrs.get('name'))
            ports[port_key] = port_attrs
        result['host:' + str(host_ref)] = {
            'attrs': {k: v for k, v in attrs.items() if k not in VOL_DEVICE}, 'keys': keys, 'ports': ports
        }
    return result


def run_php():
    dsn = f"mysql:unix_socket={settings['db_socket']};dbname=zabbix"
    status_path = os.path.join(os.environ.get('TMPDIR', '/tmp'), 'topology-ingest-status.json')
    process = subprocess.run(['php', os.path.join(HERE, '..', 'discovery', 'ingest.php'),
                              '--pdo-dsn', dsn, '--pdo-user', settings.get('db_user', 'zabbix')],
                             capture_output=True, text=True, timeout=1800)
    if process.returncode not in (0, 3):
        raise RuntimeError(f"PHP ingest failed ({process.returncode}): {(process.stderr or process.stdout)[-1000:]}")
    with open(status_path, encoding='utf-8') as stream:
        return json.load(stream)


def run_c():
    before = api.call('topologyrun.get', {'output': 'extend'})
    if before['status'] in ('1', '2'):
        raise RuntimeError('a topology request or run is already active')
    start = int(time.time())
    api.call('topologyrun.request', {})
    deadline = time.time() + 1800
    while time.time() < deadline:
        state = api.call('topologyrun.get', {'output': 'extend', 'selectSummary': 'extend'})
        if state['status'] in ('4', '5') and int(state['finished_at']) >= start:
            raise RuntimeError(f"C run ended with status {state['status']}: {state.get('error', '')}")
        if state['status'] == '3' and int(state['finished_at']) >= start:
            if state.get('summary', {}).get('executor') != 'c-pass-a':
                raise RuntimeError(f"unexpected executor summary: {state.get('summary')!r}")
            return state
        time.sleep(2)
    raise TimeoutError('C pass A did not finish in 1800 seconds')


wipe()
php_result = run_php()
php = fingerprint()
php_seconds = int(php_result['finished_at']) - int(php_result['started_at'])
print(f"PHP full run: {php_seconds}s", flush=True)
wipe()
state = run_c()
c_data = fingerprint()
diff = []
for host in sorted(set(php) | set(c_data)):
    if host not in php or host not in c_data:
        diff.append({'object': 'device '+host, 'php': host in php, 'c': host in c_data})
        continue
    for field in ('attrs', 'keys'):
        if php[host][field] != c_data[host][field]:
            diff.append({'object': f'{host} {field}', 'php': php[host][field], 'c': c_data[host][field]})
    for port in sorted(set(php[host]['ports']) | set(c_data[host]['ports'])):
        a, b = php[host]['ports'].get(port), c_data[host]['ports'].get(port)
        if a != b:
            diff.append({'object': f'{host} {port}', 'php': a, 'c': b})
json.dump({'php': php, 'c': c_data, 'diff': diff}, open(os.path.join(OUT, 'pass-a-comparison.json'), 'w'), indent=2)
print(f"C run: {state['finished_at']}; reporters PHP/C {len(php)}/{len(c_data)}; differences {len(diff)}")
for entry in diff[:30]:
    print(json.dumps(entry, default=str)[:800])
