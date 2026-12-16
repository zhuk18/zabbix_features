#!/usr/bin/env python3
# D109 (task 215): a frozen tool of the PHP-run era. It keeps a PHP state and a C state over the steps and compares them; ended at the freeze point (215 part 1). It stays as the record of how it was checked; it is not run any more and it is not changed (README rule 8).
"""server/011 part 4, incremental runs: a stand goes through steps; PHP and C each keep their OWN stored topology and run over it
after every step; the two results are compared after each step (a repeated C run over the same step must change nothing: P1).

Usage: ZBX_TOKEN=... python3 c_incremental.py SCENARIO FIRST LAST OUTDIR [--lab FILE]
Each step: `labsim show SCENARIO --step N --reset` puts the stand at step N (the reset clears the topo_* tables; the engine states are
saved here and put back before each run), then PHP over the saved PHP state, C over the saved C state.
"""
import json, os, subprocess, sys

scenario, first, last, outdir = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
lab = []
if '--lab' in sys.argv:
    lab = ['--lab', sys.argv[sys.argv.index('--lab') + 1]]
sys.argv = [sys.argv[0], scenario, outdir]
import c_full_compare as cf
cf.parse_args()
TABLES = ('topo_nodes', 'topo_edges', 'topo_identity_keys', 'topo_observations', 'topo_run_input')
PY = sys.executable
HERE = os.path.dirname(os.path.abspath(__file__))


def save():
    cur = cf.conn.cursor()
    data = {}
    for t in TABLES:
        cur.execute(f'SELECT * FROM {t}')
        data[t] = (cur.column_names, cur.fetchall())
    cf.conn.commit()
    return data


def restore(data):
    cf.wipe()
    cur = cf.conn.cursor()
    cur.execute('SET FOREIGN_KEY_CHECKS=0')
    for t in ('topo_nodes', 'topo_edges', 'topo_identity_keys', 'topo_observations', 'topo_run_input'):
        names, rows = data[t]
        if rows:
            cols = ','.join('`%s`' % n for n in names)
            cur.executemany(f'INSERT INTO {t} ({cols}) VALUES ({",".join(["%s"] * len(names))})', rows)
    cur.execute('SET FOREIGN_KEY_CHECKS=1')
    cf.conn.commit()


def empty():
    return {t: ([], []) for t in TABLES}


def changed(a, b):
    return cf.diff(a, b, '')


php_state = c_state = empty()
results = []
for step in range(first, last + 1):
    for attempt in range(4):
        # server/014: `labsim show` refuses to start while the stand of the step before is up ("the stand lab is up; stop it first"), and the old state would be compared again; down first
        subprocess.run([PY, '-m', 'labsim'] + lab + ['down'], capture_output=True, text=True, cwd=HERE)
        r = subprocess.run([PY, '-m', 'labsim'] + lab + ['show', scenario, '--step', str(step), '--reset'], capture_output=True, text=True, cwd=HERE)
        if r.returncode != 0:
            raise SystemExit('labsim show %s --step %d failed: %s' % (scenario, step, (r.stderr or r.stdout)[-300:]))
        sig = cf.snap_sig()
        restore(php_state)
        ps = cf.run_php()
        php = cf.fingerprint(); php_new = save()
        restore(c_state)
        cs = cf.run_c()
        c = cf.fingerprint(); c_new = save()
        if cf.snap_sig() == sig:
            break
        print('snapshots changed: again', flush=True)
    differences = []
    for table in ('nodes', 'keys', 'edges', 'observations', 'run_input'):
        differences += cf.diff(php[table], c[table], table)
    differences += cf.diff(cf.strip_summary(ps.get('summary')), cf.strip_summary(cs.get('summary')), 'summary')
    # P1: C again over its own result
    restore(c_new)
    cf.run_c()
    again = cf.fingerprint()
    p1 = [d for t in ('nodes', 'keys', 'edges', 'observations', 'run_input') for d in cf.diff(c[t], again[t], t)]
    counts = {k: len(v) for k, v in php.items()}
    print(f'{scenario} step {step}: rows {counts}; differences {len(differences)}; P1 (C again) changes {len(p1)}', flush=True)
    # server/014 part 2: a case that supersedes must show it: the links with the cause fields (task 176: superseded_by, superseded_run, superseded_reporter), each executor over its own result
    def caused(rows):
        return sum(1 for a in rows['edges'].values() if all(k in a for k in ('superseded_by', 'superseded_run', 'superseded_reporter')))
    print(f'{scenario} step {step}: superseded links with the cause: PHP {caused(php)}, C {caused(c)}', flush=True)
    for d in differences[:20]:
        print(json.dumps(d, default=str)[:500])
    results.append({'step': step, 'rows': counts, 'differences': differences, 'p1': p1[:50]})
    php_state, c_state = php_new, c_new
    json.dump(results, open(os.path.join(outdir, f'incremental-{scenario}.json'), 'w'), indent=2, default=str)
