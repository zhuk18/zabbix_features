"""The projection both sides are compared in (task 207 part 2): the one of the lab's own S0 comparison (`db.natural_state` -> `db.comparable`).

  devices : the sorted display names of the Devices (sysname, else chassis, else ip: the lab names a Device `sysname or chassis_id or mac`)
  ports   : per Device name the sorted port names, a pseudo port with `*`
  reporters : the names of the Devices of monitored hosts (the run: `represented_by`; the engines: Devices with a reporter)
  links   : the physical links by their two ends `<Device name>:<port name>`, sorted (the lab sorts the ends of a link by their text)

`run_projection(natural_state)` reads that part of a lab report; `world_projection(W)` the same from the objects of an engine. Device names are not unique
(twelve FortiAPs are all `FortiAP-231K`), so the projection is a multiset comparison; `engine_identity` (the key sets) is what the metrics use where names are not enough.
"""
from collections import Counter

import resolve as R


def _name(d):
    a = d.get('attrs') or {}          # engines.py (P1, P2 in one pass) keeps the display name in `name`, engines2.py in `attrs`
    return a.get('sysname') or a.get('chassis') or a.get('ip') or d.get('name') or 'device#?'


def world_projection(W):
    names = {i: _name(d) for i, d in W.dev.items()}
    ports = {}
    for p in W.port.values():
        if p['device'] in names:
            ports.setdefault(names[p['device']], []).append((p['name'] or '') + ('*' if p['pseudo'] else ''))
    links = []
    for k in W.link:
        ends = []
        for pid in k:
            p = W.port.get(pid)
            if p is None or p['device'] not in names:
                break
            ends.append('%s:%s' % (names[p['device']], p['name']))
        if len(ends) == 2:
            links.append(sorted(ends))
    return {'devices': sorted(names.values()), 'ports': {k: sorted(v) for k, v in sorted(ports.items())}, 'links': sorted(links),
            'reporters': sorted(_name(d) for d in W.dev.values() if d.get('reporter'))}


def run_projection(run):
    return {'devices': sorted(run['devices']), 'ports': {k: sorted(v) for k, v in sorted(run['ports'].items())},
            'links': sorted(sorted(l['ends']) for l in run['links'] if l['type'] == 'physical_link'), 'reporters': sorted(run['represented_by'])}


def diff(a, b, ports='all'):
    """a = the engine, b = the run: {'devices': (only in a, only in b), 'ports': ..., 'links': ...} as multiset differences, empty when equal.
    ports: `all` (every Port of every Device), `reporters` (only the Ports of the Devices of monitored hosts: the sense of the offline experiment, which counted the phantom Ports of
    reporters and ignored the pseudo Ports of the neighbors), `none`."""
    out = {}
    da, db = Counter(a['devices']), Counter(b['devices'])
    if da != db:
        out['devices'] = (sorted((da - db).elements()), sorted((db - da).elements()))
    keep = set(a.get('reporters', ())) | set(b.get('reporters', ()))
    pa = Counter((d, p) for d, ps in a['ports'].items() for p in ps if ports == 'all' or (ports == 'reporters' and d in keep))
    pb = Counter((d, p) for d, ps in b['ports'].items() for p in ps if ports == 'all' or (ports == 'reporters' and d in keep))
    if pa != pb:
        out['ports'] = (sorted((pa - pb).elements()), sorted((pb - pa).elements()))
    la, lb = Counter(tuple(x) for x in a['links']), Counter(tuple(x) for x in b['links'])
    if la != lb:
        out['links'] = (sorted((la - lb).elements()), sorted((lb - la).elements()))
    return out
