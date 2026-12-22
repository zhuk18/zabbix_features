#!/usr/bin/env python3
"""Task 207 part 3: the tables of results-overtime.json (written by overtime.py), as text.

    python3 summarize.py [results-overtime.json] > results-overtime.txt

Per scenario: (1) in how many (order, step) cells the variant's graph is the run's (the sense of the offline experiment: Devices, links, Ports of monitored hosts), per lifetime and mode;
(2) the other metrics, per variant, mode and lifetime, as means over the 24 orders and the steps (sums for the counts of wrong fixed points and oscillations).
"""
import json
import os
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
VARIANTS = ['P1', 'P2', '+mac', '+join', '+claim', '+corr', '+merge', '+several', '+repport', '+obs']
MODES = ['full', 'changed', 'dependency']


def load(path):
    out = defaultdict(lambda: defaultdict(list))
    for key, recs in json.load(open(path)).items():
        scen, variant, lifetime, mode, order = key.split('|')
        out[scen][(variant, int(lifetime), mode)].append(recs)
    return out


def cells(runs):
    return [r for recs in runs for r in recs]


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else 0.0


def table_equal(sc, data, key='equal_rep', first='first_cycle_equal_rep', what='Devices, links, Ports of monitored hosts'):
    steps = len(next(iter(data.values()))[0])
    n = len(next(iter(data.values())))
    print('equal to the run (%s), cells of %d orders x %d steps' % (what, n, steps))
    print('%-10s' % 'variant' + ''.join('| L%d %-10s ' % (lt, m) for lt in (0, 1) for m in MODES))
    for v in VARIANTS:
        row = '%-10s' % v
        for lt in (0, 1):
            for m in MODES:
                cs = cells(data[(v, lt, m)])
                e = sum(c[key] for c in cs)
                f = sum(c[first] for c in cs)
                row += '| %3d/%-3d (%3d) ' % (e, len(cs), f)
        print(row)
    print('(in brackets: equal after the first cycle of the step)')


def table_metrics(sc, data):
    cols = ['cyc', 'wrongFP', 'osc', 'writes', 'reads', 'churn', 'idchg', 'prec', 'runkeeps', 'varkeeps', 'rules']
    print('%-10s %-3s %-10s' % ('variant', 'LT', 'mode') + ''.join('%9s' % c for c in cols))
    for v in VARIANTS:
        for lt in (0, 1):
            for m in MODES:
                cs = cells(data[(v, lt, m)])
                vals = [mean(c['cycles'] for c in cs), sum(c['wrong_fixed_point'] for c in cs), sum(c['status'] == 'oscillation' for c in cs),
                        mean(c['cross_owner_writes'] for c in cs), mean(c['cross_rule_reads'] for c in cs), mean(c['churn'] for c in cs), mean(c['id_changes'] for c in cs),
                        mean(c['precision_lower'] for c in cs), mean(c['run_keeps_variant_deletes'] for c in cs), mean(c['variant_keeps_run_deletes'] for c in cs),
                        mean(c['rules_run'] for c in cs)]
                print('%-10s %-3d %-10s' % (v, lt, m) + ''.join('%9.1f' % x if isinstance(x, float) else '%9d' % x for x in vals))


def main(argv):
    path = argv[1] if len(argv) > 1 else os.path.join(HERE, 'results-overtime.json')
    for sc, data in sorted(load(path).items()):
        print('=' * 100)
        print('scenario %s' % sc)
        print()
        table_equal(sc, data)
        print()
        table_equal(sc, data, 'equal_core', 'first_cycle_equal_core', 'links and Ports of monitored hosts: differences of Devices alone are not counted')
        print()
        print('metrics (means over orders and steps; wrongFP and osc are sums): cyc = cycles to converge, writes = cross-owner writes, reads = cross-rule reads, churn = objects deleted and made again,')
        print('idchg = objects that kept their natural key and got another id between steps, prec = run links that the variant has at lower precision, runkeeps / varkeeps = lifecycle divergence,')
        print('rules = rule runs per step')
        table_metrics(sc, data)
        print()
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
