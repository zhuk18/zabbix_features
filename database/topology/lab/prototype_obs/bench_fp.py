#!/usr/bin/env python3
"""Task 213 acceptance: B1 bench (N reporters, steps 0 to 2) with a fingerprint (topo_equal.py) after every step and the time of every run.
  bench_fp.py N OUTDIR PREFIX      (run from database/topology/lab; needs ZBX_TOKEN in the environment; removes the bench hosts at the end)
Writes OUTDIR/PREFIX-step<N>.json and OUTDIR/PREFIX-times.json (the wall seconds and the run summary of each step)."""
import json, os, subprocess, sys, time
LAB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, LAB)
from labsim import bench, db, model, zbx
n, out, prefix = int(sys.argv[1]), sys.argv[2], sys.argv[3]
os.makedirs(out, exist_ok=True)
lab = model.load_lab(None); settings = lab.settings
api = zbx.Api(settings['zabbix']['url']); conn = db.connect(settings)
cfg = bench.load_config(os.path.join(LAB, 'stands', 'bench', 'bench.yaml'), reporters=n); net = bench.generate(cfg)
quiet = lambda *x: None

def waited(net, rows):
    """The values that reach a rule: step 2 of the generator gives a CDP list to reporters that have no CDP rule (it is dropped by the server), so the wait is for the others."""
    has_cdp = {r['host'] for r in net['reporters'] if r['cdp']}
    return sum(1 for h, rules in rows.items() for k, l in rules.items() if not (k == 'cdp' and (not l or h not in has_cdp)))
times = []
try:
    db.reset_topo(conn); bench.provision(api, cfg, net, log=quiet); time.sleep(40)
    for step in (0, 1, 2):
        clock = int(time.time())
        rows = net['rows_at'](0 if step < 2 else 2)
        sent = bench.send(rows, clock, log=quiet)
        bench.wait_snapshots(conn, waited(net, rows), clock, log=quiet)
        r = bench.one_run(settings, step)
        times.append(r)
        print('step', step, r['wall_seconds'], r['summary'], flush=True)
        subprocess.run([sys.executable, os.path.join(LAB, 'topo_equal.py'), 'fingerprint', os.path.join(out, '%s-step%d.json' % (prefix, step))], check=True, stdout=subprocess.DEVNULL)
    json.dump(times, open(os.path.join(out, prefix + '-times.json'), 'w'), indent=1)
finally:
    bench.remove(api, log=quiet); print('bench hosts removed', flush=True)
