#!/usr/bin/env python3
"""Compare P1/P2 with the reference (resolve.py, office capture) and test the order of rules."""
import json, os, random, sys
from collections import Counter
import engines as E
R = E.R

RM, _rows, _links, _devlinks, _cl = R.run(E.ROWS, E.FORMS)
ref_dev = {i: D for i, D in RM.dev.items()}
key_to_ref = {}
for i, D in RM.dev.items():
    for k in D['keys']:
        key_to_ref.setdefault(k, set()).add(i)
reporters = {i for i, D in RM.dev.items() if D['reporter']}


def nk(s):
    return R.namekey(s.rstrip('*')) if s else None


def ref_end(end):
    d, kind, x = end
    D = RM.dev[d]
    name = D['ports'][x]['name'] if kind == 'port' else D['pseudo'][x]['name']
    return (d, nk(name))


ref_links = {frozenset((ref_end(L['a']), ref_end(L['b']))) for L in _links.values()}
print('reference:', len(ref_dev), 'devices,', len(reporters), 'reporters,', len(ref_links), 'links,', len(_devlinks), 'device links')


def measure(W):
    # device mapping by shared keys
    pmap = {}
    hits = Counter()
    wrong_merge = 0
    extra = 0
    for i, d in W.dev.items():
        m = set()
        for prefix in ('chassis:', 'ip:', 'sysname:', 'host:'):       # strongest key kind first
            for k in d['keys']:
                if k.startswith(prefix):
                    m |= key_to_ref.get(k, set())
            if m:
                break
        if len(m) == 1:
            pmap[i] = next(iter(m))
            hits[pmap[i]] += 1
        elif len(m) > 1:
            wrong_merge += 1
        else:
            extra += 1
    dup_devices = sum(1 for n, c in hits.items() if c > 1)
    dup_objects = sum(c - 1 for c in hits.values() if c > 1)
    missing_dev = len(set(ref_dev) - set(hits))
    # ports
    phantom = 0
    for p in W.port.values():
        if p['pseudo'] and pmap.get(p['device']) in reporters:
            phantom += 1
    # links
    proj = []
    unmapped = 0
    for k in W.link:
        ends = []
        for pid in k:
            p = W.port[pid]
            dn = pmap.get(p['device'])
            if dn is None:
                break
            ends.append((dn, nk(p['name'])))
        if len(ends) != 2:
            unmapped += 1
            continue
        proj.append(frozenset(ends))
    pset = set(proj)
    port_use = Counter()
    for k in W.link:
        for pid in k:
            port_use[pid] += 1
    return {
        'devices': len(W.dev), 'ref_devices': len(ref_dev),
        'duplicate_devices': dup_devices, 'duplicate_objects': dup_objects,
        'extra_devices': extra, 'wrong_merge': wrong_merge, 'missing_devices': missing_dev,
        'ports': len(W.port), 'pseudo_ports': sum(1 for p in W.port.values() if p['pseudo']), 'phantom_ports_on_reporters': phantom,
        'links_raw': len(W.link), 'links_projected_unique': len(pset), 'links_unmapped': unmapped,
        'ref_links': len(ref_links), 'links_matching_ref': len(pset & ref_links),
        'links_missing': len(ref_links - pset), 'links_extra': len(pset - ref_links),
        'ports_with_several_links': sum(1 for c in port_use.values() if c > 1),
        '_sig': tuple(sorted(tuple(sorted(x)) for x in proj)) + (('dup', dup_objects, 'ph', phantom),),
        '_missing': sorted(tuple(sorted(x)) for x in ref_links - pset),
        '_extra': sorted(tuple(sorted(x)) for x in pset - ref_links),
    }


def orders(rules, n=20):
    base = sorted(rules, key=lambda r: (r[0], ['device', 'ports', 'lldp', 'cdp'].index(r[1])))
    out = {'reporter order': base, 'reverse': list(reversed(base)),
           'neighbors first': [r for r in base if r[1] in ('lldp', 'cdp')] + [r for r in base if r[1] in ('device', 'ports')],
           'own data first': [r for r in base if r[1] in ('device', 'ports')] + [r for r in base if r[1] in ('lldp', 'cdp')]}
    for s in range(n):
        x = list(base)
        random.Random(s).shuffle(x)
        out[f'random {s}'] = x
    return out


if __name__ == '__main__':
    hosts = E.load_hosts()
    rules = E.rules_of(hosts)
    res = {}
    for label, shared in (('P1', False), ('P2', True)):
        per = {}
        for name, order in orders(rules).items():
            per[name] = measure(E.run(order, shared, hosts))
        res[label] = per
    json.dump({k: {o: {kk: vv for kk, vv in m.items() if not kk.startswith('_sig')} for o, m in v.items()} for k, v in res.items()},
              open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'results.json'), 'w'), indent=1, default=list)
    cols = ['devices', 'duplicate_objects', 'extra_devices', 'wrong_merge', 'missing_devices', 'pseudo_ports', 'phantom_ports_on_reporters',
            'links_raw', 'links_matching_ref', 'links_missing', 'links_extra', 'ports_with_several_links']
    for label, per in res.items():
        print(f'\n== {label} (reference: {len(ref_dev)} devices, {len(ref_links)} links)')
        print('order'.ljust(18), ' '.join(c[:14].rjust(14) for c in cols))
        for o in ('reporter order', 'reverse', 'neighbors first', 'own data first', 'random 0', 'random 1'):
            m = per[o]
            print(o.ljust(18), ' '.join(str(m[c]).rjust(14) for c in cols))
        sigs = Counter(m['_sig'] for m in per.values())
        print('distinct final graphs over', len(per), 'orders:', len(sigs))
        rnd = [m for o, m in per.items() if o.startswith('random')]
        for c in ('links_matching_ref', 'links_extra', 'phantom_ports_on_reporters', 'duplicate_objects'):
            v = [m[c] for m in rnd]
            print(f'  random orders {c}: min {min(v)} max {max(v)}')
