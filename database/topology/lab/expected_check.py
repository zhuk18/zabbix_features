#!/usr/bin/env python3
"""Task 215 part 2 (D109): the expected results of the run, and the check against them.

The expected files are the stored topology (`topo_equal.py` fingerprint, the 213 format) after the C run at the freeze point, with the raw ids masked (expected/README.md).
One file per step: expected/<scenario>/step<N>.json (.json.gz when it is big), the corpus one per walk: expected/corpus/<walk>.json.

    expected_check.py SCENARIO [--step N]            compare the topology that is stored now (the `zabbix` database) with the expected step (default: the last step)
    expected_check.py SCENARIO [--step N] --run      bring the stand to each step (`labsim show ... --reset`, B1: `labsim bench run`, corpus: `labsim c1 run`), compare, take it down
    expected_check.py SCENARIO ... --write           the same, but write the expected files (a change of an expected file is a commit of its own, naming the task and the reason)
    expected_check.py SCENARIO ... --run --save DIR  the same, but write the masked fingerprints to DIR and compare nothing (to compare two executors: --diff DIR1 DIR2)
    expected_check.py --diff DIR1 DIR2               compare two folders of masked fingerprints file by file
    --run stops at its start when a monitored host with a topology template is not part of a stand (lab_guard.py) and names it; --disable-extra disables those hosts by the API for the run and enables them again at the end
Scenarios: R1 (steps 0 to 4), D1 (steps 0 to 10), S8, S9, S10, S12, S13, S14, S15 (their steps), decisions (ten operator cases on D1 step 3), B1 (the bench of 300 reporters, steps 0 to 2), corpus (the vendor corpus, one file per walk).
Exit 0 when equal, 1 when a difference (printed by natural key: the Device, Port or link signature), 2 for a usage or stand error.
D1 with `--run` is checked in one pass (task 220, D117 item 5): one stand, the steps one after another as `labsim show` runs them, the topology read after the run of each step; only step 0 starts from an empty
stand. Every other stepped scenario is stood up anew for each step.
Needs ZBX_TOKEN in the environment for `--run` (the stand and the C run use the API).
"""
import contextlib
import glob
import gzip
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
EXPECTED = os.path.join(HERE, 'expected')
PY = sys.executable
OFFICE = os.path.join('stands', 'office', 'lab-office.yaml')
BENCH = os.path.join('stands', 'bench', 'bench.yaml')
# the scenarios that the old comparison set compared PHP against C got their expected results in task 216 (decided by Dima 2026-12-16); `labsim show --step N` runs the steps 0 to N over its own stored
# topology, so D1 steps 1 to 5 are the old item D1inc, and S14 and S15 are S14inc and S15inc
STEPPED = {'R1': (5, OFFICE), 'D1': (11, None), 'S8': (5, None), 'S9': (2, None), 'S10': (4, None), 'S12': (5, None), 'S13': (2, None), 'S14': (3, None), 'S15': (3, None)}
SCENARIOS = dict({k: {'steps': n, 'lab': lab} for k, (n, lab) in STEPPED.items()}, B1={'steps': 3, 'lab': OFFICE}, corpus={}, decisions={})
ONE_PASS = ('D1',)
NAMED = ('corpus', 'decisions')      # their files are named (a walk, a case), not numbered
GZ_OVER = 256 * 1024      # a fingerprint over 256 KiB is stored gzipped (R1, D1: 450 KB; B1: 12 MB)
SECTIONS = ('devices', 'ports', 'edges', 'observations')

# the mask of task 213/214: the raw ids that a stand gets from the database (a Host or Proxy id in a signature, the rule id of an observation, the ids that name the run and the reporter of
# the cause of a replaced link). Everything else (the natural keys, the attributes, the counts) is compared as it is.
def _hash(m):
    """The masked id: `"#"` in the text of an entry (valid JSON); inside an escaped string (`\\"item\\": ...`) the same without quotes."""
    return m.group(1) + ('#' if m.group(1).lstrip().startswith('\\') or '\\"' in m.group(1) else '"#"')


MASKS = ((re.compile(r'\b(host|proxy):\d+'), r'\1:#'),
         (re.compile(r'\\?"_rport\\?": *\d+(?:, *)?'), ''),      # task 262 (D235, trial): the far Port that a result keeps for its row when it is gone
         (re.compile(r'\bport:\d+:'), 'port:#:'),      # the host id at the start of a Port key inside `merged_keys` (task 241)
         (re.compile(r'\bmanual:[0-9a-f]{32}'), 'manual:#'),      # the key of a manual Device is a random value made when the Device is created
         (re.compile(r'(\\?"item\\?": )\d+'), _hash),
         (re.compile(r'(\\?"at\\?": )\d+'), _hash),      # the clock time of an operator decision (task 216: duplicate_dismissed, shadow_ack)
        )
HASHED = re.compile(r'(": )#(?=[,}])')      # an entry stored before the mask gave valid JSON: `"item": #` -> `"item": "#"`


def mask_text(text):
    for rx, sub in MASKS:
        text = rx.sub(sub, text)
    return text


def mask(fp):
    """A fingerprint with the raw ids masked and every list sorted again (the masked values sort differently from the raw ones)."""
    out = {}
    for key, value in fp.items():
        if key in SECTIONS:
            out[key] = sorted(mask_text(i) for i in value)
        else:
            out[key] = value
    return out


def natural_key(section, entry):
    """The natural key of an entry of a fingerprint section, for the report of a difference."""
    d = json.loads(entry)
    if section == 'observations':
        return 'obs(%s;%s;%s)' % (d.get('ref'), d.get('remote'), d.get('local_port'))
    return d.get('sig')


def differences(expected, current):
    """Lines: the entries (by natural key) that are only in one side or differ, and the counts by outcome."""
    lines = []
    for section in SECTIONS:
        e, c = expected.get(section, []), current.get(section, [])
        if e == c:
            continue
        by_e, by_c = {}, {}
        for i in e:
            by_e.setdefault(natural_key(section, i), []).append(i)
        for i in c:
            by_c.setdefault(natural_key(section, i), []).append(i)
        for key in sorted(set(by_e) | set(by_c), key=str):
            a, b = sorted(by_e.get(key, [])), sorted(by_c.get(key, []))
            if a == b:
                continue
            if not a:
                lines.append('%s %s: only now (%d)' % (section, key, len(b)))
            elif not b:
                lines.append('%s %s: only expected (%d)' % (section, key, len(a)))
            else:
                da, db_ = json.loads(a[0]), json.loads(b[0])
                what = sorted(k for k in set(da) | set(db_) if da.get(k) != db_.get(k)) if len(a) == len(b) == 1 else ['count %d expected, %d now' % (len(a), len(b))]
                detail = '; '.join('%s: expected %s, now %s' % (k, json.dumps(da.get(k), sort_keys=True)[:200], json.dumps(db_.get(k), sort_keys=True)[:200]) for k in what if k in da or k in db_) if len(a) == len(b) == 1 else what[0]
                lines.append('%s %s: %s' % (section, key, detail))
    if expected.get('observations_by_outcome') != current.get('observations_by_outcome'):
        lines.append('observations_by_outcome: expected %s, now %s' % (expected.get('observations_by_outcome'), current.get('observations_by_outcome')))
    return lines


def path_of_file(base):
    """The stored file of an expected fingerprint (base without the extension): the gzipped one when it is there."""
    return base + '.json.gz' if os.path.exists(base + '.json.gz') else base + '.json'


def path_of(scenario, name):
    base = os.path.join(EXPECTED, scenario, name)
    return base + '.json.gz' if os.path.exists(base + '.json.gz') else base + '.json'


def load(path):
    opener = gzip.open if path.endswith('.gz') else open
    with opener(path, 'rt', encoding='utf-8') as f:
        data = json.load(f)
    for key in SECTIONS:
        if key in data:
            data[key] = sorted(mask_text(HASHED.sub(r'\1"#"', i)) for i in data[key])      # idempotent: a file made with an older mask is masked again
    return data


def store(path_base, fp):
    """The masked fingerprint as sorted, indented JSON (a readable diff in git); gzipped when it is big."""
    text = json.dumps(fp, sort_keys=True, indent=0, ensure_ascii=False) + '\n'
    for old in (path_base + '.json', path_base + '.json.gz'):
        if os.path.exists(old):
            os.unlink(old)
    os.makedirs(os.path.dirname(path_base), exist_ok=True)
    if len(text) > GZ_OVER:
        with gzip.GzipFile(path_base + '.json.gz', 'wb', mtime=0) as f:      # mtime 0: the same bytes for the same content
            f.write(text.encode('utf-8'))
    else:
        with open(path_base + '.json', 'w', encoding='utf-8') as f:
            f.write(text)


def current_fingerprint():
    import topo_equal
    conn = topo_equal._conn()
    try:
        return mask(topo_equal.fingerprint(conn))
    finally:
        conn.close()


def labsim(lab, *args, check=True, env=None):
    cmd = (os.environ.get('EXPECTED_LABSIM', '').split() or [PY, '-m', 'labsim']) + (['--lab', lab] if lab else []) + list(args)
    p = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True, env=env)
    if check and p.returncode != 0:
        raise SystemExit('error: %s failed (%d): %s' % (' '.join(cmd[2:]), p.returncode, (p.stderr or p.stdout).strip()[-400:]))
    return p


@contextlib.contextmanager
def runs_stopped():
    """The stop of the automatic runs for the time of a check: that of the runner (`runner.automatic_runs_stopped`, lab spec 8.2). The runs requested inside it keep it
    (`run_ingest(keep_stopped=True)`), also those of a `labsim` child (task 221 part 2)."""
    from labsim import db, model, runner
    conn = db.connect(model.load_lab(None).settings)
    try:
        with runner.automatic_runs_stopped(conn, lambda *a: print(*a, file=sys.stderr, flush=True)):
            yield
    finally:
        conn.close()


def decision_fingerprints():
    """Task 216: the operator decisions of the old comparison set (c_decision_compare.py, its cases and its actions) with the C run only, on D1 step 3. Per case: empty topology and decisions, a run, the
    actions, a run; a second run must change nothing. Yields (case, masked fingerprint)."""
    import c_decision_compare as dc
    cf = dc.cf
    from labsim import ctl, model, runner, zbx
    settings = model.load_lab(None).settings
    cf.run_c = lambda: runner.run_ingest(settings, keep_stopped=True)      # three cases run once between their actions
    labsim(None, 'down', check=False)
    with runs_stopped():
        labsim(None, 'show', 'D1', '--step', '3', '--reset')
        # D255: two cases change stored rows of two hosts, and `show` leaves the intervals of the template; a poll between the two runs of a case writes the real rows back. No polls during the check.
        with open(os.path.join(ctl.DATA_DIR, 'D1', 'manifest.json'), encoding='utf-8') as f:
            stand = sorted(json.load(f)['devices'])
        log = lambda *a: print(*a, file=sys.stderr, flush=True)
        try:
            zbx.suspend_schedule(cf.api, zbx.masters(cf.api, stand), runner.SCHEDULE_FILE, log)
            # model 8.3: of two claims the one of the row that appeared last wins, in whole seconds. Two cases have such claims, so the second in which the hosts' rows were first stored
            # would decide the result: give all rows one `first_seen`, then the port's own row wins every time (task 263 part 2 item 6)
            dc.ex('UPDATE topo_lld_row SET first_seen=(SELECT m FROM (SELECT MIN(first_seen) AS m FROM topo_lld_row) x)')
            with tempfile.TemporaryDirectory() as tmp:
                cf.OUT = tmp
                for name, case in dc.CASES.items():
                    cf.wipe()
                    dc.ex('DELETE FROM topo_decision')
                    cf.run_c()
                    pre_sql, actions = case()
                    for sql in pre_sql:
                        dc.ex(sql)
                    refused = [r for r in dc.actions_tool(actions) if not r['ok']]
                    if refused:
                        raise SystemExit('error: decisions %s: an action was refused: %s' % (name, refused))
                    cf.run_c()
                    fp = current_fingerprint()
                    cf.run_c()
                    again = differences(fp, current_fingerprint())
                    if again:
                        raise SystemExit('error: decisions %s: a second run changes the result: %s' % (name, again[:3]))
                    yield name, fp
        finally:
            dc.ex('DELETE FROM topo_decision')
            zbx.restore_schedule(cf.api, runner.SCHEDULE_FILE, log)
            labsim(None, 'down', check=False)


def show_dump(directory, scenario, last):
    """`labsim show SCENARIO --step LAST --reset` in this process, with the topology read after the run of every step: DIRECTORY/step<N>.json. `labsim` itself is not changed: its `run_ingest` (one user
    request of the C run per step, waited for) is wrapped."""
    from labsim import __main__ as cli, runner
    real, done = runner.run_ingest, []

    def dumping(*args, **kwargs):
        result = real(*args, **kwargs)
        with open(os.path.join(directory, 'step%d.json' % len(done)), 'w', encoding='utf-8') as f:
            json.dump(current_fingerprint(), f)
        done.append(1)
        return result

    runner.run_ingest = dumping
    lab = SCENARIOS[scenario].get('lab')
    code = cli.main((['--lab', lab] if lab else []) + ['show', scenario, '--step', str(last), '--reset'])
    if not code and len(done) != last + 1:
        print('error: %d runs for %d steps' % (len(done), last + 1), file=sys.stderr)
        return 2
    return code


def one_pass_fingerprints(scenario, steps):
    lab = SCENARIOS[scenario]['lab']
    with tempfile.TemporaryDirectory() as tmp:
        labsim(lab, 'down', check=False)
        with runs_stopped():
            try:
                p = subprocess.run([PY, os.path.abspath(__file__), '--show-dump', tmp, scenario, str(max(steps))], cwd=HERE, capture_output=True, text=True)
                if p.returncode != 0:
                    raise SystemExit('error: show %s failed (%d): %s' % (scenario, p.returncode, (p.stderr or p.stdout).strip()[-400:]))
            finally:
                labsim(lab, 'down', check=False)
        for n in steps:
            with open(os.path.join(tmp, 'step%d.json' % n), encoding='utf-8') as f:
                yield 'step%d' % n, json.load(f)


class Failed(str):
    """In place of a fingerprint: why a walk of the corpus gave none (or must not be compared)."""


def walk_results(result, asked):
    """{walk: Failed} of the walks of a C1 result file that are not `ok`, and of the asked walks that have no record."""
    with open(result) as f:
        walks = {w['file']: w for w in json.load(f)['walks']}
    failed = {name: Failed('%s: %s' % (w.get('status'), str(w.get('error') or w.get('errors'))[:300])) for name, w in walks.items() if w.get('status') != 'ok'}
    failed.update({name: Failed('no record in the C1 result (no walk of this name?)') for name in asked or () if name not in walks})
    return failed


def step_fingerprints(scenario, steps):
    """Yield (name, masked fingerprint) of the C run for each step; a scenario of the stepped kind is stood up, read and put down at every step."""
    spec = SCENARIOS[scenario]
    if scenario == 'decisions':
        yield from decision_fingerprints()
    elif scenario in ONE_PASS:
        yield from one_pass_fingerprints(scenario, steps)
    elif scenario in STEPPED:
        for n in steps:
            labsim(spec['lab'], 'down', check=False)
            with runs_stopped():
                labsim(spec['lab'], 'show', scenario, '--step', str(n), '--reset')
                try:
                    yield 'step%d' % n, current_fingerprint()
                finally:
                    labsim(spec['lab'], 'down', check=False)
    elif scenario == 'B1':
        with tempfile.TemporaryDirectory() as tmp:
            labsim(spec['lab'], 'down', check=False)
            env = dict(os.environ, BENCH_FP_DIR=tmp)
            with runs_stopped():
                labsim(spec['lab'], 'bench', 'run', BENCH, '--reporters', '300', '--name', 'expected-check', env=env)
            for n in steps:
                with open(os.path.join(tmp, 'b1-step%d.json' % n)) as f:
                    yield 'step%d' % n, mask(json.load(f))
    else:
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, C1_FP_DIR=tmp)
            with runs_stopped():      # task 216: a run of the server itself in a walk makes C1 refuse the walk
                labsim(None, 'c1', 'run', '--result', os.path.join(tmp, 'C1.json'), *(['--files', ','.join(steps)] if steps else []), env=env)
            failed = walk_results(os.path.join(tmp, 'C1.json'), steps)      # C1 goes on after a failed walk and exits 0 (task 240_fix)
            yield from sorted(failed.items())
            for p in sorted(glob.glob(os.path.join(tmp, '*.fp.json'))):
                name = os.path.basename(p)[:-len('.fp.json')]
                if name not in failed:
                    with open(p) as f:
                        yield name, mask(json.load(f))


def diff_dirs(a, b):
    names = lambda d: {re.sub(r'\.json(\.gz)?$', '', os.path.basename(p)) for p in glob.glob(os.path.join(d, '*.json*'))}
    bad, total = 0, 0
    for name in sorted(names(a) | names(b)):
        pa, pb = [next(iter(glob.glob(os.path.join(d, name + '.json*'))), None) for d in (a, b)]
        total += 1
        if not pa or not pb:
            print('%s: only in %s' % (name, a if pa else b))
            bad += 1
            continue
        lines = differences(load(pa), load(pb))
        if lines:
            bad += 1
            print('%s: DIFFERENT' % name)
            for l in lines[:10]:
                print('   ', l)
        else:
            print('%s: equal' % name)
    print('%d of %d equal' % (total - bad, total))
    return 1 if bad else 0


def main(argv):
    if argv[:1] == ['--show-dump'] and len(argv) == 4:      # the child process of one_pass_fingerprints()
        return show_dump(argv[1], argv[2], int(argv[3]))
    if argv[:1] == ['--diff'] and len(argv) == 3:
        return diff_dirs(argv[1], argv[2])
    if not argv or argv[0] not in SCENARIOS:
        print(__doc__)
        return 2
    scenario = argv[0]
    step = int(argv[argv.index('--step') + 1]) if '--step' in argv else None
    files = argv[argv.index('--files') + 1].split(',') if '--files' in argv else None
    save = argv[argv.index('--save') + 1] if '--save' in argv else None
    run, write = '--run' in argv or bool(save), '--write' in argv
    if write:
        run = True
    if scenario in NAMED:
        names = files
    else:
        count = SCENARIOS[scenario]['steps']
        names = list(range(count)) if step is None and run else [step if step is not None else count - 1]
        if names and max(names) >= count:
            print('%s has steps 0 to %d' % (scenario, count - 1))
            return 2
    if run:
        if not os.environ.get('ZBX_TOKEN'):
            print('ZBX_TOKEN is not set')
            return 2
        # task 229 (D131 item 10): a monitored host that no stand owns changes the result; stop, or with --disable-extra disable it for the run and enable it again at the end
        import lab_guard
        if '--disable-extra' in argv:
            import atexit
            import signal
            if lab_guard.main(['disable']):
                return 2
            atexit.register(lab_guard.main, ['enable'])
            signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
        elif lab_guard.main(['check']):
            return 2
        results = step_fingerprints(scenario, names)
    else:
        if scenario in NAMED:
            print('%s is checked with --run' % scenario)
            return 2
        results = iter([('step%d' % names[0], current_fingerprint())])
    bad, total = 0, 0
    if save:
        os.makedirs(save, exist_ok=True)
        for old in glob.glob(os.path.join(save, '*.json')) + glob.glob(os.path.join(save, '*.json.gz')):      # a case that fails saves nothing: a file of an earlier run must not stand in for it (D255)
            os.remove(old)
    for name, fp in results:
        total += 1
        if isinstance(fp, Failed):      # neither compared nor stored
            bad += 1
            print('%s %s: FAILED (%s)' % (scenario, name, fp))
            continue
        if save:
            store(os.path.join(save, name), fp)
            print('%s %s: saved' % (scenario, name))
        elif write:
            store(os.path.join(EXPECTED, scenario, name), fp)
            print('%s %s: written (%s)' % (scenario, name, ', '.join('%s %d' % (k, v) for k, v in fp['counts'].items())))
        else:
            path = path_of(scenario, name)
            if not os.path.exists(path):
                print('%s %s: no expected file (%s)' % (scenario, name, os.path.relpath(path, HERE)))
                bad += 1
                continue
            lines = differences(load(path), fp)
            if lines:
                bad += 1
                print('%s %s: DIFFERENT (%d differences)' % (scenario, name, len(lines)))
                for l in lines[:40]:
                    print('   ', l)
            else:
                print('%s %s: equal (%s)' % (scenario, name, ', '.join('%s %d' % (k, v) for k, v in fp['counts'].items())))
    if not total:      # task 240_fix: "0 of 0 equal" is not a pass
        print('%s: nothing was compared' % scenario)
        return 1
    if not save and not write:
        print('%s: %d of %d equal' % (scenario, total - bad, total))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
