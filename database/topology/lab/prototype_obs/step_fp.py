#!/usr/bin/env python3
"""Task 213 acceptance: `labsim run` with a fingerprint (topo_equal.py) of the stored topology after the ingest of every step.
  step_fp.py OUTDIR PREFIX SCENARIO [labsim run arguments]     (run from database/topology/lab; the fingerprints are OUTDIR/PREFIX-step<N>.json)
Reads nothing secret; only wraps runner.run_ingest."""
import os, subprocess, sys
LAB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, LAB)
from labsim import runner, __main__ as m
out, prefix = sys.argv[1], sys.argv[2]
os.makedirs(out, exist_ok=True)
orig, n = runner.run_ingest, [0]
def wrapped(settings):
    r = orig(settings)
    subprocess.run([sys.executable, os.path.join(LAB, 'topo_equal.py'), 'fingerprint', os.path.join(out, '%s-step%d.json' % (prefix, n[0]))], check=True, stdout=subprocess.DEVNULL)
    n[0] += 1
    return r
runner.run_ingest = wrapped
m.main(['--lab', os.path.join(LAB, 'stands/office/lab-office.yaml'), 'run'] + sys.argv[3:])
