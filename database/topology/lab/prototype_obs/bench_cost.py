#!/usr/bin/env python3
"""Task 213 acceptance, cost on B1 (MariaDB): the run's time warm and cold (3 each) and the cost of the LLD values (statements and row writes of MariaDB per value).
  bench_cost.py N OUT.json     (from database/topology/lab; ZBX_TOKEN in the environment; the bench hosts are removed at the end; the database `zabbix` is only read, the cold filler is a table in the scratch database topo_h_scratch)
Phases: step 0 values (everything new), the same values again (same data), step 2 values (5 % of the cables moved), then 3 warm and 3 cold runs of the PHP run.
The LLD numbers are the differences of the global counters of MariaDB (Com_insert, Com_update, Com_delete, Com_select, Com_commit, Handler_write/update/delete (row writes; they include the rows of internal temporary tables), Innodb_os_log_written (redo bytes)) over the push and the wait for the values, minus the idle rate of the same time before the push."""
import json, os, subprocess, sys, time
LAB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, LAB)
from labsim import bench, db, model, zbx
n, out = int(sys.argv[1]), sys.argv[2]
lab = model.load_lab(None); settings = lab.settings
api = zbx.Api(settings['zabbix']['url']); conn = db.connect(settings)
cfg = bench.load_config(os.path.join(LAB, 'stands', 'bench', 'bench.yaml'), reporters=n); net = bench.generate(cfg)
quiet = lambda *x: None

def waited(net, rows):
    """The values that reach a rule: step 2 of the generator gives a CDP list to reporters that have no CDP rule (it is dropped by the server), so the wait is for the others."""
    has_cdp = {r['host'] for r in net['reporters'] if r['cdp']}
    return sum(1 for h, rules in rows.items() for k, l in rules.items() if not (k == 'cdp' and (not l or h not in has_cdp)))
KEYS = ['Com_insert', 'Com_update', 'Com_delete', 'Com_select', 'Com_commit', 'Handler_write', 'Handler_update', 'Handler_delete', 'Innodb_os_log_written']
def counters():
    cur = conn.cursor(); cur.execute('SHOW GLOBAL STATUS'); d = {k: int(v) for k, v in cur.fetchall() if k in KEYS}; conn.commit(); return d
def delta(a, b): return {k: b[k] - a[k] for k in KEYS}
def push(step_rows):
    clock = int(time.time()); a = counters(); t = time.time()
    sent = bench.send(step_rows, clock, log=quiet); bench.wait_snapshots(conn, waited(net, step_rows), clock, log=quiet)
    time.sleep(5); return {'values': sent, 'seconds': round(time.time() - t, 1), 'delta': delta(a, counters())}
def idle(seconds):
    a = counters(); time.sleep(seconds); return delta(a, counters())
def cold():
    # evict the 128 MB buffer pool with a scratch table scanned just before (as h_check/scratch.py)
    sc = db.connect(settings); cur = sc.cursor(); cur.execute('CREATE DATABASE IF NOT EXISTS topo_h_scratch'); cur.execute('USE topo_h_scratch')
    cur.execute('CREATE TABLE IF NOT EXISTS filler (id INT AUTO_INCREMENT PRIMARY KEY, pad VARCHAR(1000) NOT NULL) ENGINE=InnoDB')
    cur.execute('SELECT COUNT(*) FROM filler'); 
    if cur.fetchone()[0] == 0: cur.execute('INSERT INTO filler (pad) SELECT REPEAT(MD5(seq), 30) FROM seq_1_to_300000'); sc.commit()
    cur.execute('SELECT SUM(LENGTH(pad)) FROM filler'); cur.fetchall(); cur.execute('SELECT SUM(LENGTH(pad)) FROM filler'); cur.fetchall(); sc.close()
res = {'reporters': n}
try:
    db.reset_topo(conn); bench.provision(api, cfg, net, log=quiet); time.sleep(40)
    res['idle_30s'] = idle(30)
    res['step0_values'] = push(net['rows_at'](0))
    res['same_values'] = push(net['rows_at'](0))
    res['step2_values'] = push(net['rows_at'](2))
    runs = {'warm': [], 'cold': []}
    for i in range(3):
        runs['warm'].append(bench.one_run(settings, 'warm%d' % i)['wall_seconds'])
    for i in range(3):
        cold(); runs['cold'].append(bench.one_run(settings, 'cold%d' % i)['wall_seconds'])
    res['runs'] = runs
    cur = conn.cursor(); cur.execute('SELECT COUNT(*) FROM topo_lld_snapshot'); res['headers'] = cur.fetchone()[0]
    try:
        cur.execute('SELECT COUNT(*) FROM topo_lld_row'); res['rows'] = cur.fetchone()[0]
    except Exception: res['rows'] = None
    cur.execute("SELECT table_name, ROUND((data_length+index_length)/1048576,2) FROM information_schema.tables WHERE table_schema='zabbix' AND table_name IN ('topo_lld_snapshot','topo_lld_row','topo_observations')")
    res['sizes_mb'] = {a: float(b) for a, b in cur.fetchall()}
finally:
    bench.remove(api, log=quiet)
    json.dump(res, open(out, 'w'), indent=1); print(json.dumps(res, indent=1))
