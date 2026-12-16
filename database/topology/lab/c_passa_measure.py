#!/usr/bin/env python3
# D109 (task 215): a frozen tool of the PHP-run era. It measures the PHP pass A (ingest.php); the PHP run is frozen. It stays as the record of how it was checked; it is not run any more and it is not changed (README rule 8).
"""server/009 parts 5B and 6, server/011 part 6 (the full run) on bench B1: time, statements, RSS and heartbeat gap of pass A (C run next to the PHP run), then SIGTERM during pass A.

Usage: ZBX_TOKEN=... python3 c_passa_measure.py N OUTDIR [--sigterm]   (N=0: the data loaded now, e.g. R1)   (a running server with StartTopologyManagers=1, started as
`zabbix_server -f -c /tmp/zabbix_task009.conf`; the script restarts it after the SIGTERM test with the same command, from the repo root.)
Statements = the delta of the global MySQL `Questions` counter over the run (other sessions of the stand are idle; stated in the report).
"""
import json, os, subprocess, sys, threading, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, 'access_probe'))
import c_items
from labsim import bench, db, model, zbx
from zapi import Api
n, out = int(sys.argv[1]), sys.argv[2]
sigterm = '--sigterm' in sys.argv
os.makedirs(out, exist_ok=True)
os.environ.setdefault('ZBX_URL', 'http://localhost/zabbix/ui/api_jsonrpc.php')
settings = model.load_lab(None).settings
conn = db.connect(settings); conn.autocommit = True
zapi = Api(os.environ['ZBX_TOKEN'])
CONF = '/tmp/zabbix_task009.conf'; SERVER = os.path.abspath(os.path.join(HERE, '..', '..', '..', 'src', 'zabbix_server', 'zabbix_server'))
result = {'reporters': n}


def one(sql):
    cur = conn.cursor(); cur.execute(sql); row = cur.fetchone(); cur.close(); return row


def questions():
    return int(one("SHOW GLOBAL STATUS LIKE 'Questions'")[1])


def wipe():
    cur = conn.cursor(); cur.execute('SET FOREIGN_KEY_CHECKS=0')
    for t in ('topo_run_input', 'topo_identity_keys', 'topo_observations', 'topo_edges', 'topo_nodes'): cur.execute(f'DELETE FROM {t}')
    for t in ('topo_observations', 'topo_edges', 'topo_nodes'): cur.execute(f'ALTER TABLE {t} AUTO_INCREMENT=1')
    cur.execute('SET FOREIGN_KEY_CHECKS=1'); cur.close()


def manager_pid():
    p = subprocess.run(['pgrep', '-f', 'topology manager #1'], capture_output=True, text=True).stdout.split()
    return int(p[0]) if p else None


def server_pid():
    p = subprocess.run(['pgrep', '-f', 'zabbix_server -f -c ' + CONF], capture_output=True, text=True).stdout.split()
    return int(p[0]) if p else None


def rss_kb(pid):
    try:
        for line in open(f'/proc/{pid}/status'):
            if line.startswith('VmHWM'): return int(line.split()[1])
    except OSError: pass
    return 0


def start_server():
    subprocess.Popen([SERVER, '-f', '-c', CONF], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                     start_new_session=True, cwd=os.path.join(HERE, '..', '..', '..'))
    time.sleep(12)


def wait_done(sampler):
    t0 = time.monotonic(); start = int(time.time()); zapi.call('topologyrun.request', {})
    while time.monotonic() - t0 < 1800:
        s = zapi.call('topologyrun.get', {'output': 'extend'})
        if s['status'] in ('3', '4', '5') and int(s['finished_at']) >= start: return s, time.monotonic() - t0
        time.sleep(0.5)
    raise TimeoutError


cfg = bench.load_config(os.path.join(HERE, 'stands', 'bench', 'bench.yaml'), reporters=n or 1); net = bench.generate(cfg)
api = zbx.Api(settings['zabbix']['url'])
quiet = lambda *x: None
try:
    if n:
        db.reset_topo(conn); bench.provision(api, cfg, net, log=quiet); time.sleep(40)
        c_items.freeze_items(conn)
        clock = int(time.time()); sent = bench.send(net['rows_at'](0), clock, log=quiet); bench.wait_snapshots(conn, sent, clock, log=quiet)
    # PHP reference
    wipe(); q0 = questions(); t0 = time.monotonic()
    dsn = f"mysql:unix_socket={settings['db_socket']};dbname=zabbix"
    p = subprocess.run(['/usr/bin/time', '-v', 'php', os.path.join(HERE, '..', 'discovery', 'ingest.php'), '--pdo-dsn', dsn, '--pdo-user', settings.get('db_user', 'zabbix')],
                       capture_output=True, text=True, timeout=1800)
    php_wall = time.monotonic() - t0; php_q = questions() - q0
    rss = [l for l in p.stderr.splitlines() if 'Maximum resident' in l]
    st = json.load(open(os.path.join(os.environ.get('TMPDIR', '/tmp'), 'topology-ingest-status.json')))
    stages = (st.get('summary') or {}).get('stats', {}).get('stages', {})
    result['php'] = {'rc': p.returncode, 'err': p.stderr[-300:] if p.returncode not in (0, 3) else '', 'wall_s': round(php_wall, 1), 'statements': php_q, 'rss_kb': int(rss[0].split()[-1]) if rss else None, 'stages_s': stages,
                     'to_end_of_pass_a_s': round(stages.get('normalize', 0) + stages.get('self', 0), 2)}
    print('PHP', result['php'], flush=True)
    # C run with a sampler of RSS and heartbeat gaps
    wipe(); gaps = {'max': 0.0, 'last_change': time.monotonic(), 'hb': None}; stop = threading.Event(); peak = {'kb': 0}
    sconn = db.connect(settings); sconn.autocommit = True

    def sample():
        cur = sconn.cursor()
        while not stop.is_set():
            pid = manager_pid()
            if pid: peak['kb'] = max(peak['kb'], rss_kb(pid))
            cur.execute('SELECT heartbeat,status FROM topo_run WHERE id=1'); hb, status = cur.fetchone(); now = time.monotonic()
            if status == 'running' and hb != gaps['hb']:
                if gaps['hb'] is not None: gaps['max'] = max(gaps['max'], now - gaps['last_change'])
                gaps['hb'] = hb; gaps['last_change'] = now
            time.sleep(0.2)
    th = threading.Thread(target=sample); th.start(); q0 = questions()
    s, wall = wait_done(None); c_q = questions() - q0; stop.set(); th.join()
    result['c'] = {'wall_s': round(wall, 1), 'statements': c_q, 'peak_rss_kb': peak['kb'], 'heartbeat_gap_s_seen_at_1s_resolution': round(gaps['max'], 1),
                   'status': s['status'], 'started_to_finished_s': int(s['finished_at']) - int(s['started_at'])}
    print('C', result['c'], flush=True)
    if sigterm:
        wipe(); zapi.call('topologyrun.request', {}); t0 = time.monotonic()
        while int(one("SELECT count(*) FROM topo_nodes WHERE type='port'")[0]) < 1000 and time.monotonic() - t0 < 600: time.sleep(0.1)
        ports_at_term = int(one("SELECT count(*) FROM topo_nodes WHERE type='port'")[0])
        pid = server_pid(); t1 = time.monotonic(); os.kill(pid, 15)
        mgr_gone = None
        while subprocess.run(['pgrep', '-x', 'zabbix_server'], capture_output=True).returncode == 0 and time.monotonic() - t1 < 120:
            if mgr_gone is None and manager_pid() is None: mgr_gone = time.monotonic() - t1
            time.sleep(0.1)
        all_gone = time.monotonic() - t1
        row = one('SELECT status,owner,requested_at,left(error,200),left(summary,300) FROM topo_run WHERE id=1')
        open_tx = one("SELECT count(*) FROM information_schema.processlist WHERE command<>'Sleep' AND id<>CONNECTION_ID()")[0]
        ports_after = int(one("SELECT count(*) FROM topo_nodes WHERE type='port'")[0])
        # a half-written step: a port node without its device or a device without keys would show here; check ports of every device are all-or-nothing by PORTS row count
        result['sigterm'] = {'ports_at_term_request': ports_at_term, 'ports_after': ports_after, 'manager_gone_s': None if mgr_gone is None else round(mgr_gone, 1),
                             'server_gone_s': round(all_gone, 1), 'run_row': [str(x) for x in row], 'open_statements_after': int(open_tx)}
        print('SIGTERM', result['sigterm'], flush=True)
        start_server()
        time.sleep(20)
        row = one('SELECT status,owner,requested_at,left(error,200),left(summary,200) FROM topo_run WHERE id=1')
        result['after_restart'] = [str(x) for x in row]; print('restart', result['after_restart'], flush=True)
finally:
    json.dump(result, open(os.path.join(out, 'measure.json'), 'w'), indent=2, default=str)
    if n:
        bench.remove(api, log=quiet); print('bench hosts removed', flush=True)
    print('items enabled again:', c_items.restore_items(conn), flush=True)
    if server_pid() is None: start_server()
