#!/usr/bin/env python3
"""Offline experiment: topology objects owned by LLD rules (P1, P2) on the rows of the office capture.

Rules per reporter host: device, ports, lldp, cdp. Rules are processed one at a time in a given order, as LLD would.
Normalization: imported from resolve.py (this folder) (the same functions the reference uses).

P1: rule-owned objects. A rule may reference its own host's Device and Ports (the host is the common parent),
    nothing across hosts. A neighbor row creates a remote Device and remote Port owned by its rule.
P2: rule-owned objects with shared identity. Devices are upserted by identity key across all rules (first match in
    key priority order wins, no ambiguity rule); remote Ports upserted on the found Device by normalized port id;
    a PORTS row claims an existing Port by if_index, else by name key; links deduplicated by their two ends, with the
    set of referencing rules. Nothing else: no LLDP/CDP correlation, no several-neighbors rule, no port uniqueness.
"""
import sys, os, json, glob
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROWS = os.environ.get('TOPOLOGY_OFFICE_ROWS', os.path.join(HERE, 'fixtures', 'office_rows'))
FORMS = os.environ.get('TOPOLOGY_NORMALIZATION_FORMS', os.path.join(os.environ.get('TOPOLOGY_SPECS', '/media/sf_topology-specs'), 'normalization/port-name-forms.tsv'))
sys.path.insert(0, HERE)
import resolve as R  # noqa: E402

R.load_forms(FORMS)


def load_hosts():
    out = []
    for f in sorted(glob.glob(ROWS + '/*.json')):
        with open(f) as fh:
            out.append(json.load(fh))
    return out


def rules_of(hosts):
    out = []
    for h in hosts:
        for kind in ('device', 'ports', 'lldp', 'cdp'):
            out.append((h['sysName'], kind))
    return out


def reporter_keys(h):
    keys = []
    lc = h['loc_chassis']
    if lc.get('{#LOC_CHASSIS_TYPE}') == 'macAddress':
        mac = R.norm_mac(lc.get('{#LOC_CHASSIS}'))
        if mac and mac not in R.PLACEHOLDER:
            keys.append(('chassis', 'chassis:mac:' + mac))
    if h['snmp_ip']:
        keys.append(('ip', f"ip:{R.SEG}:{h['snmp_ip']}"))
    return keys


class World:
    """Objects with owners. Device: keys, ports. Port: device, if_index, name, mac, pseudo. Link: two port ids."""

    def __init__(self, shared):
        self.shared = shared
        self.dev = {}
        self.port = {}
        self.link = {}            # frozenset(port ids) -> set(owner rules)
        self.n = 0
        self.events = []          # (kind, op) for flicker counting
        self.host_dev = {}        # P1/P2: host -> its own Device (host-local reference)

    def _id(self):
        self.n += 1
        return self.n

    # ---- devices ----
    def new_device(self, keys, name, owner, reporter=None):
        i = self._id()
        self.dev[i] = {'keys': {k: kd for kd, k in keys}, 'name': name, 'owners': {owner}, 'reporter': reporter}
        self.events.append(('device', 'create'))
        return i

    def find_device(self, keys, scope_owner=None):
        for _, k in keys:                       # priority order: chassis, ip, sysname
            for i, d in self.dev.items():
                if k in d['keys'] and (self.shared or scope_owner in d['owners']):
                    return i
        return None

    def upsert_device(self, keys, name, owner, reporter=None):
        i = self.find_device(keys, owner)
        if i is None:
            return self.new_device(keys, name, owner, reporter)
        d = self.dev[i]
        d['owners'].add(owner)
        for kd, k in keys:
            d['keys'].setdefault(k, kd)
        if reporter:
            d['reporter'] = reporter
            d['name'] = name
        return i

    # ---- ports ----
    def ports_of(self, dev):
        return {pid: p for pid, p in self.port.items() if p['device'] == dev}

    def new_port(self, dev, owner, **kw):
        i = self._id()
        self.port[i] = dict(device=dev, owners={owner}, if_index=None, name=None, mac=None, descr=None, pseudo=True)
        self.port[i].update(kw)
        self.events.append(('port', 'create'))
        return i


def host_device(W, h, owner):
    """The host's own Device. Every topology row carries {#LOC_CHASSIS}, and the host has its SNMP address.
    P2: upsert by these keys across all rules. P1: a host-local reference (the host is the common parent), keyed by
    the host, created by whichever of the host's rules runs first."""
    host = h['sysName']
    if W.shared:
        keys = reporter_keys(h) or [('host', 'host:' + host)]
        i = W.upsert_device(keys, host, owner, reporter=host)
        W.host_dev[host] = i
        return i
    i = W.host_dev.get(host)
    if i is None:
        i = W.new_device(reporter_keys(h) or [('host', 'host:' + host)], host, owner, reporter=host)
        W.host_dev[host] = i
    else:
        W.dev[i]['owners'].add(owner)
    return i


def process_device_rule(W, h):
    host_device(W, h, (h['sysName'], 'device'))


def process_ports_rule(W, h):
    owner = (h['sysName'], 'ports')
    d = host_device(W, h, owner)
    existing = W.ports_of(d)
    for p in h['ports']:
        ix = int(p['{#IFINDEX}'])
        name = R.clean(p.get('{#IFNAME}')) or R.clean(p.get('{#IFDESCR}'))
        hit = [pid for pid, q in existing.items() if q['if_index'] == ix]
        if not hit and W.shared and name:
            k = R.namekey(name)
            hit = [pid for pid, q in existing.items() if q['if_index'] is None and q['name'] and R.namekey(q['name']) == k]
        attrs = dict(if_index=ix, name=name, descr=R.clean(p.get('{#IFDESCR}')), mac=R.norm_mac(p.get('{#IFMAC}')), pseudo=False)
        if hit:
            W.port[hit[0]].update(attrs)
            W.port[hit[0]]['owners'].add(owner)
        else:
            W.new_port(d, owner, **attrs)


def local_port(W, d, row, owner):
    """The reporter's port of a neighbor row, among the ports known now; else a placeholder port by the row's local
    port id (LLD needs the parent object), claimed later by the PORTS rule."""
    ports = W.ports_of(d)
    t, pid, pd, num = row.get('{#LOC_PORT_ID_TYPE}'), row.get('{#LOC_PORT_ID}'), row.get('{#LOC_PORT_DESC}'), row.get('{#LOC_PORT_NUM}')
    if '{#IFINDEX}' in row:
        ix = int(row['{#IFINDEX}'])
        hit = [i for i, p in ports.items() if p['if_index'] == ix]
        if hit:
            return hit[0]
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
    if '{#IFINDEX}' in row:
        return W.new_port(d, owner, if_index=int(row['{#IFINDEX}']), name=R.clean(row.get('{#IFNAME}')))
    name = R.clean(pid) or R.clean(pd) or (num and 'num:' + num)
    if not name:
        return None
    return W.new_port(d, owner, name=name)


def far_port(W, fd, row, owner):
    """The remote port on Device fd: matched among its ports by the same primitives as the reference, else a pseudo
    port by the reference's naming rule."""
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
        if len(hit) != 1:
            hit = by_name(rpd, real) if len(hit) == 0 else hit
    if len(hit) == 1:
        return hit[0]
    if src == 'cdp' or t == 'interfaceName' or (t == 'local' and not R.numeric(rp)):
        nm = R.clean(rp)
    else:
        nm = R.clean(rpd) or R.clean(rp)
    if not nm:
        return None
    pseudo = [i for i, p in ports.items() if p['name'] and R.namekey(p['name']) == R.namekey(nm)]
    if pseudo:
        W.port[pseudo[0]]['owners'].add(owner)
        return pseudo[0]
    return W.new_port(fd, owner, name=nm)


def process_neighbor_rule(W, h, rule):
    owner = (h['sysName'], rule)
    rows = h['neighbors_lldp'] if rule == 'lldp' else h['neighbors_cdp']
    d = host_device(W, h, owner)
    for row in rows:
        lp = local_port(W, d, row, owner)
        if lp is None:
            continue
        keys, disp = R.row_keys(row, h['sysName'], W.port[lp]['if_index'] or W.port[lp]['name'])
        if not keys:
            continue
        name = disp['sysname'] or disp['chassis'] or disp['ip']
        fd = W.upsert_device(keys, name, owner)
        fp = far_port(W, fd, row, owner)
        if fp is None:
            continue
        k = frozenset((lp, fp))
        if k not in W.link:
            W.events.append(('link', 'create'))
        W.link.setdefault(k, set()).add(owner)


def run(order, shared, hosts=None):
    hosts = hosts or load_hosts()
    by = {h['sysName']: h for h in hosts}
    W = World(shared)
    for host, kind in order:
        h = by[host]
        if kind == 'device':
            process_device_rule(W, h)
        elif kind == 'ports':
            process_ports_rule(W, h)
        else:
            process_neighbor_rule(W, h, kind)
    return W
