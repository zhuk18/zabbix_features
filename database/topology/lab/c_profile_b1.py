#!/usr/bin/env python3
# D109 (task 215): a frozen tool of the PHP-run era. It profiles the PHP run against the C run on B1; ended at the freeze point (215 part 1). It stays as the record of how it was checked; it is not run any more and it is not changed (README rule 8).
"""server/011 part 6 profile: the statements of the topology manager during a C run on B1 N, from a server log at DebugLevel=4
("query [txnlev:..] [...]" lines of the manager process), normalised (numbers and quoted values -> ?, IN lists and multi-row VALUES collapsed), counted.
Usage: ZBX_TOKEN=... CF_SERVER_ROOT=... python3 c_profile_b1.py N OUTDIR"""
import collections, json, os, re, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
n, out = int(sys.argv[1]), sys.argv[2]
sys.argv = [sys.argv[0], 'profile', out]
sys.path.insert(0, HERE)
import c_full_compare as cf
import c_items
from labsim import bench, db, zbx
cf.parse_args()
zapi = zbx.Api(cf.settings['zabbix']['url'])
cfg = bench.load_config(os.path.join(HERE, 'stands', 'bench', 'bench.yaml'), reporters=n); net = bench.generate(cfg)
quiet = lambda *x: None
root = os.environ['CF_SERVER_ROOT']
try:
    db.reset_topo(cf.conn); bench.provision(zapi, cfg, net, log=quiet); time.sleep(100)
    clock = int(time.time()); sent = bench.send(net['rows_at'](0), clock, log=quiet); bench.wait_snapshots(cf.conn, sent, clock, log=quiet)
    c_items.freeze_items(cf.conn)
    subprocess.run(['pkill', '-TERM', '-x', 'zabbix_server'])
    while subprocess.run(['pgrep', '-x', 'zabbix_server'], capture_output=True).returncode == 0: time.sleep(2)
    cf.wipe()
    open('/tmp/zabbix_profile.log', 'w').close()
    subprocess.Popen([root + '/src/zabbix_server/zabbix_server', '-f', '-c', '/tmp/zabbix_profile.conf'], cwd=root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    for _ in range(60):
        time.sleep(2)
        try: cf.api.call('topologyrun.get', {'output': 'extend'}); break
        except Exception: pass
    # the server starts a run of its own on the new data: let it end first, so that the log and the counters hold the one requested run
    for _ in range(300):
        if 'update topo_run set owner=' in open('/tmp/zabbix_profile.log', errors='replace').read(): break
        time.sleep(2)
    while cf.api.call('topologyrun.get', {'output': 'extend'})['status'] in ('1', '2'): time.sleep(2)
    time.sleep(12)
    cf.wipe()      # the requested run starts from empty tables, as in the measurement
    mark = os.path.getsize('/tmp/zabbix_profile.log')
    def counters():
        cur = cf.conn.cursor(); cur.execute("SHOW GLOBAL STATUS WHERE Variable_name IN ('Questions','Queries','Com_select','Com_insert','Com_update','Com_delete','Com_begin','Com_commit','Com_rollback','Com_set_option','Com_stmt_execute','Com_show_status')")
        value = {k: int(v) for k, v in cur.fetchall()}; cur.close(); return value
    c0 = counters()
    cf.run_c()
    c1 = counters()
    delta = {k: c1[k] - c0[k] for k in c1}
    q0, q1 = 0, delta['Questions']
    json.dump(delta, open(out + '/counters.json', 'w'), indent=1)
    print('status counters delta', delta, flush=True)
    log = open('/tmp/zabbix_profile.log', errors='replace')
    log.seek(mark)
    pid = None
    for line in open('/tmp/zabbix_profile.log', errors='replace'):
        if 'topology manager started' in line: pid = line.split(':')[0]
    cnt = collections.Counter(); first = {}; verbs = collections.Counter()
    rx = re.compile(r'query \[txnlev:\d+\] \[(.*)\]\s*$')
    for line in log:
        if not line.startswith(pid + ':'): continue
        m = rx.search(line)
        if not m: continue
        q = m.group(1)
        q = re.sub(r"'(?:[^'\\]|\\.|'')*'", "?", q); q = re.sub(r'\b\d+(\.\d+)?\b', '?', q)
        q = re.sub(r'\(\s*\?(\s*,\s*\?)*\s*\)', '(?)', q); q = re.sub(r'(\(\?\)\s*,\s*)+\(\?\)', '(?)...', q)
        q = re.sub(r'\s+', ' ', q)[:230]
        cnt[q] += 1
        verb = q.split(' ', 1)[0].lower(); verbs[verb] += 1
    total = sum(cnt.values())
    top = cnt.most_common(40)
    json.dump({'total': total, 'distinct': len(cnt), 'top': top}, open(out + '/profile.json', 'w'), indent=1)
    json.dump(dict(verbs), open(out + '/verbs.json', 'w'), indent=1); print('log verbs', dict(verbs), flush=True)
    print('total statements', total, 'distinct', len(cnt), 'Questions delta', q1 - q0, '(two Questions reads and the polling of this script are in it)', flush=True)
    for q, c in top[:15]: print(c, q, flush=True)
finally:
    bench.remove(zapi, log=quiet); print('bench hosts removed', flush=True)
    print('items enabled again:', c_items.restore_items(cf.conn), flush=True)
    subprocess.run(['pkill', '-TERM', '-x', 'zabbix_server'])
    while subprocess.run(['pgrep', '-x', 'zabbix_server'], capture_output=True).returncode == 0: time.sleep(2)
