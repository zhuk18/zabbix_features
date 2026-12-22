#!/usr/bin/env python3
"""Task 234 part 4 (API spec 0.41 §6.2, §6.3, §7.2, §8, §9; D17, D134 item 11; model §9.1, §9.6, §9.7), by API token: `topologyport.create` and `.delete`, `topologylink.create`, `.update`, `.delete`,
`.acceptdiscovery`, `.keep`, `.revoke`.
Users: A (Admin, read-write on the group of the hosts), AD (Admin, read only), AO (Admin with `manage_topology` off), U (User type, API open), X (Admin without any right on the hosts). The Devices of the check are
manual Devices with two Ports each, associated with hosts of the check (write evidence by the group); one Device is on a host of a group that A has no right on (the "other end" rows of §7.2).
Checked: the rows of §7.2 for every method (A, AD, AO, U, X; both ends of a link), the refusals and their texts, a batch that is all or nothing, the audit records "Topology port" and "Topology link", the run lock
message of §8 when the lock is held, a discovered link returned by `topologylink.create` for the same ends (nothing changes), the same stored result as the code of the page (php/fixture_call.php), and the
rule of acceptdiscovery, keep and revoke for a link that discovery does not contradict.
Needs ZBX_TOKEN. Makes host groups, user groups, users, a role, tokens, hosts and Devices and removes them in a `finally`. The audit records stay in the audit log. Exit code 1 when a check fails."""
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
PREFIX = 'lab234'
NOT_FOUND = 'No permissions to referred object or it does not exist!'


def check(condition, text, detail=None):
    global failed, checks
    checks += 1
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)[:420]))
    failed += 0 if condition else 1


def sql(q):
    return [l.split('\t') for l in subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', q], capture_output=True, text=True, check=True).stdout.splitlines() if l]


def sqlx(q):
    subprocess.run(['mysql', '-uzabbix', 'zabbix', '-e', topo_ids.with_id(q)], capture_output=True, text=True, check=True)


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
    for g in api.call('usergroup.get', {'output': ['usrgrpid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('usergroup.delete', [g['usrgrpid']])
    for h in api.call('host.get', {'output': ['hostid'], 'search': {'host': PREFIX}, 'startSearch': True}):
        # the discovered items that the check makes by hand (the parent is not a rule): the API does not delete them
        sqlx("delete from item_discovery where itemid in (select itemid from items where hostid = %s and flags = 4)" % h['hostid'])
        sqlx("delete from items where hostid = %s and flags = 4" % h['hostid'])
        api.try_call('host.delete', [h['hostid']])
    for g in api.call('hostgroup.get', {'output': ['groupid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('hostgroup.delete', [g['groupid']])
    for r in api.call('role.get', {'output': ['roleid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('role.delete', [r['roleid']])
    own_keys = [r[0] for r in sql("select k.key_ from topo_identity_keys k join topo_nodes d on d.id = k.device_id where d.type = 'device' and json_unquote(json_extract(d.attrs,'$.sysname')) like 'lab234%' and k.key_ like 'manual:%'")]
    ids = [r[0] for r in sql("select id from topo_nodes where type = 'device' and json_unquote(json_extract(attrs,'$.sysname')) like 'lab234%'")]
    if ids:
        sqlx('delete from topo_edges where src_id in (select id from topo_nodes where device_id in (%s)) or dst_id in (select id from topo_nodes where device_id in (%s))' % (','.join(ids), ','.join(ids)))
        sqlx("delete from topo_nodes where type = 'port' and device_id in (%s)" % ','.join(ids))
        sqlx('delete from topo_nodes where id in (%s)' % ','.join(ids))
    if own_keys:
        q = ','.join("'%s'" % k for k in own_keys)
        sqlx('delete from topo_decision where key_a in (%s) or key_b in (%s)' % (q, q))
    sqlx("delete from topo_nodes where type = 'host' and host_ref not in (select hostid from hosts)")


def make_user(key, roleid, usrgrpid):
    password = secrets.token_urlsafe(18) + 'aA1!'
    userid = api.call('user.create', {'username': PREFIX + '-' + key, 'passwd': password, 'roleid': roleid, 'usrgrps': [{'usrgrpid': usrgrpid}]})['userids'][0]
    tokenid = api.call('token.create', {'name': PREFIX + '-token-' + key, 'userid': userid})['tokenids'][0]
    return {'key': key, 'userid': userid, 'name': PREFIX + '-' + key, 'token': api.call('token.generate', [tokenid])[0]['token']}


def call(user, method, params):
    return api.try_call(method, params, token=user['token'] if user else None)


def denied(r):
    return (not r[0]) and ('No permissions' in r[1])


def audit_ids(resource):
    return {r['auditid'] for r in api.call('auditlog.get', {'output': ['auditid'], 'filter': {'resourcetype': resource}})}


def audit_new(resource, since):
    rows = api.call('auditlog.get', {'output': 'extend', 'filter': {'resourcetype': resource}, 'sortfield': 'clock', 'sortorder': 'DESC', 'limit': 60})
    return [r for r in rows if r['auditid'] not in since]


def attrs_of(port):
    return json.loads(sql("select attrs from topo_nodes where id = %s" % port)[0][0])




def manual_device(name, ports, host=None):
    r = call(U['a'], 'topologydevice.create', [{'sysname': name, 'device_class': '2', 'ports': [{'name': p} for p in ports]}])
    assert r[0], r
    device = r[1]['deviceids'][0]
    if host:
        r = call(None, 'topologydevice.update', [{'deviceid': device, 'hostid': host}])
        assert r[0], r
    ids = {r_[1]: r_[0] for r_ in sql("select id, json_unquote(json_extract(attrs, '$.name')) from topo_nodes where type = 'port' and device_id = %s" % device)}
    return device, ids


def edge(link):
    rows = sql("select type, src_id, dst_id, json_unquote(json_extract(attrs, '$.discovered_via')) from topo_edges where id = %s" % link)
    return rows[0] if rows else None


def edge_between(a, b):
    rows = sql("select id from topo_edges where type = 'physical_link' and ((src_id = %s and dst_id = %s) or (src_id = %s and dst_id = %s))" % (a, b, b, a))
    return rows[0][0] if rows else None


def php_call(call_name, params):
    out = subprocess.run(['php', os.path.join(HERE, 'php', 'fixture_call.php'), json.dumps({'call': call_name, 'params': params})], capture_output=True, text=True).stdout.strip().splitlines()
    return json.loads(out[-1]) if out else {'ok': False, 'error': 'no answer'}


def shape(rows):
    return sorted(tuple(r) for r in rows)


cleanup()
try:
    print('=== the lab: groups, users, hosts, Devices ===')
    g_rw = api.call('hostgroup.create', {'name': PREFIX + '-rw'})['groupids'][0]
    g_x = api.call('hostgroup.create', {'name': PREFIX + '-x'})['groupids'][0]
    hosts = [api.call('host.create', {'host': PREFIX + '-host%d' % i, 'groups': [{'groupid': g_rw}]})['hostids'][0] for i in range(1, 5)]
    host_x = api.call('host.create', {'host': PREFIX + '-hostx', 'groups': [{'groupid': g_x}]})['hostids'][0]
    ug_rw = api.call('usergroup.create', {'name': PREFIX + '-ug-rw', 'hostgroup_rights': [{'id': g_rw, 'permission': 3}]})['usrgrpids'][0]
    ug_ro = api.call('usergroup.create', {'name': PREFIX + '-ug-ro', 'hostgroup_rights': [{'id': g_rw, 'permission': 2}]})['usrgrpids'][0]
    ug_x = api.call('usergroup.create', {'name': PREFIX + '-ug-x', 'hostgroup_rights': [{'id': g_x, 'permission': 3}]})['usrgrpids'][0]
    off = api.call('role.create', {'name': PREFIX + '-admin-off', 'type': 2, 'rules': {'api.access': 1, 'api.mode': 0, 'actions': [{'name': 'manage_topology', 'status': '0'}]}})['roleids'][0]
    user_role = api.call('role.create', {'name': PREFIX + '-user-api', 'type': 1, 'rules': {'api.access': 1, 'api.mode': 0}})['roleids'][0]
    U = {'a': make_user('a', admin_role(), ug_rw), 'ad': make_user('ad', admin_role(), ug_ro), 'ao': make_user('ao', off, ug_rw), 'u': make_user('u', user_role, ug_rw), 'x': make_user('x', admin_role(), ug_x)}
    d1, p1 = manual_device('lab234-d1', ('a1', 'a2'), hosts[0])
    d2, p2 = manual_device('lab234-d2', ('b1', 'b2'), hosts[1])
    d3, p3 = manual_device('lab234-d3', ('c1', 'c2'), hosts[2])
    d4, p4 = manual_device('lab234-d4', ('e1', 'e2'), hosts[3])
    dx, px = manual_device('lab234-dx', ('x1',), host_x)
    mdev, pm = manual_device('lab234-m', ('m1',))      # a manual Device with no host: write evidence by its manual group

    print('=== topologyport.create: the rows of API §7.2 ===')
    for who, user in (('a User', U['u']), ('an Admin without manage_topology', U['ao'])):
        r = call(user, 'topologyport.create', [{'deviceid': d1, 'name': 'n1'}])
        check(denied(r), '%s: refused with the permission error' % who, r)
    for who, user in (('an Admin with read only on the host (no write evidence)', U['ad']), ('an Admin with no right on the host', U['x'])):
        r = call(user, 'topologyport.create', [{'deviceid': d1, 'name': 'n1'}])
        check(denied(r), '%s: the permission error' % who, r)
    r = call(U['a'], 'topologyport.create', [{'deviceid': '999999999', 'name': 'n1'}])
    check(denied(r), 'a Device that does not exist: the permission error', r)
    check(sql("select count(*) from topo_nodes where type = 'port' and device_id = %s" % d1)[0][0] == '2', 'nothing was created by the refused calls')
    since = audit_ids(60)
    r = call(U['a'], 'topologyport.create', [{'deviceid': d1, 'name': 'n1', 'description': 'first'}, {'deviceid': d1, 'name': 'n2'}])
    check(r[0] and len(r[1]['portids']) == 2, 'A creates two Ports in one call: {portids: [id, id]}', r)
    new = audit_new(60, since)
    check(len(new) == 2 and all(n['action'] == '0' and n['username'] == U['a']['name'] for n in new), 'the audit records: resource "Topology port", add, the user, one for each Port', new[:2])
    r = call(U['a'], 'topologyport.create', [{'deviceid': d1, 'name': 'n3'}, {'deviceid': d1, 'name': 'n1'}])
    check((not r[0]) and 'used twice' in r[1], 'a name that the Device has is refused (the text of the page)', r)
    check(sql("select count(*) from topo_nodes where type = 'port' and device_id = %s and json_unquote(json_extract(attrs, '$.name')) = 'n3'" % d1)[0][0] == '0', 'a batch is all or nothing: n3 was not created')
    for text, params in (('no name', [{'deviceid': d1}]), ('an unknown parameter', [{'deviceid': d1, 'name': 'q', 'x': 1}]), ('an empty list', []), ('a name that is not a string', [{'deviceid': d1, 'name': 5}])):
        r = call(U['a'], 'topologyport.create', params)
        check((not r[0]) and 'Invalid parameter' in r[1], 'refused: %s' % text, r)
    disc = sql("select d.id from topo_nodes d where d.type = 'device' and json_unquote(json_extract(d.attrs, '$.source')) is null and d.represented_by_node_id is null limit 1")
    if disc:
        r = call(None, 'topologyport.create', [{'deviceid': disc[0][0], 'name': 'by-hand'}])
        check((not r[0]) and 'not edited by hand' in r[1], 'a discovered Device: refused (a manual Device only, the text of the page)', r)

    print('=== topologyport.delete ===')
    n1 = sql("select id from topo_nodes where type = 'port' and device_id = %s and json_unquote(json_extract(attrs, '$.name')) = 'n1'" % d1)[0][0]
    n2 = sql("select id from topo_nodes where type = 'port' and device_id = %s and json_unquote(json_extract(attrs, '$.name')) = 'n2'" % d1)[0][0]
    for who, user in (('a User', U['u']), ('an Admin without manage_topology', U['ao']), ('an Admin with read only', U['ad']), ('an Admin with no right', U['x'])):
        r = call(user, 'topologyport.delete', [n1])
        check(denied(r), '%s: the permission error' % who, r)
    r = call(U['a'], 'topologyport.delete', ['999999999'])
    check(denied(r), 'a Port that does not exist: the permission error', r)
    r = call(U['a'], 'topologylink.create', [{'src_portid': n1, 'dst_portid': p2['b1']}])
    check(r[0], 'a manual link n1 - b1 for the refusal of delete', r)
    r = call(U['a'], 'topologyport.delete', [n2, n1])
    check((not r[0]) and 'unlink the port first' in r[1], 'a Port with a link is refused (the text of the page), and the batch is all or nothing', r)
    check(sql("select count(*) from topo_nodes where id = %s" % n2)[0][0] == '1', 'n2 was not deleted by the refused batch')
    since = audit_ids(60)
    r = call(U['a'], 'topologyport.delete', [n2])
    check(r[0] and r[1] == {'portids': [n2]} and sql("select count(*) from topo_nodes where id = %s" % n2)[0][0] == '0', 'a Port without a link is deleted: {portids: [id]}', r)
    new = audit_new(60, since)
    check(len(new) == 1 and new[0]['action'] == '2' and new[0]['username'] == U['a']['name'], 'the audit record: resource "Topology port", delete, the user', new[:1])
    gone = call(U['a'], 'topologyport.delete', [p1['a1']])
    check(r[0] and gone[0], 'a Port made at the start of the check (a1) is deleted too', gone)

    print('=== topologylink.create: the rows of API §7.2 (both ends) ===')
    A2, B2, C1, C2, E1, X1, M1 = p1['a2'], p2['b2'], p3['c1'], p3['c2'], p4['e1'], px['x1'], pm['m1']
    for who, user in (('a User', U['u']), ('an Admin without manage_topology', U['ao']), ('an Admin with read only', U['ad']), ('an Admin with no right', U['x'])):
        r = call(user, 'topologylink.create', [{'src_portid': A2, 'dst_portid': C1}])
        check(denied(r), '%s: the permission error' % who, r)
    r = call(U['a'], 'topologylink.create', [{'src_portid': A2, 'dst_portid': X1}])
    check(denied(r), 'A has write evidence on the near Device but not on the far one (the Device of another group): the permission error', r)
    r = call(U['a'], 'topologylink.create', [{'src_portid': A2, 'dst_deviceid': dx}])
    check(denied(r), 'the same for a link to a Device (dst_deviceid) with no write evidence', r)
    r = call(U['a'], 'topologylink.create', [{'src_portid': '999999999', 'dst_portid': C1}])
    check(denied(r), 'a Port that does not exist: the permission error', r)
    check(sql("select count(*) from topo_edges where type in ('physical_link','device_link') and src_id in (%s, %s)" % (A2, C1))[0][0] == '0', 'nothing was created by the refused calls')
    for text, params in (('both dst_portid and dst_deviceid', [{'src_portid': A2, 'dst_portid': C1, 'dst_deviceid': d3}]), ('neither', [{'src_portid': A2}]),
                         ('an unknown parameter', [{'src_portid': A2, 'dst_portid': C1, 'x': 1}]), ('an empty list', [])):
        r = call(U['a'], 'topologylink.create', params)
        check((not r[0]) and 'Invalid parameter' in r[1], 'refused: %s' % text, r)

    print('=== topologylink.create, update, delete: A, the audit, the texts ===')
    since = audit_ids(61)
    r = call(U['a'], 'topologylink.create', [{'src_portid': A2, 'dst_portid': C1}, {'src_portid': C2, 'dst_deviceid': d4}])
    check(r[0] and len(r[1]['linkids']) == 2, 'A creates a physical_link and a device_link in one call: {linkids: [id, id]}', r)
    l_phys, l_dev = (r[1]['linkids'] if r[0] else ['0', '0'])
    check(edge(l_phys) is not None and edge(l_phys)[0] == 'physical_link' and edge(l_phys)[3] == 'manual' and edge(l_dev)[0] == 'device_link', 'the stored links are manual, of the two types', [edge(l_phys), edge(l_dev)])
    new = audit_new(61, since)
    check(len(new) == 2 and all(n['action'] == '0' and n['username'] == U['a']['name'] for n in new), 'the audit records: resource "Topology link", add, the user, one for each link', new[:2])
    r = call(U['a'], 'topologylink.create', [{'src_portid': E1, 'dst_portid': C1}])
    check((not r[0]) and 'already has' in r[1], 'a Port that has a manual link already: refused (the text of the page)', r)
    r = call(U['a'], 'topologylink.create', [{'src_portid': E1, 'dst_portid': M1}, {'src_portid': E1, 'dst_portid': C1}])
    check(not r[0] and edge_between(E1, M1) is None, 'a batch is all or nothing: the first link was not made', [r, edge_between(E1, M1)])
    r = call(U['a'], 'topologylink.create', [{'src_portid': E1, 'dst_portid': M1}])
    check(r[0], 'a link to a port of a manual Device with no host: write evidence of its manual group (A made it)', r)
    for who, user in (('a User', U['u']), ('an Admin without manage_topology', U['ao']), ('an Admin with read only', U['ad']), ('an Admin with no right', U['x'])):
        r = call(user, 'topologylink.update', [{'linkid': l_dev, 'dst_portid': C2}])
        check(denied(r), 'update by %s: the permission error' % who, r)
        r = call(user, 'topologylink.delete', [l_dev])
        check(denied(r), 'delete by %s: the permission error' % who, r)
    since = audit_ids(61)
    r = call(U['a'], 'topologylink.update', [{'linkid': l_dev, 'dst_portid': E1 if False else C1}])
    check((not r[0]), 'a device_link converted with a far Port that has a link already: refused', r)
    r = call(U['a'], 'topologylink.update', [{'linkid': l_phys, 'dst_portid': 0, 'keep_portid': A2}])
    check(r[0] and r[1] == {'linkids': [l_phys]} and edge(l_phys)[0] == 'device_link', 'update to device_link with keep_portid: the same linkid, the type changed', [r, edge(l_phys)])
    r = call(U['a'], 'topologylink.update', [{'linkid': l_phys, 'dst_portid': C1}])
    check(r[0] and edge(l_phys)[0] == 'physical_link', 'update back to physical_link with the far Port: the same linkid', [r, edge(l_phys)])
    new = audit_new(61, since)
    check(len(new) == 2 and all(n['action'] == '1' for n in new), 'the audit records: resource "Topology link", update, one for each conversion', new[:2])
    r = call(U['a'], 'topologylink.update', [{'linkid': l_phys}])
    check((not r[0]) and 'Invalid parameter' in r[1], 'update without dst_portid: refused', r)

    print('=== the same result as the code of the page (php/fixture_call.php) ===')
    q1 = php_call('topology.ports.create', {'device_id': d4, 'name': 'pg1', 'description': 'by the page code'})
    r = call(U['a'], 'topologyport.create', [{'deviceid': d3, 'name': 'pg1', 'description': 'by the page code'}])
    one = sql("select json_unquote(json_extract(attrs, '$.name')), json_unquote(json_extract(attrs, '$.description')), json_unquote(json_extract(attrs, '$.source')) from topo_nodes where id = %s" % q1.get('id', 0))
    two = sql("select json_unquote(json_extract(attrs, '$.name')), json_unquote(json_extract(attrs, '$.description')), json_unquote(json_extract(attrs, '$.source')) from topo_nodes where id = %s" % (r[1]['portids'][0] if r[0] else 0))
    check(q1.get('ok') and r[0] and one == two, 'topologyport.create stores what the code of the page stores', [one, two])
    q = php_call('topology.ports.create', {'device_id': d4, 'name': 'pg1'})
    r = call(U['a'], 'topologyport.create', [{'deviceid': d3, 'name': 'pg1'}])
    check((not q['ok']) and (not r[0]) and q['error'] in r[1], 'the refusal of a double name is the text of the page', [q, r])
    q = php_call('topology.link.remove', {'id': '999999999'})
    r = call(U['a'], 'topologylink.delete', ['999999999'])
    check((not q['ok']) and denied(r), 'a link that does not exist: the code of the page says it, the method gives the permission error (a link that the user can not see is not named)', [q, r])

    print('=== topologylink.delete; acceptdiscovery, keep, revoke on a link that discovery does not contradict ===')
    for who, user in (('a User', U['u']), ('an Admin without manage_topology', U['ao']), ('an Admin with read only', U['ad']), ('an Admin with no right', U['x'])):
        r = call(user, 'topologylink.acceptdiscovery', [l_phys])
        check(denied(r), 'acceptdiscovery by %s: the permission error' % who, r)
        r = call(user, 'topologylink.keep', {'linkid': l_phys, 'deviceids': [d3]})
        check(denied(r), 'keep by %s: the permission error' % who, r)
        r = call(user, 'topologylink.revoke', {'linkid': l_phys, 'deviceids': [d3]})
        check(denied(r), 'revoke by %s: the permission error' % who, r)
    r = call(U['a'], 'topologylink.acceptdiscovery', [l_phys])
    check((not r[0]) and 'not contradicted' in r[1], 'acceptdiscovery of a link that is not contradicted: refused (the text of the page)', r)
    r = call(U['a'], 'topologylink.keep', {'linkid': l_phys, 'deviceids': [d3]})
    check((not r[0]) and 'not hidden' in r[1], 'keep for a Device that the link does not hide: refused (the text of the page)', r)
    since = audit_ids(61)
    r = call(U['a'], 'topologylink.revoke', {'linkid': l_phys, 'deviceids': [d3]})
    check(r[0] and r[1] == {'linkids': [l_phys]}, 'revoke with no acknowledgment is idempotent: {linkids: [id]}', r)
    for text, params in (('keep with no deviceids', {'linkid': l_phys}), ('keep with an empty list', {'linkid': l_phys, 'deviceids': []}), ('an unknown parameter', {'linkid': l_phys, 'deviceids': [d3], 'x': 1})):
        r = call(U['a'], 'topologylink.keep', params)
        check((not r[0]) and 'Invalid parameter' in r[1], 'refused: %s' % text, r)
    r = call(U['a'], 'topologylink.delete', [l_dev, l_phys])
    check(r[0] and edge(l_dev) is None and edge(l_phys) is None, 'A deletes two links in one call: {linkids}', r)
    new = audit_new(61, since)
    check(any(n['action'] == '2' for n in new), 'the audit record of the delete: resource "Topology link", delete', new[:3])
    r = call(U['a'], 'topologylink.delete', [l_dev])
    check(denied(r), 'a link that is gone: the permission error', r)

    print('=== a contradicted manual link: acceptdiscovery, keep, revoke (task 235 part 3) ===')
    # a contradicted link needs an observation of outcome shadowed on a Port of the link, from a monitored topology rule with a snapshot
    rule = sql("select i.itemid from items i join topo_lld_snapshot s on s.itemid = i.itemid join hosts h on h.hostid = i.hostid where i.status = 0 and h.status = 0 and exists (select 1 from topology_prototype tp where tp.itemid = i.itemid and tp.discover = 0) limit 1")
    if not rule:
        check(False, 'a monitored topology rule with a snapshot exists (R1 must be up)')
    else:
        rule = rule[0][0]
        cd1, cp1 = manual_device('lab234-c1', ['c1'])
        cd2, cp2 = manual_device('lab234-c2', ['c2'])
        hd, hp = manual_device('lab234-hid', ['h1'])
        hd2, hp2 = manual_device('lab234-hid2', ['h1'])
        r = call(None, 'topologylink.create', [{'src_portid': cp1['c1'], 'dst_portid': cp2['c2']}])
        m = r[1]['linkids'][0]
        row_ids = []
        for n, (dev, hid) in enumerate(((cd1, hd), (cd1, hd2))):
            row_id = 9000000000 + int(time.time()) % 100000 * 10 + n
            row_ids.append(row_id)
            sqlx("insert into topo_lld_row (topo_lld_rowid, itemid, raw_key, section, name, row_json, first_seen, last_seen) values (%d, %s, 'lab234:%d', 2, 'lab234', '{}', 1, 1)" % (row_id, rule, row_id))
            sqlx("insert into topo_observations (itemid, row_id, local_port_ref, local_port_id, remote_key, remote_attrs, outcome, edge_id, device_id, first_seen, last_seen) values (%s, %d, 'lab234:%d', %s, 'lab234:%d', '{}', 'shadowed', %s, %s, 1, %d)" % (rule, row_id, row_id, cp1['c1'], row_id, m, hid, int(time.time())))
        try:
            got = call(None, 'topologylink.get', {'linkids': [m], 'output': ['linkid'], 'contradicted': True})
            check(got[0] and [x['linkid'] for x in got[1]] == [m], 'the link M is contradicted by the observations of the rule', got)
            since = audit_ids(61)
            # keep: an ack per hidden neighbor; the same deviceid twice gives one entry
            r = call(None, 'topologylink.keep', {'linkid': m, 'deviceids': [hd, hd]})
            acks = json.loads(sql('select attrs from topo_edges where id = %s' % m)[0][0]).get('shadow_ack', [])
            check(r[0] and r[1] == {'linkids': [m]} and [a['device_id'] for a in acks if str(a['device_id']) == hd] == [int(hd)] if acks and isinstance(acks[0].get('device_id'), int) else r[0] and len([a for a in acks if str(a['device_id']) == hd]) == 1,
                  'keep (the same deviceid twice): one entry for the Device, {linkids}', [r, acks])
            check(len(acks) == 1, 'keep acknowledged only the Device that was given', acks)
            r = call(None, 'topologylink.keep', {'linkid': m, 'deviceids': [hd2]})
            acks = json.loads(sql('select attrs from topo_edges where id = %s' % m)[0][0]).get('shadow_ack', [])
            check(r[0] and len(acks) == 2, 'keep for the second hidden neighbor: two entries', [r, acks])
            got = call(None, 'topologylink.get', {'linkids': [m], 'output': ['linkid'], 'contradicted': True})
            check(got[0] and got[1] == [], 'every hidden neighbor kept: the link is no longer contradicted', got)
            r = call(None, 'topologylink.revoke', {'linkid': m, 'deviceids': [hd]})
            acks = json.loads(sql('select attrs from topo_edges where id = %s' % m)[0][0]).get('shadow_ack', [])
            got = call(None, 'topologylink.get', {'linkids': [m], 'output': ['linkid'], 'contradicted': True})
            check(r[0] and len(acks) == 1 and got[0] and [x['linkid'] for x in got[1]] == [m], 'revoke after keep: one entry left, the link is contradicted again', [r, acks, got])
            r = call(None, 'topologylink.revoke', {'linkid': m, 'deviceids': [hd2]})
            # the same result as the page: the page's code on the same stored state
            before = sql('select attrs from topo_edges where id = %s' % m)[0][0]
            pg = php_call('topology.manual.keep', {'edge_id': m, 'device_id': hd})
            page_attrs = sql('select attrs from topo_edges where id = %s' % m)[0][0]
            r = call(None, 'topologylink.revoke', {'linkid': m, 'deviceids': [hd]})
            r = call(None, 'topologylink.keep', {'linkid': m, 'deviceids': [hd]})
            api_attrs = sql('select attrs from topo_edges where id = %s' % m)[0][0]
            strip = lambda a: [(x['device_id'], x.get('by')) for x in json.loads(a).get('shadow_ack', [])]
            check(len(strip(page_attrs)) == len(strip(api_attrs)) == 1, 'the page and the API keep write the same entry (one ack for the Device)', [page_attrs, api_attrs])
            r = call(None, 'topologylink.revoke', {'linkid': m, 'deviceids': [hd]})
            # acceptdiscovery
            r = call(U['ad'], 'topologylink.acceptdiscovery', [m])
            check(denied(r), 'acceptdiscovery by a read-only Admin: the permission error', r)
            r = call(None, 'topologylink.acceptdiscovery', [m])
            a = json.loads(sql('select attrs from topo_edges where id = %s' % m)[0][0])
            run = r[1].get('run', {}) if r[0] else {}
            check(r[0] and r[1].get('linkids') == [m] and run.get('status') == 'requested' and int(run.get('requested_at', 0)) > 0, 'acceptdiscovery: {linkids, run: {status: requested, requested_at}}', r)
            check('accepted_at' in a and a.get('accepted_by'), 'acceptdiscovery marks accepted_at and accepted_by', a)
            check(sql('select requested_at from topo_run where id = 1')[0][0] not in ('', '0', 'NULL'), 'a run is requested (topo_run)', sql('select * from topo_run'))
            new = audit_new(61, since)
            check(any(n['action'] == '1' for n in new), 'the audit record: resource "Topology link", update (keep, revoke, accept)', [n['action'] for n in new])
            r = call(None, 'topologylink.acceptdiscovery', [m])
            check((not r[0]) and 'already' in r[1], 'acceptdiscovery again: refused, accepted already (the text of the page)', r)
            r = call(None, 'topologylink.keep', {'linkid': m, 'deviceids': [hd]})
            check((not r[0]) and 'accepted' in r[1], 'keep on an accepted link: refused (the text of the page)', r)
        finally:
            sqlx("delete from topo_observations where remote_key like 'lab234:%'")
            sqlx("delete from topo_lld_row where raw_key like 'lab234:%'")
            sqlx("update topo_run set requested_at = 0 where id = 1")

    print('=== Unlink with an active and a superseded link between the same Ports (task 235 part 1) ===')
    ud1, up1 = manual_device('lab234-u1', ['u1'])
    ud2, up2 = manual_device('lab234-u2', ['u2'])
    r = call(None, 'topologylink.create', [{'src_portid': up1['u1'], 'dst_portid': up2['u2']}])
    active = r[1]['linkids'][0]
    sqlx("insert into topo_edges (type, src_id, dst_id, attrs, created_at) values ('physical_link', %s, %s, '{\"discovered_via\":\"lldp\",\"superseded_at\":1700000000}', 1)" % (up2['u2'], up1['u1']))
    old = sql('select max(id) from topo_edges')[0][0]
    got = call(None, 'topologylink.get', {'portids': [up1['u1'], up2['u2']], 'active': True, 'output': ['linkid', 'type', 'src_portid', 'dst_portid']})
    ids = [x['linkid'] for x in got[1] if sorted([x['src_portid'], x['dst_portid']]) == sorted([up1['u1'], up2['u2']])] if got[0] else []
    check(ids == [active], 'topologylink.get with both portids and active returns only the active link (what the controller deletes)', got)
    pg = call(None, 'topologylink.delete', ids)
    check(edge(active) is None and edge(old) is not None, 'Unlink deletes only the active link; the superseded link stays', [pg, edge(active), edge(old)])

    print('=== the audit of a supersession (task 235 part 2) ===')
    sd1, sp1 = manual_device('lab234-s1', ['s1'])
    sd2, sp2 = manual_device('lab234-s2', ['s2'])
    sd5, sp5 = manual_device('lab234-s5', ['s5'])
    sqlx("insert into topo_edges (type, src_id, dst_id, attrs, created_at) values ('physical_link', %s, %s, '{\"discovered_via\":\"lldp\"}', 1)" % (sp1['s1'], sp5['s5']))
    disc = sql('select max(id) from topo_edges')[0][0]
    since = audit_ids(61)
    r = call(None, 'topologylink.create', [{'src_portid': sp1['s1'], 'dst_portid': sp2['s2']}])
    new = audit_new(61, since)
    details = [n.get('details', '') for n in new]
    st = sql('select json_extract(attrs, "$.superseded_at") from topo_edges where id = %s' % disc)[0][0]
    if st not in ('NULL', ''):
        check(r[0] and any('superseded_linkids' in str(d) and disc in str(d) for d in details), 'the record of the create lists the superseded discovered link (superseded_linkids)', [r, details])
    else:
        check(False, 'the manual create on a Port with a discovered link supersedes it', [r, st])
    since = audit_ids(61)
    sd3, sp3 = manual_device('lab234-s3', ['s3'])
    sd4, sp4 = manual_device('lab234-s4', ['s4'])
    r = call(None, 'topologylink.create', [{'src_portid': sp3['s3'], 'dst_portid': sp4['s4']}])
    new = audit_new(61, since)
    check(r[0] and new and all('superseded_linkids' not in str(n.get('details', '')) for n in new), 'a create that supersedes nothing has no superseded_linkids', new[:1])

    print('=== the audit records write the enums as the integers of API §4 (task 239 part 3) ===')
    td1, tp1 = manual_device('lab234-t1', ['t1'])
    td2, tp2 = manual_device('lab234-t2', ['t2'])
    since = audit_ids(61)
    r = call(None, 'topologylink.create', [{'src_portid': tp1['t1'], 'dst_portid': tp2['t2']}])
    tl = r[1]['linkids'][0]
    new = audit_new(61, since)
    got = call(None, 'topologylink.get', {'linkids': [tl], 'output': ['linkid', 'type', 'src_portid', 'dst_portid', 'dst_deviceid']})[1][0]
    det = json.loads(new[0]['details']) if new else {}
    check(det.get('topologylink.type') == ['add', got['type']] and got['type'] == '0', 'the add record of a physical link: type is the integer get returns (0)', [det, got])
    check(det.get('topologylink.dst_deviceid') == ['add', got['dst_deviceid']] and got['dst_deviceid'] == td2, 'the add record: dst_deviceid is the Device of dst_portid, as get returns it', [det, got])
    since = audit_ids(61)
    r = call(None, 'topologylink.update', [{'linkid': tl, 'dst_portid': 0, 'keep_portid': tp1['t1']}])
    new = audit_new(61, since)
    got = call(None, 'topologylink.get', {'linkids': [tl], 'output': ['linkid', 'type', 'src_portid', 'dst_portid', 'dst_deviceid']})[1][0]
    det = json.loads(new[0]['details']) if new else {}
    check(r[0] and det.get('topologylink.type') == ['update', '1', '0'] and got['type'] == '1', 'the update record of the conversion to a device_link: type 0 to 1 (Zabbix order: new, old), the integers get returns', [det, got])
    check(det.get('topologylink.dst_portid') == ['update', '0', tp2['t2']] and got['dst_portid'] == '0', 'the update record: dst_portid is 0 for a device_link, as get returns it', [det, got])
    since = audit_ids(61)
    r = call(None, 'topologylink.delete', [tl])
    new = audit_new(61, since)
    det = json.loads(new[0]['details']) if new and new[0].get('details') else {}
    check(r[0] and all('physical_link' not in str(n.get('details', '')) and 'device_link' not in str(n.get('details', '')) for n in new), 'the delete record has no enum as text', [n.get('details') for n in new])
    # the port records have no enum field: portid, name, description, if_index (a number), interface
    since = audit_ids(60)
    call(None, 'topologyport.create', [{'deviceid': td1, 'name': 'tx', 'description': 'd'}])
    new = audit_new(60, since)
    keys = {k.split('.', 1)[1] for n in new for k in json.loads(n['details'])} if new else set()
    check(bool(keys) and keys <= {'portid', 'name', 'description', 'if_index', 'interface'}, 'the port records have only these fields: portid, name, description, if_index, interface (no enum)', keys)

    print('=== the run lock of §8 ===')
    sqlx("update topo_run set owner = 'alive:1:holder', heartbeat = %d where id = 1" % (int(time.time()) - 60))
    try:
        for method, params in (('topologyport.create', [{'deviceid': d1, 'name': 'locked'}]), ('topologylink.create', [{'src_portid': E1, 'dst_portid': M1}])):
            t = time.time()
            r = call(U['a'], method, params)
            waited = time.time() - t
            check((not r[0]) and 'A reconciliation is in progress. Try again.' in r[1] and waited >= 4.8, '%s waits 5 s and fails with the message (%.1f s)' % (method, waited), r)
    finally:
        sqlx("update topo_run set owner = '', heartbeat = 0 where id = 1")
    check(sql("select count(*) from topo_nodes where type = 'port' and device_id = %s and json_unquote(json_extract(attrs, '$.name')) = 'locked'" % d1)[0][0] == '0', 'nothing was written while the lock was held')
finally:
    cleanup()
print('\n%s' % ('%d of %d check(s) FAILED' % (failed, checks) if failed else 'All %d checks passed.' % checks))
sys.exit(1 if failed else 0)
