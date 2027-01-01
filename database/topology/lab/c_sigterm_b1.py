#!/usr/bin/env python3
"""server/011 part 5: SIGTERM to the server while the processor is in Resolve, on B1 N.
Usage: ZBX_TOKEN=... CF_SERVER_ROOT=... [CF_SIG=TERM|KILL] [CF_STAGE='"resolve"'|'"stage":"passB"'] python3 c_sigterm_b1.py N OUTDIR
(server/012: the crash mark is the row of topo_run_mark; with CF_SIG=KILL the server is killed at that stage and the crash is detected by the next start)
After the stop: topo_run state, the log, the time from SIGTERM to exit; then the server is started again, a C run is made over what the stop
left, and it is compared with a C run from empty tables (as c_crash_after.py)."""
import json, os, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
n, out = int(sys.argv[1]), sys.argv[2]
sys.argv = [sys.argv[0], 'sigterm', out]
sys.path.insert(0, HERE)
import c_full_compare as cf
import c_items
from labsim import bench, db, model, zbx
cf.parse_args()
settings = cf.settings
zapi = zbx.Api(settings['zabbix']['url'])
cfg = bench.load_config(os.path.join(HERE, 'stands', 'bench', 'bench.yaml'), reporters=n); net = bench.generate(cfg)
quiet = lambda *x: None
cur = cf.conn.cursor()
os.environ['CF_STOP_SERVER'] = '1'
try:
    db.reset_topo(cf.conn); bench.provision(zapi, cfg, net, log=quiet); time.sleep(40)
    clock = int(time.time()); sent = bench.send(net['rows_at'](0), clock, log=quiet); bench.wait_snapshots(cf.conn, sent, clock, log=quiet)
    c_items.freeze_items(cf.conn)
    cf.wipe()
    start = int(time.time())
    cf.api.call('topologyrun.request', {})
    while True:
        cur.execute("SELECT r.status, m.crash_mark FROM topo_run r LEFT JOIN topo_run_mark m ON m.id=1 WHERE r.id=1"); row = cur.fetchone(); cf.conn.commit()
        if row[0] == 'running' and row[1] and os.environ.get('CF_STAGE', '"resolve"') in row[1]:
            break
        if row[0] not in ('requested', 'running', 'idle') and int(time.time()) - start > 60:
            break
        time.sleep(0.2)
    t0 = time.time()
    print('in Resolve, mark:', row[1][:100], flush=True)
    subprocess.run(['pkill', '-' + os.environ.get('CF_SIG', 'TERM'), '-x', 'zabbix_server'])
    if os.environ.get('CF_SIG') == 'KILL':
        subprocess.run(['pkill', '-KILL', '-f', 'zabbix_server: '])
    while subprocess.run(['pgrep', '-x', 'zabbix_server'], capture_output=True).returncode == 0:
        time.sleep(0.5)
    print('server stopped %.1f s after SIGTERM' % (time.time() - t0), flush=True)
    cur.execute('SELECT status,owner,error,crash_mark IS NOT NULL FROM topo_run WHERE id=1'); print('topo_run after the stop:', cur.fetchone(), flush=True); cf.conn.commit()
    cur.execute('SELECT COUNT(*) FROM topo_nodes'); print('nodes', cur.fetchone(), flush=True); cf.conn.commit()
    os.system("grep -i 'topology' /tmp/zabbix_server.log | grep -v 'slow query' | tail -n 5 | cut -c1-300")
    cf.server_start()
    time.sleep(8)
    cur.execute('SELECT status,error,left(crash_mark,160) FROM topo_run WHERE id=1'); print('topo_run after the next start:', cur.fetchone(), flush=True); cf.conn.commit()
    cf.run_c()
    after = cf.fingerprint()
    cf.wipe(); cf.run_c(); clean = cf.fingerprint()
    d = []
    for t in ('nodes', 'keys', 'edges', 'observations', 'run_input'):
        d += cf.diff(clean[t], after[t], t)
    TS = ('first_seen', 'last_seen', 'last_seen_src', 'last_seen_dst', 'last_seen_port', 'updated_at')
    print('rows', {k: len(v) for k, v in clean.items()}, 'differences', len(d), 'without timestamp fields', len([e for e in d if e['path'].rsplit('/', 1)[-1] not in TS]))
    json.dump(d, open(out + '/sigterm-diff.json', 'w'), indent=1, default=str)
finally:
    bench.remove(zapi, log=quiet); print('bench hosts removed', flush=True)
    print('items enabled again:', c_items.restore_items(cf.conn), flush=True)
