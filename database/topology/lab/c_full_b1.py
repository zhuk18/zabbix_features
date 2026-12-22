#!/usr/bin/env python3
# D109 (task 215): a frozen tool of the PHP-run era. It runs B1 with the PHP run and the C run and compares them; ended at the freeze point (215 part 1). It stays as the record of how it was checked; it is not run any more and it is not changed (README rule 8).
"""Provision bench B1 (N reporters, snapshots only) and run c_full_compare.py on it.

Usage: ZBX_TOKEN=... python3 c_passa_b1.py N OUTDIR   (needs a running server with StartTopologyManagers=1)
Removes the bench hosts at the end. The items it disabled are enabled again at the end (c_items.py); R1 itself needs `labsim run R1 --reset` only if the stand was changed by something else.
"""
import os, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import c_items
from labsim import bench, db, model, zbx
n, out = int(sys.argv[1]), sys.argv[2]
lab = model.load_lab(None); settings = lab.settings
api = zbx.Api(settings['zabbix']['url']); conn = db.connect(settings)
cfg = bench.load_config(os.path.join(HERE, 'stands', 'bench', 'bench.yaml'), reporters=n); net = bench.generate(cfg)
quiet = lambda *x: None
try:
    db.reset_topo(conn); bench.provision(api, cfg, net, log=quiet); time.sleep(40)
    clock = int(time.time()); sent = bench.send(net['rows_at'](0), clock, log=quiet); bench.wait_snapshots(conn, sent, clock, log=quiet)
    # the live stand must not refresh its snapshots between the PHP and the C run: its non-trapper items are disabled (restored exactly, in the finally below)
    c_items.freeze_items(conn)
    print('B1 ready', flush=True)
    subprocess.run([sys.executable, os.path.join(HERE, 'c_full_compare.py'), 'B1-%d' % n, out], check=False)
finally:
    bench.remove(api, log=quiet); print('bench hosts removed', flush=True)
    print('items enabled again:', c_items.restore_items(conn), flush=True)
