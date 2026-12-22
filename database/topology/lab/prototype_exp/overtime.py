#!/usr/bin/env python3
"""Task 207 part 3: LLD-owned topology objects over time. The engines of engines2.py carry their state from step to step of a lab scenario; every step is compared with
what the run stored at that step (lab report: `reports.py`, `project.py`).

A lineage is one variant, one lifetime of lost resources (0 or 1 step), one replay mode and one processing order, over the steps of one scenario:

  variants   P1 (rule-owned, the host's own Device and Ports only), P2 (shared registry), the P2+ steps of the offline ladder, P2+obs (all steps and the observation reads)
  modes      full         every rule, every cycle, until the state is the same after two cycles (at most MAX_CYCLES; a state that comes back with a period > 1 is an oscillation)
             changed      one cycle; only the rules whose rows changed since their last run (their `rows_hash`)
             dependency   one cycle of the changed rules; then another cycle of every rule that references an object (Device, Port or link, or the observations of a Port) that
                          the last cycle created, changed or deleted (a merge deletes the object it takes in); until no object changes (at most MAX_CYCLES)
  orders     24: reporter order, reverse, neighbors first, own data first, 20 random (seeds 0 to 19); the same order in every cycle and every step

The first step builds from an empty state. A rule that is not in a later step's snapshots (a host that left) gives up all its objects (lost resources apply).

Usage (needs PyYAML for the scenarios: ~/work/labenv/bin/python):
    overtime.py SCENARIO [SCENARIO ...] [--workers N] [--orders N] [--out FILE]
"""
import argparse
import hashlib
import json
import multiprocessing
import os
import sys
import time
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault('TOPOLOGY_SPECS', '/media/sf_topology-specs')

import adapter  # noqa: E402
import engines as E  # noqa: E402
import engines2 as E2  # noqa: E402
import project  # noqa: E402
from orders import orders  # noqa: E402

R = E.R
MAX_CYCLES = 6
LADDER = [('P1', ['p1']), ('P2', []), ('+mac', ['mac']), ('+join', ['mac', 'join']), ('+claim', ['mac', 'join', 'claim']), ('+corr', ['mac', 'join', 'claim', 'corr']),
          ('+merge', ['mac', 'join', 'claim', 'corr', 'merge']), ('+several', ['mac', 'join', 'claim', 'corr', 'merge', 'several']),
          ('+repport', ['mac', 'join', 'claim', 'corr', 'merge', 'several', 'repport']), ('+obs', ['mac', 'join', 'claim', 'corr', 'merge', 'several', 'repport', 'obs'])]
MODES = ('full', 'changed', 'dependency')
LIFETIMES = (0, 1)


# ---- the state of the objects: signatures, natural keys ----

def object_sigs(W):
    """{(kind, id): what the other rules can see of it}: for the dependency replay (what a cycle created, changed or deleted)."""
    out = {}
    for i, d in W.dev.items():
        out[('dev', i)] = (tuple(sorted(d['keys'])), tuple(sorted((a, str(v)) for a, v in d['attrs'].items())), d['reporter'])
    obs = {}
    for (lp, owner), devs in W.obs.items():
        obs.setdefault(lp, []).append((owner, tuple(sorted(devs))))
    for i, p in W.port.items():
        out[('port', i)] = (p['device'], p['if_index'], p['name'], p['pseudo'], p['mac'], tuple(sorted(obs.get(i, ()))))
    for k in W.link:
        out[('link', k)] = ()
    # a Port whose observations changed is a change of the Port (the rules that read it); a Port that is gone has no entry: it is in the difference
    return out


def changed_objects(before, after):
    return {k for k in set(before) | set(after) if before.get(k) != after.get(k)}


_PRIORITY = ('chassis:', 'ip:', 'sysname:', 'host:')


def dev_natkey(W, i):
    keys = W.dev[i]['keys']
    for prefix in _PRIORITY:
        ks = sorted(k for k in keys if k.startswith(prefix))
        if ks:
            return ks[0]
    return 'device#%s' % i


def natkeys(W):
    """{natural key: [ids]}: a Device by its strongest key, a Port by its Device and if_index (else name), a link by the natural keys of its ends."""
    out = {}
    dk = {i: dev_natkey(W, i) for i in W.dev}
    pk = {}
    for i, p in W.port.items():
        if p['device'] in dk:
            pk[i] = (dk[p['device']], p['if_index'] if p['if_index'] is not None else R.namekey(p['name'] or ''))
    for i, k in dk.items():
        out.setdefault(('dev', k), []).append(i)
    for i, k in pk.items():
        out.setdefault(('port',) + k, []).append(i)
    for k in W.link:
        if all(p in pk for p in k):
            out.setdefault(('link',) + tuple(sorted(str(pk[p]) for p in k)), []).append(k)
    return out


def link_ends(W):
    """{link key: (end1, end2, pseudo1, pseudo2)}: the links of the engine as the projection names them."""
    names = {i: project._name(d) for i, d in W.dev.items()}
    out = {}
    for k in W.link:
        ends = []
        for pid in k:
            p = W.port.get(pid)
            if p is None or p['device'] not in names:
                break
            ends.append(('%s:%s' % (names[p['device']], p['name']), bool(p['pseudo'])))
        if len(ends) == 2:
            ends.sort()
            out[k] = (ends[0][0], ends[1][0], ends[0][1], ends[1][1])
    return out


# ---- the run's side: what it reported at a step, what it kept ----

def run_info(step):
    """The run's physical links of a step as sorted end pairs, and which of them an observation of the step reports (outcome `applied`). The others are kept without a report
    now: stale, or superseded."""
    links = {tuple(sorted(l['ends'])) for l in step['run']['links'] if l['type'] == 'physical_link'}
    ends_of = {l['id']: tuple(sorted(l['ends'])) for l in step['links'] if l['type'] == 'physical_link'}
    reported = {ends_of[o['edge_id']] for o in step['observations'] if o['outcome'] == 'applied' and o.get('edge_id') in ends_of}
    return links, reported


def run_identity_changes(prev, cur):
    """The run's own identity between two steps: nodes by natural name that have another id (names that occur once in both steps)."""
    def once(ids):
        c = Counter(ids.values())
        return {n: i for i, n in ids.items() if c[n] == 1}
    a, b = once(prev['ids']), once(cur['ids'])
    return sum(1 for n in set(a) & set(b) if a[n] != b[n])


# ---- one lineage ----

def run_lineage(steps, flags, lifetime, mode, order, trace=None):
    """steps: [{'hosts': adapter host dicts, 'run': ..., 'observations': ..., 'links': ...}] -> one record per step. `trace`, a list, gets (step, cycle, rule) for every rule run."""
    W = E2.World(flags, lifetime)
    last_hash, refs = {}, {}
    ever_deleted, prev_nat, end_ids = set(), set(), None
    seq, changed_at, run_seq = [0], {}, {}      # dependency replay: the number of rule runs, when each object last changed, when each rule last ran
    records = []
    for si, st in enumerate(steps):
        W.step = si
        hosts = {h['sysName']: h for h in st['hosts']}
        present = {(h['sysName'], k) for h in st['hosts'] for k in h['_rules']}
        current = [object_sigs(W)] if mode == 'dependency' else None

        def track(rule=None):
            """Dependency replay: the objects that the last rule run created, changed or deleted are marked with the number of the run; a rule is affected when an object it references
            changed after its own last run (not by itself: an object that a rule made is seen by it)."""
            if current is None:
                return
            seq[0] += 1
            new = object_sigs(W)
            for o in changed_objects(current[0], new):
                changed_at[o] = seq[0]
            current[0] = new
            if rule is not None:
                run_seq[rule] = seq[0]

        for owner in [o for o in last_hash if o not in present]:
            E2.release(W, owner, {'dev': set(), 'port': set(), 'link': set(), 'obs': set()})
            del last_hash[owner]
            refs.pop(owner, None)
            run_seq.pop(owner, None)
            track()

        def affected(r):
            return any(changed_at.get(o, 0) > run_seq.get(r, 0) for o in refs.get(r, ()))
        ordered = [r for r in order if r in present]
        now_hash = {r: hosts[r[0]]['_hash'][r[1]] for r in present}
        foreign0, reads0, churn = W.foreign, W.reads, 0

        runs = []

        def run_set(rules):
            for r in rules:
                runs.append(r)
                if trace is not None:
                    trace.append((si, len(cycle_ends) + 1, r))
                T = E2.run_rule(W, hosts[r[0]], r[1])
                refs[r] = {('dev', i) for i in T['dev']} | {('port', i) for i in T['port']} | {('link', k) for k in T['link']}
                last_hash[r] = now_hash[r]
                track(r)

        cycle_ends = []

        def after_cycle():
            nonlocal prev_nat, churn
            cycle_ends.append(len(runs))
            cur = set(natkeys(W))
            ever_deleted.update(prev_nat - cur)
            again = (cur - prev_nat) & ever_deleted
            churn += len(again)
            ever_deleted.difference_update(again)
            prev_nat = cur

        sigs = [E2.state_sig(W)]
        first_proj = None
        cycles = 0
        status = ''
        run_proj = project.run_projection(st['run'])
        if mode == 'full':
            for c in range(MAX_CYCLES):
                run_set(ordered)
                cycles += 1
                after_cycle()
                sigs.append(E2.state_sig(W))
                if first_proj is None:
                    first_proj = project.world_projection(W)
                if sigs[-1] == sigs[-2]:
                    status = 'fixed'
                    break
                if sigs[-1] in sigs[:-2]:
                    status = 'oscillation'
                    break
            else:
                status = 'not converged'
        elif mode == 'changed':
            run_set([r for r in ordered if last_hash.get(r) != now_hash[r]])
            cycles = 1
            after_cycle()
            status = 'one cycle'
        else:
            todo = [r for r in ordered if last_hash.get(r) != now_hash[r] or affected(r)]
            while todo and cycles < MAX_CYCLES:
                run_set(todo)
                cycles += 1
                after_cycle()
                if first_proj is None:
                    first_proj = project.world_projection(W)
                todo = [r for r in ordered if affected(r)]
            status = 'fixed' if not todo else 'not converged'
        proj = project.world_projection(W)
        final_sig = E2.state_sig(W)
        first_proj = first_proj or proj
        d = project.diff(proj, run_proj)
        d_rep = project.diff(proj, run_proj, 'reporters')
        # the converged state: full replay stops when two cycles give the same state; cycles to converge is the number of cycles before the confirming one
        if mode == 'full' and status == 'fixed':
            to_converge = len(sigs) - 2
        else:
            to_converge = cycles
        # precision and lifecycle against the run
        run_links, reported = run_info(st)
        mine_by_key = link_ends(W)
        mine = list(mine_by_key.values())
        mine_pairs = {(a, b) for a, b, pa, pb in mine}
        near = {}
        for a, b, pa, pb in mine:
            near.setdefault(a, []).append((b, pb))
            near.setdefault(b, []).append((a, pa))
        lower = 0
        for L in run_links - mine_pairs:
            if any(o[1] for e in L for o in near.get(e, ())):
                lower += 1
        variant_reported = set()
        for r in present:
            variant_reported |= {x for x in refs.get(r, set()) if x[0] == 'link' and x[1] in W.link}
        nk = natkeys(W)
        ids = {k: v[0] for k, v in nk.items() if len(v) == 1}
        id_changes = None if end_ids is None else sum(1 for k in set(ids) & set(end_ids) if ids[k] != end_ids[k])
        end_ids = ids
        records.append({
            'step': st['step'], 'equal': not d, 'equal_rep': not d_rep, 'equal_core': not (set(d_rep) - {'devices'}), 'first_cycle_equal_core': not (set(project.diff(first_proj, run_proj, 'reporters')) - {'devices'}), 'first_cycle_equal': not project.diff(first_proj, run_proj), 'first_cycle_equal_rep': not project.diff(first_proj, run_proj, 'reporters'), 'cycles': to_converge, 'status': status,
            'wrong_fixed_point': bool(d_rep) and status in ('fixed', 'one cycle'),
            'diff': {k: [len(v[0]), len(v[1])] for k, v in d.items()},
            'rules_run': len(runs), 'devices': len(proj['devices']), 'run_devices': len(run_proj['devices']), 'links': len(proj['links']), 'run_links': len(run_proj['links']),
            'cross_owner_writes': W.foreign - foreign0, 'cross_rule_reads': W.reads - reads0, 'churn': churn, 'id_changes': id_changes,
            'precision_lower': lower,
            'run_keeps_variant_deletes': len((run_links - reported) - mine_pairs),
            'variant_keeps_run_deletes': len(mine_pairs - run_links - {(mine_by_key[k][0], mine_by_key[k][1]) for _, k in variant_reported if k in mine_by_key}),
            'sig': hashlib.sha1(repr(final_sig).encode()).hexdigest()[:12],
        })
    return records


def prepare(scenario):
    """The steps of a scenario for the lineages: the host dicts of the snapshot rows, and the run's side."""
    import reports
    steps = []
    for st in reports.load(scenario):
        steps.append({'step': st['step'], 'note': st['note'], 'hosts': adapter.hosts_from_snapshot_rows(st['snapshot_rows'], st['ips']),
                      'run': st['run'], 'observations': st['observations'], 'links': st['links'], 'ids': st['ids']})
    return steps


_STEPS = {}


def _work(task):
    scenario, variant, lifetime, mode, oname = task
    steps = _STEPS[scenario]
    rules = sorted({(h['sysName'], k) for st in steps for h in st['hosts'] for k in h['_rules']})
    order = orders(rules)[oname]
    flags = dict(LADDER)[variant]
    return task, run_lineage(steps, flags, lifetime, mode, order)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('scenarios', nargs='+')
    ap.add_argument('--workers', type=int, default=4)
    ap.add_argument('--orders', type=int, default=24, help='the first N of the 24 orders (default all)')
    ap.add_argument('--variants')
    ap.add_argument('--out', default=os.path.join(HERE, 'results-overtime.json'))
    a = ap.parse_args(argv)
    for s in a.scenarios:
        _STEPS[s] = prepare(s)
    variants = a.variants.split(',') if a.variants else [v for v, _ in LADDER]
    tasks = []
    for s in a.scenarios:
        rules = sorted({(h['sysName'], k) for st in _STEPS[s] for h in st['hosts'] for k in h['_rules']})
        onames = list(orders(rules))[:a.orders]
        tasks += [(s, v, lt, m, o) for v in variants for lt in LIFETIMES for m in MODES for o in onames]
    print('%d lineages' % len(tasks), flush=True)
    t0 = time.time()
    out = {}
    with multiprocessing.get_context('fork').Pool(a.workers) as pool:      # fork: the workers read _STEPS
        for n, (task, recs) in enumerate(pool.imap_unordered(_work, tasks, chunksize=4), 1):
            out['|'.join(map(str, task))] = recs
            if n % 100 == 0:
                print('%d/%d  %.0f s' % (n, len(tasks), time.time() - t0), flush=True)
    with open(a.out, 'w') as f:
        json.dump(out, f)
    print('written %s (%d lineages, %.0f s)' % (a.out, len(out), time.time() - t0))
    return 0


if __name__ == '__main__':
    sys.exit(main())
