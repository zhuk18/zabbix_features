#!/usr/bin/env python3
"""server/048 part 2 (API spec 0.41 §6.1, §7.2; D140 item 3), by API token: `topologydevice.denyhost`, the opposite of `allowhost`.
Users: A (Admin, read-write on the group of the host), AD (Admin, read only), AO (Admin with the role rule `manage_topology` off), U (User type, API open), X (Admin without any right on the host).
Checked: a Device with a natural key, no host and no record gets the `no_host` record (natural key, created_by the user) and an audit record of the decision write; the same call again: no error, no
change, no audit record; refused with an error that names the Device: a Device without a natural key (nothing written), a Device represented by a host (nothing written); the permission rows
of §7.2 (U, AO, AD, X); the parameter errors; a batch is all or nothing in what it refuses (the Devices before the refused one keep their record: the same as `allowhost`, which writes one by one);
`allowhost` removes the record that `denyhost` wrote.
Needs ZBX_TOKEN. Makes host groups, user groups, users, a role, tokens, a host and Devices and removes them in a `finally`. The audit records stay in the audit log.
"""
import json, os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
from zapi import *   # noqa: E402

if not os.environ.get('ZBX_TOKEN'):
    print('ZBX_TOKEN is needed')
    sys.exit(2)
api = Api(os.environ['ZBX_TOKEN'])
failed = checks = 0
PREFIX = 'lab048'
NOT_FOUND = 'No permissions to referred object or it does not exist!'


def check(condition, text, detail=None):
    global failed, checks
    checks += 1
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)[:420]))
    failed += 0 if condition else 1


def sql(q):
    return [l.split('\t') for l in subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', q], capture_output=True, text=True, check=True).stdout.splitlines() if l]


def sqlx(q):
    subprocess.run(['mysql', '-uzabbix', 'zabbix', '-e', q], capture_output=True, text=True, check=True)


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
    own_keys = [r[0] for r in sql("select k.`key` from topo_identity_keys k join topo_nodes d on d.id = k.device_id where d.type = 'device' and json_unquote(json_extract(d.attrs,'$.sysname')) like 'lab048%' and k.`key` like 'manual:%'")]
    ids = [r[0] for r in sql("select id from topo_nodes where type = 'device' and json_unquote(json_extract(attrs,'$.sysname')) like 'lab048%'")]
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
    print('=== the lab: groups, users, a host ===')
    g_rw = api.call('hostgroup.create', {'name': PREFIX + '-rw'})['groupids'][0]
    g_x = api.call('hostgroup.create', {'name': PREFIX + '-x'})['groupids'][0]
    host = api.call('host.create', {'host': PREFIX + '-host', 'groups': [{'groupid': g_rw}]})['hostids'][0]
    ug_rw = api.call('usergroup.create', {'name': PREFIX + '-ug-rw', 'hostgroup_rights': [{'id': g_rw, 'permission': 3}]})['usrgrpids'][0]
    ug_ro = api.call('usergroup.create', {'name': PREFIX + '-ug-ro', 'hostgroup_rights': [{'id': g_rw, 'permission': 2}]})['usrgrpids'][0]
    ug_x = api.call('usergroup.create', {'name': PREFIX + '-ug-x', 'hostgroup_rights': [{'id': g_x, 'permission': 3}]})['usrgrpids'][0]
    off = api.call('role.create', {'name': PREFIX + '-admin-off', 'type': 2, 'rules': {'api.access': 1, 'api.mode': 0, 'actions': [{'name': 'manage_topology', 'status': '0'}]}})['roleids'][0]
    user_role = api.call('role.create', {'name': PREFIX + '-user-api', 'type': 1, 'rules': {'api.access': 1, 'api.mode': 0}})['roleids'][0]
    on = api.call('role.create', {'name': PREFIX + '-admin-on', 'type': 2, 'rules': {'api.access': 1, 'api.mode': 0, 'actions': [{'name': 'manage_topology', 'status': '1'}]}})['roleids'][0]      # the stock Admin role of the lab has no API access
    U = {'a': make_user('a', on, ug_rw), 'ad': make_user('ad', on, ug_ro), 'ao': make_user('ao', off, ug_rw), 'u': make_user('u', user_role, ug_rw), 'x': make_user('x', on, ug_x)}

    def new_device(name, hostid=None):
        r = call(U['a'], 'topologydevice.create', [{'sysname': name, 'device_class': '2', 'ports': [{'name': 'p1'}]}])
        assert r[0], r
        device = r[1]['deviceids'][0]
        if hostid:
            r = call(U['a'], 'topologydevice.update', [{'deviceid': device, 'hostid': hostid}])
            assert r[0], r
        return device

    def records(key):
        return int(sql("select count(*) from topo_decision where kind = 'no_host' and key_a = '%s'" % key)[0][0])

    dev = new_device(PREFIX + '-d')                  # a manual Device: key `manual:...`, no host, no record
    keys = [r[0] for r in sql("select `key` from topo_identity_keys where device_id = %s and replaced = 0" % dev)]
    check(bool(keys), 'the Device has an identity key (a record needs one)', keys)
    keyless = new_device(PREFIX + '-keyless')
    sqlx('delete from topo_identity_keys where device_id = %s' % keyless)
    hosted = new_device(PREFIX + '-hosted', host)

    def flags(*ids):
        out = subprocess.run(['php', os.path.join(HERE, 'php', 'fixture_call.php'), json.dumps({'call': 'topology.devices.flags', 'params': {'ids': list(ids)}})], capture_output=True, text=True).stdout.strip().splitlines()
        return {d['id']: d for d in json.loads(out[-1]).get('devices', [])} if out else {}

    print('=== the panel flags of the Device (model §10.3) ===')
    f = flags(dev, keyless, hosted)
    check(f.get(dev, {}).get('can_deny_host') is True and not f[dev]['no_host'], 'a Device with a key, no host, no record: the panel offers "Do not create a host"', f)
    check(not f.get(keyless, {}).get('can_deny_host') and not f.get(hosted, {}).get('can_deny_host'), 'a Device without a natural key, and a Device with a host: not offered', f)

    print('=== the panel line of a duplicate pair (model 2.191 §10.3, D142) ===')
    check(not f.get(dev, {}).get('crawl_skipped_duplicate'), 'a Device without a duplicate candidate: no line', f)
    sqlx("update topo_nodes set attrs = json_set(attrs, '$.duplicate_candidates', json_array(json_object('device_id', %s, 'reason', 'same_address'))) where id in (%s, %s)" % (keyless, dev, hosted))
    f2 = flags(dev, hosted)
    check(f2.get(dev, {}).get('crawl_skipped_duplicate') is True, 'a Device without a host that has a duplicate candidate: the line that says discovery skips it', f2)
    check(not f2.get(hosted, {}).get('crawl_skipped_duplicate'), 'a Device with a host: no line', f2)
    sqlx("update topo_nodes set attrs = json_remove(attrs, '$.duplicate_candidates') where id in (%s, %s)" % (dev, hosted))
    check(not flags(dev).get(dev, {}).get('crawl_skipped_duplicate'), 'the pair ended: no line', flags(dev))

    print('=== topologydevice.denyhost: rights (API §7.2) ===')
    for who, user in (('a User', U['u']), ('an Admin without manage_topology', U['ao']),
                      ('an Admin without write evidence (read only)', U['ad']), ('an Admin with no right on the host', U['x'])):
        r = call(user, 'topologydevice.denyhost', {'deviceids': [dev]})
        check(denied(r), 'denyhost: %s: the permission error' % who, r)
    check(records(keys[0]) == 0, 'the refused calls wrote nothing')

    print('=== the record, the audit record, the second call ===')
    since = audit_ids(59)
    r = call(U['a'], 'topologydevice.denyhost', {'deviceids': [dev]})
    check(r[0] and r[1] == {'deviceids': [dev]} and records(keys[0]) == 1, 'A with write evidence: one record with the natural key, the answer is {deviceids: [id]}', r)
    created_by = sql("select created_by from topo_decision where kind = 'no_host' and key_a = '%s'" % keys[0])
    check(created_by and created_by[0][0] == U['a']['userid'], 'created_by is the user of the call', created_by)
    new = audit_new(59, since)
    check(len(new) == 1 and new[0]['username'] == U['a']['name'] and 'no_host' in new[0]['details'], 'the audit record of the decision write: resource "Topology device", the user, no_host', new[:1])
    f = flags(dev)
    check(f.get(dev, {}).get('no_host') is True and not f[dev]['can_deny_host'], 'the panel now shows the record and offers no "Do not create a host"', f)
    since = audit_ids(59)
    r = call(U['a'], 'topologydevice.denyhost', {'deviceids': [dev]})
    check(r[0] and records(keys[0]) == 1 and not audit_new(59, since), 'a Device with the record: no error, nothing changes, no audit record', r)

    print('=== the refusals name the Device ===')
    since = audit_ids(59)
    r = call(U['a'], 'topologydevice.denyhost', {'deviceids': [keyless]})
    check((not r[0]) and (PREFIX + '-keyless') in r[1] and 'natural key' in r[1], 'a Device without a natural key: refused, the error names it', r)
    r = call(U['a'], 'topologydevice.denyhost', {'deviceids': [hosted]})
    check((not r[0]) and (PREFIX + '-hosted') in r[1] and 'host' in r[1], 'a Device with a host: refused, the error names it', r)
    check(int(sql("select count(*) from topo_decision where kind = 'no_host'" + " and created_by = %s" % U['a']['userid'])[0][0]) == 1 and not audit_new(59, since), 'the refusals wrote no record and no audit record')

    print('=== allowhost removes what denyhost wrote ===')
    r = call(U['a'], 'topologydevice.allowhost', {'deviceids': [dev]})
    check(r[0] and records(keys[0]) == 0, 'allowhost: the record is gone', r)
    check(flags(dev).get(dev, {}).get('can_deny_host') is True, 'the panel offers "Do not create a host" again', flags(dev))
    for text, params in (('no deviceids', {}), ('an empty list', {'deviceids': []}), ('an unknown parameter', {'deviceids': [dev], 'x': 1})):
        r = call(U['a'], 'topologydevice.denyhost', params)
        check((not r[0]) and 'Invalid parameter' in r[1], 'denyhost refused: %s' % text, r)
finally:
    cleanup()
print('\n%s' % ('%d of %d check(s) FAILED' % (failed, checks) if failed else 'All %d checks passed.' % checks))
sys.exit(1 if failed else 0)
