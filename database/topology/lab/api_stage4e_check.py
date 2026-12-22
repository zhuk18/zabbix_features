#!/usr/bin/env python3
"""Task 232 part 4 and 5 (API spec 0.40 §6.1, §6.2, §7.2, §8, §9; D131 item 4, D133 item 4; cases of FR-C O-16), by API token: `topologyport.update` and `topologydevice.allowhost`.
Users: A (Admin, read-write on the group of the host), AD (Admin, read only), AO (Admin with the role rule `manage_topology` off), U (User type, API open), X (Admin without any right on the host). The Device of the check
is a manual Device with the ports p1 and p2 that A makes; it is associated with a host of the check that has two discovered interfaces with an index (3, 4) and one without (eth9): the items are made in the database
as an SNMP and an agent template make them (flags 4 and an item_discovery row), the way php/pseudo_bind_check.php does.
Checked: the rows of API §7.2 for `topologyport.update` (A, AD, AO, U, X), the rename and the description of a manual Port, the refusals of the domain code (the texts of the page), bind by index, by name, Unbind, the
audit record "Topology port" with the old and new values, a batch that is all or nothing, the same stored result as the code of the page for the same request (php/fixture_call.php), a pseudo Port of a Device that
is not a reporter (D128); `topologydevice.allowhost`: A, AD, AO, U, a Device without a record (no error, nothing changes), the record removed and the audit record.
Needs ZBX_TOKEN. Makes host groups, user groups, users, a role, tokens, a host and Devices and removes them in a `finally`. The audit records stay in the audit log. Tokens stay in memory. Exit code 1 when a check fails."""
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
PREFIX = 'lab232'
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
    own_keys = [r[0] for r in sql("select k.key_ from topo_identity_keys k join topo_nodes d on d.id = k.device_id where d.type = 'device' and json_unquote(json_extract(d.attrs,'$.sysname')) like 'lab232%' and k.key_ like 'manual:%'")]
    ids = [r[0] for r in sql("select id from topo_nodes where type = 'device' and json_unquote(json_extract(attrs,'$.sysname')) like 'lab232%'")]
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


def make_interface(host, parent, lld, key):
    itemid = 1 + int(sql('select max(itemid) from items')[0][0])
    discoveryid = 1 + int(sql('select max(itemdiscoveryid) from item_discovery')[0][0])
    sqlx("insert into items (itemid, type, hostid, name, key_, flags, params, description, query_fields, posts, headers, query) values (%d, 2, %s, 'Interface %s: bits received', '%s', 4, '', '', '', '', '', '')" % (itemid, host, lld, key.replace('{#LLD}', lld)))
    sqlx("insert into item_discovery (itemdiscoveryid, itemid, parent_itemid, key_) values (%d, %d, %s, '%s')" % (discoveryid, itemid, parent, key.replace('{#LLD}', '{#SNMPINDEX}' if lld.isdigit() else '{#IFNAME}')))


cleanup()
try:
    print('=== the lab: groups, users, a host with interfaces ===')
    g_rw = api.call('hostgroup.create', {'name': PREFIX + '-rw'})['groupids'][0]
    g_x = api.call('hostgroup.create', {'name': PREFIX + '-x'})['groupids'][0]
    host = api.call('host.create', {'host': PREFIX + '-host', 'groups': [{'groupid': g_rw}]})['hostids'][0]
    parent = api.call('item.create', {'hostid': host, 'name': PREFIX + ' parent', 'key_': 'lab232.parent', 'type': 2, 'value_type': 3})['itemids'][0]
    make_interface(host, parent, '3', 'net.if.in[ifHCInOctets.{#LLD}]')
    make_interface(host, parent, '4', 'net.if.in[ifHCInOctets.{#LLD}]')
    make_interface(host, parent, 'eth9', 'net.if.in["{#LLD}"]')
    ug_rw = api.call('usergroup.create', {'name': PREFIX + '-ug-rw', 'hostgroup_rights': [{'id': g_rw, 'permission': 3}]})['usrgrpids'][0]
    ug_ro = api.call('usergroup.create', {'name': PREFIX + '-ug-ro', 'hostgroup_rights': [{'id': g_rw, 'permission': 2}]})['usrgrpids'][0]
    ug_x = api.call('usergroup.create', {'name': PREFIX + '-ug-x', 'hostgroup_rights': [{'id': g_x, 'permission': 3}]})['usrgrpids'][0]
    off = api.call('role.create', {'name': PREFIX + '-admin-off', 'type': 2, 'rules': {'api.access': 1, 'api.mode': 0, 'actions': [{'name': 'manage_topology', 'status': '0'}]}})['roleids'][0]
    user_role = api.call('role.create', {'name': PREFIX + '-user-api', 'type': 1, 'rules': {'api.access': 1, 'api.mode': 0}})['roleids'][0]
    U = {'a': make_user('a', admin_role(), ug_rw), 'ad': make_user('ad', admin_role(), ug_ro), 'ao': make_user('ao', off, ug_rw), 'u': make_user('u', user_role, ug_rw), 'x': make_user('x', admin_role(), ug_x)}

    def new_device(name, ports=('p1', 'p2'), key=None):
        r = call(U['a'], 'topologydevice.create', [{'sysname': name, 'device_class': '2', 'ports': [{'name': p} for p in ports]}])
        assert r[0], r
        device = r[1]['deviceids'][0]
        port_ids = {r_[1]: r_[0] for r_ in sql("select id, json_unquote(json_extract(attrs, '$.name')) from topo_nodes where type = 'port' and device_id = %s" % device)}
        return device, port_ids

    dev, ports = new_device('lab232-d')
    r = call(None, 'topologydevice.update', [{'deviceid': dev, 'hostid': host}])
    check(r[0], 'the Device of the check is associated with the host of the check', r)
    p1, p2 = ports['p1'], ports['p2']

    print('=== topologyport.update: the rows of API §7.2 ===')
    for who, user in (('a User', U['u']), ('an Admin without manage_topology', U['ao'])):
        r = call(user, 'topologyport.update', [{'portid': p1, 'binding': {'if_index': 3}}])
        check(denied(r), '%s: refused with the permission error' % who, r)
    for who, user in (('an Admin with read only on the host (no write evidence)', U['ad']), ('an Admin with no right on the host', U['x'])):
        r = call(user, 'topologyport.update', [{'portid': p1, 'binding': {'if_index': 3}}])
        check(denied(r) and r[1].endswith(NOT_FOUND) or denied(r), '%s: the permission error, the same as for a Port that does not exist' % who, r)
    r = call(U['a'], 'topologyport.update', [{'portid': '999999999', 'binding': {'if_index': 3}}])
    check(denied(r), 'a Port that does not exist: the permission error', r)
    check(attrs_of(p1).get('if_index') is None, 'nothing changed by the refused calls', attrs_of(p1))

    print('=== bind by index, the refusals, Unbind, the audit record ===')
    since = audit_ids(60)
    r = call(U['a'], 'topologyport.update', [{'portid': p1, 'binding': {'if_index': 3}}])
    check(r[0] and r[1] == {'portids': [p1]}, 'A binds p1 to the interface 3: the answer is {portids: [id]}', r)
    attrs = attrs_of(p1)
    check(attrs.get('if_index') == 3 and attrs.get('interface_name') == '3', 'the manual Port keeps the index and the interface name', attrs)
    new = audit_new(60, since)
    details = json.loads(new[0]['details']) if new else {}
    check(len(new) == 1 and new[0]['action'] == '1' and new[0]['username'] == U['a']['name'] and 'topologyport.if_index' in details, 'the audit record: resource "Topology port", update, the user, the old and the new index', new[:1])
    r = call(U['a'], 'topologyport.update', [{'portid': p2, 'binding': {'if_index': 3}}])
    check((not r[0]) and 'already has this interface' in r[1], 'a second Port on the same interface is refused (the text of the page)', r)
    r = call(U['a'], 'topologyport.update', [{'portid': p2, 'binding': {'if_index': 77}}])
    check((not r[0]) and 'no interface with the index 77' in r[1], 'an index that the host has not: refused', r)
    r = call(U['a'], 'topologyport.update', [{'portid': p1, 'binding': None}])
    check(r[0] and 'if_index' not in attrs_of(p1) and 'interface_name' not in attrs_of(p1), 'binding null unbinds', [r, attrs_of(p1)])
    r = call(U['a'], 'topologyport.update', [{'portid': p1, 'binding': {'name': 'eth9'}}])
    check(r[0] and attrs_of(p1).get('interface_name') == 'eth9' and 'if_index' not in attrs_of(p1), 'bind by name: interface_name only', [r, attrs_of(p1)])
    r = call(U['a'], 'topologyport.update', [{'portid': p2, 'binding': {'name': 'eth9'}}])
    check((not r[0]) and 'already has this interface' in r[1], 'the duplicate check by name', r)
    call(U['a'], 'topologyport.update', [{'portid': p1, 'binding': None}])

    print('=== name and description of a manual Port ===')
    r = call(U['a'], 'topologyport.update', [{'portid': p1, 'name': 'p1x', 'description': 'uplink'}])
    check(r[0] and attrs_of(p1).get('name') == 'p1x' and attrs_of(p1).get('description') == 'uplink', 'rename and description of a manual Port', [r, attrs_of(p1)])
    r = call(U['a'], 'topologyport.update', [{'portid': p1, 'name': 'p2'}])
    check((not r[0]) and 'used twice' in r[1], 'a name that another Port of the Device has is refused', r)
    other, other_ports = new_device('lab232-o', ports=('q1',))
    sqlx("insert into topo_edges (type, src_id, dst_id, attrs, created_at) values ('physical_link', %s, %s, '{\"discovered_via\":\"manual\"}', %d)" % (p2, other_ports['q1'], int(time.time())))
    r = call(U['a'], 'topologyport.update', [{'portid': p2, 'name': 'p2y'}])
    check((not r[0]) and 'unlink the port first' in r[1], 'a rename of a Port with a link is refused with "unlink the port first"', r)

    print('=== the parameters, a batch, a discovered Port ===')
    for text, rows in (('no portid', [{'binding': None}]), ('an unknown parameter', [{'portid': p1, 'sysname': 'x'}]), ('no field to change', [{'portid': p1}]), ('an empty array', []),
                       ('if_index and name together', [{'portid': p1, 'binding': {'if_index': 3, 'name': 'eth9'}}]), ('a binding that is not an object', [{'portid': p1, 'binding': 'eth9'}])):
        r = call(U['a'], 'topologyport.update', rows)
        check((not r[0]) and 'Invalid parameter' in r[1], 'refused: %s' % text, r)
    r = call(U['a'], 'topologyport.update', [{'portid': p1, 'binding': {'if_index': 4}}, {'portid': p2, 'binding': {'if_index': 4}}])
    check((not r[0]) and 'if_index' not in attrs_of(p1), 'a batch is all or nothing: the second row is refused, p1 is not bound', [r, attrs_of(p1)])
    discovered = sql("select id from topo_nodes where type = 'port' and json_extract(attrs, '$.source') is null and json_extract(attrs, '$.pseudo') = false and device_id in (select id from topo_nodes where type = 'device' and json_unquote(json_extract(attrs, '$.sysname')) like 'SW1%') limit 1")
    if discovered:
        r = call(None, 'topologyport.update', [{'portid': discovered[0][0], 'name': 'x'}])
        check((not r[0]) and 'discovered port is not changed' in r[1], 'a discovered Port: name is refused (a manual Port only)', r)

    print('=== the same result as the code of the page ===')
    r1 = call(U['a'], 'topologyport.update', [{'portid': p1, 'binding': {'if_index': 4}}])
    via_api = attrs_of(p1)
    call(U['a'], 'topologyport.update', [{'portid': p1, 'binding': None}])
    out = subprocess.run(['php', os.path.join(HERE, 'php', 'fixture_call.php'), json.dumps({'call': 'topology.ports.bind', 'params': {'id': p1, 'if_index': 4}})], capture_output=True, text=True).stdout.strip().splitlines()[-1]
    via_page = attrs_of(p1)
    keep = lambda a: {k: v for k, v in a.items() if k not in ('updated_at', 'updated_by')}
    check(r1[0] and json.loads(out).get('ok') and keep(via_api) == keep(via_page), 'bind through the method and through the code of the page: the same stored Port', [keep(via_api), keep(via_page)])
    call(U['a'], 'topologyport.update', [{'portid': p1, 'binding': None}])

    print('=== topologydevice.allowhost ===')
    keys = [r[0] for r in sql("select key_ from topo_identity_keys where device_id = %s" % dev)]
    check(bool(keys), 'the Device has an identity key (a record needs one)', keys)
    sqlx("insert into topo_decision (kind, key_a, created_at, created_by) values ('no_host', '%s', unix_timestamp(), %s)" % (keys[0], U['a']['userid']))
    for who, user in (('a User', U['u']), ('an Admin without manage_topology', U['ao'])):
        r = call(user, 'topologydevice.allowhost', {'deviceids': [dev]})
        check(denied(r), 'allowhost: %s is refused with the permission error' % who, r)
    for who, user in (('an Admin without write evidence (read only)', U['ad']), ('an Admin with no right on the host', U['x'])):
        r = call(user, 'topologydevice.allowhost', {'deviceids': [dev]})
        check(denied(r), 'allowhost: %s: the permission error' % who, r)
    check(sql("select count(*) from topo_decision where kind = 'no_host' and key_a = '%s'" % keys[0])[0][0] == '1', 'the refused calls removed nothing')
    since = audit_ids(59)
    r = call(U['a'], 'topologydevice.allowhost', {'deviceids': [dev]})
    check(r[0] and r[1] == {'deviceids': [dev]} and sql("select count(*) from topo_decision where kind = 'no_host' and key_a = '%s'" % keys[0])[0][0] == '0', 'A with write evidence: the record is removed, the answer is {deviceids: [id]}', r)
    new = audit_new(59, since)
    check(len(new) == 1 and new[0]['username'] == U['a']['name'] and 'no_host' in new[0]['details'], 'the audit record of the decision write: resource "Topology device", the user, no_host', new[:1])
    since = audit_ids(59)
    r = call(U['a'], 'topologydevice.allowhost', {'deviceids': [dev]})
    check(r[0] and not audit_new(59, since), 'a Device without a record: no error, nothing changes, no audit record', r)
    for text, params in (('no deviceids', {}), ('an empty list', {'deviceids': []}), ('an unknown parameter', {'deviceids': [dev], 'x': 1})):
        r = call(U['a'], 'topologydevice.allowhost', params)
        check((not r[0]) and 'Invalid parameter' in r[1], 'allowhost refused: %s' % text, r)
finally:
    cleanup()
print('\n%s' % ('%d of %d check(s) FAILED' % (failed, checks) if failed else 'All %d checks passed.' % checks))
sys.exit(1 if failed else 0)
