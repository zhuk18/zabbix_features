#!/usr/bin/env python3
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
    db.reset_topo(cf.conn); bench.provision(zapi, cfg, net, log=quiet); time.sleep(40)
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
    mark = os.path.getsize('/tmp/zabbix_profile.log')
    cf.run_c()
    log = open('/tmp/zabbix_profile.log', errors='replace')
    log.seek(mark)
    pid = None
    for line in open('/tmp/zabbix_profile.log', errors='replace'):
        if 'topology manager started' in line: pid = line.split(':')[0]
    cnt = collections.Counter(); first = {}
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
    total = sum(cnt.values())
    top = cnt.most_common(40)
    json.dump({'total': total, 'distinct': len(cnt), 'top': top}, open(out + '/profile.json', 'w'), indent=1)
    print('total statements', total, 'distinct', len(cnt), flush=True)
    for q, c in top[:15]: print(c, q, flush=True)
finally:
    bench.remove(zapi, log=quiet); print('bench hosts removed', flush=True)
    print('items enabled again:', c_items.restore_items(cf.conn), flush=True)
    subprocess.run(['pkill', '-TERM', '-x', 'zabbix_server'])
    while subprocess.run(['pgrep', '-x', 'zabbix_server'], capture_output=True).returncode == 0: time.sleep(2)
