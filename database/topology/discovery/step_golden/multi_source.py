#!/usr/bin/env python3
"""The step with a list of sources (LLD spec 2.34 §4.2, §4.3, D121; task 223 part 2) on walks of the vendor corpus.

For each walk of expected/multi_source.json: the step with device,ports,lldp,cdp (the parameters of the template) and with each source alone. Checked: the rows of the list are the
rows of the four single-source results one after another, each with the {#TOPOLOGY.TYPE} of its source (a neighbor row has {#SOURCE} from the source alone already); the result per source
is that of the source alone, in the order of the parameter; and the committed fixture: rows per section and source, the results, and the SHA-256 of the output.
The corpus (GPLv3) is read at run time (corpus_walk.py, TOPOLOGY_CORPUS) and never copied here: the fixture keeps counts and a hash, not the rows.

  multi_source.py [--topo-step PATH] [--write]     --write rewrites the fixture from the step (the diff is the review)
"""
import argparse, collections, hashlib, json, os, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', '..', 'corpus'))
import corpus_walk  # noqa: E402

SOURCES = ['device', 'ports', 'lldp', 'cdp']
SECTION = {'device': 'device', 'ports': 'port', 'lldp': 'neighbor', 'cdp': 'neighbor'}
# both LLDP and CDP neighbors (two of them), and a walk with the device's own LLDP objects
WALKS = ['librenms/ciscosb_sg550x-8f8t', 'librenms/nxos_n3k-3064pq', 'librenms/voss_7432cq']
FIXTURE = os.path.join(HERE, 'expected', 'multi_source.json')

ap = argparse.ArgumentParser()
ap.add_argument('--topo-step', default=os.path.join(HERE, 'topo_step'))
ap.add_argument('--write', action='store_true')
a = ap.parse_args()
failures = checks = 0


def check(ok, what, detail=None):
    global failures, checks
    checks += 1
    failures += 0 if ok else 1
    print(('  ok: ' if ok else '  FAIL: ') + what + ('' if ok else ' ' + json.dumps(detail, default=str)[:500]))


def step(walk, source):
    r = subprocess.run([a.topo_step, walk, source], capture_output=True, text=True, errors='replace')
    if r.returncode != 0:
        raise SystemExit('the step fails on %s (%s): %s' % (walk, source, r.stdout.strip()[:300]))
    return r.stdout.strip()


fixture = {}
for name in WALKS:
    path = os.path.join(corpus_walk.CORPUS, name + '.snmprec')
    with tempfile.NamedTemporaryFile('w', suffix='.walk', delete=False, encoding='utf-8', errors='surrogateescape') as tmp:
        tmp.write(corpus_walk.convert_file(path))
    text = step(tmp.name, ','.join(SOURCES))
    several = json.loads(text)
    union, results = [], []
    for source in SOURCES:
        out = subprocess.run([a.topo_step, tmp.name, source], capture_output=True, text=True, errors='replace').stdout.strip()
        if 'holds no' in out:     # a source alone whose MIB is not there fails; in a list it gives no rows
            results.append({'source': source, 'mib': 'not_found', 'dropped': 0})
            continue
        one = json.loads(out)
        union += one['data']
        results += one['topology']['sources']
    os.unlink(tmp.name)
    rows = several['data']
    check(rows == union and rows, '%s: the rows are those of the four single-source results (%d)' % (name, len(union)), [len(rows), len(union)])
    check(several['topology'] == {'sources': results}, '%s: the result per source is that of the source alone' % name, several['topology'])
    check(all(r['{#TOPOLOGY.TYPE}'] == ('neighbor' if '{#SOURCE}' in r else r['{#TOPOLOGY.TYPE}']) and r['{#TOPOLOGY.TYPE}'] in SECTION.values() for r in rows),
          '%s: every row has its section, a neighbor row its source' % name)
    counts = collections.Counter(r['{#TOPOLOGY.TYPE}'] + (':' + r['{#SOURCE}'] if '{#SOURCE}' in r else '') for r in rows)
    fixture[name] = {'rows': dict(sorted(counts.items())), 'sources': results, 'sha256': hashlib.sha256(text.encode()).hexdigest()}

if a.write:
    with open(FIXTURE, 'w') as f:
        json.dump(fixture, f, indent=4)
        f.write('\n')
    print('wrote expected/multi_source.json')
else:
    with open(FIXTURE) as f:
        expected = json.load(f)
    for name in WALKS:
        check(fixture[name] == expected.get(name), '%s: equals the fixture' % name, [expected.get(name), fixture[name]])
check(any('neighbor:cdp' in v['rows'] and 'neighbor:lldp' in v['rows'] for v in fixture.values()), 'at least one walk has CDP and LLDP rows')
print('%s: %d checks' % ('OK' if not failures else 'FAILED %d of' % failures, checks))
sys.exit(1 if failures else 0)
