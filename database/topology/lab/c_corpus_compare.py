#!/usr/bin/env python3
# D109 (task 215): a frozen tool of the PHP-run era. It compares the PHP run with the C run on every walk of the corpus; the expected results of the C run are checked by expected_check.py corpus. It stays as the record of how it was checked; it is not run any more and it is not changed (README rule 8).
"""server/012 part 1: the vendor corpus (128 walks of topology-specs/corpus/librenms) through the native step, then the PHP full run against the C full run.

Usage: ZBX_TOKEN=... python3 c_corpus_compare.py OUTDIR [--files a,b] [--resume]
Per walk, on empty topo tables:
  1. corpus_walk.py makes the walk text (ifIndex.N = N added as in the stand `corpus`), the native step (step_golden/topo_step, the same C function the server
     runs) makes the rows of the sources device, ports, lldp, cdp. A source that the step rejects is listed with its message (not a difference).
  2. one host with trapper rules of the bench ("snapshots only"), the rows pushed with zabbix_sender, the snapshots waited for.
  3. PHP full run, wipe, C full run; the stored topology is compared by natural keys as c_full_compare.py does (nodes, keys, edges, observations, run_input
     and the summary counters).
One walk at a time: walks of different contributors can share anonymized identifiers. The host is removed after its walk; the topo tables are emptied at the
start and the end (R1 needs `labsim run R1 --reset` afterwards). Result: OUTDIR/<walk>.json and OUTDIR/corpus-comparison.json.
"""
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
opts = sys.argv[1:]
out = opts[0]
files = opts[opts.index('--files') + 1].split(',') if '--files' in opts else None
resume = '--resume' in opts
sys.argv = [sys.argv[0], 'corpus', out]
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..', 'corpus'))
import c_full_compare as cf
import corpus_walk
from labsim import bench, db, zbx
from labsim.corpus import IP_PREFIX          # the corpus net (task 199): the one constant

CORPUS = os.environ.get('TOPOLOGY_CORPUS', os.path.join(os.environ.get('TOPOLOGY_SPECS', '/media/sf_topology-specs'), 'corpus'))
STEP = os.path.join(HERE, '..', 'discovery', 'step_golden', 'topo_step')
SOURCES = ('device', 'ports', 'lldp', 'cdp')
cf.parse_args()
zapi = zbx.Api(cf.settings['zabbix']['url'])
quiet = lambda *x: None
scratch = os.path.join(out, 'walks')
os.makedirs(scratch, exist_ok=True)


def step_rows(walk_path):
    rows, rejected = {}, {}
    for source in SOURCES:
        p = subprocess.run([STEP, walk_path, source], capture_output=True, text=True, errors='replace')
        if p.returncode != 0:
            rejected[source] = (p.stdout.strip() or p.stderr.strip())[:300]
            continue
        data = json.loads(p.stdout)['data']
        if data:
            rows[source] = data
        else:
            rejected[source] = 'no rows'
    return rows, rejected


def stored_names(fp, sysname):
    """F-8: what a side stores for a system name of digits (the node names that equal it)."""
    found = []
    for key, node in fp['nodes'].items():
        if isinstance(node, dict) and sysname in [str(v) for v in node.values()]:
            found.append(key)
    return found


def one(path):
    name = os.path.basename(path)[:-len('.snmprec')]
    rec = {'walk': name}
    text = corpus_walk.convert_file(path, with_ifindex=True)
    walk_path = os.path.join(scratch, name + '.walk')
    with open(walk_path, 'w', encoding='utf-8', errors='surrogateescape') as f:
        f.write(text)
    m = re.search(r'^\.1\.3\.6\.1\.2\.1\.1\.5\.0 = STRING: "(.*)"$', text, re.M)
    rec['sysname'] = m.group(1) if m else None
    rows, rejected = step_rows(walk_path)
    rec['rows'] = {k: len(v) for k, v in rows.items()}
    rec['rejected'] = rejected
    os.unlink(walk_path)
    if not rows:
        rec['status'] = 'no_rows'
        return rec
    host = 'corpus-' + name.replace('_', '-')
    net = {'reporters': [{'host': host, 'ip': IP_PREFIX + '201', 'cdp': 'cdp' in rows}]}
    db.reset_topo(cf.conn); cf.conn.commit()
    try:
        bench.provision(zapi, None, net, log=quiet)
        time.sleep(8)       # the configuration cache reads the new trapper items every few seconds
        clock = int(time.time())
        bench.send({host: rows}, clock, log=quiet)
        bench.wait_snapshots(cf.conn, len(rows), clock, log=quiet, wait=120)
        php_summary, php, state = cf.run_pair()
        c = cf.fingerprint()
        diffs = []
        for table in ('nodes', 'keys', 'edges', 'observations', 'run_input'):
            diffs += cf.diff(php[table], c[table], table)
        diffs += cf.diff(cf.strip_summary(php_summary.get('summary')), cf.strip_summary(state.get('summary')), 'summary')
        rec.update({'status': 'ok', 'counts': {k: len(v) for k, v in php.items()}, 'differences': diffs,
                    'php_summary': php_summary.get('summary'), 'c_summary': state.get('summary')})
        if rec['sysname'] and rec['sysname'].isdigit():
            rec['f8'] = {'sysname': rec['sysname'], 'php_nodes': stored_names(php, rec['sysname']), 'c_nodes': stored_names(c, rec['sysname'])}
    except Exception as exc:
        rec.update({'status': 'error', 'error': '%s: %s' % (type(exc).__name__, str(exc)[:500])})
    finally:
        bench.remove(zapi, log=quiet)
    return rec


results = []
try:
    paths = sorted(os.path.join(CORPUS, 'librenms', f) for f in os.listdir(os.path.join(CORPUS, 'librenms')) if f.endswith('.snmprec'))
    for i, path in enumerate(paths, 1):
        name = os.path.basename(path)[:-len('.snmprec')]
        if files and name not in files:
            continue
        saved = os.path.join(out, name + '.json')
        if resume and os.path.exists(saved):
            results.append(json.load(open(saved)))
            continue
        t0 = time.time()
        rec = one(path)
        rec['seconds'] = round(time.time() - t0, 1)
        json.dump(rec, open(saved, 'w'), indent=1, default=str)
        results.append(rec)
        print('[%d/%d] %s: %s, differences %s, %.0fs' % (i, len(paths), name, rec['status'], len(rec.get('differences', [])) if rec['status'] == 'ok' else '-', rec['seconds']), flush=True)
finally:
    db.reset_topo(cf.conn); cf.conn.commit()
    bench.remove(zapi, log=quiet)
    json.dump({'walks': results}, open(os.path.join(out, 'corpus-comparison.json'), 'w'), indent=1, default=str)
    from collections import Counter
    print('statuses', dict(Counter(r['status'] for r in results)), 'walks with differences', sum(1 for r in results if r.get('differences')), flush=True)
