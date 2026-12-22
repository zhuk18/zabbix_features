#!/usr/bin/env python3
# task 240_fix: the run-lock section (C-241) holds the lease of the run row itself; it ran a real run through the PHP executor until D109.
"""Task 170 (API stage 4, part 2; API spec 0.20 §6.1, §7.2, §8, §9; access spec 0.20 §2.4, §4, §5; model §6.7.5, §9.7, §10.3; FR-C O-5, O-6, O-11, O-12, O-13, O-15, A-9, A-10; cases C-271, C-272, C-278,
C-280, C-241), on R1, by API token: the write methods of Devices as each kind of user.
Users (the lab of task 165): A, A2 (Admin, the same group: read-write on A's three switches), B (Admin, B's three switches), AD (Admin, read-only on A's switches), AO (Admin with the role rule
`manage_topology` off), U (User type, API open), and a Super admin. Hosts of the check: a host in A's group (read-write), a host that A only reads, a host of B, a proxy.
For every method: the rows of API §7.2, every refusal (permission error: the same text for an id that does not exist and for one the user can't see or change), the answer (the ids), the data, the audit
record with the old and the new values, a batch that is all or nothing, and the run lock for a real method (C-241).
Needs ZBX_TOKEN and R1. Makes host groups, user groups, users, a role, tokens, hosts, a proxy and manual Devices and removes them in a `finally`. The audit records of the checks stay in the audit log.
Tokens and passwords stay in memory. Exit code 1 when a check fails."""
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
PREFIX = 'lab170'
NOT_FOUND = 'No permissions to referred object or it does not exist!'
A = ['SW16-09-ACC-2530-48G', 'SW17-09-ACC-2530-48G', 'SW18-09-ACC-2530-48G']
B = ['SW20-07-ACC-2530-48G', 'SW21-07-ACC-2530-48G', 'SW22-07-ACC-2530-48G']
CORE = ['SW12-10-CORE-6000-48G', 'SW15-10-POE-6000-24G', 'zbx-office-gw1', 'zbx-office-gw2']


def check(condition, text, detail=None):
    global failed, checks
    checks += 1
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)[:420]))
    failed += 0 if condition else 1


def sql(q):
    return [l.split('\t') for l in subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', q], capture_output=True, text=True, check=True).stdout.splitlines() if l]


def sqlx(q):
    subprocess.run(['mysql', '-uzabbix', 'zabbix', '-e', topo_ids.with_id(q)], capture_output=True, text=True, check=True)


def device_of_host(hostid):
    rows = sql("select d.id from topo_nodes d join topo_nodes h on h.id = d.represented_by_node_id where h.type = 'host' and h.host_ref = %s" % hostid)
    return rows[0][0] if rows else None


_admin_role = []


def admin_role():
    """An Admin-type role with API access and the rule manage_topology on, made for this script and removed by cleanup(): the stock Admin role of a database has no API access (D144 item 5)."""
    if not _admin_role:
        _admin_role.append(api.call('role.create', {'name': PREFIX + '-admin-on', 'type': 2, 'rules': {'api.access': 1, 'api.mode': 0, 'actions': [{'name': 'manage_topology', 'status': '1'}]}})['roleids'][0])
    return _admin_role[0]


ROW_BASE = 9170000000           # topo_lld_rowid of the observation rows of this check (topo_observations.row_id is NOT NULL and names a topo_lld_row, one observation per row)
_rows = []


def lld_row(item):
    rowid = ROW_BASE + len(_rows)
    _rows.append(rowid)
    sqlx("insert into topo_lld_row (topo_lld_rowid, itemid, section, raw_key, if_index, row_json) values (%d, %s, 1, 'lab170-%d', 1, '{}')" % (rowid, item, rowid))
    return rowid


def drop_lld_rows():
    sqlx('delete from topo_lld_row where topo_lld_rowid between %d and %d' % (ROW_BASE, ROW_BASE + 999))


def cleanup():
    for t in api.call('token.get', {'output': ['tokenid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('token.delete', [t['tokenid']])
    for u in api.call('user.get', {'output': ['userid'], 'search': {'username': PREFIX}, 'startSearch': True}):
        api.try_call('user.delete', [u['userid']])
    for g in api.call('usergroup.get', {'output': ['usrgrpid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('usergroup.delete', [g['usrgrpid']])
    for h in api.call('host.get', {'output': ['hostid'], 'search': {'host': PREFIX}, 'startSearch': True}):
        api.try_call('host.delete', [h['hostid']])
    for g in api.call('hostgroup.get', {'output': ['groupid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('hostgroup.delete', [g['groupid']])
    for p in api.call('proxy.get', {'output': ['proxyid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('proxy.delete', [p['proxyid']])
    for r in api.call('role.get', {'output': ['roleid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('role.delete', [r['roleid']])
    # the manual keys of the check's Devices, read before the Devices go (a merged-away Device's keys sit on the kept one)
    own_keys = [r[0] for r in sql("select k.key_ from topo_identity_keys k join topo_nodes d on d.id = k.device_id where d.type = 'device' and json_unquote(json_extract(d.attrs,'$.sysname')) like 'lab170%' and k.key_ like 'manual:%'")]
    ids = [r[0] for r in sql("select id from topo_nodes where type = 'device' and json_unquote(json_extract(attrs,'$.sysname')) like 'lab170%'")]
    if ids:
        sqlx('delete from topo_edges where src_id in (select id from topo_nodes where device_id in (%s)) or dst_id in (%s)' % (','.join(ids), ','.join(ids)))
        sqlx("delete from topo_nodes where type = 'port' and device_id in (%s)" % ','.join(ids))
        sqlx('delete from topo_nodes where id in (%s)' % ','.join(ids))
    if own_keys:      # only the decisions on the manual keys of the check's own Devices (task 186 part 4); a manual decision of someone else stays
        q = ','.join("'%s'" % k for k in own_keys)
        sqlx('delete from topo_decision where key_a in (%s) or key_b in (%s)' % (q, q))
    sqlx("delete from topo_nodes where type = 'host' and host_ref not in (select hostid from hosts)")


def make_user(key, roleid, usrgrpid):
    password = secrets.token_urlsafe(18) + 'aA1!'
    userid = api.call('user.create', {'username': PREFIX + '-' + key, 'passwd': password, 'roleid': roleid, 'usrgrps': [{'usrgrpid': usrgrpid}]})['userids'][0]
    tokenid = api.call('token.create', {'name': PREFIX + '-token-' + key, 'userid': userid})['tokenids'][0]
    return {'key': key, 'userid': userid, 'name': PREFIX + '-' + key, 'token': api.call('token.generate', [tokenid])[0]['token']}


def call(user, method, params):
    """-> (ok, answer or error text)."""
    return api.try_call(method, params, token=user['token'] if user else None)


def denied(r):
    return (not r[0]) and ('No permissions' in r[1])


def audit(resource, since, action=None):
    rows = api.call('auditlog.get', {'output': 'extend', 'filter': {'resourcetype': resource}, 'sortfield': 'clock', 'sortorder': 'DESC', 'limit': 60})
    return [r for r in rows if r['auditid'] not in since and (action is None or r['action'] == action)]


def audit_ids(resource):
    return {r['auditid'] for r in api.call('auditlog.get', {'output': ['auditid'], 'filter': {'resourcetype': resource}})}


FOREIGN = ('manual:lab170-foreign-a', 'manual:lab170-foreign-b')      # a manual decision that is not the check's: the clean-up must leave it (task 186 part 4)
sqlx("delete from topo_decision where key_a = '%s'" % FOREIGN[0])
sqlx("insert into topo_decision (kind, key_a, key_b, created_at, created_by) values ('merge', '%s', '%s', unix_timestamp(), 0)" % FOREIGN)
cleanup()
try:
    print('=== the lab: groups, users, hosts ===')
    hosts = {h['host']: h['hostid'] for h in api.call('host.get', {'output': ['hostid', 'host']})}
    gid = {}
    for name, members in (('a', A), ('b', B), ('ro', [])):
        gid[name] = api.call('hostgroup.create', {'name': '%s-%s' % (PREFIX, name)})['groupids'][0]
        if members:
            api.call('host.massadd', {'hosts': [{'hostid': hosts[n]} for n in members], 'groups': [{'groupid': gid[name]}]})
    host_rw = api.call('host.create', {'host': PREFIX + '-host-rw', 'groups': [{'groupid': gid['a']}]})['hostids'][0]
    host_rw2 = api.call('host.create', {'host': PREFIX + '-host-rw2', 'groups': [{'groupid': gid['a']}]})['hostids'][0]
    host_ro = api.call('host.create', {'host': PREFIX + '-host-ro', 'groups': [{'groupid': gid['ro']}]})['hostids'][0]
    host_b = api.call('host.create', {'host': PREFIX + '-host-b', 'groups': [{'groupid': gid['b']}]})['hostids'][0]
    proxy = api.call('proxy.create', {'name': PREFIX + '-proxy', 'operating_mode': 0})['proxyids'][0]
    ug = {}
    ug['a'] = api.call('usergroup.create', {'name': PREFIX + '-ug-a', 'hostgroup_rights': [{'id': gid['a'], 'permission': 3}, {'id': gid['ro'], 'permission': 2}]})['usrgrpids'][0]
    ug['b'] = api.call('usergroup.create', {'name': PREFIX + '-ug-b', 'hostgroup_rights': [{'id': gid['b'], 'permission': 3}]})['usrgrpids'][0]
    ug['ad'] = api.call('usergroup.create', {'name': PREFIX + '-ug-ad', 'hostgroup_rights': [{'id': gid['a'], 'permission': 2}]})['usrgrpids'][0]
    off = api.call('role.create', {'name': PREFIX + '-admin-off', 'type': 2, 'rules': {'api.access': 1, 'api.mode': 0, 'actions': [{'name': 'manage_topology', 'status': '0'}]}})['roleids'][0]
    user_role = api.call('role.create', {'name': PREFIX + '-user-api', 'type': 1, 'rules': {'api.access': 1, 'api.mode': 0}})['roleids'][0]
    U = {'a': make_user('a', admin_role(), ug['a']), 'a2': make_user('a2', admin_role(), ug['a']), 'b': make_user('b', admin_role(), ug['b']), 'ad': make_user('ad', admin_role(), ug['ad']), 'ao': make_user('ao', off, ug['a']),
         'u': make_user('u', user_role, ug['a'])}
    S = None      # a Super admin: the token of the script
    sw_a, sw_b = device_of_host(hosts[A[0]]), device_of_host(hosts[B[0]])
    core = device_of_host(hosts[CORE[0]])
    now = int(time.time())

    def observe(device, host):
        item = sql("select i.itemid from items i join topo_lld_snapshot s on s.itemid = i.itemid where i.hostid = %s limit 1" % host)[0][0]
        port = sql("select p.id from topo_nodes p where p.type = 'port' and p.device_id = %s limit 1" % device_of_host(host))[0][0]
        sqlx("insert into topo_observations (row_id, itemid, local_port_ref, local_port_id, remote_key, remote_attrs, outcome, device_id, first_seen, last_seen) values (%d, %s, 'lab170:%s', %s, 'lab170:%s', '{}', 'applied', %s, 1, %d)" % (lld_row(item), item, device, port, device, device, now))

    print('=== topologydevice.create: the rows of API §7.2 ===')
    row = {'sysname': 'lab170-m1', 'device_class': '2', 'chassis_id': '02:17:00:00:00:11', 'mgmt_ip': '10.170.0.11', 'ports': [{'name': 'p1'}, {'name': 'p2', 'description': 'second'}]}
    for who, user in (('a User', U['u']), ('an Admin without manage_topology', U['ao'])):
        r = call(user, 'topologydevice.create', [row])
        check(denied(r), '%s: topologydevice.create is refused with the permission error' % who, r)
    before_audit = audit_ids(59)
    r = call(U['a'], 'topologydevice.create', [row])
    check(r[0] and len(r[1]['deviceids']) == 1, 'A (Admin with the rule): created, the answer is {deviceids: [id]}', r)
    m1 = r[1]['deviceids'][0] if r[0] else None
    got = api.call('topologydevice.get', {'deviceids': [m1], 'selectPorts': ['name', 'description']}, token=U['a']['token']) if m1 else []
    check(len(got) == 1 and got[0]['sysname'] == 'lab170-m1' and got[0]['source'] == '1' and got[0]['device_class'] == '2' and got[0]['chassis_id'] == '02:17:00:00:00:11' and got[0]['mgmt_ip'] == '10.170.0.11' and sorted(p['name'] for p in got[0]['ports']) == ['p1', 'p2'] and got[0]['created_by'] == U['a']['userid'], 'the manual Device: fields, Ports, created_by is A (the new Device is seen by its creator, §11 question 8)', got)
    new = audit(59, before_audit, '0')
    check(len(new) == 1 and new[0]['resourcename'] == 'lab170-m1' and new[0]['username'] == U['a']['name'] and json.loads(new[0]['details']).get('topologydevice.device_class') == ['add', '2'], 'the audit record: resource "Topology device", add, the user, the name as the page shows it, the fields', new[:1])
    r = call(U['a'], 'topologydevice.create', [dict(row, sysname='lab170-dup')])
    check((not r[0]) and 'has this hardware ID' in r[1] and 'lab170-m1' in r[1], 'a hardware ID that a Device that A sees has: the refusal says which (the page\'s text)', r)
    hw_b = call(None, 'topologydevice.create', [{'sysname': 'lab170-hw-b', 'device_class': '0', 'chassis_id': '02:17:00:00:00:b1'}])
    b_dev = hw_b[1]['deviceids'][0]
    r = call(U['a'], 'topologydevice.create', [{'sysname': 'lab170-hw-a', 'device_class': '0', 'chassis_id': '02:17:00:00:00:b1'}])
    check((not r[0]) and 'This hardware ID is already used' in r[1] and 'lab170-hw-b' not in r[1] and b_dev not in r[1], 'a hardware ID of a Device that A can not see: "This hardware ID is already used", no name, no id (API §8, access spec §2.4)', r)
    before_count = sql("select count(*) from topo_nodes where type = 'device'")[0][0]
    r = call(U['a'], 'topologydevice.create', [{'sysname': 'lab170-ok1', 'device_class': '1'}, {'sysname': 'lab170-bad', 'device_class': '9'}])
    check((not r[0]) and sql("select count(*) from topo_nodes where type = 'device'")[0][0] == before_count, 'a batch is all or nothing: the second row is invalid, the first is not created', r)
    r = call(U['a'], 'topologydevice.create', [{'sysname': '', 'device_class': '1'}])
    check(not r[0], 'an empty name is refused', r)

    print('=== topologydevice.update: manual fields, the association (O-6), the proxy ===')
    # M1 is joined to A's switch by a manual link (a link write is the next task): so that A2, who reads the same group, sees it by the evidence of the group (C-278)
    port_a = sql("select id from topo_nodes where type = 'port' and device_id = %s and id not in (select src_id from topo_edges union select dst_id from topo_edges) limit 1" % sw_a)[0][0]
    port_m1 = sql("select id from topo_nodes where type = 'port' and device_id = %s order by id limit 1" % m1)[0][0]
    lo, hi = sorted((port_a, port_m1), key=int)
    sqlx("insert into topo_edges (type, src_id, dst_id, attrs, created_at) values ('physical_link', %s, %s, '%s', %d)" % (lo, hi, json.dumps({'discovered_via': 'manual', 'created_by': U['a']['userid'], 'created_at': now, 'last_seen': now}), now))
    before_audit = audit_ids(59)
    r = call(U['a2'], 'topologydevice.update', [{'deviceid': m1, 'sysname': 'lab170-m1-by-a2', 'mgmt_ip': '10.170.0.12'}])
    check(r[0], 'C-278: A2 (the same group as A) edits the manual Device of A', r)
    got = api.call('topologydevice.get', {'deviceids': [m1], 'output': ['sysname', 'mgmt_ip', 'updated_by']}, token=U['a']['token'])
    check(got and got[0]['sysname'] == 'lab170-m1-by-a2' and got[0]['mgmt_ip'] == '10.170.0.12' and got[0]['updated_by'] == U['a2']['userid'], 'the fields changed, updated_by is A2', got)
    new = audit(59, before_audit, '1')
    d = json.loads(new[0]['details']) if new else {}
    check(len(new) == 1 and d.get('topologydevice.sysname') == ['update', 'lab170-m1-by-a2', 'lab170-m1'] and d.get('topologydevice.mgmt_ip', [None, None, None])[1:] == ['10.170.0.12', '10.170.0.11'], 'the audit record has the old and the new values (name and address)', new[:1] and d)
    r = call(U['b'], 'topologydevice.update', [{'deviceid': m1, 'sysname': 'x'}])
    check(denied(r) and NOT_FOUND in r[1], 'B can not see the Device: the "no permissions or does not exist" error', r)
    r2 = call(U['b'], 'topologydevice.update', [{'deviceid': '99999999', 'sysname': 'x'}])
    check(r == r2 or r[1].split(': ', 1)[-1] == r2[1].split(': ', 1)[-1], 'the same error as for an id that does not exist', [r, r2])
    r = call(U['ad'], 'topologydevice.update', [{'deviceid': m1, 'sysname': 'x'}])
    check(denied(r), 'AD (read-only on the hosts of A): no write evidence: refused', r)
    r = call(U['a'], 'topologydevice.update', [{'deviceid': sw_a, 'sysname': 'x'}])
    check((not r[0]) and 'manual' in r[1].lower() and 'No permissions' not in r[1], 'a discovered Device: the manual fields are refused (it is seen and A has write evidence)', r)
    r = call(U['a'], 'topologydevice.update', [{'deviceid': core, 'sysname': 'x'}])
    check(denied(r), 'the core (a host that A can not write): refused', r)
    r = call(U['a'], 'topologydevice.update', [{'deviceid': m1, 'hostid': host_rw, 'proxyid': proxy}])
    check((not r[0]) and 'No permissions' not in r[1], 'hostid and proxyid together are refused', r)
    r = call(U['a'], 'topologydevice.update', [{'deviceid': m1, 'proxyid': proxy}])
    check(denied(r), 'a proxyid by an Admin: refused (a proxy only by a Super admin)', r)
    r = call(U['a'], 'topologydevice.update', [{'deviceid': m1, 'hostid': host_ro}])
    check(denied(r), 'A associates with a host that it only reads: refused (read-write is needed)', r)
    r = call(U['a'], 'topologydevice.update', [{'deviceid': m1, 'hostid': host_b}])
    check(denied(r), 'A associates with a host of B (A can not read it): refused', r)
    before_audit = audit_ids(59)
    r = call(U['a'], 'topologydevice.update', [{'deviceid': m1, 'hostid': host_rw}])
    check(r[0], 'A associates with a host of its group (read-write)', r)
    got = api.call('topologydevice.get', {'deviceids': [m1], 'output': ['hostid', 'association_type']}, token=U['a']['token'])
    check(got and got[0]['hostid'] == host_rw and got[0]['association_type'] == '3', 'the association is set (hostid, type manual)', got)
    new = audit(59, before_audit, '1')
    check(new and json.loads(new[0]['details']).get('topologydevice.hostid') == ['update', host_rw, '0'], 'the audit record: hostid 0 to the host', new[:1])
    r = call(U['a'], 'topologydevice.update', [{'deviceid': m1, 'hostid': host_rw2}])
    check((not r[0]) and 'already represented' in r[1], 'a Device that has an association: refused with the text of the page (remove the association first)', r)
    r = call(U['a'], 'topologydevice.update', [{'deviceid': m1, 'hostid': 0}])
    check(r[0] and api.call('topologydevice.get', {'deviceids': [m1], 'output': ['hostid']}, token=U['a']['token'])[0]['hostid'] == '0', 'hostid 0 removes the association', r)
    r = call(S, 'topologydevice.update', [{'deviceid': m1, 'proxyid': proxy}])
    check(r[0] and api.call('topologydevice.get', {'deviceids': [m1], 'output': ['proxyid']})[0]['proxyid'] == proxy, 'a Super admin sets a proxyid', r)
    r = call(S, 'topologydevice.update', [{'deviceid': m1, 'proxyid': 0}])
    check(r[0], 'and removes it', r)

    print('=== topologydevice.delete (O-13) ===')
    r = call(U['a'], 'topologydevice.delete', [sw_a])
    check((not r[0]) and 'No permissions' not in r[1], 'a Device that has an association: refused with the text of the page', r)
    r = call(U['b'], 'topologydevice.delete', [m1])
    check(denied(r), 'B can not see the Device: refused', r)
    r = call(U['u'], 'topologydevice.delete', [m1])
    check(denied(r), 'a User: refused', r)
    # D162 (model §6.7.5 2.202, API §6.1): a manual Device is deleted with its manual links; was (task 175, D57 item 4): refused while it had one
    links_m1 = [row[0] for row in sql('select id from topo_edges where src_id = %s or dst_id = %s' % (port_m1, port_m1))]
    before_audit, before_links = audit_ids(59), audit_ids(61)
    r = call(U['a'], 'topologydevice.delete', [sw_a, m1])
    check((not r[0]) and api.call('topologydevice.get', {'deviceids': [m1]}) != [] and sql('select id from topo_edges where id in (%s)' % ','.join(links_m1))
          and audit(61, before_links, '2') == [], 'in a batch with an associated Device: nothing is deleted, the link stays, no audit record', r)
    r = call(U['a'], 'topologydevice.delete', [m1])
    check(links_m1 and r[0] and r[1]['deviceids'] == [m1] and api.call('topologydevice.get', {'deviceids': [m1]}) == []
          and not sql('select id from topo_edges where id in (%s)' % ','.join(links_m1)), 'a manual Device with a manual link: the Device and the link are deleted (D162)', r)
    new = audit(59, before_audit, '2')
    check(len(new) == 1 and new[0]['username'] == U['a']['name'], 'the audit record of the Device: delete, the user', new[:1])
    new = audit(61, before_links, '2')
    check(len(new) == len(links_m1) and all(x['username'] == U['a']['name'] for x in new), 'and one delete record for each link', new[:2])

    print('=== topologydevice.merge (O-5), dismissduplicate, revokedismissal (O-12) ===')
    d1 = call(U['a'], 'topologydevice.create', [{'sysname': 'lab170-k', 'device_class': '2'}])[1]['deviceids'][0]
    d2 = call(U['a'], 'topologydevice.create', [{'sysname': 'lab170-r1', 'device_class': '2'}])[1]['deviceids'][0]
    d3 = call(U['a'], 'topologydevice.create', [{'sysname': 'lab170-r2', 'device_class': '2'}])[1]['deviceids'][0]
    d4 = call(U['a'], 'topologydevice.create', [{'sysname': 'lab170-n1', 'device_class': '2'}])[1]['deviceids'][0]
    for dev in (d1, d2, d3, d4):
        observe(dev, hosts[A[0]])
    for method, params in (('topologydevice.merge', {'deviceid': d1, 'removeids': [d2]}), ('topologydevice.dismissduplicate', {'deviceids': [d1, d4]}), ('topologydevice.revokedismissal', {'deviceids': [d1, d4]})):
        check(denied(call(U['u'], method, params)) and denied(call(U['ao'], method, params)), '%s: a User and an Admin without the rule are refused' % method)
        r = call(U['b'], method, params)
        check(denied(r) and NOT_FOUND in r[1], '%s: B can not see the Devices: the "no permissions or does not exist" error' % method, r)
    r = call(U['a'], 'topologydevice.merge', {'deviceid': d1, 'removeids': [core]})
    check(denied(r), 'A merges a Device into... the core: no write evidence on the core (its host is not A\'s): refused', r)
    r = call(U['a'], 'topologydevice.merge', {'deviceid': core, 'removeids': [d2]})
    check(denied(r), 'A keeps the core: refused (write evidence on the kept Device too)', r)
    r = call(U['ad'], 'topologydevice.merge', {'deviceid': d1, 'removeids': [d2]})
    check(denied(r), 'AD (read-only): refused', r)
    r = call(U['a'], 'topologydevice.dismissduplicate', {'deviceids': [d1, core]})
    check(denied(r), 'dismissduplicate: a Device of the call without write evidence refuses the call', r)
    before_audit = audit_ids(59)
    r = call(U['a'], 'topologydevice.dismissduplicate', {'deviceids': [d1, d4]})
    check(r[0] and sorted(r[1]['deviceids']) == sorted([d1, d4]), 'A: Not the same device for two Devices of its group', r)
    dis = api.call('topologydevice.get', {'deviceids': [d1], 'selectDismissed': 'extend'}, token=U['a']['token'])[0]['dismissed']
    check([x['deviceid'] for x in dis] == [d4] and dis[0]['created_by'] == U['a']['userid'], 'selectDismissed shows the pair, created_by is A', dis)
    new = audit(59, before_audit, '1')
    check(len(new) == 2 and all('topologydevice.duplicate_dismissed' in json.loads(x['details']) for x in new), 'the audit records: an update of each Device of the pair (duplicate_dismissed, old and new)', [x['details'][:120] for x in new])
    r = call(U['a'], 'topologydevice.revokedismissal', {'deviceids': [d1, d4]})
    check(r[0] and api.call('topologydevice.get', {'deviceids': [d1], 'selectDismissed': 'extend'}, token=U['a']['token'])[0]['dismissed'] == [], 'A revokes it', r)
    before_audit = audit_ids(59)
    r = call(U['a'], 'topologydevice.merge', {'deviceid': d1, 'removeids': [d2, d3]})
    check(r[0] and r[1]['deviceids'] == [d1] and api.call('topologydevice.get', {'deviceids': [d2, d3]}) == [] and len(api.call('topologydevice.get', {'deviceids': [d1]})) == 1, 'A merges a group: the kept Device stays, the removed ones are gone, the answer is the kept id', r)
    upd = audit(59, before_audit, '1')
    dele = audit(59, before_audit, '2')
    check(len(upd) == 1 and len(dele) == 2 and {x['resourcename'] for x in dele} >= {'lab170-r1', 'lab170-r2'} and all('merged into' in x['resourcename'] or True for x in dele), 'the audit: an update of the kept Device and a delete of each removed one', [upd and upd[0]['details'][:140], [x['resourcename'] for x in dele]])
    kept_details = json.loads(upd[0]['details']) if upd else {}
    check('topologydevice.merged_deviceids' in kept_details, 'the update record of the kept Device names the removed Devices', kept_details)
    r = call(U['a'], 'topologydevice.merge', {'deviceid': sw_a, 'removeids': [sw_b]})
    check(denied(r), 'A merges B\'s switch into its own: B\'s switch is not visible: the "no permissions or does not exist" error', r)

    print('=== topologydevice.acceptchassis (O-11; API 0.26 §6.1, task 178) ===')
    NO_CHANGE = 'This Device has no chassis change to accept.'
    # a Device that the user sees and that has no chassis change: the page's text, before the check of the rights on the reporter host
    for who, user, dev in (('A, the Device of its own switch', U['a'], sw_a), ('A, a manual Device (no host)', U['a'], d1), ('A, the core (read-only)', U['a'], core),
                           ('AD, the switch of A (read-only host)', U['ad'], sw_a)):
        r = call(user, 'topologydevice.acceptchassis', {'deviceid': dev})
        check((not r[0]) and NO_CHANGE in r[1], '%s, no chassis change: "%s"' % (who, NO_CHANGE), r)
    # a Device that the user can't see, and an id that does not exist: the permission error, the same for both (access spec §2.4)
    r_hidden, r_none = call(U['b'], 'topologydevice.acceptchassis', {'deviceid': sw_a}), call(U['a'], 'topologydevice.acceptchassis', {'deviceid': '999999999'})
    check(denied(r_hidden) and denied(r_none) and r_hidden[1] == r_none[1], 'B, the switch of A (not visible) and A, an id that does not exist: the same permission error', [r_hidden, r_none])
    # a Device with a chassis change (lab step: the candidate `reporter_chassis_change` written into the attrs of A's switch, put back after): as before, the rights on the reporter host decide first
    saved_attrs = sql("select attrs from topo_nodes where id = %s" % sw_a)[0][0]
    attrs = json.loads(saved_attrs)
    attrs['duplicate_candidates'] = (attrs.get('duplicate_candidates') or []) + [{'device_id': None, 'key': 'chassis', 'reason': 'reporter_chassis_change', 'value': '02:17:80:00:00:01'}]
    sqlx("update topo_nodes set attrs = '%s' where id = %s" % (json.dumps(attrs).replace("'", "''"), sw_a))
    try:
        r_a, r_ad, r_b = (call(user, 'topologydevice.acceptchassis', {'deviceid': sw_a}) for user in (U['a'], U['ad'], U['b']))
        check((not r_a[0]) and 'No permissions' not in r_a[1] and NO_CHANGE not in r_a[1], 'A, its switch with a chassis change: the rights pass, the refusal is the page\'s (the host does not report that chassis now)', r_a)
        check(denied(r_ad), 'AD, the same switch (read-only host): the permission error, as before', r_ad)
        check(denied(r_b), 'B (not visible): the permission error', r_b)
    finally:
        sqlx("update topo_nodes set attrs = '%s' where id = %s" % (saved_attrs.replace("'", "''"), sw_a))
    check(denied(call(U['u'], 'topologydevice.acceptchassis', {'deviceid': sw_a})) and denied(call(U['ao'], 'topologydevice.acceptchassis', {'deviceid': sw_a})), 'a User and an Admin without the rule: refused')

    print('=== the run lock for a real method (C-241) ===')
    count0 = sql("select count(*) from topo_nodes where type = 'device'")[0][0]
    # the lease of the run row is held by the check (what a run does while it works; a live heartbeat, so nobody takes it over)
    sqlx("update topo_run set owner = 'alive:170:holder', heartbeat = %d where id = 1" % int(time.time()))
    t = time.time()
    r = call(U['a'], 'topologydevice.create', [{'sysname': 'lab170-locked', 'device_class': '1'}])
    waited = time.time() - t
    check((not r[0]) and 'A reconciliation is in progress. Try again.' in r[1] and waited >= 4.8, 'topologydevice.create waits 5 s and fails with the message (%.1f s)' % waited, r)
    check(sql("select count(*) from topo_nodes where type = 'device'")[0][0] == count0, 'nothing is written')
    sqlx("update topo_run set owner = '', heartbeat = 0 where id = 1")

    print('=== the rows of API §7.2: a Super admin ===')
    r = call(S, 'topologydevice.create', [{'sysname': 'lab170-s', 'device_class': '3'}])
    check(r[0], 'a Super admin creates', r)
    r2 = call(S, 'topologydevice.delete', r[1]['deviceids'])
    check(r2[0], 'and deletes', r2)
finally:
    sqlx("update topo_run set owner = '', heartbeat = 0 where id = 1 and owner = 'alive:170:holder'")
    cleanup()
    sqlx("delete from topo_observations where remote_key like 'lab170:%'")
    drop_lld_rows()

left = [u['username'] for u in api.call('user.get', {'output': ['username'], 'search': {'username': PREFIX}, 'startSearch': True})]
left += [h['host'] for h in api.call('host.get', {'output': ['host'], 'search': {'host': PREFIX}, 'startSearch': True})]
left += [g['name'] for g in api.call('hostgroup.get', {'output': ['name'], 'search': {'name': PREFIX}, 'startSearch': True})]
left += [p['name'] for p in api.call('proxy.get', {'output': ['name'], 'search': {'name': PREFIX}, 'startSearch': True})]
left += [r[0] for r in sql("select id from topo_nodes where json_unquote(json_extract(attrs,'$.sysname')) like 'lab170%'")]
check(not left, 'nothing of the lab is left (users, hosts, groups, proxy, Devices)', left)
kept = sql("select count(*) from topo_decision where key_a = '%s'" % FOREIGN[0])[0][0]
sqlx("delete from topo_decision where key_a = '%s'" % FOREIGN[0])
check(kept == '1', 'a manual decision that is not the check\'s is still there after the clean-up', kept)
print('\n%s' % ('%d of %d check(s) FAILED' % (failed, checks) if failed else 'ALL OK (%d checks)' % checks))
sys.exit(1 if failed else 0)
