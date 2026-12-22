import os
import json, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from zapi import *
import evidence as EV
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
import topology_json as tj      # the SQL conditions on JSON attrs (model §18)

def readable_hosts(state, key):
    names = {'a': ['SW16-09-ACC-2530-48G', 'SW17-09-ACC-2530-48G', 'SW18-09-ACC-2530-48G'], 'b': ['SW20-07-ACC-2530-48G', 'SW21-07-ACC-2530-48G', 'SW22-07-ACC-2530-48G']}.get(key)
    core = ['SW12-10-CORE-6000-48G', 'SW15-10-POE-6000-24G', 'zbx-office-gw1', 'zbx-office-gw2']
    hosts = state['hosts']
    if key == 's':
        return None
    return [hosts[n] for n in names + core]


def link_rows():
    rows = EV.sql("select e.id, e.type, s.device_id, case when e.type='device_link' then e.dst_id else d.device_id end, " + tj.text('e.attrs', '$.discovered_via') + ", "
                  "(" + tj.number('e.attrs', '$.last_seen_src') + " IS NOT NULL), (" + tj.number('e.attrs', '$.last_seen_dst') + " IS NOT NULL) from topo_edges e join topo_nodes s on s.id=e.src_id "
                  "left join topo_nodes d on d.id=e.dst_id where e.type in ('physical_link','device_link')")
    return rows


def expected(state, key, ev, rh, rep):
    readable = readable_hosts(state, key)
    if readable is None:
        vis = set(ev)
        links = {r[0] for r in link_rows()}
        return vis, links
    vis = EV.visible(ev, rh, readable)
    links = set()
    for lid, t, d1, d2, via, src, dst in link_rows():
        if d1 not in vis or d2 not in vis:
            continue
        if via == 'manual':
            links.add(lid)
            continue
        ok = False
        if src == '1' and set(rep.get(d1, set())) & set(readable):
            ok = True
        if dst == '1' and set(rep.get(d2, set())) & set(readable):
            ok = True
        if ok:
            links.add(lid)
    return vis, links


def run(state):
    ev, rh, rep = EV.evidence()
    names = dict(EV.sql("select id, " + tj.text('attrs', '$.sysname') + " from topo_nodes where type='device'"))
    by_name = {v: k for k, v in names.items() if v}
    probe_devices = {'own A (SW17)': by_name.get('SW17-09-ACC-2530-48G'), 'own B (SW21)': by_name.get('SW21-07-ACC-2530-48G'), 'core (SW12)': by_name.get('SW12-10-CORE-6000-48G'), 'nobody (SW13)': by_name.get('SW13-10-ACC-6000-48G')}
    result = {}
    for key in ('a', 'b', 's'):
        s = Session(state['users'][key]['name'], state['users'][key]['password'])
        r = {'user': state['users'][key]['name']}
        vis, links = expected(state, key, ev, rh, rep)
        # task 149 part 6: the page starts empty (model 2.117): the read asks for the hosts of R1 with their host group (the group of the office stand hosts), no depth limit
        d = s.json('topology.devices.get&groupids[]=' + str(EV.sql("select groupid from hstgrp where name = 'Test'")[0][0]))
        got = {n['id'] for n in d.get('devices', []) if n['type'] == 'device'}
        r['devices'] = {'expected': len(vis), 'got': len(got), 'extra': len(got - vis), 'missing': len(vis - got)}
        rel = [x for x in d.get('relations', []) if x.get('type') in ('physical_link', 'device_link')]
        got_links = {str(x.get('edge_id') or x.get('id')) for x in rel}
        r['links'] = {'expected': len(links), 'got': len(got_links), 'extra': len(got_links - links), 'sample_keys': sorted(rel[0].keys()) if rel else []}
        r['contradictions'] = len(d.get('contradictions', []))
        r['junctions'] = len(d.get('junctions', []))
        for label, dev in probe_devices.items():
            if dev is None:
                continue
            visible = dev in vis
            n = s.json('topology.neighbors.get', id=dev)
            p = s.json('topology.ports.get', id=dev)
            ad = s.json('topology.addresses.get', id=dev)
            r.setdefault('per_device', {})[label] = {'visible': visible, 'neighbors_keys': list(n.keys())[:4], 'neighbors': len(n.get('neighbors', n.get('links', []))) if isinstance(n, dict) else None,
                                                     'ports_groups': len(p.get('groups', p.get('ports', []))) if isinstance(p, dict) else None, 'addresses': len(ad.get('addresses', [])) if isinstance(ad, dict) else None,
                                                     'problems': 'ok'}
        o = s.json('topology.observations.get')
        r['observations'] = len(o.get('observations', o.get('rows', []))) if isinstance(o, dict) else str(o)[:80]
        r['observations_keys'] = list(o.keys())[:5] if isinstance(o, dict) else None
        snap = s.json('topology.snapshots.get')
        r['snapshots'] = 'refused' if ('error' in snap or '_not_json' in snap) else 'allowed'
        st = s.json('topology.ingest.status')
        r['ingest_status'] = {'has_summary': bool(st.get('summary')), 'keys': list(st.keys())[:6]}
        f = s.json('topology.devices.find', q='SW1')
        r['find'] = len(f.get('devices', f.get('results', []))) if isinstance(f, dict) else str(f)[:80]
        h = s.json('topology.hosts.search', q='SW')
        r['hosts_search'] = len(h.get('hosts', h.get('results', []))) if isinstance(h, dict) else (len(h) if isinstance(h, list) else str(h)[:60])
        r['view_page'] = 'page' if s.token_of_topology_page() else 'no page (no csrf token)'
        result[key] = r
    return result
