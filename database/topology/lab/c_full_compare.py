#!/usr/bin/env python3
# D109 (task 215): a frozen tool of the PHP-run era. It runs the PHP run and the C run and compares them; the comparison ended at the freeze point (215 part 1), the one executor is the C run. Its helpers (wipe, seed, fingerprint, run_c) are still imported by the C tools. It stays as the record of how it was checked; it is not run any more and it is not changed (README rule 8).
"""server/011 part 4: compare the whole stored topology of a PHP full run and a C full run on one provisioned stand.

Usage: ZBX_TOKEN=... python3 database/topology/lab/c_full_compare.py NAME OUTDIR [--seed FILE.sql] [--steps]
  NAME   a label for the output (R1, D1, B1-300, S12 ...); the data that is loaded now is used.
  --seed SQL file run (as one script, statements separated by ';') after each wipe, before each run: operator decisions,
         manual links, manual associations as the PHP tests make them (the same file for both runs).
  --keep run PHP and C over the SAME previous state without wiping between the steps of a scenario is NOT done here:
         incremental runs are compared by calling this script with --no-wipe on a stand after each step (see README).
Only the zabbix database is accepted. Needs a server with StartTopologyManagers=1 (C run).
Compared by natural keys (host_ref, identity keys, if_index): topo_nodes (all types), topo_identity_keys, topo_edges, topo_observations,
topo_run_input, the summary counters (the run summary of PHP's status file against topo_run.summary of the C run, without `stats`
and `executor`). Volatile columns (ids, created_at, updated_at, represented_by_at) are left out.
"""
import json
import re
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
from labsim import db, model
from zapi import Api

NAME = OUT = SEED = None
NO_WIPE = False


def parse_args():
    global NAME, OUT, SEED, NO_WIPE
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    opts = [a for a in sys.argv[1:] if a.startswith('--')]
    if len(args) < 2:
        raise SystemExit(__doc__)
    NAME, OUT = args[0], args[1]
    if '--seed' in sys.argv:
        SEED = sys.argv[sys.argv.index('--seed') + 1]
        if SEED in args:
            args.remove(SEED)
    NO_WIPE = '--no-wipe' in opts
    os.makedirs(OUT, exist_ok=True)


if not os.environ.get('ZBX_TOKEN'):
    raise SystemExit('ZBX_TOKEN is required in the environment')
settings = model.load_lab(None).settings
conn = db.connect(settings)
os.environ.setdefault('ZBX_URL', 'http://localhost/zabbix/ui/api_jsonrpc.php')
api = Api(os.environ['ZBX_TOKEN'])
VOLATILE_NODE = {'created_at', 'updated_at', 'represented_by_at'}


def db_name():
    cur = conn.cursor()
    cur.execute('SELECT DATABASE()')
    return cur.fetchone()[0]


def wipe():
    if db_name() != 'zabbix':
        raise RuntimeError(f"safety guard: expected database 'zabbix', got {db_name()!r}")
    cur = conn.cursor()
    for _ in range(600):      # a scheduled run of the server itself is over first
        cur.execute("SELECT status,owner FROM topo_run WHERE id=1")
        state = cur.fetchone()
        conn.commit()
        if state is None or not (state[1] or state[0] in ('requested', 'running')):
            break
        time.sleep(2)
    if state is None or state[1] or state[0] in ('requested', 'running'):
        raise RuntimeError(f'topo_run is not idle: {state!r}')
    cur.execute('SET FOREIGN_KEY_CHECKS=0')
    for table in ('topo_run_input', 'topo_identity_keys', 'topo_observations', 'topo_edges', 'topo_nodes'):
        cur.execute(f'DELETE FROM {table}')
    for table in ('topo_observations', 'topo_edges', 'topo_nodes'):
        cur.execute(f'ALTER TABLE {table} AUTO_INCREMENT=1')
    cur.execute('SET FOREIGN_KEY_CHECKS=1')
    conn.commit()


def seed():
    if not SEED:
        return
    cur = conn.cursor()
    for statement in open(SEED, encoding='utf-8').read().split(';\n'):
        if statement.strip():
            cur.execute(statement)
    conn.commit()


def loads(raw):
    return json.loads(raw) if raw else None


def fingerprint():
    cur = conn.cursor()
    cur.execute('SELECT id,type,host_ref,proxy_ref,device_id,lag_id,represented_by_node_id,represented_by_matched_by,attrs FROM topo_nodes ORDER BY id')
    nodes = {r[0]: r for r in cur.fetchall()}
    cur.execute('SELECT device_id,`key`,kind,replaced FROM topo_identity_keys ORDER BY device_id,`key`')
    keys = {}
    for device_id, key, kind, replaced in cur.fetchall():
        keys.setdefault(device_id, []).append((key, kind, replaced))
    labels = {}

    def label(node_id):
        if node_id is None:
            return None
        if node_id in labels:
            return labels[node_id]
        _, ntype, host_ref, proxy_ref, device_id, lag_id, rep, matched, attrs_raw = nodes[node_id]
        attrs = loads(attrs_raw) or {}
        if ntype == 'host':
            value = f'host:{host_ref}'
        elif ntype == 'proxy':
            value = f'proxy:{proxy_ref}'
        elif ntype == 'device':
            if rep is not None and nodes[rep][1] == 'host':
                value = f'dev@host:{nodes[rep][2]}'
            else:
                held = sorted(k for k, kind, replaced in keys.get(node_id, []) if not replaced)
                value = 'dev#' + '|'.join(held) if held else f"dev~{attrs.get('sysname')}~{attrs.get('mgmt_ip')}"
        else:
            dev = label(device_id)
            if attrs.get('pseudo'):
                value = f"{dev}/pseudo:{attrs.get('name')}"
            elif 'if_index' in attrs:
                value = f"{dev}/ix:{attrs.get('if_index')}"
            else:
                value = f"{dev}/name:{attrs.get('name')}"
        labels[node_id] = value
        return value

    seen = {}
    for node_id in nodes:
        value = label(node_id)
        seen[value] = seen.get(value, 0) + 1
    collisions = {k: v for k, v in seen.items() if v > 1}

    def translate(attrs, ntype):
        attrs = dict(attrs or {})
        if 'scope_ports' in attrs:
            attrs['scope_ports'] = sorted(label(p) if p in nodes else f'?{p}' for p in attrs['scope_ports'])
        if 'scope_port' in attrs:
            attrs['scope_port'] = label(attrs['scope_port']) if attrs['scope_port'] in nodes else attrs['scope_port']
        for field in ('duplicate_candidates', 'duplicate_dismissed'):
            if isinstance(attrs.get(field), list):
                out = []
                for entry in attrs[field]:
                    if isinstance(entry, dict):
                        entry = dict(entry)
                        for k in ('device_id', 'other_device_id'):
                            if entry.get(k) in nodes:
                                entry[k] = label(entry[k])
                        out.append(entry)
                    else:
                        out.append(label(entry) if entry in nodes else entry)
                attrs[field] = sorted(out, key=lambda x: json.dumps(x, sort_keys=True, default=str))
        return attrs

    result = {'nodes': {}, 'keys': {}, 'edges': {}, 'observations': {}, 'run_input': {}}
    rank = {}
    for node_id, row in nodes.items():
        value = label(node_id)
        if value in collisions:
            rank[value] = rank.get(value, 0) + 1
            value = f'{value}#{rank[value]}'
        rep = row[6]
        result['nodes'][value] = {
            'type': row[1], 'lag': label(row[5]) if row[5] else None,
            'represented_by': label(rep) if rep else None, 'matched_by': row[7],
            'attrs': translate(loads(row[8]), row[1]),
        }
    for device_id, held in keys.items():
        result['keys'][label(device_id)] = held
    edge_label = {}
    cur.execute('SELECT id,type,src_id,dst_id FROM topo_edges')
    for edge_id, etype, src, dst in cur.fetchall():
        edge_label[edge_id] = f'{etype}|{label(src)}|{label(dst)}'
    cur.execute('SELECT id,type,src_id,dst_id,attrs FROM topo_edges ORDER BY id')
    for edge_id, etype, src, dst, attrs in cur.fetchall():
        a = loads(attrs) or {}
        # the cause of a supersede (2.159, server/013): the link that took the port as its natural key, the run as "a run" (the run_id of each executor differs)
        if 'superseded_by' in a:
            a['superseded_by'] = edge_label.get(a['superseded_by'], f"?{a['superseded_by']}")
        if 'superseded_run' in a:
            a['superseded_run'] = 'run'
        result['edges'][f'{etype}|{label(src)}|{label(dst)}'] = a
    cur2 = conn.cursor()
    cur2.execute('SELECT itemid,local_port_ref,local_port_id,remote_key,remote_attrs,outcome,edge_id,device_id,link_precision,far_port_reason,precision_lower,first_seen,last_seen,(SELECT r.raw_key FROM topo_lld_row r WHERE r.topo_lld_rowid=topo_observations.row_id) FROM topo_observations')
    for row in cur2.fetchall():
        itemid, ref, lport, rkey, rattrs, outcome, edge_id, dev, precision, reason, lower, first, last, row_key = row
        result['observations'][f'{itemid}|{ref}|{rkey}'] = {
            'local_port': label(lport) if lport else None, 'remote_attrs': loads(rattrs), 'outcome': outcome,
            'edge': edge_label.get(edge_id), 'device': label(dev) if dev else None, 'precision': precision,
            'far_port_reason': reason, 'precision_lower': lower, 'first_seen': first, 'last_seen': last, 'row_key': row_key,
        }
    cur.execute('SELECT itemid,rows_hash FROM topo_run_input')
    result['run_input'] = {str(i): h for i, h in cur.fetchall()}
    return result


def server_stop():
    """CF_STOP_SERVER=1: the server (its collectors) is stopped for the PHP run, the database is then quiet (a big bench makes the PHP heartbeat late otherwise).
    The server is started again by server_start() with the config in CF_SERVER_CONF (default /tmp/zabbix_task009.conf, the path of the server machine; task 187)."""
    if not os.environ.get('CF_STOP_SERVER'):
        return
    subprocess.run(['pkill', '-TERM', '-x', 'zabbix_server'])
    for _ in range(120):
        if subprocess.run(['pgrep', '-x', 'zabbix_server'], capture_output=True).returncode != 0:
            return
        time.sleep(2)
    raise RuntimeError('the server does not stop')


def server_start():
    if not os.environ.get('CF_STOP_SERVER'):
        return
    root = os.environ['CF_SERVER_ROOT']
    log = open('/tmp/zabbix_server.log', 'a')
    env = dict(os.environ, ASAN_OPTIONS='detect_leaks=0:log_path=/tmp/asan')
    subprocess.Popen([os.path.join(root, 'src/zabbix_server/zabbix_server'), '-f', '-c', os.environ.get('CF_SERVER_CONF', '/tmp/zabbix_task009.conf')],
                     cwd=root, stdout=log, stderr=log, env=env, start_new_session=True)
    for _ in range(120):
        time.sleep(2)
        try:
            api.call('topologyrun.get', {'output': 'extend'})
            return
        except Exception:
            pass
    raise RuntimeError('the server does not start')


def run_php():
    dsn = f"mysql:unix_socket={settings['db_socket']};dbname=zabbix"
    status_path = os.path.join(os.environ.get('TMPDIR', '/tmp'), 'topology-ingest-status.json')
    process = subprocess.run(['php', os.path.join(HERE, '..', 'discovery', 'ingest.php'), '--pdo-dsn', dsn, '--pdo-user',
                              settings.get('db_user', 'zabbix')], capture_output=True, text=True, timeout=3600)
    if process.returncode not in (0, 3):
        raise RuntimeError(f"PHP ingest failed ({process.returncode}): {(process.stderr or process.stdout)[-1000:]}")
    with open(status_path, encoding='utf-8') as stream:
        return json.load(stream)


def run_c():
    for _ in range(600):
        before = api.call('topologyrun.get', {'output': 'extend'})
        if before['status'] not in ('1', '2'):
            break
        time.sleep(2)      # a run of the server itself (its own schedule) is over first
    else:
        raise RuntimeError('a topology request or run stays active')
    start = int(time.time())
    api.call('topologyrun.request', {})
    deadline = time.time() + 3600
    while time.time() < deadline:
        state = api.call('topologyrun.get', {'output': 'extend', 'selectSummary': 'extend'})
        if state['status'] in ('4', '5') and int(state['finished_at']) >= start:
            raise RuntimeError(f"C run ended with status {state['status']}: {state.get('error', '')}")
        if state['status'] == '3' and int(state['finished_at']) >= start:
            return state
        time.sleep(1)
    raise TimeoutError('C run did not finish')


def strip_summary(summary):
    summary = json.loads(json.dumps(summary or {}))
    for key in ('stats', 'executor'):
        summary.pop(key, None)
    # server/014: the summary names Devices by node id (decisions_ambiguous, the text of an `attention` reason); the two executors number their rows differently, so only the ids are
    # replaced: the keys, the kinds, the counts and the rest of the text are still compared
    for item in summary.get('decisions_ambiguous') or []:
        if isinstance(item, dict) and isinstance(item.get('device_ids'), list):
            item['device_ids'] = len(item['device_ids'])
    for item in summary.get('attention') or []:
        if isinstance(item, dict) and isinstance(item.get('reason'), str):
            item['reason'] = re.sub(r'\(\d+(?:, \d+)*\)', '(ids)', item['reason'])
    return summary


def diff(a, b, path=''):
    out = []
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(set(a) | set(b), key=str):
            if key not in a:
                out.append({'path': f'{path}/{key}', 'php': None, 'c': b[key], 'note': 'only in C'})
            elif key not in b:
                out.append({'path': f'{path}/{key}', 'php': a[key], 'c': None, 'note': 'only in PHP'})
            else:
                out.extend(diff(a[key], b[key], f'{path}/{key}'))
    elif a != b:
        out.append({'path': path, 'php': a, 'c': b})
    return out


def snap_sig():
    cur = conn.cursor()
    cur.execute('SELECT COUNT(*), COALESCE(SUM(clock),0), COALESCE(SUM(rows_total),0) FROM topo_lld_snapshot')
    row = cur.fetchone()
    cur.close()
    conn.commit()
    return row


def run_pair():
    """PHP then C from empty tables; a live stand may refresh a snapshot between the two runs: then both are made again (up to 4 times)."""
    for attempt in range(4):
        if not NO_WIPE:
            wipe()
        seed()
        before = snap_sig()
        server_stop()
        php_summary = run_php()
        php = fingerprint()
        print(f"PHP full run: {int(php_summary['finished_at']) - int(php_summary['started_at'])}s", flush=True)
        if not NO_WIPE:
            wipe()
            seed()
        server_start()
        state = run_c()
        if snap_sig() == before or NO_WIPE:
            return php_summary, php, state
        print('a snapshot changed between the two runs (live stand): again', flush=True)
    raise RuntimeError('the snapshots kept changing between the runs')


def main():
    parse_args()
    php_summary, php, state = run_pair()
    c_data = fingerprint()
    differences = []
    for table in ('nodes', 'keys', 'edges', 'observations', 'run_input'):
        for entry in diff(php[table], c_data[table], table):
            differences.append(entry)
    c_summary = strip_summary(state.get('summary'))
    for entry in diff(strip_summary(php_summary.get('summary')), c_summary, 'summary'):
        differences.append(entry)
    json.dump({'php': php, 'c': c_data, 'php_summary': php_summary.get('summary'), 'c_summary': state.get('summary'),
               'diff': differences}, open(os.path.join(OUT, 'full-comparison.json'), 'w'), indent=2, default=str)
    counts = {k: len(v) for k, v in php.items()}
    print(f"{NAME}: PHP rows {counts}; differences {len(differences)}")
    for entry in differences[:40]:
        print(json.dumps(entry, default=str)[:600])


if __name__ == '__main__':
    main()
