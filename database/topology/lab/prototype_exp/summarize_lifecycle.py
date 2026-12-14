#!/usr/bin/env python3
"""Task 209: tables from results-lifecycle.json (lifecycle.py): per scenario and variant, per lifetime: the mean count of each class per step (over the 24 orders and the two replay modes),
the equality rates (a) against the run's active graph as it is, (b) against the run relaxed (a stale link older than the lifetime counts as deleted), and whether any record has
neither retention_lost nor double_on_port.   summarize_lifecycle.py [FILE] [--variant V]"""
import json, os, sys
from collections import defaultdict
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from lifecycle import CLASSES, LIFETIMES, MODES  # noqa: E402

args = [a for a in sys.argv[1:] if not a.startswith('--')]
variant_only = sys.argv[sys.argv.index('--variant') + 1] if '--variant' in sys.argv else None
data = json.load(open(args[0] if args and not args[0] == variant_only else os.path.join(HERE, 'results-lifecycle.json')))
agg = defaultdict(lambda: {'n': 0, 'c': defaultdict(int), 'a': 0, 'b': 0, 'both0': 0, 'mode': defaultdict(lambda: [0, 0, 0])})
for key, recs in data.items():
    s, v, lt, m, o = key.split('|')
    if variant_only and v != variant_only:
        continue
    x = agg[(s, v, int(lt))]
    for r in recs:
        x['n'] += 1
        for k, n in r['classes'].items():
            x['c'][k] += n
        x['a'] += r['equal_a']
        x['b'] += r['equal_b']
        x['both0'] += not r['classes'].get('retention_lost') and not r['classes'].get('double_on_port')
        mm = x['mode'][m]
        mm[0] += 1
        mm[1] += r['equal_a']
        mm[2] += r['equal_b']
for s in sorted({k[0] for k in agg}):
    for v in sorted({k[1] for k in agg if k[0] == s}):
        print('\n### %s, %s (mean per step over %s modes and orders; rates in %% of step records, full / dependency)' % (s, v, '+'.join(MODES)))
        print('| lifetime | ' + ' | '.join(CLASSES) + ' | equal (a) | equal (b) | no retention_lost and no double_on_port |')
        print('|---|' + '---|' * (len(CLASSES) + 3))
        for lt in LIFETIMES:
            x = agg.get((s, v, lt))
            if not x:
                continue
            n = x['n']
            m = x['mode']
            rate = lambda i: ' / '.join('%d' % round(100 * m[k][i] / m[k][0]) for k in MODES if k in m)
            print('| %d | ' % lt + ' | '.join('%.2f' % (x['c'][c] / n) for c in CLASSES) + ' | %s | %s | %d%% |' % (rate(1), rate(2), round(100 * x['both0'] / n)))
