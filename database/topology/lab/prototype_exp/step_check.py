#!/usr/bin/env python3
"""Task 207 part 2: the engines over the rows of a lab step, from an empty state, against what the run stored at that step.

    ~/work/labenv/bin/python prototype_exp/step_check.py SCENARIO [STEP ...] [--detail]

Per step: `resolve.py` (the reference of the offline experiment) against the run; then every variant (P1, P2, the P2+ ladder; the ladder after 1 and after 3 LLD cycles, the same order
in every cycle; 24 orders) against the run: in how many of the 24 orders the engine's graph is the run's (project.py: Devices, Ports, links by name), and how many different graphs the orders
give. The lab report of the scenario is read (`reports/<SCENARIO>.json`); no Zabbix, no database.
"""
import argparse
import os
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault('TOPOLOGY_SPECS', '/media/sf_topology-specs')

import adapter  # noqa: E402
import engines as E  # noqa: E402
import engines2 as E2  # noqa: E402
import orders as O  # noqa: E402
import project  # noqa: E402
import reference  # noqa: E402
import reports  # noqa: E402

LADDER = [('P2', []), ('+mac', ['mac']), ('+join', ['mac', 'join']), ('+claim', ['mac', 'join', 'claim']), ('+corr', ['mac', 'join', 'claim', 'corr']),
          ('+merge', ['mac', 'join', 'claim', 'corr', 'merge']), ('+several', ['mac', 'join', 'claim', 'corr', 'merge', 'several']),
          ('+repport', ['mac', 'join', 'claim', 'corr', 'merge', 'several', 'repport']), ('+obs', ['mac', 'join', 'claim', 'corr', 'merge', 'several', 'repport', 'obs'])]


def summary(d):
    return ', '.join('%s %d/%d' % (k, len(v[0]), len(v[1])) for k, v in d.items()) or 'equal'


def check_step(st, detail=False, out=print):
    hosts = adapter.hosts_from_snapshot_rows(st['snapshot_rows'], st['ips'])
    run = project.run_projection(st['run'])
    out('step %s (%s): %d reporters, run: %d Devices, %d links' % (st['step'], st['note'], len(hosts), len(run['devices']), len(run['links'])))
    d = project.diff(reference.projection(hosts), run)
    out('  resolve.py against the run: %s   (resolve.py only / run only)' % summary(d))
    if detail:
        for k, v in d.items():
            out('    %s: resolve.py only %s; run only %s' % (k, v[0][:5], v[1][:5]))
    rules = sorted({(h['sysName'], k) for h in hosts for k in h['_rules']})
    all_orders = O.orders(rules)
    ref = reference.projection(hosts)
    out('  equal in how many of the 24 orders; "all": Devices, links and every Port; "rep": Devices, links and the Ports of the Devices of monitored hosts (the sense of the offline experiment)')
    out('  %-18s %-10s %-10s %-10s %s' % ('variant', 'run, all', 'run, rep', 'resolve, rep', 'graphs'))
    rows = [('P1', lambda o: E.run(o, False, hosts), None), ('P2 (1 pass)', lambda o: E.run(o, True, hosts), None)]
    for label, flags in LADDER:
        rows.append((label + ' 1 cycle', lambda o, f=flags: E2.run(o, f, hosts, cycles=1), None))
        rows.append((label + ' 3 cycles', lambda o, f=flags: E2.run(o, f, hosts, cycles=3), None))
    for label, make, _ in rows:
        eq, eq_dl, eq_ref, graphs, sample = 0, 0, 0, Counter(), None
        for name, order in all_orders.items():
            p = project.world_projection(make(order))
            diff = project.diff(p, run)
            eq += not diff
            eq_dl += not project.diff(p, run, 'reporters')
            eq_ref += not project.diff(p, ref, 'reporters')
            graphs[repr(p)] += 1
            if diff and sample is None:
                sample = diff
        out('  %-18s %-8s %-8s %-8s %2d%s' % (label, '%d/%d' % (eq, len(all_orders)), '%d/%d' % (eq_dl, len(all_orders)), '%d/%d' % (eq_ref, len(all_orders)), len(graphs),
                                                '   e.g. %s' % summary(sample) if sample and detail else ''))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('scenario')
    ap.add_argument('steps', nargs='*', type=int)
    ap.add_argument('--detail', action='store_true')
    a = ap.parse_args(argv)
    steps = reports.load(a.scenario)
    print('scenario %s' % a.scenario)
    for st in steps:
        if not a.steps or st['step'] in a.steps:
            check_step(st, a.detail)
    return 0


if __name__ == '__main__':
    sys.exit(main())
