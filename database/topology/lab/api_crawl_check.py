#!/usr/bin/env python3
"""server/055 part 2 (API spec 0.44 §5.9, model §6.12), by API token: `topologycrawl.get`.
Users: A (Admin, API open; makes two manual Devices and so sees them), X (Admin that has no right on anything: sees no Device of A), U (User type, API open), and the token of the caller (Super admin).
Checked: rows of the rule for the Devices that the user sees only (A: 2 rows, X: none, Super admin: all the fixture rows); `deviceids`, `reasons`, `druleids` filters; `countOutput` and `countOutput` with
`groupCount` (counts only the visible rows, one {reason, rowscount} per reason); `output` fields; the error for a wrong reason and an unknown parameter; a User type is refused (min type Admin).
Needs ZBX_TOKEN. Makes a rule (by SQL, topology mode), a user group, users with tokens, Devices and rows of topo_crawl_target, and removes them in a `finally`.
"""
import json, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
from zapi import *   # noqa: E402

if not os.environ.get('ZBX_TOKEN'):
    print('ZBX_TOKEN is needed')
    sys.exit(2)
api = Api(os.environ['ZBX_TOKEN'])
failed = checks = 0
PREFIX = 'lab055'
DRULE = 9055101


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
    for g in api.call('hostgroup.get', {'output': ['groupid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('hostgroup.delete', [g['groupid']])
    for r in api.call('role.get', {'output': ['roleid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('role.delete', [r['roleid']])
    sqlx('delete from drules where druleid = %d' % DRULE)      # the rows of topo_crawl_target go with it
    own = [r[0] for r in sql("select d.id from topo_nodes d where d.type = 'device' and json_unquote(json_extract(d.attrs,'$.sysname')) like '%s%%'" % PREFIX)]
    if own:
        ids = ','.join(own)
        sqlx('delete from topo_edges where src_id in (select id from topo_nodes where device_id in (%s)) or dst_id in (select id from topo_nodes where device_id in (%s))' % (ids, ids))
        sqlx("delete from topo_nodes where type = 'port' and device_id in (%s)" % ids)
        sqlx('delete from topo_nodes where id in (%s)' % ids)


def make_user(key, roleid, usrgrpid):
    password = secrets.token_urlsafe(18) + 'aA1!'
    userid = api.call('user.create', {'username': PREFIX + '-' + key, 'passwd': password, 'roleid': roleid, 'usrgrps': [{'usrgrpid': usrgrpid}]})['userids'][0]
    tokenid = api.call('token.create', {'name': PREFIX + '-token-' + key, 'userid': userid})['tokenids'][0]
    return {'key': key, 'userid': userid, 'token': api.call('token.generate', [tokenid])[0]['token']}


def call(user, method, params):
    return api.try_call(method, params, token=user['token'] if user else None)


cleanup()
try:
    print('=== the lab: a rule, users, Devices, rows ===')
    g = api.call('hostgroup.create', {'name': PREFIX + '-g'})['groupids'][0]
    ug = api.call('usergroup.create', {'name': PREFIX + '-ug', 'hostgroup_rights': [{'id': g, 'permission': 3}]})['usrgrpids'][0]
    admin = api.call('role.create', {'name': PREFIX + '-admin', 'type': 2, 'rules': {'api.access': 1, 'api.mode': 0, 'actions': [{'name': 'manage_topology', 'status': '1'}]}})['roleids'][0]
    user_role = api.call('role.create', {'name': PREFIX + '-user', 'type': 1, 'rules': {'api.access': 1, 'api.mode': 0}})['roleids'][0]
    A = make_user('a', admin, ug)
    X = make_user('x', admin, ug)
    U = make_user('u', user_role, ug)
    sqlx("insert into drules (druleid, name, iprange, status, target_type) values (%d, '%s-rule', '10.215.0.0/24', 1, 1)" % (DRULE, PREFIX))
    devices = []
    for name in ('a1', 'a2'):
        r = call(A, 'topologydevice.create', [{'sysname': PREFIX + '-' + name, 'device_class': '2', 'ports': [{'name': 'p1'}]}])
        assert r[0], r
        devices.append(r[1]['deviceids'][0])
    a1, a2 = devices
    other = sql("select id from topo_nodes where type = 'device' and json_unquote(json_extract(attrs,'$.sysname')) not like '%s%%' order by id limit 1" % PREFIX)[0][0]
    now = 1766300000
    for dev, address, reason in ((a1, '10.215.0.1', 'target'), (a2, 'NULL', 'no_address'), (other, '10.215.0.9', 'outside')):
        sqlx("insert into topo_crawl_target (druleid, deviceid, address, reason, clock) values (%d, %s, %s, '%s', %d)" % (DRULE, dev, "'%s'" % address if address != 'NULL' else 'NULL', reason, now))

    print('=== rows ===')
    r = call(None, 'topologycrawl.get', {'druleids': [DRULE]})
    check(r[0] and sorted(x['deviceid'] for x in r[1]) == sorted([a1, a2, other]), 'Super admin: the three rows of the rule', r)
    row = {x['deviceid']: x for x in r[1]}.get(a1, {})
    check(row == {'druleid': str(DRULE), 'deviceid': a1, 'address': '10.215.0.1', 'reason': 'target', 'clock': str(now)}, 'the fields of a row', row)
    check({x['deviceid']: x['address'] for x in r[1]}.get(a2) == '', 'a Device with no address: address is the empty string', r)
    r = call(A, 'topologycrawl.get', {'druleids': [DRULE]})
    check(r[0] and sorted(x['deviceid'] for x in r[1]) == sorted([a1, a2]), 'A (the creator of the manual Devices): the rows of the two Devices that A sees, not the third', r)
    r = call(X, 'topologycrawl.get', {'druleids': [DRULE]})
    check(r[0] and sorted(x['deviceid'] for x in r[1]) == [], 'X: the Devices of A are not visible to X: no rows', r)

    print('=== filters, count, groupCount, output ===')
    r = call(A, 'topologycrawl.get', {'druleids': [DRULE], 'reasons': ['no_address']})
    check(r[0] and [x['deviceid'] for x in r[1]] == [a2], 'reasons filter', r)
    r = call(A, 'topologycrawl.get', {'druleids': [DRULE], 'deviceids': [a1]})
    check(r[0] and [x['deviceid'] for x in r[1]] == [a1], 'deviceids filter', r)
    r = call(A, 'topologycrawl.get', {'druleids': [DRULE + 1]})
    check(r[0] and r[1] == [], 'another rule: no rows', r)
    r = call(None, 'topologycrawl.get', {'druleids': [DRULE], 'countOutput': True})
    check(r[0] and r[1] == '3', 'countOutput (Super admin)', r)
    r = call(A, 'topologycrawl.get', {'druleids': [DRULE], 'countOutput': True})
    check(r[0] and r[1] == '2', 'countOutput counts only the visible rows (A)', r)
    r = call(A, 'topologycrawl.get', {'druleids': [DRULE], 'countOutput': True, 'groupCount': True})
    check(r[0] and r[1] == [{'reason': 'no_address', 'rowscount': '1'}, {'reason': 'target', 'rowscount': '1'}] or (r[0] and sorted(r[1], key=lambda x: x['reason']) == [{'reason': 'no_address', 'rowscount': '1'}, {'reason': 'target', 'rowscount': '1'}]), 'groupCount by reason (A: the visible rows)', r)
    r = call(X, 'topologycrawl.get', {'druleids': [DRULE], 'countOutput': True, 'groupCount': True})
    check(r[0] and r[1] == [], 'groupCount for X: nothing', r)
    r = call(A, 'topologycrawl.get', {'druleids': [DRULE], 'output': ['deviceid', 'reason']})
    check(r[0] and all(set(x) == {'deviceid', 'reason'} for x in r[1]), 'output fields', r)

    print('=== errors and rights ===')
    r = call(A, 'topologycrawl.get', {'reasons': ['nope']})
    check((not r[0]) and 'reasons' in r[1], 'a wrong reason is a parameter error', r)
    r = call(A, 'topologycrawl.get', {'nothing': 1})
    check((not r[0]) and 'unexpected parameter' in r[1], 'an unknown parameter', r)
    r = call(U, 'topologycrawl.get', {'druleids': [DRULE]})
    check((not r[0]) and 'No permissions' in r[1], 'a User type is refused (the rule can not be read)', r)
finally:
    cleanup()

print('%d checks, %d failed' % (checks, failed))
sys.exit(1 if failed else 0)
