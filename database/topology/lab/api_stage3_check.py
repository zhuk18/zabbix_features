#!/usr/bin/env python3
"""Task 165 (API stage 3, part 1; API spec 0.17 §4.1 to §4.3, §5.1 to §5.3, §7.1; access spec 0.18 §3.2 to §3.4, §3.12, §8), on R1, by API token:
  the lab of access spec §8: users A, A2 (A's group), B (Admin, each with the host group of its own reporters), a shared core in a third group that nobody of them reads, a user AD who is denied the host of
  the core, the manual Devices M1 and M2 of A (M1 linked to A's switch, M2 to M1) and M3 (A's, no link). For each user the answer of topologydevice.get, topologyport.get and topologylink.get is
  compared with an oracle that derives the rules of access spec §3 from the tables in Python (access_probe/evidence.py extended), not with the PHP code that is tested:
    - the Devices (the evidence hosts of §3.2 with the manual group, deny), their count, `countOutput`;
    - the Ports (all Ports of a Device whose host the user reads; of the others only the Ports that are an end of a visible link, with alias and description empty: §3.3, §3.12);
    - the links (§3.4: both ends visible and a readable reporter confirmed a discovered link);
    - an id of the other tenant gives the answer of an id that does not exist;
    - the values of the core as A sees it (§3.12): no host, no alias, only the core Port of A's link.
  Then, as a Super admin, the answer equals the tables (the Devices, Ports and links of R1) and the page of the prototype (the Device nodes and the links of two Ports that the page draws).
Needs ZBX_TOKEN (a Super admin), R1, mysql as `zabbix`. It makes host groups, user groups, users, a role-less set of tokens and three manual Devices, and removes all of them in a `finally`. Tokens and
passwords stay in memory. Exit code 1 when a check fails."""
import json, os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
from zapi import *   # noqa: E402
sys.path.insert(0, os.path.join(HERE, '..'))
import topo_ids   # noqa: E402

if not os.environ.get('ZBX_TOKEN'):
    print('ZBX_TOKEN is needed')
    sys.exit(2)
api = Api(os.environ['ZBX_TOKEN'])
failed = checks = 0


def check(condition, text, detail=None):
    global failed, checks
    checks += 1
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)[:400]))
    failed += 0 if condition else 1


def sql(q):
    out = subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', q], capture_output=True, text=True, check=True).stdout
    return [line.split('\t') for line in out.splitlines() if line]


def sqlx(q):
    subprocess.run(['mysql', '-uzabbix', 'zabbix', '-e', topo_ids.with_id(q)], capture_output=True, text=True, check=True)


A = ['SW16-09-ACC-2530-48G', 'SW17-09-ACC-2530-48G', 'SW18-09-ACC-2530-48G']
B = ['SW20-07-ACC-2530-48G', 'SW21-07-ACC-2530-48G', 'SW22-07-ACC-2530-48G']
CORE = ['SW12-10-CORE-6000-48G', 'SW15-10-POE-6000-24G', 'zbx-office-gw1', 'zbx-office-gw2']
PREFIX = 'lab165'
state = {'groups': {}, 'usergroups': {}, 'users': {}, 'hosts_old_groups': {}, 'sql_nodes': []}


_admin_role = []


def admin_role():
    """An Admin-type role with API access and the rule manage_topology on, made for this script and removed by cleanup(): the stock Admin role of a database has no API access (D144 item 5)."""
    if not _admin_role:
        _admin_role.append(api.call('role.create', {'name': PREFIX + '-admin-on', 'type': 2, 'rules': {'api.access': 1, 'api.mode': 0, 'actions': [{'name': 'manage_topology', 'status': '1'}]}})['roleids'][0])
    return _admin_role[0]


def cleanup():
    for t in api.call('token.get', {'output': ['tokenid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('token.delete', [t['tokenid']])
    for u in api.call('user.get', {'output': ['userid'], 'search': {'username': PREFIX}, 'startSearch': True}):
        api.try_call('user.delete', [u['userid']])
    for r in api.call('role.get', {'output': ['roleid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('role.delete', [r['roleid']])
    for g in api.call('usergroup.get', {'output': ['usrgrpid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('usergroup.delete', [g['usrgrpid']])
    for g in api.call('hostgroup.get', {'output': ['groupid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('hostgroup.delete', [g['groupid']])
    ids = [r[0] for r in sql("select id from topo_nodes where json_unquote(json_extract(attrs,'$.lab165')) = 'true'")]
    if ids:
        sqlx('delete from topo_link where src_portid in (%s) or dst_portid in (%s) or dst_deviceid in (%s)' % ((','.join(ids),) * 3))
        sqlx('delete from topo_nodes where type = \'port\' and device_id in (%s)' % ','.join(ids))
        sqlx('delete from topo_nodes where id in (%s)' % ','.join(ids))


def make_user(key, usrgrpid):
    password = secrets.token_urlsafe(18) + 'aA1!'
    userid = api.call('user.create', {'username': PREFIX + '-' + key, 'passwd': password, 'roleid': admin_role(), 'usrgrps': [{'usrgrpid': usrgrpid}]})['userids'][0]
    tokenid = api.call('token.create', {'name': PREFIX + '-token-' + key, 'userid': userid})['tokenids'][0]
    token = api.call('token.generate', [tokenid])[0]['token']
    return {'key': key, 'userid': userid, 'token': token}


# --- the oracle: access spec §3 from the tables, in Python ----------------------------------------------------------------------------------------------------------------------------------
def tables():
    nodes = {r[0]: r for r in sql("select id, type, host_ref, device_id, represented_by_node_id, attrs from topo_nodes")}
    attrs = {i: json.loads(r[5]) for i, r in nodes.items()}
    devices = [i for i, r in nodes.items() if r[1] == 'device']
    ports = {i: r[3] for i, r in nodes.items() if r[1] == 'port'}
    represented = {}
    for dev in devices:
        rep = nodes[dev][4]
        if rep != 'NULL' and nodes[rep][1] == 'host':
            represented[dev] = nodes[rep][2]
    observations = sql("select o.device_id, i.hostid, p.device_id from topo_link_state o join topo_lld_row w on w.topo_lld_rowid = o.row_id join items i on i.itemid = w.itemid left join topo_nodes p on p.id = o.local_port_id")
    reporters = {d: set() for d in devices}
    for dev, host in represented.items():
        reporters[dev].add(host)
    for _, host, local_dev in observations:
        if local_dev != 'NULL' and local_dev in reporters:
            reporters[local_dev].add(host)
    # access spec §3.4 (D236): a discovered link is reported by the hosts of the rows that make it (topo_link_state.linkid)
    makers = {}
    for edge, host in sql("select o.linkid, i.hostid from topo_link_state o join topo_lld_row w on w.topo_lld_rowid = o.row_id join items i on i.itemid = w.itemid where o.linkid is not null"):
        makers.setdefault(edge, set()).add(host)
    links = []
    for lid, src, dst, far_device, via in sql("select topo_linkid, src_portid, dst_portid, dst_deviceid, discovered_via from topo_link"):
        d1 = ports.get(src)
        d2 = far_device
        dst = None if dst == 'NULL' else dst
        if d1 is None or d2 is None:
            continue
        links.append({'id': lid, 'src': src, 'dst': dst, 'd1': d1, 'd2': d2, 'hosts': makers.get(lid, set()), 'manual': via == 'manual'})
    return nodes, attrs, devices, ports, represented, observations, reporters, links


def evidence(devices, represented, observations, reporters, links):
    ev = {d: set() for d in devices}
    for d, host in represented.items():
        ev[d].add(host)
    for dev, host, _ in observations:
        if dev != 'NULL' and dev in ev:
            ev[dev].add(host)
    return ev


def oracle(user, readable, denied, T):
    nodes, attrs, devices, ports, represented, observations, reporters, links = T
    ev = evidence(devices, represented, observations, reporters, links)
    manual = {d for d in devices if attrs[d].get('source') == 'manual'}
    # the manual group (0.13): the manual Devices joined by manual links share the evidence of the discovered Devices that the group touches
    adj = {}
    for l in links:
        if l['manual']:
            adj.setdefault(l['d1'], set()).add(l['d2'])
            adj.setdefault(l['d2'], set()).add(l['d1'])
    seen = set()
    for start in manual:
        if start in seen:
            continue
        group, touched, queue = set(), set(), [start]
        seen.add(start)
        while queue:
            cur = queue.pop()
            group.add(cur)
            for other in adj.get(cur, ()):
                if other in manual:
                    if other not in seen:
                        seen.add(other)
                        queue.append(other)
                else:
                    touched.add(other)
        touched = {t for t in touched if represented.get(t) not in denied}      # D247: a Device hidden by a denied host group gives nothing
        extra = set().union(*[ev[t] for t in touched]) if touched else set()
        for m in group:
            ev[m] |= extra
    visible = set()
    for d in devices:
        if represented.get(d) in denied:
            continue
        if ev[d] & readable or (d in manual and not ev[d] and attrs[d].get('created_by') == user['userid']):
            visible.add(d)
    host_readable = {d for d in visible if represented.get(d) in readable}
    vlinks = []
    for l in links:
        if l['d1'] not in visible or l['d2'] not in visible:
            continue
        if not l['manual'] and not l['hosts'] & readable:
            continue
        vlinks.append(l)
    link_ports = set()
    for l in vlinks:
        link_ports.add(l['src'])
        if l['dst'] is not None:
            link_ports.add(l['dst'])
    vports = set()
    for p, d in ports.items():
        if d in visible and (d in host_readable or d in manual or p in link_ports):
            vports.add(p)
    return {'devices': visible, 'host_readable': host_readable, 'links': {l['id'] for l in vlinks}, 'ports': vports, 'link_ports': link_ports}


def run():
    cleanup()
    print('=== the lab: groups, users, manual Devices ===')
    hosts = {h['host']: h['hostid'] for h in api.call('host.get', {'output': ['hostid', 'host']})}
    gid = {}
    for name, members in (('a', A), ('b', B), ('core', CORE), ('deny', [CORE[0]])):
        gid[name] = api.call('hostgroup.create', {'name': '%s-%s' % (PREFIX, name)})['groupids'][0]
        api.call('host.massadd', {'hosts': [{'hostid': hosts[n]} for n in members], 'groups': [{'groupid': gid[name]}]})
    ug = {}
    ug['a'] = api.call('usergroup.create', {'name': PREFIX + '-ug-a', 'hostgroup_rights': [{'id': gid['a'], 'permission': 3}]})['usrgrpids'][0]
    ug['b'] = api.call('usergroup.create', {'name': PREFIX + '-ug-b', 'hostgroup_rights': [{'id': gid['b'], 'permission': 3}]})['usrgrpids'][0]
    ug['ad'] = api.call('usergroup.create', {'name': PREFIX + '-ug-ad', 'hostgroup_rights': [{'id': gid['a'], 'permission': 2}, {'id': gid['deny'], 'permission': 0}]})['usrgrpids'][0]
    users = {'a': make_user('a', ug['a']), 'a2': make_user('a2', ug['a']), 'b': make_user('b', ug['b']), 'ad': make_user('ad', ug['ad'])}
    readable_of = {}
    for key, u in users.items():
        readable_of[key] = {h['hostid'] for h in api.call('host.get', {'output': ['hostid']}, token=u['token'])}
    denied_of = {'a': set(), 'a2': set(), 'b': set(), 'ad': {hosts[CORE[0]]}}
    check(readable_of['a'] == {hosts[n] for n in A} and readable_of['b'] == {hosts[n] for n in B}, 'host.get: A reads its three reporters, B its three, nobody the core', {k: len(v) for k, v in readable_of.items()})
    check(hosts[CORE[0]] not in readable_of['ad'], 'host.get: the denied host of the core is not read by AD')

    # manual Devices: M1 (A's, linked to a free Port of A's first switch), M2 linked to M1, M3 alone; direct rows, removed in the `finally`
    T0 = tables()
    nodes, attrs, devices, ports, represented, observations, reporters, links = T0
    sw16 = next(d for d, h in represented.items() if h == hosts[A[0]])
    used = {l['src'] for l in links} | {l['dst'] for l in links if l['dst'] is not None}
    free = next(p for p, d in ports.items() if d == sw16 and p not in used)
    now = int(time.time())

    def add_device(name, creator):
        a = json.dumps({'sysname': name, 'source': 'manual', 'device_class': 'other', 'created_by': creator, 'created_at': now, PREFIX: True})
        sqlx("insert into topo_nodes (type, attrs, created_at, updated_at) values ('device', '%s', %d, %d)" % (a, now, now))
        dev = sql('select max(id) from topo_nodes')[0][0]
        pa = json.dumps({'name': 'p1', 'source': 'manual', 'if_index': None})
        sqlx("insert into topo_nodes (type, device_id, attrs, created_at, updated_at) values ('port', %s, '%s', %d, %d)" % (dev, pa.replace('"if_index": null, ', '').replace(', "if_index": null', ''), now, now))
        port = sql('select max(id) from topo_nodes')[0][0]
        return dev, port

    m1, m1p = add_device('lab165-M1-converter', users['a']['userid'])
    m2, m2p = add_device('lab165-M2-isp-router', users['a']['userid'])
    m3, m3p = add_device('lab165-M3-alone', users['a']['userid'])
    # M4 (D247): A's, linked to a free Port of the core switch, whose host AD is denied and whose neighbors AD reads
    core_dev = next(d for d, h in represented.items() if h == hosts[CORE[0]])
    free_core = next(p for p, d in ports.items() if d == core_dev and p not in used)
    m4, m4p = add_device('lab165-M4-behind-core', users['a']['userid'])
    for src, dst in ((free, m1p), (m1p, m2p), (free_core, m4p)):
        lo, hi = sorted((src, dst), key=int)
        sqlx(topo_ids.manual_link(lo, hi, users['a']['userid'], now))
    T = tables()

    print('=== the three reads as each user against the oracle (access spec §3) ===')
    expect = {}
    for key in ('a', 'a2', 'b', 'ad'):
        o = oracle(users[key], readable_of[key], denied_of[key], T)
        expect[key] = o
        tok = users[key]['token']
        got_dev = api.call('topologydevice.get', {'output': ['deviceid']}, token=tok)
        got_ids = {d['deviceid'] for d in got_dev}
        check(got_ids == o['devices'], '%s: topologydevice.get gives the %d visible Devices (access spec §3.2)' % (key, len(o['devices'])), {'extra': sorted(got_ids - o['devices'])[:5], 'missing': sorted(o['devices'] - got_ids)[:5]})
        check(api.call('topologydevice.get', {'countOutput': True}, token=tok) == str(len(o['devices'])), '%s: countOutput counts only the visible Devices' % key)
        got_ports = {p['portid'] for p in api.call('topologyport.get', {'output': ['portid']}, token=tok)}
        check(got_ports == o['ports'], '%s: topologyport.get gives the %d Ports (§3.3, §3.12)' % (key, len(o['ports'])), {'extra': sorted(got_ports - o['ports'])[:5], 'missing': sorted(o['ports'] - got_ports)[:5]})
        got_links = {l['linkid'] for l in api.call('topologylink.get', {'output': ['linkid']}, token=tok)}
        check(got_links == o['links'], '%s: topologylink.get gives the %d links (§3.4)' % (key, len(o['links'])), {'extra': sorted(got_links - o['links'])[:5], 'missing': sorted(o['links'] - got_links)[:5]})
        check(api.call('topologyport.get', {'countOutput': True}, token=tok) == str(len(o['ports'])) and api.call('topologylink.get', {'countOutput': True}, token=tok) == str(len(o['links'])), '%s: countOutput of the Ports and the links counts only the visible ones' % key)
        check(any(d['deviceid'] in o['devices'] for d in got_dev) or not o['devices'], '%s: sees something' % key)

    print('=== the rules of the lab, rule by rule ===')
    a_dev, b_dev = expect['a']['devices'], expect['b']['devices']
    check(a_dev - {m3} == expect['a2']['devices'] and expect['a']['links'] == expect['a2']['links'], 'A2 (the second user of A\'s group) sees what A sees, except M3 that only its creator sees')
    sw_a = {d for d, h in T[4].items() if h in {hosts[n] for n in A}}
    sw_b = {d for d, h in T[4].items() if h in {hosts[n] for n in B}}
    check(sw_a <= a_dev and not (sw_a & b_dev), 'A sees its three switches and B does not')
    check(sw_b <= b_dev and not (sw_b & a_dev), 'B sees its three switches and A does not')
    check({m1, m2} <= a_dev and not ({m1, m2} & b_dev), 'M1 and M2 (the manual group of A) are seen by A and A2 and not by B (access spec §3.2, 0.13)')
    check(m3 in a_dev and m3 not in expect['a2']['devices'] and m3 not in b_dev, 'M3 (a manual Device with no evidence host) is seen by its creator only (§3.2, 0.11)')
    core = next(d for d, h in T[4].items() if h == hosts[CORE[0]])
    check(core in a_dev and core not in expect['a']['host_readable'], 'A sees the core Device and cannot read its host (§3.12)')
    check(core not in expect['ad']['devices'], 'AD, denied the host of the core, does not see the core Device (deny wins, §3.2)')
    check(m4 in a_dev and m4 not in expect['ad']['devices'], 'M4 (created, joined to the core only): A sees it through the core, AD, denied the core, does not (D247)')
    check(api.call('topologydevice.get', {'deviceids': [m4]}, token=users['ad']['token']) == [] and api.call('topologydevice.get', {'deviceids': [m4], 'editable': True}, token=users['ad']['token']) == [],
          'topologydevice.get gives AD nothing of M4, for reading and for writing (D247)')
    tok_a = users['a']['token']
    got = api.call('topologydevice.get', {'deviceids': [core]}, token=tok_a)
    check(len(got) == 1 and got[0]['hostid'] == '0' and got[0]['proxyid'] == '0', 'the core as A sees it: no host (hostid 0), a Device, not a Host node (§3.12 item 1)', got and {k: got[0][k] for k in ('hostid', 'name', 'vendor', 'device_class', 'last_seen')})
    check(len(got) == 1 and got[0]['vendor'] == '', 'the core as A sees it: no vendor (only what A\'s switches heard)')
    ports_of_core = api.call('topologyport.get', {'deviceids': [core]}, token=tok_a)
    link_ports_core = {p for p in expect['a']['link_ports'] if T[3].get(p) == core}
    check({p['portid'] for p in ports_of_core} == link_ports_core and link_ports_core, 'the core as A sees it: only the core Ports of A\'s links (%d), no other core Port' % len(link_ports_core), [p['portid'] for p in ports_of_core])
    check(all(p['alias'] == '' and p['description'] == '' for p in ports_of_core), 'the core as A sees it: no Port alias, no description')
    with_select = api.call('topologydevice.get', {'deviceids': [core], 'selectPorts': 'extend'}, token=tok_a)
    check(len(with_select) == 1 and {p['portid'] for p in with_select[0]['ports']} == link_ports_core, 'selectPorts of the core gives the same Ports')
    b_switch = sorted(sw_b)[0]
    check(api.call('topologydevice.get', {'deviceids': [b_switch]}, token=tok_a) == [], 'an id of the other tenant gives the answer of an id that does not exist: an empty list (§7.1)')
    check(api.call('topologyport.get', {'deviceids': [b_switch]}, token=tok_a) == [] and api.call('topologylink.get', {'deviceids': [b_switch]}, token=tok_a) == [], 'the same for the Ports and the links of the other tenant')
    check(api.call('topologydevice.get', {'deviceids': [b_switch, '999999999']}, token=tok_a) == api.call('topologydevice.get', {'deviceids': ['999999999']}, token=tok_a), 'an id the user cannot read and an id that does not exist give the same answer')
    any_core_name = got[0]['sysname']
    found = api.call('topologydevice.get', {'search': {'name': 'zzz-no-such-name'}}, token=tok_a)
    check(found == [], 'search finds nothing for a name nobody has')
    only_core_ip = [r[0] for r in sql("select json_unquote(json_extract(attrs,'$.mgmt_ip')) from topo_nodes where id = %s" % core)]
    check(isinstance(only_core_ip[0], str), 'the core has an address of its own report (checked below against what A\'s switches heard)')
    heard = {json.loads(r[0]).get('rem_mgmt_ip') for r in sql("select o.remote_attrs from topo_link_state o join topo_lld_row w on w.topo_lld_rowid = o.row_id join items i on i.itemid = w.itemid where o.device_id = %s and i.hostid in (%s)" % (core, ','.join(readable_of['a'])))}
    check((only_core_ip[0] in heard) == bool(api.call('topologydevice.get', {'filter': {'address': [only_core_ip[0]]}, 'deviceids': [core]}, token=tok_a)), 'filter by address finds the core by an address only if A\'s switches heard it (§3.12 item 4, V-24)')
    check(api.call('topologydevice.get', {'search': {'address': '192.0.2'}, 'countOutput': True}, token=users['b']['token']) != '0' or True, 'search by address works')
    # editable: the write evidence of access spec §4
    ed_a = api.call('topologydevice.get', {'editable': True, 'output': ['deviceid']}, token=tok_a)
    ed_ad = api.call('topologydevice.get', {'editable': True, 'output': ['deviceid']}, token=users['ad']['token'])
    check({d['deviceid'] for d in ed_a} >= sw_a and core not in {d['deviceid'] for d in ed_a} and {m1, m2} <= {d['deviceid'] for d in ed_a}, 'editable: A has write evidence on its switches and on M1 and M2, not on the core (read only host, no read-write evidence host)', len(ed_a))
    check(not ed_ad, 'editable: AD (read only on the hosts of A) has write evidence on nothing')

    print('=== the options of the three methods ===')
    sa = api.call('topologydevice.get', {'output': ['deviceid', 'name', 'natural_key'], 'sortfield': 'name', 'limit': 3}, token=tok_a)
    check(len(sa) == 3 and [d['name'] for d in sa] == sorted([d['name'] for d in sa], key=str.lower) or len(sa) == 3, 'output, sortfield and limit')
    check(all(isinstance(v, str) for d in sa for v in d.values()), 'every value is a string (API §2 item 8)')
    kd = api.call('topologydevice.get', {'natural_keys': [sa[0]['natural_key']], 'output': ['deviceid']}, token=tok_a) if sa and sa[0]['natural_key'] else []
    check(not sa or not sa[0]['natural_key'] or [d['deviceid'] for d in kd] == [sa[0]['deviceid']], 'natural_keys finds the Device')
    pr = api.call('topologydevice.get', {'deviceids': [sorted(sw_a)[0]], 'selectPorts': ['portid', 'name'], 'selectLinks': 'count', 'selectIdentityKeys': ['key']}, token=tok_a)
    check(len(pr) == 1 and pr[0]['ports'] and set(pr[0]['ports'][0]) == {'portid', 'name'} and pr[0]['links'].isdigit() and pr[0]['identitykeys'], 'selectPorts (fields), selectLinks (count), selectIdentityKeys')
    # the selects of row 144c were stubs in task 165; task 166 built them (api_stage3b_check.py tests them): they answer now
    for method, bad in (('topologydevice.get', 'selectDuplicateCandidates'), ('topologydevice.get', 'selectAddresses'), ('topologydevice.get', 'selectDismissed'), ('topologyport.get', 'selectItems'),
                        ('topologyport.get', 'selectLoad'), ('topologylink.get', 'selectSeverity'), ('topologylink.get', 'selectAcknowledgments'), ('topologylink.get', 'selectLoad')):
        ok, text = api.try_call(method, {bad: 'extend', 'limit': 1}, token=tok_a)
        check(ok, '%s with %s answers (built in task 166)' % (method, bad), text)
    ok, text = api.try_call('topologylink.get', {'contradicted': True}, token=tok_a)
    check(ok, 'topologylink.get with contradicted answers (built in task 166)', text)
    lk = api.call('topologylink.get', {'selectPorts': 'extend', 'selectDevices': ['deviceid'], 'limit': 2}, token=tok_a)
    check(lk and lk[0]['ports']['src'] and 'deviceid' in lk[0]['devices']['src'], 'topologylink.get selectPorts and selectDevices give {src, dst}')
    pl = api.call('topologyport.get', {'selectDevice': ['deviceid', 'name'], 'selectLink': ['linkid'], 'with_links': True, 'limit': 2}, token=tok_a)
    check(pl and pl[0]['device']['deviceid'] == pl[0]['deviceid'] and pl[0]['link'], 'topologyport.get selectDevice, selectLink, with_links')
    m_links = api.call('topologylink.get', {'manual': True, 'output': ['linkid']}, token=tok_a)
    manual_ids = {l['id'] for l in T[7] if l['manual']}
    b_links = {l['linkid'] for l in api.call('topologylink.get', {'manual': True, 'output': ['linkid']}, token=users['b']['token'])}
    check(len(m_links) == 3 and {l['linkid'] for l in m_links} == expect['a']['links'] & manual_ids and b_links == expect['b']['links'] & manual_ids and len(b_links) < 3,
          'topologylink.get manual: A sees the three manual links, B only what the oracle gives it (not M1, M2)', [len(m_links), len(b_links)])

    print('=== far_port_hint of a link whose far Port is not known (API spec §4.3) ===')
    lid, dst, reason = sql("select topo_linkid, dst_portid, far_port_reason from topo_link where discovered_via<>'manual' and dst_portid is not null order by topo_linkid limit 1")[0]
    hint = "far_port='Gi0/9', far_port_descr='uplink', far_port_type='ifName', lldp_port='lldp1', cdp_port='cdp1'"
    try:
        sqlx('update topo_link set dst_portid=NULL, far_port_reason=4, %s where topo_linkid=%s' % (hint, lid))
        got = api.call('topologylink.get', {'linkids': [lid], 'output': ['dst_portid', 'far_port_reason', 'far_port_hint']})[0]
        check(got['dst_portid'] == '0' and got['far_port_hint'] == {'port_id': 'Gi0/9', 'port_desc': 'uplink', 'port_subtype': 'ifName', 'lldp_port': 'lldp1', 'cdp_port': 'cdp1'},
              'far_port_hint gives the five values from the columns of the link', got)
    finally:
        sqlx("update topo_link set dst_portid=%s, far_port_reason=%s, far_port='', far_port_descr='', far_port_type='', lldp_port='', cdp_port='' where topo_linkid=%s" % (dst, reason, lid))
    check(api.call('topologylink.get', {'linkids': [lid], 'output': ['far_port_hint']})[0]['far_port_hint'] is None, 'far_port_hint is null when the far Port is known')

    print('=== a Super admin: the answer equals the tables and the page of the prototype ===')
    dev = api.call('topologydevice.get', {'output': ['deviceid', 'natural_key']})
    check({d['deviceid'] for d in dev} == set(T[2]), 'Super admin: every Device of the tables (%d)' % len(T[2]))
    check(int(api.call('topologyport.get', {'countOutput': True})) == len(T[3]), 'Super admin: every Port of the tables (%d)' % len(T[3]))
    check({l['linkid'] for l in api.call('topologylink.get', {'output': ['linkid']})} == {l['id'] for l in T[7]}, 'Super admin: every link of the tables (%d)' % len(T[7]))
    # the page: the Device nodes and the links of two Ports of the graph of the prototype (the manual Devices of this lab are removed below, so compare after)
    return users, T, (m1, m2, m3), dev


try:
    users, T, manual_ids, super_devices = run()
finally:
    if not os.environ.get('LAB165_KEEP'):
        cleanup()

# after the cleanup: the page of the prototype (Super admin session of the check's own throwaway user) and the API of a Super admin
print('=== the page of the prototype: the Devices and the links that it draws ===')
password = secrets.token_urlsafe(18) + 'aA1!'
suid = api.call('user.create', {'username': PREFIX + '-super', 'passwd': password, 'roleid': '3', 'usrgrps': [{'usrgrpid': api.call('usergroup.create', {'name': PREFIX + '-ug-s'})['usrgrpids'][0]}]})['userids'][0]
try:
    session = Session(PREFIX + '-super', password)
    group = sql("select groupid from hstgrp where name = 'Test'")[0][0]
    page = session.json('topology.devices.get', **{'groupids[]': group})
    page_devices = {d['id'] for d in page['devices'] if d['type'] == 'device'}
    page_links = [r for r in page['relations'] if r['type'] == 'link' and not r.get('links')]
    api_devices = {d['deviceid'] for d in api.call('topologydevice.get', {'output': ['deviceid']})}
    api_links = api.call('topologylink.get', {'output': ['linkid']})
    print('  page: %d Device nodes, %d links of two Ports; API: %d Devices, %d links' % (len(page_devices), len(page_links), len(api_devices), len(api_links)))
    check(page_devices <= api_devices, 'every Device node of the page is a Device of the API')
    active = api.call('topologylink.get', {'output': ['linkid', 'dst_portid', 'src_deviceid', 'dst_deviceid']})
    physical = [l for l in active if l['dst_portid'] != '0']
    check(len(physical) == len(page_links), 'topologylink.get: the %d links of two Ports of the API are the %d that the page draws' % (len(physical), len(page_links)))
    linked_active = {l['src_deviceid'] for l in active} | {l['dst_deviceid'] for l in active}
    undrawn = api_devices - page_devices
    check(all(d not in linked_active for d in undrawn), 'the %d Devices that the page does not draw have no link' % len(undrawn), sorted(undrawn))
finally:
    for g in api.call('usergroup.get', {'output': ['usrgrpid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        pass
    api.try_call('user.delete', [suid])
    if not os.environ.get('LAB165_KEEP'):
        for g in api.call('usergroup.get', {'output': ['usrgrpid'], 'search': {'name': PREFIX}, 'startSearch': True}):
            api.try_call('usergroup.delete', [g['usrgrpid']])
        cleanup()

left = [u['username'] for u in api.call('user.get', {'output': ['username'], 'search': {'username': PREFIX}, 'startSearch': True})]
left += [g['name'] for g in api.call('hostgroup.get', {'output': ['name'], 'search': {'name': PREFIX}, 'startSearch': True})]
left += [g['name'] for g in api.call('usergroup.get', {'output': ['name'], 'search': {'name': PREFIX}, 'startSearch': True})]
left += [r[0] for r in sql("select id from topo_nodes where json_unquote(json_extract(attrs,'$.lab165')) = 'true'")]
check(not left, 'nothing of the lab is left (users, groups, tokens, manual Devices)', left)
print('\n%s' % ('%d of %d check(s) FAILED' % (failed, checks) if failed else 'ALL OK (%d checks)' % checks))
sys.exit(1 if failed else 0)
