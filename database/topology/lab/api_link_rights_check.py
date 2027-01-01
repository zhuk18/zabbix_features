#!/usr/bin/env python3
"""Task 264 parts A to C (D240, D245), on R1, by API token:
  1. a link for a user who reads one end only, with the far Port known and not known (access spec §3.4: both ends);
  2. the far Port becomes unknown and known again: the link keeps its id; two links from one Device to another, both without a far Port;
  3. topologydevice.get `selectDecisions` for a user of type User: a record that finds a Device that the user can't see is not given.
Needs ZBX_TOKEN (a Super admin), R1, mysql as `zabbix`. Everything it makes is removed in a `finally`. Tokens and passwords stay in memory. Exit code 1 when a check fails."""
import hashlib, json, os, subprocess, sys, time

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
PREFIX = 'lab264'
A = 'SW16-09-ACC-2530-48G'
B = 'SW20-07-ACC-2530-48G'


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
    ids = [r[0] for r in sql("select id from topo_nodes where type = 'device' and json_unquote(json_extract(attrs,'$.lab264')) = 'true'")]
    sqlx("delete from topo_link_state where remote_key like 'lab264:%'")
    sqlx("delete from topo_lld_row where raw_key like 'lab264-%'")
    sqlx("delete from topo_decision where key_a like 'port:%lab264%'")
    mine = "select id from (select id from topo_nodes where type = 'port' and json_unquote(json_extract(attrs,'$.lab264')) = 'true') x"
    sqlx('delete from topo_link where src_portid in (%s) or dst_portid in (%s)' % (mine, mine))
    sqlx("delete from topo_nodes where type = 'port' and json_unquote(json_extract(attrs,'$.lab264')) = 'true'")
    if ids:
        sqlx('delete from topo_nodes where id in (%s)' % ','.join(ids))


def make_port(device, name):
    attrs = {'name': name, 'if_index': 26400 + int(name[-1]), 'pseudo': False, 'if_type': 'physical', 'lab264': True}
    sqlx("insert into topo_nodes (type, device_id, attrs, created_at, updated_at) values ('port', %s, '%s', 0, 0)" % (device, json.dumps(attrs)))
    return sql('select max(id) from topo_nodes')[0][0]


def device_of_host(hostid):
    rows = sql("select d.id from topo_nodes d join topo_nodes h on h.id = d.represented_by_node_id where h.type = 'host' and h.host_ref = %s" % hostid)
    return rows[0][0]


def make_user(key, roleid, groups):
    ug = api.call('usergroup.create', {'name': PREFIX + '-ug-' + key, 'hostgroup_rights': [{'id': g, 'permission': 2} for g in groups]})['usrgrpids'][0]
    userid = api.call('user.create', {'username': PREFIX + '-' + key, 'passwd': secrets.token_urlsafe(18) + 'aA1!', 'roleid': roleid, 'usrgrps': [{'usrgrpid': ug}]})['userids'][0]
    tokenid = api.call('token.create', {'name': PREFIX + '-token-' + key, 'userid': userid})['tokenids'][0]
    return api.call('token.generate', [tokenid])[0]['token']


def observe(device, hostid, n):
    item = sql("select i.itemid from items i join topo_lld_snapshot s on s.itemid = i.itemid where i.hostid = %s limit 1" % hostid)[0][0]
    port = sql("select id from topo_nodes where type = 'port' and device_id = %s limit 1" % device_of_host(hostid))[0][0]
    rowid = 9264000000 + n
    sqlx("insert into topo_lld_row (topo_lld_rowid, itemid, section, raw_key, if_index, row_json) values (%d, %s, 1, 'lab264-%d', 1, '{}')" % (rowid, item, rowid))
    sqlx("insert into topo_link_state (row_id, local_port_ref, local_port_id, remote_key, remote_attrs, outcome, device_id, first_seen, last_seen) values (%d, 'lab264', %s, 'lab264:%d', '{}', 'applied', %s, 1, %d)"
         % (rowid, port, rowid, device, int(time.time())))


def link(linkid, token=None):
    return api.call('topologylink.get', {'linkids': [linkid], 'output': ['linkid', 'src_portid', 'dst_portid', 'dst_deviceid']}, token=token)


def decisions_of(deviceid, token=None):
    got = api.call('topologydevice.get', {'deviceids': [deviceid], 'output': ['deviceid'], 'selectDecisions': 'extend'}, token=token)
    return [d['decisionid'] for d in got[0]['decisions']] if got else None


cleanup()
try:
    hosts = {h['host']: h['hostid'] for h in api.call('host.get', {'output': ['hostid', 'host']})}
    groups = {}
    for key, host in (('a', A), ('b', B)):
        groups[key] = api.call('hostgroup.create', {'name': PREFIX + '-' + key})['groupids'][0]
        api.call('host.massadd', {'hosts': [{'hostid': hosts[host]}], 'groups': [{'groupid': groups[key]}]})
    rights = {'api.access': 1, 'api.mode': 0}
    admin_role = api.call('role.create', {'name': PREFIX + '-admin', 'type': 2, 'rules': dict(rights, actions=[{'name': 'manage_topology', 'status': '1'}])})['roleids'][0]
    user_role = api.call('role.create', {'name': PREFIX + '-user', 'type': 1, 'rules': rights})['roleids'][0]
    admin_a = make_user('admin-a', admin_role, [groups['a']])
    user_a = make_user('user-a', user_role, [groups['a']])
    user_ab = make_user('user-ab', user_role, [groups['a'], groups['b']])
    sw_a, sw_b = device_of_host(hosts[A]), device_of_host(hosts[B])
    pa1, pa2 = make_port(sw_a, 'l264-1'), make_port(sw_a, 'l264-2')
    pb1 = make_port(sw_b, 'l264-3')

    print('=== one kind of link: a user who reads one end only ===')
    lid = api.call('topologylink.create', [{'src_portid': pa1, 'dst_portid': pb1}])['linkids'][0]
    for state, far in (('known', pb1), ('not known', '0')):
        if far == '0':
            api.call('topologylink.update', [{'linkid': lid, 'dst_portid': 0, 'keep_portid': pa1}])
        got = link(lid)
        check(len(got) == 1 and got[0]['linkid'] == lid and got[0]['dst_portid'] == far and got[0]['dst_deviceid'] == sw_b, 'far port %s: the link has the same id, dst_deviceid always' % state, got)
        check(link(lid, user_a) == [] and link(lid, admin_a) == [], 'far port %s: a User and an Admin who read the near end only do not get the link' % state)
        check(len(link(lid, user_ab)) == 1, 'far port %s: a User who reads both ends gets it' % state)
        ok, m = api.try_call('topologylink.delete', [lid], token=admin_a)
        check(not ok and len(link(lid)) == 1, 'far port %s: an Admin who reads the near end only can not delete it' % state, m)
        near = api.call('topologydevice.get', {'deviceids': [sw_a], 'output': ['deviceid'], 'selectLinks': 'extend'}, token=user_a)
        check(len(near) == 1 and lid not in [l['linkid'] for l in near[0]['links']], 'far port %s: the near Device of the user does not list the link' % state, near)
    api.call('topologylink.update', [{'linkid': lid, 'dst_portid': pb1}])
    got = link(lid)
    check(len(got) == 1 and got[0]['dst_portid'] == pb1 and {got[0]['src_portid'], got[0]['dst_portid']} == {pa1, pb1}, 'the far Port is known again: the same id', got)
    by = sql("select updated_by from topo_link where topo_linkid = %s" % lid)[0][0]
    me = sql("select userid from token where token = '%s'" % hashlib.sha512(os.environ['ZBX_TOKEN'].encode()).hexdigest())
    check(me and by == me[0][0], 'updated_by is the user of the last topologylink.update', (by, me))

    print('=== two links without a far Port from one Device to another ===')
    api.call('topologylink.update', [{'linkid': lid, 'dst_portid': 0, 'keep_portid': pa1}])
    lid2 = api.call('topologylink.create', [{'src_portid': pa2, 'dst_deviceid': sw_b}])['linkids'][0]
    got = api.call('topologylink.get', {'linkids': [lid, lid2], 'output': ['linkid', 'dst_portid', 'dst_deviceid']})
    check(lid != lid2 and len(got) == 2 and all(g['dst_portid'] == '0' and g['dst_deviceid'] == sw_b for g in got), 'both stored, each with its own near Port', got)
    api.call('topologylink.delete', [lid, lid2])

    print('=== selectDecisions for a User: every Device that the record finds must be visible ===')
    keyless = {}
    for n, (key, host) in enumerate((('a', A), ('b', B))):
        port = make_port(sw_a if key == 'a' else sw_b, 'l264-%d' % (4 + n))
        sqlx("insert into topo_nodes (type, attrs, created_at, updated_at) values ('device', '%s', 0, 0)"
             % json.dumps({'sysname': 'lab264-x' + key, 'scope_ports': [int(port)], 'last_seen': int(time.time()), 'lab264': True}))
        keyless[key] = sql('select max(id) from topo_nodes')[0][0]
        observe(keyless[key], hosts[host], n)
    keys = {d['deviceid']: d['natural_key'] for d in api.call('topologydevice.get', {'deviceids': list(keyless.values()), 'output': ['deviceid', 'natural_key']})}
    check(all(keys[d].startswith('port:') for d in keyless.values()), 'the two Devices of the check have `port:` keys', keys)
    sqlx("insert into topo_decision (kind, key_a, key_b, created_at, created_by) values ('merge', '%s', '%s', %d, 1)" % (keys[keyless['a']], keys[keyless['b']], int(time.time())))
    did = sql("select max(decisionid) from topo_decision")[0][0]
    check(decisions_of(keyless['a']) == [did] and decisions_of(keyless['b']) == [did], 'a Super admin gets the record on both Devices')
    check(decisions_of(keyless['a'], user_a) == [], 'a User who can not see the second Device does not get the record', decisions_of(keyless['a'], user_a))
    check(decisions_of(keyless['b'], user_a) is None, 'and does not get the second Device at all')
    check(decisions_of(keyless['a'], user_ab) == [did], 'a User who sees both gets it', decisions_of(keyless['a'], user_ab))
finally:
    cleanup()
    print('  ok: nothing of the check is left' if not sql("select id from topo_nodes where json_unquote(json_extract(attrs,'$.lab264')) = 'true'") else '  FAIL: data is left')

print('\n%s' % ('All %d checks passed.' % checks if not failed else '%d of %d check(s) FAILED' % (failed, checks)))
sys.exit(1 if failed else 0)
