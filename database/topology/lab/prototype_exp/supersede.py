#!/usr/bin/env python3
"""Task 211 part 2: the variant "+supersede" on top of "+obs", and its lifecycle classes on the ten scenarios (R1, S1, S2, S3, S4, S7, S10, S12, S14, S15).

The variant (task 211): when a rule makes or confirms a current link L (a link in the rule's references of this run), for each Port at either end of L every other link on that Port that no
rule references in this step (kept only as lost, by a lifetime: every owner of it has it in `W.lost`) is deleted at once and its owners released. The deletion of such a link that another rule
owns is a cross-owner write (`W.foreign`). A link that some owner still references is not touched (a conflict, model 8.4: out of scope). Nothing else changes.

engines2.py, overtime.py and lifecycle.py are not changed: `run_rule` of the engine module is wrapped here (the lineage calls `E2.run_rule`), "+supersede" is added to `overtime.LADDER`.
  supersede.py [SCENARIO...] [--workers N] [--orders N] [--out FILE]      (default: the ten scenarios; the variants +obs and +supersede)
The record of a step has, besides the classes of lifecycle.py, `writes`: the cross-owner writes of the step.
"""
import argparse, json, multiprocessing, os, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import engines2 as E2  # noqa: E402
import overtime as O  # noqa: E402
import lifecycle as L  # noqa: E402
from orders import orders  # noqa: E402

SCENARIOS = ('R1', 'S1', 'S2', 'S3', 'S4', 'S7', 'S10', 'S12', 'S14', 'S15')
VARIANTS = ('+obs', '+supersede')
OBS_FLAGS = dict(O.LADDER)['+obs']
if '+supersede' not in dict(O.LADDER):
    O.LADDER.append(('+supersede', OBS_FLAGS + ['supersede']))

_orig_run_rule = E2.run_rule


def supersede_links(W, owner, T):
    """The rule of the variant, after the rule has run (its lost resources are applied): returns the number of links deleted."""
    n = 0
    for k in list(T['link']):
        if k not in W.link:
            continue
        for p in k:
            for k2 in [x for x in W.link if x != k and p in x]:
                owners = W.link[k2]
                lost = {o for (kind, key, o) in W.lost if kind == 'link' and key == k2}
                if not owners or not owners <= lost:
                    continue
                if owners - {owner}:
                    W.foreign += 1
                for o in owners:
                    W.lost.pop(('link', k2, o), None)
                W.del_link(k2)
                n += 1
    return n


def run_rule(W, h, kind):
    T = _orig_run_rule(W, h, kind)
    if 'supersede' in W.f:
        supersede_links(W, (h['sysName'], kind), T)
    return T


E2.run_rule = run_rule


def lineage(task, steps, runs):
    """As lifecycle.lineage, with the cross-owner writes of each step."""
    scenario, variant, lifetime, mode, oname = task
    rules = sorted({(h['sysName'], k) for st in steps for h in st['hosts'] for k in h['_rules']})
    order = orders(rules)[oname]
    flags = dict(O.LADDER)[variant]
    L._CAPTURE.clear()
    recs = O.run_lineage(steps, flags, lifetime, mode, order)
    out = []
    for si in range(len(steps)):
        eng = L._CAPTURE.get(si, {})
        active, reported, age, sup = runs[si]
        c, _ = L.classify(scenario, si, eng, runs[si])
        relaxed = {p for p in active if p not in age or age[p] <= lifetime}
        out.append({'step': si, 'classes': dict(c), 'equal_a': set(eng) == active, 'equal_b': set(eng) == relaxed, 'writes': recs[si]['cross_owner_writes']})
    return out


_STEPS, _RUNS = {}, {}


def _work(task):
    return task, lineage(task, _STEPS[task[0]], _RUNS[task[0]])


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('scenarios', nargs='*', default=list(SCENARIOS))
    ap.add_argument('--workers', type=int, default=5)
    ap.add_argument('--orders', type=int, default=24)
    ap.add_argument('--variants', default=','.join(VARIANTS))
    ap.add_argument('--out', default=os.path.join(HERE, 'results-supersede.json'))
    a = ap.parse_args(argv)
    for s in a.scenarios:
        _STEPS[s] = O.prepare(s)
        _RUNS[s] = L.run_side(_STEPS[s])
    tasks = []
    for s in a.scenarios:
        rules = sorted({(h['sysName'], k) for st in _STEPS[s] for h in st['hosts'] for k in h['_rules']})
        for o in list(orders(rules))[:a.orders]:
            tasks += [(s, v, lt, m, o) for v in a.variants.split(',') for lt in L.LIFETIMES for m in L.MODES]
    print('%d lineages' % len(tasks), flush=True)
    t0, out = time.time(), {}
    with multiprocessing.get_context('fork').Pool(a.workers) as pool:
        for n, (task, recs) in enumerate(pool.imap_unordered(_work, tasks, chunksize=4), 1):
            out['|'.join(map(str, task))] = recs
            if n % 500 == 0:
                print('%d/%d %.0f s' % (n, len(tasks), time.time() - t0), flush=True)
    json.dump(out, open(a.out, 'w'))
    print('written %s (%d lineages, %.0f s)' % (a.out, len(out), time.time() - t0))


if __name__ == '__main__':
    main()
