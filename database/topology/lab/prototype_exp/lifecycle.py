#!/usr/bin/env python3
"""Task 209: the lifecycle differences of 207 by kind. Every link difference between an engine (over time, as overtime.py) and the run is put into one class; the lifetimes 0, 1, 2, 3, 6.
No Zabbix, no database: the lab reports in `../reports/` and the engines of this directory. overtime.py and the engines are not changed: the engine state of a step is taken from
`project.world_projection(W)`, which run_lineage calls at the end of every step (this module wraps it).

The run's side of a step (report `links`, `observations`, `natural_state`; the reports have no `stale` state, see README "Task 209" for what is derived):
  active    the physical links of `natural_state` (the run's current links: reported or kept)
  reported  those that an observation of the step with outcome `applied` points at (`edge_id`)
  stale     active and not reported now: kept without a report (the run keeps it until the housekeeper); its age = steps since it was last reported (1 = first step without a report)
  superseded the links of the report with state `superseded`
The engine's side: the links of the world; a link is `lost` when no rule that owns it references it in this step (W.lost), kept for `lifetime` steps.

Classes of a link difference (a pair of Port ends 'Device:port'):
  match_active      in the run's active graph and in the engine
  retention_lost    the run keeps it stale, the engine deleted it
  retention_extra   the engine keeps it as lost, the run has dropped it (superseded or deleted) and no current link of the engine is on its Ports
  double_on_port    the engine keeps it as lost while a current link of the engine is on one of its Ports (the run has one active link per Port, model 4.4)
  superseded_both   the run superseded it, the engine deleted it (equal in the active graph)
  not_lifecycle     everything else: identity, ambiguity, port MAC chassis (all of S15), the chassis change (the superseded link of R1 steps 3 and 4)
"""
import argparse, json, multiprocessing, os, sys, time
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import overtime as O  # noqa: E402
import project  # noqa: E402
from orders import orders  # noqa: E402

CLASSES = ('match_active', 'retention_lost', 'retention_extra', 'double_on_port', 'superseded_both', 'not_lifecycle')
LIFETIMES = (0, 1, 2, 3, 6)
VARIANTS = ('P2', '+several', '+obs')
MODES = ('full', 'dependency')
SCENARIOS = ('R1', 'S1', 'S10', 'S12', 'S14', 'S15')
NOT_LIFECYCLE_STEPS = {'R1': {3, 4}}        # chassis change: the superseded link there is not a retention or replacement of a neighbor

_CAPTURE = {}
_orig_world_projection = project.world_projection


def _capture(W):
    """The state of the links of the world at this call (the last call of a step is the end of its last cycle)."""
    lost = {}
    for (kind, key, owner) in W.lost:
        if kind == 'link':
            lost.setdefault(key, set()).add(owner)
    ends = O.link_ends(W)
    links = {}
    for k, owners in W.link.items():
        if k not in ends:
            continue
        a, b = ends[k][0], ends[k][1]
        current = set(owners) - lost.get(k, set())
        links[(a, b)] = {'lost': not current, 'owners': sorted(map(str, current or owners))}
    _CAPTURE[W.step] = links


def _wrapped(W):
    _capture(W)
    return _orig_world_projection(W)


project.world_projection = _wrapped


def run_side(steps):
    """Per step: (active, reported, stale_age {pair: age}, superseded). The age counts steps since the link was last reported (not reported at step 0 is age 1)."""
    out, last = [], {}
    for si, st in enumerate(steps):
        # overtime.run_info (207) counts every physical link of natural_state, superseded ones too: here the active graph is the links whose state is not superseded
        active = {tuple(sorted(l['ends'])) for l in st['run']['links'] if l['type'] == 'physical_link' and l['state'] != 'superseded'}
        ends_of = {l['id']: tuple(sorted(l['ends'])) for l in st['links']}
        reported = {ends_of[o['edge_id']] for o in st['observations'] if o['outcome'] == 'applied' and o.get('edge_id') in ends_of} & active
        sup = {tuple(sorted(l['ends'])) for l in st['links'] if l['type'] == 'physical_link' and l['state'] == 'superseded'}
        for p in reported:
            last[p] = si
        age = {p: si - last.get(p, -1) for p in active - reported}
        out.append((active, reported, age, sup))
    return out


def classify(scenario, si, engine, run):
    """engine: {pair: {'lost', 'owners'}}; run: the tuple of run_side. -> (Counter of classes, list of cases)"""
    active, reported, age, sup = run
    cur = {p for p, v in engine.items() if not v['lost']}
    c, cases = Counter(), []
    on_port = Counter(e for p in cur for e in p)
    for p in set(engine) | active | sup:
        e, a, s = p in engine, p in active, p in sup
        if scenario == 'S15' and (e != a):
            c['not_lifecycle'] += 1
            continue
        if e and a:
            c['match_active'] += 1
        elif a and not e:
            c['retention_lost' if p in age else 'not_lifecycle'] += 1
        elif e and not a:
            if engine[p]['lost'] and s and si not in NOT_LIFECYCLE_STEPS.get(scenario, ()):
                k = 'double_on_port' if any(on_port[x] for x in p) else 'retention_extra'
            elif engine[p]['lost'] and not s:
                k = 'double_on_port' if any(on_port[x] for x in p) else 'retention_extra'
            else:
                k = 'not_lifecycle'
            c[k] += 1
            if k == 'double_on_port':
                new = [q for q in cur if set(q) & set(p)]
                cases.append({'step': si, 'old': list(p), 'old_owners': engine[p]['owners'], 'new': [list(q) for q in new], 'new_owners': [engine[q]['owners'] for q in new]})
        elif s:
            c['superseded_both' if si not in NOT_LIFECYCLE_STEPS.get(scenario, ()) else 'not_lifecycle'] += 1
    return c, cases


def lineage(task, steps, runs, cases_out=False):
    scenario, variant, lifetime, mode, oname = task
    rules = sorted({(h['sysName'], k) for st in steps for h in st['hosts'] for k in h['_rules']})
    order = orders(rules)[oname]
    flags = dict(O.LADDER)[variant]
    _CAPTURE.clear()
    O.run_lineage(steps, flags, lifetime, mode, order)
    out = []
    for si in range(len(steps)):
        eng = _CAPTURE.get(si, {})
        active, reported, age, sup = runs[si]
        c, cases = classify(scenario, si, eng, runs[si])
        cur_or_kept = set(eng)
        equal_a = cur_or_kept == active
        # (b) relaxed: a stale link older than the engine's lifetime counts as deleted
        relaxed = {p for p in active if p not in age or age[p] <= lifetime}
        out.append({'step': si, 'classes': dict(c), 'equal_a': equal_a, 'equal_b': cur_or_kept == relaxed,
                    'cases': cases if cases_out else []})
    return out


_STEPS, _RUNS = {}, {}


def _work(task):
    return task, lineage(task, _STEPS[task[0]], _RUNS[task[0]])


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('scenarios', nargs='*', default=list(SCENARIOS))
    ap.add_argument('--workers', type=int, default=4)
    ap.add_argument('--orders', type=int, default=24)
    ap.add_argument('--out', default=os.path.join(HERE, 'results-lifecycle.json'))
    a = ap.parse_args(argv)
    for s in a.scenarios:
        _STEPS[s] = O.prepare(s)
        _RUNS[s] = run_side(_STEPS[s])
    tasks = []
    for s in a.scenarios:
        rules = sorted({(h['sysName'], k) for st in _STEPS[s] for h in st['hosts'] for k in h['_rules']})
        for o in list(orders(rules))[:a.orders]:
            tasks += [(s, v, lt, m, o) for v in VARIANTS for lt in LIFETIMES for m in MODES]
    print('%d lineages' % len(tasks), flush=True)
    t0, out = time.time(), {}
    with multiprocessing.get_context('fork').Pool(a.workers) as pool:
        for n, (task, recs) in enumerate(pool.imap_unordered(_work, tasks, chunksize=4), 1):
            out['|'.join(map(str, task))] = recs
            if n % 200 == 0:
                print('%d/%d %.0f s' % (n, len(tasks), time.time() - t0), flush=True)
    json.dump(out, open(a.out, 'w'))
    print('written %s (%d lineages, %.0f s)' % (a.out, len(out), time.time() - t0))


if __name__ == '__main__':
    main()
