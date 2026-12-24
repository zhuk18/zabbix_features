#!/usr/bin/env python3
"""Task server/028 (D114): a link's `discovered_via` and a promoted pseudo port follow the current input, not the order of the rules or of the runs.

    d114_check.py [source] [pseudo]      (default: both); exit 0 when all checks hold

  source (model 4.2): host d114-a has a CDP rule with a lower item id than its LLDP rule, both report the cable to d114-b: the link says `lldp`; with the LLDP rule
    disabled the next run says `cdp`; enabled again, `lldp`.
  pseudo (model 6.7.3): d114-c reports d114-d by a numeric local port id before d114-d has any Port (a pseudo port with `local_ifindex`); then d114-d's PORTS rows
    arrive: the real Port is not pseudo and has no `local_ifindex`. A real Port that still carries `local_ifindex` loses it at the next run.

It empties the topology tables of the lab database `zabbix` (restore a stand afterwards), makes its own hosts and deletes them by id. Rows are written as the LLD
worker writes them (fixture_run.load_rule). Needs ZBX_TOKEN and a server with StartTopologyManagers >= 1.
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from fixture_run import load_rule
from labsim import bench, db, model, runner, zbx
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import topo_prototype   # noqa: E402

GROUP = 'D114 check'
MAC = {'a': 'a2:d1:14:00:00:01', 'b': 'a2:d1:14:00:00:02', 'c': 'a2:d1:14:00:00:03', 'd': 'a2:d1:14:00:00:04'}
failures = []


def check(what, ok, got=None):
    print('%s %s%s' % ('PASS' if ok else 'FAIL', what, '' if ok else ' (got %r)' % (got,)))
    if not ok:
        failures.append(what)


def make_host(api, groupid, name, ip, kinds):
    """A host with trapper topology rules, created in the order of `kinds` (so their item ids rise in that order). Returns (hostid, {kind: itemid})."""
    hostid = api.call('host.create', {'host': name, 'groups': [{'groupid': groupid}],
                                      'interfaces': [{'type': 2, 'main': 1, 'useip': 1, 'ip': ip, 'dns': '', 'port': '161', 'details': {'version': 2, 'bulk': 1, 'community': 'bench'}}]})['hostids'][0]
    items = {}
    for kind in kinds:
        key, ttype = bench.RULES[kind]
        itemid = api.call('discoveryrule.create', {'hostid': hostid, 'name': 'D114 ' + kind, 'key_': key, 'type': 2})['itemids'][0]
        topo_prototype.set_topology(api.call, itemid)
        items[kind] = int(itemid)
    return int(hostid), items


def port_row(mac, if_index):
    name = 'Gi0/%d' % if_index
    return {'raw_key': 'p%d' % if_index, 'if_index': if_index, 'row_json': {'if_index': if_index, 'name': name, 'loc_chassis': mac}}


def neighbor_row(source, loc, rem, rem_name, rem_port, rem_port_type, if_index=1):
    return {'raw_key': '%s%d' % (source, if_index), 'if_index': if_index,
            'row_json': {'if_index': if_index, 'loc_chassis': MAC[loc], 'loc_chassis_type': 'macAddress', 'rem_chassis': MAC[rem], 'rem_chassis_type': 'macAddress',
                         'rem_sysname': rem_name, 'rem_port': rem_port, 'rem_port_type': rem_port_type, 'source': source}}


def load(conn, host, kind, rows):
    hostid, items = host
    load_rule(conn, items[kind], hostid, bench.RULES[kind][1], {'clock': int(time.time()), 'rows': rows}, int(time.time()))


def run(settings):
    time.sleep(1)      # the run of the lab is told apart by its start time
    runner.run_ingest(settings)


def links(conn):
    cur = conn.cursor()
    cur.execute("SELECT attrs FROM topo_edges WHERE type IN ('physical_link','device_link')")
    return [json.loads(a) for a, in cur.fetchall()]


def ports(conn, if_index):
    cur = conn.cursor()
    cur.execute("SELECT id, attrs FROM topo_nodes WHERE type = 'port'")
    return {i: a for i, a in ((i, json.loads(a)) for i, a in cur.fetchall()) if a.get('if_index') == if_index}


def case_source(api, settings, conn, groupid, hosts):
    a = make_host(api, groupid, 'd114-a', '10.214.0.1', ('ports', 'cdp', 'lldp'))
    hosts.append(a[0])
    b = make_host(api, groupid, 'd114-b', '10.214.0.2', ('ports',))
    hosts.append(b[0])
    time.sleep(3)
    check('source: the CDP rule has the lower item id', a[1]['cdp'] < a[1]['lldp'], a[1])
    load(conn, a, 'ports', [port_row(MAC['a'], 1)])
    load(conn, b, 'ports', [port_row(MAC['b'], 1)])
    for source in ('cdp', 'lldp'):
        load(conn, a, source, [neighbor_row(source, 'a', 'b', 'd114-b', 'Gi0/1', 'interfaceName')])
    for what, status, want in (('both rules enabled', None, 'lldp'), ('the LLDP rule disabled', 1, 'cdp'), ('the LLDP rule enabled again', 0, 'lldp')):
        if status is not None:
            api.call('discoveryrule.update', {'itemid': a[1]['lldp'], 'status': status})
        run(settings)
        got = [x.get('discovered_via') for x in links(conn)]
        check('source: %s: one link, discovered_via %s' % (what, want), got == [want], got)


def case_pseudo(api, settings, conn, groupid, hosts):
    c = make_host(api, groupid, 'd114-c', '10.214.0.3', ('ports', 'lldp'))
    hosts.append(c[0])
    d = make_host(api, groupid, 'd114-d', '10.214.0.4', ('ports',))
    hosts.append(d[0])
    time.sleep(3)
    load(conn, c, 'ports', [port_row(MAC['c'], 1)])
    load(conn, c, 'lldp', [neighbor_row('lldp', 'c', 'd', 'd114-d', '47', 'local')])
    run(settings)
    first = ports(conn, 47)
    got = [(a.get('pseudo'), a.get('local_ifindex')) for a in first.values()]
    check('pseudo: before the walk of d114-d, one pseudo port 47 with local_ifindex', got == [(True, True)], got)

    load(conn, d, 'ports', [port_row(MAC['d'], 47)])
    run(settings)
    second = ports(conn, 47)
    check('pseudo: the real Port takes the node of the pseudo port', list(second) == list(first), (list(first), list(second)))
    got = [(a.get('pseudo'), a.get('local_ifindex')) for a in second.values()]
    check('pseudo: the real Port is not pseudo and has no local_ifindex', got == [(False, None)], got)

    # a Port that was already real and still carries the attribute (a lab upgraded from before D114)
    cur = conn.cursor()
    for i, a in second.items():
        cur.execute('UPDATE topo_nodes SET attrs = %s WHERE id = %s', (json.dumps(dict(a, local_ifindex=True)), i))
    run(settings)
    got = [a.get('local_ifindex') for a in ports(conn, 47).values()]
    check('pseudo: a real Port with a left local_ifindex loses it at the next run', got == [None], got)


def main(argv):
    if not os.environ.get('ZBX_TOKEN'):
        print('ZBX_TOKEN is not set')
        return 2
    cases = argv or ['source', 'pseudo']
    settings = model.load_lab(None).settings
    api = zbx.Api(settings['zabbix']['url'])
    conn = db.connect(settings)
    conn.autocommit = True
    if api.call('host.get', {'filter': {'host': ['d114-a', 'd114-b', 'd114-c', 'd114-d']}, 'output': ['host']}):
        print('the hosts d114-* exist already: remove them first')
        return 2
    have = api.call('hostgroup.get', {'filter': {'name': [GROUP]}})
    groupid = have[0]['groupid'] if have else api.call('hostgroup.create', {'name': GROUP})['groupids'][0]
    hosts = []
    try:
        for name in cases:
            db.reset_topo(conn)
            {'source': case_source, 'pseudo': case_pseudo}[name](api, settings, conn, groupid, hosts)
    finally:
        if hosts:
            api.call('host.delete', hosts)
        api.call('hostgroup.delete', [groupid])
        db.reset_topo(conn)
    print('%d failed' % len(failures))
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
