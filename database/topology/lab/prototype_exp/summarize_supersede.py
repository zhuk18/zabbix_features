#!/usr/bin/env python3
"""Task 211: tables from the json of supersede.py: per scenario and variant (+obs, +supersede), per lifetime: the mean count of each class per step (over modes and orders), equality (a) against the run's
active graph and (b) relaxed (full / dependency, in % of step records), the share of step records with neither retention_lost nor double_on_port, and the cross-owner writes per step (mean).
  summarize_supersede.py FILE [--variant V] [--totals]       --totals: one table per variant over all scenarios (the share of scenarios x lifetimes with no retention_lost and no double_on_port in every record)"""
import json, os, sys
from collections import defaultdict
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from lifecycle import CLASSES, LIFETIMES, MODES  # noqa: E402

args = [a for a in sys.argv[1:] if not a.startswith('--')]
variant_only = sys.argv[sys.argv.index('--variant') + 1] if '--variant' in sys.argv else None
data = json.load(open(args[0]))
agg = defaultdict(lambda: {'n': 0, 'c': defaultdict(int), 'both0': 0, 'writes': 0, 'bad': 0, 'mode': defaultdict(lambda: [0, 0, 0])})
for key, recs in data.items():
    s, v, lt, m, o = key.split('|')
    if variant_only and v != variant_only:
        continue
    x = agg[(s, v, int(lt))]
    for r in recs:
        x['n'] += 1
        for k, n in r['classes'].items():
            x['c'][k] += n
        ok = not r['classes'].get('retention_lost') and not r['classes'].get('double_on_port')
        x['both0'] += ok
        x['bad'] += not ok
        x['writes'] += r['writes']
        mm = x['mode'][m]
        mm[0] += 1
        mm[1] += r['equal_a']
        mm[2] += r['equal_b']
scen = [s for s in ('R1', 'S1', 'S2', 'S3', 'S4', 'S7', 'S10', 'S12', 'S14', 'S15') if any(k[0] == s for k in agg)]
if '--totals' in sys.argv:
    print('| variant | lifetime | scenarios with no retention_lost and no double_on_port in every record | records with either | retention_lost per step | double_on_port per step | cross-owner writes per step |')
    print('|---|---|---|---|---|---|---|')
    for v in sorted({k[1] for k in agg}):
        for lt in LIFETIMES:
            xs = [agg[(s, v, lt)] for s in scen if (s, v, lt) in agg]
            clean = sum(1 for x in xs if not x['bad'])
            n = sum(x['n'] for x in xs)
            print('| %s | %d | %d of %d | %d%% | %.2f | %.2f | %.2f |' % (v, lt, clean, len(xs), round(100 * sum(x['bad'] for x in xs) / n), sum(x['c']['retention_lost'] for x in xs) / n,
                                                                      sum(x['c']['double_on_port'] for x in xs) / n, sum(x['writes'] for x in xs) / n))
    sys.exit(0)
for s in scen:
    for v in sorted({k[1] for k in agg if k[0] == s}):
        print('\n### %s, %s (mean per step over %s modes and orders; rates in %% of step records, full / dependency)' % (s, v, '+'.join(MODES)))
        print('| lifetime | ' + ' | '.join(CLASSES) + ' | equal (a) | equal (b) | no retention_lost and no double_on_port | cross-owner writes per step |')
        print('|---|' + '---|' * (len(CLASSES) + 4))
        for lt in LIFETIMES:
            x = agg.get((s, v, lt))
            if not x:
                continue
            n = x['n']
            m = x['mode']
            rate = lambda i: ' / '.join('%d' % round(100 * m[k][i] / m[k][0]) for k in MODES if k in m)
            print('| %d | ' % lt + ' | '.join('%.2f' % (x['c'][c] / n) for c in CLASSES) + ' | %s | %s | %d%% | %.2f |' % (rate(1), rate(2), round(100 * x['both0'] / n), x['writes'] / n))
