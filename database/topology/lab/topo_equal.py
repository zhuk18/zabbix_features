#!/usr/bin/env python3
"""Task 154 part 1: the equality check of two stored topologies by natural keys, independent of the raw ids (report 148; server/001 p5_equal.py).

What is compared (everything that a run writes, without the ids and the times):
  - Devices: the sorted set of identity keys (and `replaced`) and the attributes without the times; a Device without a key by its sysname and its Ports;
    `represented_by` (the Host or Proxy by host_ref / proxy_ref, and matched_by); `duplicate_candidates` / `duplicate_dismissed` / `scope_ports` with the ids replaced by the natural signature;
  - Ports: the Device, if_index, name, the attributes without the times, the LAG (by the name of the aggregate);
  - links (physical and device level): the type, the two ends by the signature of their Ports (or Device; a physical link without its direction, D114), the attributes without the times, superseded or not;
  - observations: by claim (the rule `itemid`, the reporter port `local_port_ref`, `remote_key`): the outcome, the precision, the far port reason, the remote attributes, the Device and the link by signature;
  - the counts of each table and the observations by outcome.
Usage:  topo_equal.py fingerprint OUT.json [--database NAME]     (default: the `zabbix` database of the lab through the socket of settings; NAME: a copy of it, task 249)
        topo_equal.py compare A.json B.json [--apart-from-cause]    (exit 1 when they differ; prints the differences)
  --apart-from-cause: the links are compared without the cause of their last replacement (CAUSE: model §4.2 2.159, task 176 part 1), which code before task 176 does not write
"""
import json, os, re, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

VOLATILE = {'last_seen', 'last_seen_src', 'last_seen_dst', 'last_seen_port', 'created_at', 'updated_at', 'first_seen', 'confirmed_at', 'represented_by_at', 'superseded_at', 'seen_at'}


def _clean(value, sig_of_node):
    """The attributes without the times; ids that name nodes are replaced by their signature."""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if k in VOLATILE:
                out[k] = bool(v)      # whether it is there, not when
                continue
            if k in ('device_id', 'port_id', 'edge_id') and isinstance(v, (int, str)) and str(v).isdigit():
                out[k] = sig_of_node.get(int(v), 'id?')
                continue
            if k in ('scope_ports', 'scope_port'):
                v = sorted(str(sig_of_node.get(int(p), p)) for p in (v if isinstance(v, list) else [v]) if str(p).isdigit())
            out[k] = _clean(v, sig_of_node)
        return out
    if isinstance(value, list):
        items = [_clean(i, sig_of_node) for i in value]
        try:
            return sorted(items, key=lambda x: json.dumps(x, sort_keys=True, default=str))
        except TypeError:
            return items
    return value


def _order_key(signature):
    """The signature as the order of two ends sees it: the key of a manual Device is random (expected_check masks it), so it does not decide the order."""
    return re.sub(r'manual:[0-9a-f]{32}', 'manual:#', signature)


def fingerprint(conn):
    cur = conn.cursor()
    cur.execute('SELECT device_id, key_, kind, replaced FROM topo_identity_keys')
    keys = {}
    for d, k, kind, rep in cur.fetchall():
        keys.setdefault(d, []).append((k, int(rep)))
    cur.execute('SELECT id, type, device_id, lag_id, host_ref, proxy_ref, represented_by_node_id, represented_by_matched_by, attrs FROM topo_nodes')
    nodes = {}
    for i, t, d, lag, host_ref, proxy_ref, rb, matched, a in cur.fetchall():
        nodes[i] = {'id': i, 'type': t, 'device_id': d, 'lag_id': lag, 'host_ref': host_ref, 'proxy_ref': proxy_ref, 'rb': rb, 'matched': matched, 'attrs': json.loads(a) if a else {}}
    sig = {}
    # the signature of a node: a Host or a Proxy by its reference, a Device by its keys (else its sysname and the names of its Ports), a Port by its Device and its if_index and name
    for i, n in nodes.items():
        if n['type'] == 'host':
            sig[i] = 'host:%s' % n['host_ref']
        elif n['type'] == 'proxy':
            sig[i] = 'proxy:%s' % n['proxy_ref']
    ports_of = {}
    for i, n in nodes.items():
        if n['type'] == 'port':
            ports_of.setdefault(n['device_id'], []).append(n['attrs'].get('name'))
    for i, n in nodes.items():
        if n['type'] == 'device':
            ks = sorted(k for k, _ in keys.get(i, []))
            sig[i] = 'D[' + '|'.join(ks) + ']' if ks else 'D<%s;%s>' % (n['attrs'].get('sysname'), ','.join(sorted(str(p) for p in ports_of.get(i, []))))
    for i, n in nodes.items():
        if n['type'] == 'port':
            sig[i] = 'P(%s;%s;%s)' % (sig.get(n['device_id'], '?'), n['attrs'].get('if_index'), n['attrs'].get('name'))
    devices, ports = [], []
    for i, n in nodes.items():
        if n['type'] == 'device':
            devices.append(json.dumps({'sig': sig[i], 'keys': sorted(keys.get(i, [])), 'rb': sig.get(n['rb']), 'matched': n['matched'], 'attrs': _clean(n['attrs'], sig)}, sort_keys=True, default=str))
        elif n['type'] == 'port':
            lag = sig.get(n['lag_id'])
            ports.append(json.dumps({'sig': sig[i], 'lag': lag, 'attrs': _clean(n['attrs'], sig)}, sort_keys=True, default=str))
    devices.sort(), ports.sort()
    cur.execute('SELECT id, type, src_id, dst_id, attrs FROM topo_edges')
    edges, edge_sig = [], {}
    rows = cur.fetchall()
    reversed_ = set()
    for i, t, s, d, a in rows:
        ends = [str(sig.get(s, s)), str(sig.get(d, d))]
        # D114 (server/028): a physical link is compared without its direction: the ends in the order of their natural keys (the stored order follows the Port ids, so the order of creation)
        if t == 'physical_link' and _order_key(ends[1]) < _order_key(ends[0]):
            ends.reverse()
            reversed_.add(i)
        edge_sig[i] = '%s(%s>%s)' % (t, ends[0], ends[1])
    for i, t, s, d, a in rows:
        at = json.loads(a) if a else {}
        if i in reversed_:      # the sides follow their ends
            at = {{'last_seen_src': 'last_seen_dst', 'last_seen_dst': 'last_seen_src'}.get(k, k): v for k, v in at.items()}
        edges.append(json.dumps({'sig': edge_sig[i], 'superseded': 'superseded_at' in at, 'attrs': _clean(at, sig)}, sort_keys=True, default=str))
    edges.sort()
    cur.execute('SELECT r.itemid, o.local_port_ref, o.local_port_id, o.remote_key, o.remote_attrs, o.outcome, o.edge_id, o.device_id, o.link_precision, o.far_port_reason, o.precision_lower FROM topo_link_state o JOIN topo_lld_row r ON r.topo_lld_rowid=o.row_id')
    obs = []
    by_outcome = {}
    for itemid, ref, lp, rk, ra, outcome, eid, did, prec, reason, lower in cur.fetchall():
        by_outcome[outcome] = by_outcome.get(outcome, 0) + 1
        obs.append(json.dumps({'item': itemid, 'ref': ref, 'remote': rk, 'outcome': outcome, 'local_port': sig.get(lp), 'edge': edge_sig.get(eid), 'device': sig.get(did), 'precision': prec,
                               'reason': reason, 'lower': int(lower or 0), 'attrs': _clean(json.loads(ra) if ra else {}, sig)}, sort_keys=True, default=str))
    obs.sort()
    return {'devices': devices, 'ports': ports, 'edges': edges, 'observations': obs, 'counts': {'devices': len(devices), 'ports': len(ports), 'edges': len(edges), 'observations': len(obs)},
            'observations_by_outcome': dict(sorted(by_outcome.items()))}


CAUSE = ('superseded_by', 'superseded_run', 'superseded_reporter', 'superseded_user')


def without_cause(edges):
    """The links of a fingerprint without the attrs of CAUSE (the other attrs, the ends and `superseded` stay)."""
    out = []
    for e in edges:
        d = json.loads(e)
        for k in CAUSE:
            d['attrs'].pop(k, None)
        out.append(json.dumps(d, sort_keys=True, default=str))
    return sorted(out)


def compare(a, b, apart_from_cause=False):
    out = {}
    for section in ('devices', 'ports', 'edges', 'observations'):
        sa, sb = a[section], b[section]
        if section == 'edges' and apart_from_cause:
            sa, sb = without_cause(sa), without_cause(sb)
        if sa != sb:
            ca, cb = set(sa), set(sb)
            out[section] = {'only_a': len(ca - cb), 'only_b': len(cb - ca), 'count_a': len(sa), 'count_b': len(sb), 'sample_a': sorted(ca - cb)[:2], 'sample_b': sorted(cb - ca)[:2]}
    if a['observations_by_outcome'] != b['observations_by_outcome']:
        out['observations_by_outcome'] = [a['observations_by_outcome'], b['observations_by_outcome']]
    return out


def _conn(database=None):
    from labsim import db, model
    settings = model.load_lab(None).settings
    if database is None:
        return db.connect(settings)
    # a copy of the lab database (task 249): read only, so the guard of `zabbix` does not apply
    import mysql.connector
    conn = mysql.connector.connect(user=settings.get('db_user', 'zabbix'), password=settings.get('db_password', ''), database=database,
                                   unix_socket=settings.get('db_socket', '/var/run/mysqld/mysqld.sock'))
    conn.cursor().execute('SET SESSION TRANSACTION READ ONLY')
    return conn


if __name__ == '__main__':
    if len(sys.argv) in (3, 5) and sys.argv[1] == 'fingerprint' and sys.argv[3:4] in ([], ['--database']):
        json.dump(fingerprint(_conn(sys.argv[4] if len(sys.argv) == 5 else None)), open(sys.argv[2], 'w'))
        print('fingerprint written:', sys.argv[2])
    elif len(sys.argv) in (4, 5) and sys.argv[1] == 'compare' and sys.argv[4:] in ([], ['--apart-from-cause']):
        d = compare(json.load(open(sys.argv[2])), json.load(open(sys.argv[3])), sys.argv[4:] == ['--apart-from-cause'])
        print('EQUAL' if not d else 'DIFFERENT ' + json.dumps(d)[:3000])
        sys.exit(1 if d else 0)
    else:
        print(__doc__)
        sys.exit(2)
