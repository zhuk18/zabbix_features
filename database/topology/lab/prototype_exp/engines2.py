#!/usr/bin/env python3
"""P2+: LLD-owned topology objects with shared identity, lost resources (lifetime 0) and repeated LLD cycles.

Each rule, each time it runs, re-derives its objects from its rows. Objects it no longer references lose it as an owner;
an object without owners is deleted (cascade: Device -> its Ports -> their links; Port -> its links).

Flags add the reference's rules one at a time:
  mac     a Device with a MAC chassis never takes a row with a different MAC chassis (FR-A: different MAC HW-IDs are
          different devices, also with an equal address); weaker keys never join such a Device either
  join    same-port join: on one reporter port, a row whose only key is the scoped sysname and a row whose chassis
          (or sysname) equals that name are one Device, whichever rule runs first (model 2.29)
  claim   a PORTS row claims pseudo Ports of its Device by name, description or alias, and merges them into the real
          Port (their links move with them)
  corr    on one local port, links to the same far Device from different rules are one link at the best precision
          (a real far Port wins over a pseudo one)
  several on one local port, neighbors that resolve to two or more Devices make no link (model 8.5); a rule that
          sees another rule's link to a different Device on its port removes it
Metric `foreign_writes`: changes a rule makes to objects it does not own (merges, removals).
"""
import os, json, glob
from collections import defaultdict
import engines as E
R = E.R


class World:
    def __init__(self, flags, lifetime=0):
        self.f = set(flags)
        self.dev, self.port, self.link = {}, {}, {}
        self.n = 0
        self.foreign = 0
        self.reads = 0              # cross-rule reads: a rule takes an object that another rule owns (touch), or reads the observations of other rules (obs)
        self.host_dev = {}
        self.obs = {}
        self.lifetime = lifetime    # lost resources: an owner that a rule no longer references is dropped when `step - first step it was lost >= lifetime` (0: at once)
        self.step = 0
        self.lost = {}              # (kind, object key, owner) -> the step in which the owner was first not referenced

    def nid(self):
        self.n += 1
        return self.n

    # ---------- deletion with cascade ----------
    def del_link(self, k):
        self.link.pop(k, None)

    def del_port(self, pid):
        for k in [k for k in self.link if pid in k]:
            self.del_link(k)
        self.port.pop(pid, None)

    def del_dev(self, did):
        for pid in [p for p, q in self.port.items() if q['device'] == did]:
            self.del_port(pid)
        self.dev.pop(did, None)
        for h, d in list(self.host_dev.items()):
            if d == did:
                del self.host_dev[h]

    def ports_of(self, d):
        return {i: p for i, p in self.port.items() if p['device'] == d}


def has_other_mac(dev, keys):
    macs_row = {k for kd, k in keys if k.startswith('chassis:mac:')}
    macs_dev = {k for k in dev['keys'] if k.startswith('chassis:mac:')}
    return bool(macs_row and macs_dev and not (macs_row & macs_dev))


def find_device(W, keys, port_devs=None, disp=None, owner=None):
    if 'p1' in W.f:
        # P1: rule-owned objects: a rule finds only the Devices it owns itself (the host's own Device is found through W.host_dev)
        for kind, k in keys:
            for i, d in W.dev.items():
                if k in d['keys'] and owner in d['owners']:
                    return i
        return None
    if 'join' in W.f and port_devs and disp:
        names = {x for x in (disp.get('sysname'), disp.get('chassis')) if x}
        row_sn_only = [kd for kd, _ in keys] == ['sysname']
        hit = [d for d in port_devs if d in W.dev and names & {W.dev[d]['attrs'].get('sysname'), W.dev[d]['attrs'].get('chassis')}
               and (row_sn_only or set(W.dev[d]['keys'].values()) == {'sysname'})]
        hit = [d for d in hit if not ('mac' in W.f and has_other_mac(W.dev[d], keys))]
        if len(hit) > 1 and 'merge' in W.f:
            macs = {k for d in hit for k in W.dev[d]['keys'] if k.startswith('chassis:mac:')}
            if len(macs) <= 1:
                keep = min(hit)
                for d in hit:
                    if d != keep:
                        merge_device_into(W, d, keep)
                hit = [keep]
        if len(hit) == 1:
            return hit[0]
    for n, (kind, k) in enumerate(keys):
        stronger = {kd for kd, _ in keys[:n]}
        for i, d in W.dev.items():
            if k in d['keys']:
                if 'mac' in W.f and has_other_mac(d, keys):
                    continue
                if 'mac' in W.f and stronger & set(d['keys'].values()):
                    continue        # model 6.7.1: a weaker key does not join a Device that has a key of a stronger kind
                return i
    return None


def merge_device_into(W, src, dst):
    """A rule merges two existing Devices (a write to objects other rules own)."""
    W.foreign += 1
    S, D = W.dev[src], W.dev[dst]
    for k, kd in S['keys'].items():
        D['keys'].setdefault(k, kd)
    for a, v in S['attrs'].items():
        if v and not D['attrs'].get(a):
            D['attrs'][a] = v
    D['owners'] |= S['owners']
    D['reporter'] = D['reporter'] or S['reporter']
    for pid, p in list(W.port.items()):
        if p['device'] == src:
            twin = [q for q, x in W.port.items() if x['device'] == dst and x['name'] and p['name'] and R.namekey(x['name']) == R.namekey(p['name'])]
            if twin:
                merge_port_into(W, pid, twin[0], None)
            else:
                p['device'] = dst
    W.dev.pop(src, None)
    for h, d in list(W.host_dev.items()):
        if d == src:
            W.host_dev[h] = dst


def touch(W, kind, i, owner, T):
    obj = {'dev': W.dev, 'port': W.port}[kind][i]
    if obj['owners'] and owner not in obj['owners']:
        W.reads += 1
    obj['owners'].add(owner)
    T[kind].add(i)


def upsert_device(W, keys, disp, owner, T, reporter=None, port_devs=None):
    i = find_device(W, keys, port_devs, disp, owner)
    if i is None:
        i = W.nid()
        W.dev[i] = {'keys': {}, 'attrs': {}, 'owners': set(), 'reporter': None, 'name': None}
    d = W.dev[i]
    for kd, k in keys:
        if kd == 'sysname' or k not in d['keys']:
            d['keys'].setdefault(k, kd)
    for a, v in (disp or {}).items():
        if v and not d['attrs'].get(a):
            d['attrs'][a] = v
    if reporter:
        d['reporter'] = reporter
        d['name'] = reporter
    d['name'] = d['name'] or (disp or {}).get('sysname') or (disp or {}).get('chassis') or (disp or {}).get('ip')
    touch(W, 'dev', i, owner, T)
    return i


def host_device(W, h, owner, T):
    keys = E.reporter_keys(h) or [('host', 'host:' + h['sysName'])]
    disp = {'sysname': h['sysName'], 'chassis': h['loc_chassis'].get('{#LOC_CHASSIS}')}
    if 'p1' in W.f:
        # P1: the host is the common parent of its rules: they share the host's own Device (created by whichever rule runs first), nothing else
        i = W.host_dev.get(h['sysName'])
        if i is None or i not in W.dev:
            i = W.nid()
            W.dev[i] = {'keys': {}, 'attrs': {}, 'owners': set(), 'reporter': None, 'name': None}
            for kd, k in keys:
                W.dev[i]['keys'].setdefault(k, kd)
            for a, v in disp.items():
                if v:
                    W.dev[i]['attrs'][a] = v
            W.dev[i]['reporter'] = W.dev[i]['name'] = h['sysName']
        touch(W, 'dev', i, owner, T)
    else:
        i = upsert_device(W, keys, disp, owner, T, reporter=h['sysName'])
    W.host_dev[h['sysName']] = i
    return i


def new_port(W, d, owner, T, **kw):
    i = W.nid()
    W.port[i] = dict(device=d, owners=set(), if_index=None, name=None, descr=None, alias=None, mac=None, pseudo=True)
    W.port[i].update(kw)
    touch(W, 'port', i, owner, T)
    return i


def merge_port_into(W, src, dst, owner):
    """Move links of src to dst, union owners, delete src."""
    if any(o != owner for o in W.port[src]['owners']):
        W.foreign += 1
    W.port[dst]['owners'] |= W.port[src]['owners']
    for k in [k for k in W.link if src in k]:
        owners = W.link.pop(k)
        nk = frozenset(dst if p == src else p for p in k)
        if len(nk) == 2:
            W.link.setdefault(nk, set()).update(owners)
    W.port.pop(src, None)


def rule_ports(W, h, owner, T):
    d = host_device(W, h, owner, T)
    for p in h['ports']:
        ix = int(p['{#IFINDEX}'])
        name = R.clean(p.get('{#IFNAME}')) or R.clean(p.get('{#IFDESCR}'))
        attrs = dict(if_index=ix, name=name, descr=R.clean(p.get('{#IFDESCR}')), alias=R.clean(p.get('_ifalias')),
                     mac=R.norm_mac(p.get('{#IFMAC}')), pseudo=False)
        ports = W.ports_of(d)
        hit = [i for i, q in ports.items() if not q['pseudo'] and q['if_index'] == ix]
        if not hit:
            hit = [i for i, q in ports.items() if q['pseudo'] and q['if_index'] == ix]
        if not hit and name:
            hit = [i for i, q in ports.items() if q['pseudo'] and q['name'] and R.namekey(q['name']) == R.namekey(name)]
        if hit:
            i = hit[0]
            W.port[i].update(attrs)
        else:
            i = new_port(W, d, owner, T, **attrs)
        touch(W, 'port', i, owner, T)
        if 'claim' in W.f:
            names = {R.namekey(x) for x in (name, attrs['descr'], attrs['alias']) if x}
            for j, q in list(W.ports_of(d).items()):
                if j != i and q['pseudo'] and q['name'] and R.namekey(q['name']) in names:
                    merge_port_into(W, j, i, owner)


def local_port(W, d, row, owner, T):
    ports = W.ports_of(d)
    pid, pd, num = row.get('{#LOC_PORT_ID}'), row.get('{#LOC_PORT_DESC}'), row.get('{#LOC_PORT_NUM}')
    if '{#IFINDEX}' in row:
        ix = int(row['{#IFINDEX}'])
        hit = [i for i, p in ports.items() if p['if_index'] == ix]
        if hit:
            return hit[0]
        return new_port(W, d, owner, T, if_index=ix, name=R.clean(row.get('{#IFNAME}')))
    for val in (pid, pd):
        v = R.clean(val)
        if v:
            hit = [i for i, p in ports.items() if p['name'] and R.namekey(p['name']) == R.namekey(v)]
            if len(hit) == 1:
                return hit[0]
    n = R.numeric(num)
    if n:
        hit = [i for i, p in ports.items() if p['if_index'] == n]
        if hit:
            return hit[0]
    name = R.clean(pid) or R.clean(pd) or (num and 'num:' + num)
    return new_port(W, d, owner, T, name=name) if name else None


def far_port(W, fd, row, owner, T):
    t, rp, rpd, src = row.get('{#REM_PORT_TYPE}'), row.get('{#REM_PORT}'), row.get('{#REM_PORT_DESC}'), row['{#SOURCE}']
    ports = W.ports_of(fd)
    real = {i: p for i, p in ports.items() if not p['pseudo']}

    def by_name(val, pool):
        v = R.clean(val)
        if not v:
            return []
        k = R.namekey(v)
        return [i for i, p in pool.items() if p['name'] and R.namekey(p['name']) == k]

    hit = []
    if real:
        if src == 'cdp' or t == 'interfaceName':
            hit = by_name(rp, real)
        elif t == 'macAddress':
            m = R.norm_mac(rp)
            hit = [i for i, p in real.items() if m and p['mac'] == m]
            hit = hit if len(hit) == 1 else []
        elif t == 'local' and R.numeric(rp):
            hit = by_name(rpd, real) or [i for i, p in real.items() if p['if_index'] == R.numeric(rp)] or by_name(rp, real)
        else:
            hit = by_name(rp, real)
        if not hit:
            hit = by_name(rpd, real)
    if len(hit) == 1:
        touch(W, 'port', hit[0], owner, T)
        return hit[0]
    if 'repport' in W.f and W.dev[fd].get('reporter'):
        return ('device', fd)          # device level: supports an existing link to this Device, makes no pseudo port
    if src == 'cdp' or t == 'interfaceName' or (t == 'local' and not R.numeric(rp)):
        nm = R.clean(rp)
    else:
        nm = R.clean(rpd) or R.clean(rp)
    if not nm:
        return None
    ps = [i for i, p in ports.items() if p['pseudo'] and p['name'] and R.namekey(p['name']) == R.namekey(nm)]
    if ps:
        touch(W, 'port', ps[0], owner, T)
        return ps[0]
    return new_port(W, fd, owner, T, name=nm)


def links_on(W, lp):
    return [k for k in W.link if lp in k]


def other_end(k, lp):
    return next(p for p in k if p != lp)


def rule_neighbors(W, h, rule, owner, T):
    rows = h['neighbors_lldp'] if rule == 'lldp' else h['neighbors_cdp']
    d = host_device(W, h, owner, T)
    per_port = defaultdict(list)
    for row in rows:
        lp = local_port(W, d, row, owner, T)
        if lp is not None:
            touch(W, 'port', lp, owner, T)
            per_port[lp].append(row)
    for lp, prow in per_port.items():
        res = []
        for row in prow:
            keys, disp = R.row_keys(row, h['sysName'], W.port[lp]['if_index'] or W.port[lp]['name'])
            if not keys:
                continue
            port_devs = {W.port[other_end(k, lp)]['device'] for k in links_on(W, lp) if other_end(k, lp) in W.port}
            port_devs |= {x[0] for x in res}
            fd = upsert_device(W, keys, disp, owner, T, port_devs=port_devs)
            res.append((fd, row))
        if not res:
            continue
        devs = {fd for fd, _ in res}
        if 'obs' in W.f:
            W.obs[(lp, owner)] = set(devs)
            T['obs'].add((lp, owner))
        if 'several' in W.f:
            if 'obs' in W.f:
                others = set().union(*[v for (p, o), v in W.obs.items() if p == lp and o != owner and p in W.port]) if W.obs else set()
                others = {x for x in others if x in W.dev}
                W.reads += sum(1 for (p, o) in W.obs if p == lp and o != owner)
            else:
                others = {W.port[other_end(k, lp)]['device'] for k in links_on(W, lp) if not (W.link[k] <= {owner})}
            if len(devs) > 1 or (others - devs):
                for k in links_on(W, lp):
                    if W.link[k] - {owner}:
                        W.foreign += 1
                    W.del_link(k)
                continue
        for fd, row in res:
            fp = far_port(W, fd, row, owner, T)
            if fp is None:
                continue
            if isinstance(fp, tuple):
                for x in links_on(W, lp):
                    if W.port[other_end(x, lp)]['device'] == fd:
                        W.link[x].add(owner)
                        T['link'].add(x)
                continue
            k = frozenset((lp, fp))
            if 'corr' in W.f:
                same = [x for x in links_on(W, lp) if x != k and W.port[other_end(x, lp)]['device'] == fd]
                mine_real = not W.port[fp]['pseudo']
                skip = False
                for x in same:
                    theirs_real = not W.port[other_end(x, lp)]['pseudo']
                    if mine_real and not theirs_real:
                        if W.link[x] - {owner}:
                            W.foreign += 1
                        owners = W.link.pop(x)
                        W.link.setdefault(k, set()).update(owners - {owner})
                    elif theirs_real and not mine_real:
                        W.link[x].add(owner)
                        T['link'].add(x)
                        skip = True
                if skip:
                    continue
            W.link.setdefault(k, set()).add(owner)
            T['link'].add(k)


def release(W, owner, T):
    # lost resources (lifetime W.lifetime steps; 0: at once, as the offline experiment): an object that the rule references again keeps its owner;
    # an object it does not reference loses the owner when it has been lost for W.lifetime steps. The observations of a rule are not kept.
    refs = {'dev': T['dev'], 'port': T['port'], 'link': T['link']}
    for x in [x for x in W.lost if x[2] == owner and x[1] in refs[x[0]]]:
        del W.lost[x]

    def drop(kind, key):
        first = W.lost.setdefault((kind, key, owner), W.step)
        if W.step - first >= W.lifetime:
            del W.lost[(kind, key, owner)]
            return True
        return False

    for key in [k for k in W.obs if k[1] == owner and k not in T['obs']]:
        del W.obs[key]
    for k in list(W.link):
        if owner in W.link.get(k, ()) and k not in T['link'] and drop('link', k):
            W.link[k].discard(owner)
            if not W.link[k]:
                W.del_link(k)
    for pid in list(W.port):
        p = W.port.get(pid)
        if p and owner in p['owners'] and pid not in T['port'] and drop('port', pid):
            p['owners'].discard(owner)
            if not p['owners']:
                W.del_port(pid)
    for did in list(W.dev):
        dv = W.dev.get(did)
        if dv and owner in dv['owners'] and did not in T['dev'] and drop('dev', did):
            dv['owners'].discard(owner)
            if not dv['owners']:
                W.del_dev(did)


def run_rule(W, h, kind):
    owner = (h['sysName'], kind)
    T = {'dev': set(), 'port': set(), 'link': set(), 'obs': set()}
    if kind == 'device':
        host_device(W, h, owner, T)
    elif kind == 'ports':
        rule_ports(W, h, owner, T)
    else:
        rule_neighbors(W, h, kind, owner, T)
    release(W, owner, T)
    return T


def state_sig(W):
    devs = tuple(sorted(tuple(sorted(d['keys'])) for d in W.dev.values()))
    def pk(pid):
        p = W.port[pid]
        return (tuple(sorted(W.dev[p['device']]['keys'])), str(p['if_index']), R.namekey(p['name']) if p['name'] else '', p['pseudo'])
    links = tuple(sorted(tuple(sorted(pk(p) for p in k)) for k in W.link))
    return (devs, links)


def run(order, flags, hosts, cycles=1, reshuffle=None):
    import random
    by = {h['sysName']: h for h in hosts}
    W = World(flags)
    sigs = []
    for c in range(cycles):
        o = list(order)
        if reshuffle is not None and c > 0:
            random.Random(reshuffle * 1000 + c).shuffle(o)
        for host, kind in o:
            run_rule(W, by[host], kind)
        sigs.append(state_sig(W))
    W.cycle_sigs = sigs
    return W
