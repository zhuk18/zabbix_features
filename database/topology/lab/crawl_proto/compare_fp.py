#!/usr/bin/env python3
"""Compare two fingerprints of topo_equal.py (task 208): the reference (R1 step 0) and the result of a crawl. Host references (`rb`: host ids) and `matched` (reporter_self for a host
that reported itself first, manual for a host that the crawl associated) are masked on the Devices, since they must differ; every other difference is printed.
  compare_fp.py REF.json NEW.json"""
import json, sys

def load(p):
    return json.load(open(p))

def mask(x):
    x = json.loads(x)
    x['rb'] = bool(x.get('rb'))
    x['matched'] = bool(x.get('matched'))
    return json.dumps(x, sort_keys=True)

a, b = load(sys.argv[1]), load(sys.argv[2])
bad = 0
for k in ('devices', 'ports', 'edges', 'observations'):
    f = (lambda x: mask(x)) if k == 'devices' else (lambda x: json.dumps(x, sort_keys=True))
    sa, sb = {}, {}
    for x in a[k]:
        sa[f(x)] = sa.get(f(x), 0) + 1
    for x in b[k]:
        sb[f(x)] = sb.get(f(x), 0) + 1
    oa, ob = sorted(set(sa) - set(sb)), sorted(set(sb) - set(sa))
    print('%s: ref %d, new %d, only in ref %d, only in new %d' % (k, len(a[k]), len(b[k]), len(oa), len(ob)))
    for tag, rows in (('ref', oa), ('new', ob)):
        for r in rows[:8]:
            print('  only in %s: %s' % (tag, r[:260]))
    bad += len(oa) + len(ob)
print('counts', a['counts'], b['counts'])
sys.exit(1 if bad else 0)
