#!/usr/bin/env python3
"""Task 166 (API stage 3, part 2; API spec 0.18 §4, §5, §7.1; access spec 0.19 §1, §3), on R1, by API token. The lab of task 165 (api_stage3_check.py) extended; each section makes its own objects and removes them.
  1. proxy rights (D51 item 4): `proxyid` of a Device and the keys that name a proxy or a proxy group are given when the user can read that proxy or proxy group (proxy.get, proxygroup.get), else 0 and hidden;
  2. deny (D51 item 5): the tree fills `permission` from `rights` with no inheritance from a parent group at read time (CUser.php:1892 to 1966); `hostgroup.propagate` writes the rights of the subgroups
     (CHostGroup.php:1181, :1242). Three cases: deny on the parent group only, on the host's own group only, and deny written to the subgroup by "Include subgroups";
  (the sections of the other parts follow in this file.)
Needs ZBX_TOKEN (a Super admin), R1, mysql as `zabbix`. Everything it makes (host groups, user groups, users, tokens, proxies, Devices, keys, rows of observations) is removed in a `finally`. Tokens and passwords
stay in memory. Exit code 1 when a check fails."""
import json, os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
from zapi import *   # noqa: E402

if not os.environ.get('ZBX_TOKEN'):
    print('ZBX_TOKEN is needed')
    sys.exit(2)
api = Api(os.environ['ZBX_TOKEN'])
failed = checks = 0
PREFIX = 'lab166'


def check(condition, text, detail=None):
    global failed, checks
    checks += 1
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)[:400]))
    failed += 0 if condition else 1


def sql(q):
    out = subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', q], capture_output=True, text=True, check=True).stdout
    return [line.split('\t') for line in out.splitlines() if line]


def sqlx(q):
    subprocess.run(['mysql', '-uzabbix', 'zabbix', '-e', q], capture_output=True, text=True, check=True)


A = ['SW16-09-ACC-2530-48G', 'SW17-09-ACC-2530-48G', 'SW18-09-ACC-2530-48G']
B = ['SW20-07-ACC-2530-48G', 'SW21-07-ACC-2530-48G', 'SW22-07-ACC-2530-48G']
CORE = ['SW12-10-CORE-6000-48G', 'SW15-10-POE-6000-24G', 'zbx-office-gw1', 'zbx-office-gw2']


def cleanup():
    for t in api.call('token.get', {'output': ['tokenid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('token.delete', [t['tokenid']])
    for u in api.call('user.get', {'output': ['userid'], 'search': {'username': PREFIX}, 'startSearch': True}):
        api.try_call('user.delete', [u['userid']])
    for g in api.call('usergroup.get', {'output': ['usrgrpid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('usergroup.delete', [g['usrgrpid']])
    # child groups first
    for g in sorted(api.call('hostgroup.get', {'output': ['groupid', 'name'], 'search': {'name': PREFIX}, 'startSearch': True}), key=lambda g: -len(g['name'])):
        api.try_call('hostgroup.delete', [g['groupid']])
    for p in api.call('proxy.get', {'output': ['proxyid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('proxy.delete', [p['proxyid']])
    for g in api.call('proxygroup.get', {'output': ['proxy_groupid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('proxygroup.delete', [g['proxy_groupid']])
    ids = [r[0] for r in sql("select id from topo_nodes where json_unquote(json_extract(attrs,'$.lab166')) = 'true'")]
    sqlx("delete from topo_observations where remote_key like 'lab166:%'")
    sqlx("delete from topo_nodes where type = 'proxy' and json_unquote(json_extract(attrs,'$.lab166')) = 'true'")
    if ids:
        sqlx('delete from topo_identity_keys where device_id in (%s)' % ','.join(ids))
        sqlx('delete from topo_edges where src_id in (%s) or dst_id in (%s)' % (','.join(ids), ','.join(ids)))
        sqlx("delete from topo_nodes where type = 'port' and device_id in (%s)" % ','.join(ids))
        sqlx('delete from topo_nodes where id in (%s)' % ','.join(ids))
    sqlx("delete from topo_nodes where type = 'proxy' and proxy_ref not in (select proxyid from proxy)")


def make_user(key, usrgrpid, roleid='2'):
    password = secrets.token_urlsafe(18) + 'aA1!'
    userid = api.call('user.create', {'username': PREFIX + '-' + key, 'passwd': password, 'roleid': roleid, 'usrgrps': [{'usrgrpid': usrgrpid}]})['userids'][0]
    tokenid = api.call('token.create', {'name': PREFIX + '-token-' + key, 'userid': userid})['tokenids'][0]
    token = api.call('token.generate', [tid := tokenid])[0]['token']
    return {'key': key, 'userid': userid, 'token': token}


def hostids():
    return {h['host']: h['hostid'] for h in api.call('host.get', {'output': ['hostid', 'host']})}


def device_of_host(hostid):
    rows = sql("select d.id from topo_nodes d join topo_nodes h on h.id = d.represented_by_node_id where h.type = 'host' and h.host_ref = %s" % hostid)
    return rows[0][0] if rows else None


def add_device(attrs, represented_node=None, matched_by=None):
    attrs = dict(attrs, lab166=True)
    now = int(time.time())
    rep = ("%s, '%s', %d" % (represented_node, matched_by, now)) if represented_node else 'NULL, NULL, NULL'
    sqlx("insert into topo_nodes (type, attrs, created_at, updated_at, represented_by_node_id, represented_by_matched_by, represented_by_at) values ('device', '%s', %d, %d, %s)" % (json.dumps(attrs), now, now, rep))
    return sql('select max(id) from topo_nodes')[0][0]


def section_proxy_rights():
    print('=== 1. proxy rights (D51 item 4) ===')
    hosts = hostids()
    p1 = api.call('proxy.create', {'name': PREFIX + '-proxy-1', 'operating_mode': 0})['proxyids'][0]
    p2 = api.call('proxy.create', {'name': PREFIX + '-proxy-2', 'operating_mode': 0})['proxyids'][0]
    pg = api.call('proxygroup.create', {'name': PREFIX + '-pgroup'})['proxy_groupids'][0]
    gid = api.call('hostgroup.create', {'name': PREFIX + '-pr-a'})['groupids'][0]
    api.call('host.massadd', {'hosts': [{'hostid': hosts[A[0]]}], 'groups': [{'groupid': gid}]})
    # the user group of an Admin who reads the host of A and the proxy p1 and the proxy group (allow mode: only the listed); and one who reads no proxy (allow mode, empty list)
    ug_reads = api.call('usergroup.create', {'name': PREFIX + '-ug-pr-reads', 'hostgroup_rights': [{'id': gid, 'permission': 3}], 'proxy_mode': 1, 'proxy_group_mode': 1, 'proxies': [{'proxyid': p1}], 'proxy_groups': [{'proxy_groupid': pg}]})['usrgrpids'][0]
    ug_none = api.call('usergroup.create', {'name': PREFIX + '-ug-pr-none', 'hostgroup_rights': [{'id': gid, 'permission': 3}], 'proxy_mode': 1, 'proxy_group_mode': 1})['usrgrpids'][0]
    reads = make_user('pr-reads', ug_reads)
    none = make_user('pr-none', ug_none)
    # a Device that a proxy represents (the node of the proxy, model §10.1), one that the proxy p2 represents, and a Device whose identity keys name the proxies and the proxy group; all are reported by the host of A
    node1 = None
    for pid in (p1, p2):
        sqlx("insert into topo_nodes (type, proxy_ref, attrs, created_at, updated_at) values ('proxy', %s, '%s', 0, 0)" % (pid, json.dumps({'lab166': True})))
    n1 = sql("select id from topo_nodes where type = 'proxy' and proxy_ref = %s" % p1)[0][0]
    n2 = sql("select id from topo_nodes where type = 'proxy' and proxy_ref = %s" % p2)[0][0]
    d1 = add_device({'sysname': 'lab166-by-proxy-1', 'mac': '02:16:66:00:00:01', 'chassis_id': '02:16:66:00:00:01', 'last_seen': int(time.time())}, n1, 'manual')
    d2 = add_device({'sysname': 'lab166-by-proxy-2', 'mac': '02:16:66:00:00:02', 'chassis_id': '02:16:66:00:00:02', 'last_seen': int(time.time())}, n2, 'manual')
    d3 = add_device({'sysname': 'lab166-keys', 'last_seen': int(time.time())})
    for dev in (d1, d2, d3):
        # evidence for the user: an observation of the host of A that names the Device (rule item of A's host, a local Port of A's Device)
        item = sql("select i.itemid from items i join topo_lld_snapshot s on s.itemid = i.itemid where i.hostid = %s limit 1" % hosts[A[0]])
        port = sql("select p.id from topo_nodes p where p.type = 'port' and p.device_id = %s limit 1" % device_of_host(hosts[A[0]]))
        if item and port:
            sqlx("insert into topo_observations (itemid, local_port_ref, local_port_id, remote_key, remote_attrs, outcome, device_id, first_seen, last_seen) values (%s, 'lab166:%s', %s, 'lab166:%s', '{}', 'applied', %s, 1, %d)" % (item[0][0], dev, port[0][0], dev, dev, int(time.time())))
    for key, kind in (('ip:proxy:%s:10.166.0.1' % p1, 'ip'), ('ip:proxy:%s:10.166.0.2' % p2, 'ip'), ('ip:pg:%s:10.166.0.3' % pg, 'ip'), ('ip:server:10.166.0.4', 'ip')):
        sqlx("insert into topo_identity_keys (device_id, `key`, kind, first_seen, replaced) values (%s, '%s', '%s', 1, 0)" % (d3, key, kind))
    for who, user, sees_p1, sees_pg in (('reads p1 and the group', reads, True, True), ('reads no proxy', none, False, False)):
        got = {d['deviceid']: d for d in api.call('topologydevice.get', {'deviceids': [d1, d2, d3], 'selectIdentityKeys': 'extend'}, token=user['token'])}
        check(set(got) == {d1, d2, d3}, '%s: the three Devices are seen (the host of A reports them)' % who, sorted(got))
        check(got[d1]['proxyid'] == (p1 if sees_p1 else '0'), '%s: proxyid of the Device that proxy 1 represents is %s' % (who, 'given' if sees_p1 else '0'), got[d1]['proxyid'])
        check(got[d2]['proxyid'] == '0', '%s: proxyid of the Device that proxy 2 represents is 0 (proxy 2 is read by nobody of them)' % who, got[d2]['proxyid'])
        keys = {k['key'] for k in got[d3]['identitykeys']}
        check(('ip:proxy:%s:10.166.0.1' % p1 in keys) == sees_p1, '%s: the key that names proxy 1 is %s' % (who, 'given' if sees_p1 else 'hidden'), sorted(keys))
        check('ip:proxy:%s:10.166.0.2' % p2 not in keys, '%s: the key that names proxy 2 is hidden' % who)
        check(('ip:pg:%s:10.166.0.3' % pg in keys) == sees_pg, '%s: the key that names the proxy group is %s' % (who, 'given' if sees_pg else 'hidden'), sorted(keys))
        check('ip:server:10.166.0.4' in keys, '%s: the key of the segment `server` is given' % who)
    sup = {d['deviceid']: d for d in api.call('topologydevice.get', {'deviceids': [d1, d2, d3], 'selectIdentityKeys': 'extend'})}
    check(sup[d1]['proxyid'] == p1 and sup[d2]['proxyid'] == p2 and len(sup[d3]['identitykeys']) == 4, 'Super admin: every proxyid and every key', {k: v['proxyid'] for k, v in sup.items()})
    ok = api.call('proxy.get', {'output': ['proxyid'], 'proxyids': [p1, p2]}, token=reads['token'])
    check({p['proxyid'] for p in ok} == {p1}, 'proxy.get as the user who reads proxy 1 gives proxy 1 only (the rule that the topology follows)', ok)


def section_deny():
    print('=== 2. deny: the rule of the tree (CUser.php:1892 to 1966; no inheritance at read time) ===')
    hosts = hostids()
    parent = api.call('hostgroup.create', {'name': PREFIX + '-p'})['groupids'][0]
    child = api.call('hostgroup.create', {'name': PREFIX + '-p/c'})['groupids'][0]
    own = api.call('hostgroup.create', {'name': PREFIX + '-own'})['groupids'][0]
    a_group = api.call('hostgroup.create', {'name': PREFIX + '-deny-a'})['groupids'][0]
    api.call('host.massadd', {'hosts': [{'hostid': hosts[n]} for n in A], 'groups': [{'groupid': a_group}]})
    api.call('host.massadd', {'hosts': [{'hostid': hosts[A[0]]}], 'groups': [{'groupid': child}]})      # the host of A is in the child group
    dev0 = device_of_host(hosts[A[0]])

    def user_with(key, rights):
        ug = api.call('usergroup.create', {'name': '%s-ug-%s' % (PREFIX, key), 'hostgroup_rights': rights})['usrgrpids'][0]
        return make_user(key, ug), ug

    cases = []
    # (c) deny on the parent and "Include subgroups": hostgroup.propagate writes the deny to the child (it also removes the child right of every user group that has no right on the parent: so it comes first)
    uc, ugc = user_with('deny-propagated', [{'id': a_group, 'permission': 2}, {'id': parent, 'permission': 0}])
    api.call('hostgroup.propagate', {'groups': [{'groupid': parent}], 'permissions': True})
    rows = sql("select r.id from rights r where r.groupid = %s and r.permission = 0" % ugc)
    check({r[0] for r in rows} == {parent, child}, '"Include subgroups" (hostgroup.propagate) writes the deny to the subgroup: rights rows of the user group %s' % sorted(r[0] for r in rows))
    # (a) deny only on the parent group of the host's group: no row of rights for the child, so no deny at read time
    ua, uga = user_with('deny-parent', [{'id': a_group, 'permission': 2}, {'id': parent, 'permission': 0}])
    rows_a = sql("select r.id from rights r where r.groupid = %s and r.permission = 0" % uga)
    check({r[0] for r in rows_a} == {parent}, 'deny on the parent group only: the rights rows of the user group are %s (none for the child)' % sorted(r[0] for r in rows_a))
    # (b) deny only on the host's own group (the child)
    ub, ugb = user_with('deny-own', [{'id': a_group, 'permission': 2}, {'id': child, 'permission': 0}])
    for key, user, denied in (('deny only on the parent group', ua, False), ('deny only on the host\'s own group', ub, True), ('deny written to the subgroup by "Include subgroups"', uc, True)):
        readable = {h['hostid'] for h in api.call('host.get', {'output': ['hostid']}, token=user['token'])}
        check((hosts[A[0]] not in readable) == denied, '%s: host.get %s the host (the rule of the tree)' % (key, 'does not give' if denied else 'gives'), sorted(readable))
        got = {d['deviceid'] for d in api.call('topologydevice.get', {'output': ['deviceid']}, token=user['token'])}
        check((dev0 not in got) == denied, '%s: the Device that the host represents is %s' % (key, 'hidden (deny wins)' if denied else 'seen'), dev0 in got)
        other = device_of_host(hosts[A[1]])
        check(other in got, '%s: the Device of another host of A is seen' % key)
    return


try:
    cleanup()
    section_proxy_rights()
    section_deny()
finally:
    cleanup()

left = [u['username'] for u in api.call('user.get', {'output': ['username'], 'search': {'username': PREFIX}, 'startSearch': True})]
left += [g['name'] for g in api.call('hostgroup.get', {'output': ['name'], 'search': {'name': PREFIX}, 'startSearch': True})]
left += [g['name'] for g in api.call('usergroup.get', {'output': ['name'], 'search': {'name': PREFIX}, 'startSearch': True})]
left += [p['name'] for p in api.call('proxy.get', {'output': ['name'], 'search': {'name': PREFIX}, 'startSearch': True})]
left += [r[0] for r in sql("select id from topo_nodes where json_unquote(json_extract(attrs,'$.lab166')) = 'true'")]
check(not left, 'nothing of the lab is left (users, groups, proxies, Devices, keys, observations)', left)
print('\n%s' % ('%d of %d check(s) FAILED' % (failed, checks) if failed else 'ALL OK (%d checks)' % checks))
sys.exit(1 if failed else 0)
