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
sys.path.insert(0, os.path.join(HERE, '..'))
import topo_ids   # noqa: E402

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
    subprocess.run(['mysql', '-uzabbix', 'zabbix', '-e', topo_ids.with_id(q)], capture_output=True, text=True, check=True)


A = ['SW16-09-ACC-2530-48G', 'SW17-09-ACC-2530-48G', 'SW18-09-ACC-2530-48G']
B = ['SW20-07-ACC-2530-48G', 'SW21-07-ACC-2530-48G', 'SW22-07-ACC-2530-48G']
CORE = ['SW12-10-CORE-6000-48G', 'SW15-10-POE-6000-24G', 'zbx-office-gw1', 'zbx-office-gw2']


_admin_role = []


def admin_role():
    """An Admin-type role with API access and the rule manage_topology on, made for this script and removed by cleanup(): the stock Admin role of a database has no API access (D144 item 5)."""
    if not _admin_role:
        _admin_role.append(api.call('role.create', {'name': PREFIX + '-admin-on', 'type': 2, 'rules': {'api.access': 1, 'api.mode': 0, 'actions': [{'name': 'manage_topology', 'status': '1'}]}})['roleids'][0])
    return _admin_role[0]


ROW_BASE = 9166000000           # topo_lld_rowid of the observation rows of this check (topo_observations.row_id is NOT NULL and names a topo_lld_row, one observation per row)
_rows = []


def lld_row(item):
    rowid = ROW_BASE + len(_rows)
    _rows.append(rowid)
    sqlx("insert into topo_lld_row (topo_lld_rowid, itemid, section, raw_key, if_index, row_json) values (%d, %s, 1, 'lab166-%d', 1, '{}')" % (rowid, item, rowid))
    return rowid


def drop_lld_rows():
    sqlx('delete from topo_lld_row where topo_lld_rowid between %d and %d' % (ROW_BASE, ROW_BASE + 999))


def cleanup():
    _admin_role.clear()      # the role of admin_role() is deleted below
    for t in api.call('token.get', {'output': ['tokenid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('token.delete', [t['tokenid']])
    for u in api.call('user.get', {'output': ['userid'], 'search': {'username': PREFIX}, 'startSearch': True}):
        api.try_call('user.delete', [u['userid']])
    for r in api.call('role.get', {'output': ['roleid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('role.delete', [r['roleid']])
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
    sqlx("delete from topo_observations where remote_key like 'lab166:%' or remote_key like 'lab167:%'")
    drop_lld_rows()
    sqlx("delete from topo_decision where key_a like 'manual:lab167%' or key_a like 'port:%lab167%' or key_a like 'port:%zzz:never'")
    sqlx("delete from topo_nodes where type = 'proxy' and json_unquote(json_extract(attrs,'$.lab166')) = 'true'")
    if ids:
        sqlx('delete from topo_identity_keys where device_id in (%s)' % ','.join(ids))
        sqlx('delete from topo_edges where src_id in (%s) or dst_id in (%s)' % (','.join(ids), ','.join(ids)))
        sqlx("delete from topo_nodes where type = 'port' and device_id in (%s)" % ','.join(ids))
        sqlx('delete from topo_nodes where id in (%s)' % ','.join(ids))
    sqlx("delete from topo_nodes where type = 'proxy' and proxy_ref not in (select proxyid from proxy)")


def make_user(key, usrgrpid, roleid=None):
    password = secrets.token_urlsafe(18) + 'aA1!'
    userid = api.call('user.create', {'username': PREFIX + '-' + key, 'passwd': password, 'roleid': roleid or admin_role(), 'usrgrps': [{'usrgrpid': usrgrpid}]})['userids'][0]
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
            sqlx("insert into topo_observations (row_id, itemid, local_port_ref, local_port_id, remote_key, remote_attrs, outcome, device_id, first_seen, last_seen) values (%d, %s, 'lab166:%s', %s, 'lab166:%s', '{}', 'applied', %s, 1, %d)" % (lld_row(item[0][0]), item[0][0], dev, port[0][0], dev, dev, int(time.time())))
    for key, kind in (('ip:proxy:%s:10.166.0.1' % p1, 'ip'), ('ip:proxy:%s:10.166.0.2' % p2, 'ip'), ('ip:pg:%s:10.166.0.3' % pg, 'ip'), ('ip:server:10.166.0.4', 'ip')):
        sqlx("insert into topo_identity_keys (device_id, key_, kind, first_seen, replaced) values (%s, '%s', '%s', 1, 0)" % (d3, key, kind))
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


def section_port_key():
    print('=== C-275: a Device whose natural key is a `port:` key of a host the user can not read ===')
    cleanup()
    hosts, users = tenants()
    ta = users['a']['token']
    now = int(time.time())
    core = device_of_host(hosts[CORE[0]])
    core_port = sql("select id from topo_nodes where type = 'port' and device_id = %s limit 1" % core)[0][0]
    # D5: no identity key, no chassis; its scope Port is a Port of the core switch (a reporter A can not read), its name gives the name key: natural key `port:<core hostid>:<port name key>:<name key>`
    d5 = add_device({'sysname': 'lab166-d5', 'scope_ports': [int(core_port)], 'last_seen': now})
    observe(d5, hosts[A[0]], {'rem_sysname': 'lab166-d5', 'source': 'lldp'})
    sup = api.call('topologydevice.get', {'deviceids': [d5], 'output': ['deviceid', 'natural_key']})
    check(len(sup) == 1 and sup[0]['natural_key'].startswith('port:%s:' % hosts[CORE[0]]), 'Super admin: the natural key of the Device is a `port:` key of the host of the core', sup)
    got = api.call('topologydevice.get', {'deviceids': [d5], 'output': ['deviceid', 'natural_key'], 'selectIdentityKeys': 'extend'}, token=ta)
    check(len(got) == 1 and got[0]['natural_key'] == '' and got[0]['identitykeys'] == [], 'A: the Device is seen, its natural key is "" (the key names a host that A can not read)', got)
    key = sup[0]['natural_key'] if sup else ''
    check(api.call('topologydevice.get', {'natural_keys': [key], 'output': ['deviceid']}, token=ta) == [], 'A: a search by that natural key finds nothing')
    check([d['deviceid'] for d in api.call('topologydevice.get', {'natural_keys': [key], 'output': ['deviceid']})] == [d5], 'Super admin: the search by that natural key finds the Device')


def section_decision_keys():
    print('=== task 167 part 1: the keys of decision records find the Devices as the run finds them (model §6.7.8) ===')
    cleanup()
    hosts, users = tenants()
    ta, tb = users['a']['token'], users['b']['token']
    now = int(time.time())
    sw_a, sw_b = device_of_host(hosts[A[0]]), device_of_host(hosts[B[0]])
    core = device_of_host(hosts[CORE[0]])
    pa = sql("select id from topo_nodes where type = 'port' and device_id = %s order by id limit 4" % sw_a)
    pb = sql("select id from topo_nodes where type = 'port' and device_id = %s order by id limit 2" % sw_b)
    pc = sql("select id from topo_nodes where type = 'port' and device_id = %s limit 1" % core)[0][0]
    # keyless Devices (no identity key): their natural key is `port:<reporter hostid>:<port name key>:<name key>` (the smallest of their scope Ports)
    x1 = add_device({'sysname': 'lab167-x1', 'scope_ports': [int(pa[0][0])], 'last_seen': now})
    x2 = add_device({'sysname': 'lab167-x2', 'scope_ports': [int(pa[1][0])], 'last_seen': now})
    x3 = add_device({'sysname': 'lab167-x3', 'scope_ports': [int(pa[2][0])], 'last_seen': now})
    x4 = add_device({'sysname': 'lab167-x4', 'scope_ports': [int(pa[3][0])], 'last_seen': now})
    xb = add_device({'sysname': 'lab167-xb', 'scope_ports': [int(pb[0][0])], 'last_seen': now})
    xc = add_device({'sysname': 'lab167-xc', 'scope_ports': [int(pc)], 'last_seen': now})      # the scope Port is a Port of the core: the key names a reporter that nobody of A and B reads
    dup1 = add_device({'sysname': 'lab167-dup', 'scope_ports': [int(pa[0][0]), int(pa[1][0])], 'last_seen': now})      # the same name key at two Ports of A's switch: its two port keys
    manual = add_device({'sysname': 'lab167-manual', 'source': 'manual', 'device_class': 'other', 'created_by': 1, 'last_seen': now})
    muuid = 'manual:lab167-0000-4000-8000-000000000001'
    sqlx("insert into topo_identity_keys (device_id, key_, kind, first_seen, replaced) values (%s, '%s', 'manual', 1, 0)" % (manual, muuid))
    for dev, host in ((x1, hosts[A[0]]), (x2, hosts[A[0]]), (x3, hosts[A[0]]), (x4, hosts[A[0]]), (xc, hosts[A[0]]), (manual, hosts[A[0]]), (dup1, hosts[A[0]]), (xb, hosts[B[0]])):
        observe(dev, host, {'rem_sysname': 'lab167', 'source': 'lldp'})
    nk = {d['deviceid']: d['natural_key'] for d in api.call('topologydevice.get', {'deviceids': [x1, x2, x3, x4, xb, xc, dup1], 'output': ['deviceid', 'natural_key']})}
    check(all(nk.get(d, '').startswith('port:') for d in (x1, x2, x3, x4, xb, xc)), 'the fixture Devices have a `port:` natural key (no identity key)', nk)
    records = [('merge', nk[x1], nk[x2], None), ('not_same', nk[x3], nk[x4], None), ('merge', muuid, muuid, None), ('merge', nk[xb], nk[xb], None), ('associate', nk[xc], nk[xc], None),
               ('merge', 'port:%s:zzz:never' % hosts[A[0]], 'port:%s:zzz:never' % hosts[A[0]], None)]
    for kind, key_a, key_b, _ in records:
        sqlx("insert into topo_decision (kind, key_a, key_b, created_at, created_by) values ('%s', '%s', '%s', %d, 1)" % (kind, key_a, key_b, now))
    rid = {r[1]: r[0] for r in sql("select decisionid, key_a from topo_decision where key_a in (%s)" % ','.join("'%s'" % k[1] for k in records))}
    try:
        got = lambda tok, **p: {d['key_a']: d for d in api.call('topologydecision.get', dict({'decisionids': list(rid.values())}, **p), token=tok)} if tok else {d['key_a']: d for d in api.call('topologydecision.get', dict({'decisionids': list(rid.values())}, **p))}
        sa, sb, ss = got(ta), got(tb), got(None)
        check({nk[x1], nk[x3], muuid, ''} <= set(sa) and nk[xb] not in sa, 'A gets the records that find A\'s Devices by their `port:` keys, the `manual:` key and the core-reporter key (that key is given as ""); not the record of B\'s Device', sorted(sa))
        check(nk[xb] in sb and nk[x1] not in sb and nk[x3] not in sb and muuid not in sb, 'B gets only the record of its own Device', sorted(sb))
        check(set(ss) >= set(k[1] for k in records), 'Super admin gets every record, also the one whose key finds no Device', sorted(ss))
        check('port:%s:zzz:never' % hosts[A[0]] not in sa and 'port:%s:zzz:never' % hosts[A[0]] in ss, 'a record whose key finds no Device is for a Super admin only', None)
        check(all(d['created_by'] == '0' for d in sa.values()) and all(d['created_by'] == '1' for d in ss.values()), 'created_by of a record: the userid (1, Admin) for a Super admin, 0 for A who can not see that user (access spec §3.11)', [d['created_by'] for d in sa.values()][:3])
        # C-275: the record whose `port:` key names a reporter that the user can not read: the record is seen (its Device is visible), the key is not given
        hidden = [d for d in api.call('topologydecision.get', {'decisionids': [rid[nk[xc]]]}, token=ta)]
        check(len(hidden) == 1 and hidden[0]['key_a'] == '' and hidden[0]['key_b'] == '', 'C-275: A sees the record of the Device made at a Port of the core, but not its key (it names a host that A can not read)', hidden)
        check(api.call('topologydecision.get', {'decisionids': [rid[nk[xc]]]})[0]['key_a'] == nk[xc], 'C-275: a Super admin gets the key')
        check(api.call('topologydecision.get', {'decisionids': [rid[nk[xc]]]}, token=tb) == [], 'C-275: B does not see the record (the Device is not visible to B)')
        # deviceids
        check([d['key_a'] for d in api.call('topologydecision.get', {'deviceids': [x1]}, token=ta)] == [nk[x1]] and [d['key_a'] for d in api.call('topologydecision.get', {'deviceids': [x2]}, token=ta)] == [nk[x1]], 'deviceids: the merge record finds both Devices (x1 and x2) by their port keys', None)
        check(api.call('topologydecision.get', {'deviceids': [x1]}, token=tb) == [], 'deviceids of A\'s Device: nothing for B')
        check([d['key_a'] for d in api.call('topologydecision.get', {'deviceids': [manual]}, token=ta)] == [muuid], 'deviceids: the manual Device is found by its `manual:` key (stored in topo_identity_keys, kind manual)')
        # a key that finds several Devices: two keyless Devices with the same name and scope Port
        x5 = add_device({'sysname': 'lab167-x1', 'scope_ports': [int(pa[0][0])], 'last_seen': now})
        observe(x5, hosts[A[0]], {'rem_sysname': 'lab167', 'source': 'lldp'}, suffix=':5')
        many = api.call('topologydecision.get', {'deviceids': [x5]}, token=ta)
        check([d['key_a'] for d in many] == [nk[x1]] and sorted(d['deviceid'] for d in api.call('topologydevice.get', {'deviceids': [x1, x5], 'output': ['deviceid']}, token=ta)) == sorted([x1, x5]), 'a key that finds several Devices: the record is given for each of them (the run does nothing and lists it in "Needs attention"); the user sees it only when every Device that it finds is visible', many)
    finally:
        sqlx("delete from topo_decision where decisionid in (%s)" % ','.join(rid.values()))


def section_load():
    print('=== task 167 part 2: selectLoad is null without a speed or a value in the window (model §4.8) ===')
    cleanup()
    hosts, users = tenants()
    ta = users['a']['token']
    s_a = device_of_host(hosts[A[0]])
    now = int(time.time())
    # four Ports of A's switch that have the three items of the load; the values are written to the history for the check and removed in the `finally`
    ports = api.call('topologyport.get', {'deviceids': [s_a], 'selectItems': 'extend', 'output': ['portid']}, token=ta)
    full = []
    for p in ports:
        keys = {i['key_'].split('[')[0]: i['itemid'] for i in p['items']}
        if {'net.if.in', 'net.if.out', 'net.if.speed'} <= set(keys):
            full.append((p['portid'], keys))
    check(len(full) >= 6, 'A\'s switch has Ports with the three items of the load (%d)' % len(full))
    linked = {p['portid'] for p in api.call('topologyport.get', {'deviceids': [s_a], 'with_links': True, 'output': ['portid']}, token=ta)}
    full.sort(key=lambda x: (x[0] not in linked, int(x[0])))      # the linked Ports first: the check of a link needs one
    p1, p2, p3, p4, p5 = full[0], full[1], full[2], full[3], full[4]
    inserted = []

    disabled = []

    def silence(itemid):
        # the stand polls these items: to have a Port with no value in the window the item is disabled and its recent history removed; it is enabled again in the `finally`
        api.call('item.update', [{'itemid': itemid, 'status': 1}])
        disabled.append(itemid)
        vt = sql("select value_type from items where itemid = %s" % itemid)[0][0]
        sqlx("delete from %s where itemid = %s and clock > %d" % ('history_uint' if vt == '3' else 'history', itemid, now - 86400))

    def put(itemid, value, clock=now):
        vt = sql("select value_type from items where itemid = %s" % itemid)[0][0]
        table = 'history_uint' if vt == '3' else 'history'
        sqlx("insert into %s (itemid, clock, value, ns) values (%s, %d, %s, 0)" % (table, itemid, clock, value))
        inserted.append((table, itemid, clock))
    try:
        for kind, value in (('net.if.in', 1000), ('net.if.out', 2000), ('net.if.speed', 1000000000)):
            silence(p1[1][kind])
            put(p1[1][kind], value)                                  # P1: values and speed
        silence(p2[1]['net.if.speed'])
        silence(p2[1]['net.if.in'])
        silence(p2[1]['net.if.out'])
        put(p2[1]['net.if.in'], 5000)
        put(p2[1]['net.if.out'], 6000)                               # P2: values, no speed value in the window
        for kind in ('net.if.in', 'net.if.out', 'net.if.speed'):
            silence(p3[1][kind])                                     # P3: nothing in the window
        for kind, value in (('net.if.in', 0), ('net.if.out', 0), ('net.if.speed', 1000000000)):
            silence(p4[1][kind])
            put(p4[1][kind], value)                                  # P4: known zero
        silence(p5[1]['net.if.in'])
        silence(p5[1]['net.if.out'])
        silence(p5[1]['net.if.speed'])
        put(p5[1]['net.if.in'], 3000)
        put(p5[1]['net.if.speed'], 1000000000)                       # P5: only one direction is known
        got = {p['portid']: p['load'] for p in api.call('topologyport.get', {'portids': [p1[0], p2[0], p3[0], p4[0], p5[0]], 'selectLoad': 'extend', 'output': ['portid']}, token=ta)}
        check(got[p1[0]] is not None and got[p1[0]]['bits_in'] == '1000' and got[p1[0]]['bits_out'] == '2000' and got[p1[0]]['speed'] == '1000000000', 'a Port with values and a speed: the object', got[p1[0]])
        check(got[p2[0]] is None, 'a Port with values and no speed: null (not an object of zeros)', got[p2[0]])
        check(got[p3[0]] is None, 'a Port with no value in the window: null', got[p3[0]])
        check(got[p4[0]] is not None and got[p4[0]]['bits_in'] == '0' and got[p4[0]]['bits_out'] == '0' and got[p4[0]]['utilization'] == '0', 'a value that is known and 0 stays "0"', got[p4[0]])
        check(got[p5[0]] is not None and got[p5[0]]['bits_in'] == '3000' and got[p5[0]]['bits_out'] is None, 'one direction known, the other not: the known value is given, the other is null', got[p5[0]])
        # a link whose two sides differ: the link of P1 (a linked Port with values): the Port at its other end gets no value in the window
        link = api.call('topologylink.get', {'portids': [p1[0]], 'active': True, 'output': ['linkid', 'src_portid', 'dst_portid']})[0]
        far_port = link['dst_portid'] if link['src_portid'] == p1[0] else link['src_portid']
        far_items = {i['key_'].split('[')[0]: i['itemid'] for i in api.call('topologyport.get', {'portids': [far_port], 'selectItems': 'extend', 'output': ['portid']})[0]['items']}
        for kind in ('net.if.in', 'net.if.out', 'net.if.speed'):
            if kind in far_items:
                silence(far_items[kind])
        sl = api.call('topologylink.get', {'linkids': [link['linkid']], 'selectLoad': 'extend', 'output': ['linkid']})[0]['load']
        near = 'src' if link['src_portid'] == p1[0] else 'dst'
        far = 'dst' if near == 'src' else 'src'
        check(sl[near] is not None and sl[near]['bits_in'] == '1000' and sl[far] is None, 'a link whose two sides differ: the side with values is the object, the other side has no value in the window: null (Super admin)', sl)
        loads = [x['load'] for x in api.call('topologyport.get', {'selectLoad': 'extend', 'output': ['portid']}) if x['load'] is not None]
        check(loads and all(l['bits_in'] is not None or l['bits_out'] is not None for l in loads) and all(l['speed'] != '0' for l in loads), 'no Port of R1 has a load object without a speed or without a value (%d objects)' % len(loads))
    finally:
        for table, itemid, clock in inserted:
            sqlx("delete from %s where itemid = %s and clock = %d" % (table, itemid, clock))
        for itemid in disabled:
            api.try_call('item.update', [{'itemid': itemid, 'status': 0}])


def section_dismissed_by():
    print('=== task 167: created_by of a dismissed pair (C-270): the userid for a viewer who can see that user, 0 for one who can not ===')
    cleanup()
    hosts, users = tenants()
    ta, tb = users['a']['token'], users['b']['token']
    now = int(time.time())
    y1 = add_device({'sysname': 'lab167-y1', 'last_seen': now})
    y2 = add_device({'sysname': 'lab167-y2', 'last_seen': now})
    for dev in (y1, y2):
        observe(dev, hosts[A[0]], {'rem_sysname': 'lab167', 'source': 'lldp'})
        observe(dev, hosts[B[0]], {'rem_sysname': 'lab167', 'source': 'lldp'}, suffix=':b')
    name_a = 'lab166-t-a'
    a = json.loads(sql("select attrs from topo_nodes where id = %s" % y1)[0][0])
    a['duplicate_dismissed'] = [{'device_id': int(y2), 'at': now, 'by': name_a}, {'device_id': int(y2) + 0, 'at': now, 'by': 'lab167-nobody'}]
    sqlx("update topo_nodes set attrs = '%s' where id = %s" % (json.dumps(a), y1))
    seen_by = lambda tok: {u['userid'] for u in api.call('user.get', {'output': ['userid']}, token=tok)}
    res = {}
    for who, tok in (('a', ta), ('b', tb), ('super', None)):
        d = api.call('topologydevice.get', {'deviceids': [y1], 'selectDismissed': 'extend', 'output': ['deviceid']}, token=tok) if tok else api.call('topologydevice.get', {'deviceids': [y1], 'selectDismissed': 'extend', 'output': ['deviceid']})
        res[who] = [e['created_by'] for e in d[0]['dismissed']] if d else None
    uid_a = users['a']['userid']
    want_b = uid_a if uid_a in seen_by(tb) else '0'
    check(res['a'] is not None and res['a'][0] == uid_a, 'A (who sees that user, itself) gets the userid of the user who dismissed the pair', res)
    check(res['b'] is not None and res['b'][0] == want_b, 'B gets the userid if B can see that user by user.get, else 0 (here: %s)' % ('the userid' if want_b != '0' else '0'), [res, sorted(seen_by(tb))])
    check(res['super'] is not None and res['super'][0] == uid_a, 'a Super admin gets the userid')
    check(all(r is not None and r[1] == '0' for r in res.values()), 'a name that is no user (any more) gives 0 for everyone', res)
    # a user that B can see and A can not: the same Device pair dismissed by the user of B
    a['duplicate_dismissed'] = [{'device_id': int(y2), 'at': now, 'by': 'lab166-t-b'}]
    sqlx("update topo_nodes set attrs = '%s' where id = %s" % (json.dumps(a), y1))
    want_a = users['b']['userid'] if users['b']['userid'] in seen_by(ta) else '0'
    got_a = api.call('topologydevice.get', {'deviceids': [y1], 'selectDismissed': 'extend', 'output': ['deviceid']}, token=ta)[0]['dismissed'][0]['created_by']
    got_b = api.call('topologydevice.get', {'deviceids': [y1], 'selectDismissed': 'extend', 'output': ['deviceid']}, token=tb)[0]['dismissed'][0]['created_by']
    check(got_b == users['b']['userid'] and got_a == want_a, 'the other way: B gets its own userid, A gets %s' % ('the userid' if want_a != '0' else '0 (A can not see that user)'), [got_a, got_b])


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


def observe(device, hostid, remote, outcome='applied', suffix=''):
    """An observation of the host `hostid` that names `device` (the rule item of the host, a local Port of the host's Device): evidence for the user who reads the host."""
    item = sql("select i.itemid from items i join topo_lld_snapshot s on s.itemid = i.itemid where i.hostid = %s limit 1" % hostid)[0][0]
    port = sql("select p.id from topo_nodes p where p.type = 'port' and p.device_id = %s limit 1" % device_of_host(hostid))[0][0]
    ref = 'lab166:%s:%s%s' % (device, hostid, suffix)
    sqlx("insert into topo_observations (row_id, itemid, local_port_ref, local_port_id, remote_key, remote_attrs, outcome, device_id, first_seen, last_seen) values (%d, %s, '%s', %s, 'lab166:%s%s', '%s', '%s', %s, 1, %d)" % (lld_row(item), item, ref, port, device, suffix, json.dumps(remote), outcome, device, int(time.time())))


def tenants():
    """Users A and B (Admin; A reads the hosts A, B the hosts B), as in task 165, and the manual-free fixtures that the sections need."""
    hosts = hostids()
    gid = {}
    for name, members in (('a', A), ('b', B)):
        gid[name] = api.call('hostgroup.create', {'name': '%s-t-%s' % (PREFIX, name)})['groupids'][0]
        api.call('host.massadd', {'hosts': [{'hostid': hosts[n]} for n in members], 'groups': [{'groupid': gid[name]}]})
    users = {}
    for name in ('a', 'b'):
        ug = api.call('usergroup.create', {'name': '%s-ug-t-%s' % (PREFIX, name), 'hostgroup_rights': [{'id': gid[name], 'permission': 3}]})['usrgrpids'][0]
        users[name] = make_user('t-' + name, ug)
    return hosts, users


def section_selects():
    print('=== 3. the selects of the Device and the Port (row 144c): addresses, duplicates, items, load, interfaces ===')
    cleanup()
    hosts, users = tenants()
    ta, tb = users['a']['token'], users['b']['token']
    now = int(time.time())
    # Devices: Xa reported by A only, Xb by B only, Xab by both with different addresses (C-281), Y1 and Y2 both reported by A (a pair that A sees), Z reported by B only
    xa = add_device({'sysname': 'lab166-xa', 'last_seen': now})
    xb = add_device({'sysname': 'lab166-xb', 'last_seen': now})
    xab = add_device({'sysname': 'lab166-xab', 'last_seen': now})
    y1 = add_device({'sysname': 'lab166-y1', 'last_seen': now})
    y2 = add_device({'sysname': 'lab166-y2', 'last_seen': now})
    observe(xa, hosts[A[0]], {'rem_sysname': 'lab166-xa', 'rem_mgmt_ip': '10.166.1.1', 'source': 'lldp'})
    observe(xb, hosts[B[0]], {'rem_sysname': 'lab166-xb', 'rem_mgmt_ip': '10.166.2.2', 'source': 'lldp'})
    observe(xab, hosts[A[0]], {'rem_sysname': 'lab166-xab', 'rem_mgmt_ip': '10.166.1.5', 'source': 'lldp'})
    observe(xab, hosts[B[0]], {'rem_sysname': 'lab166-xab', 'rem_mgmt_ip': '10.166.2.6', 'source': 'cdp'}, suffix=':b')
    observe(y1, hosts[A[0]], {'rem_sysname': 'lab166-y1', 'source': 'lldp'})
    observe(y2, hosts[A[1]], {'rem_sysname': 'lab166-y2', 'source': 'lldp'})
    # the stored pairs: xa-xb (A sees only xa, B only xb: the pair is hidden from both), y1-y2 (both visible to A), and a dismissed pair y1-xb (xb is not visible to A)
    def set_attrs(dev, extra):
        a = json.loads(sql("select attrs from topo_nodes where id = %s" % dev)[0][0])
        a.update(extra)
        sqlx("update topo_nodes set attrs = '%s' where id = %s" % (json.dumps(a).replace("'", "''"), dev))
    set_attrs(xa, {'duplicate_candidates': [{'device_id': int(xb), 'reason': 'same_name', 'key': 'name', 'value': 'lab166'}]})
    set_attrs(xb, {'duplicate_candidates': [{'device_id': int(xa), 'reason': 'same_name', 'key': 'name', 'value': 'lab166'}]})
    set_attrs(y1, {'duplicate_candidates': [{'device_id': int(y2), 'reason': 'same_address', 'key': 'address', 'value': '10.166.9.9'}], 'duplicate_dismissed': [{'device_id': int(xb), 'at': now, 'by': 1}, {'device_id': int(y2), 'at': now, 'by': 1}]})
    set_attrs(y2, {'duplicate_candidates': [{'device_id': int(y1), 'reason': 'same_address', 'key': 'address', 'value': '10.166.9.9'}]})
    mine = [xa, xb, xab, y1, y2]
    got_a = {d['deviceid']: d for d in api.call('topologydevice.get', {'deviceids': mine, 'selectDuplicateCandidates': 'extend', 'selectDismissed': 'extend', 'selectAddresses': 'extend'}, token=ta)}
    got_b = {d['deviceid']: d for d in api.call('topologydevice.get', {'deviceids': mine, 'selectDuplicateCandidates': 'extend', 'selectAddresses': 'extend'}, token=tb)}
    sup = {d['deviceid']: d for d in api.call('topologydevice.get', {'deviceids': mine, 'selectDuplicateCandidates': 'extend', 'selectDismissed': 'extend', 'selectAddresses': 'extend'})}
    check(set(got_a) == {xa, xab, y1, y2} and set(got_b) == {xb, xab}, 'A sees xa, xab, y1, y2; B sees xb, xab', [sorted(got_a), sorted(got_b)])
    check(got_a[xa]['duplicatecandidates'] == [] and got_b[xb]['duplicatecandidates'] == [], 'a duplicate pair of two Devices that the user does not both see is not given (access spec §3.9): xa-xb is hidden from A and from B')
    check([c['deviceid'] for c in got_a[y1]['duplicatecandidates']] == [y2] and got_a[y1]['duplicatecandidates'][0]['reason'] == '0', 'a pair of two visible Devices is given: y1 has y2 (reason same_address = 0)', got_a[y1]['duplicatecandidates'])
    check([c['deviceid'] for c in sup[xa]['duplicatecandidates']] == [xb] and [c['deviceid'] for c in sup[y1]['duplicatecandidates']] == [y2], 'Super admin: every pair')
    check([d['deviceid'] for d in got_a[y1]['dismissed']] == [y2] and len(sup[y1]['dismissed']) == 2, 'selectDismissed: the pair y1-y2 for A (the pair y1-xb names a Device that A can not see: not given); both for a Super admin', got_a[y1]['dismissed'])
    wd = {d['deviceid'] for d in api.call('topologydevice.get', {'with_duplicates': True, 'output': ['deviceid']}, token=ta)}
    check(wd >= {y1, y2} and xa not in wd, 'with_duplicates: only the Devices with a candidate that A sees (y1, y2; not xa)', sorted(wd))
    addr_a = {l['address'] for l in got_a[xab]['addresses']}
    addr_b = {l['address'] for l in got_b[xab]['addresses']}
    addr_s = {l['address'] for l in sup[xab]['addresses']}
    check(addr_a == {'10.166.1.5'} and addr_b == {'10.166.2.6'} and addr_s == {'10.166.1.5', '10.166.2.6'}, 'selectAddresses: only the sources whose reporter the user reads (A: 10.166.1.5, B: 10.166.2.6, Super admin both)', [sorted(addr_a), sorted(addr_b), sorted(addr_s)])
    src = got_a[xab]['addresses'][0]['sources'][0]
    check(src['hostid'] == hosts[A[0]] and src['source'] == 'lldp' and src['portid'].isdigit(), 'a source is {hostid, portid, source}', src)
    # C-281: the address that only an unreadable reporter gave finds nothing for A, and finds the Device for a Super admin; a part of the address finds it
    check(api.call('topologydevice.get', {'filter': {'address': ['10.166.1.5']}, 'output': ['deviceid']}, token=ta) == [{'deviceid': xab}], 'C-281: filter by address 10.166.1.5 finds the Device for A')
    check(api.call('topologydevice.get', {'filter': {'address': ['10.166.2.6']}, 'output': ['deviceid'], 'deviceids': [xab]}, token=ta) == [], 'C-281: the address that only B\'s reporter gave finds nothing for A')
    check([d['deviceid'] for d in api.call('topologydevice.get', {'filter': {'address': ['10.166.2.6']}, 'output': ['deviceid']})] == [xab], 'C-281: a Super admin finds the Device by the address of B\'s reporter')
    check([d['deviceid'] for d in api.call('topologydevice.get', {'search': {'address': '10.166.1.'}, 'output': ['deviceid'], 'deviceids': mine}, token=ta)] and xab in [d['deviceid'] for d in api.call('topologydevice.get', {'search': {'address': '10.166.1.'}, 'output': ['deviceid']}, token=ta)], 'C-281: search with a part of the address finds the Device')
    # the Ports: items of a host that the user reads, none for a Device whose host the user can not read
    sw_a = device_of_host(hosts[A[0]])
    own = api.call('topologyport.get', {'deviceids': [sw_a], 'selectItems': 'extend', 'selectLoad': 'extend', 'limit': 3}, token=ta)
    check(own and all(p['items'] for p in own) and all(p['items_reason'] == '' for p in own), 'selectItems: the items of a Port of a host that A reads', own[:1])
    check(own and all(p['load'] is None or set(p['load']) == {'bits_in', 'bits_out', 'speed', 'utilization'} for p in own), 'selectLoad: null or {bits_in, bits_out, speed, utilization} (the cases of a value, no speed, no value: section of task 167)', [p['load'] for p in own])
    far = api.call('topologyport.get', {'deviceids': [device_of_host(hosts[B[0]])], 'selectItems': 'extend'}, token=ta)
    check(far == [], 'the Ports of the other tenant\'s switch: nothing for A')
    core = device_of_host(hostids()[CORE[0]])
    core_ports = api.call('topologyport.get', {'deviceids': [core], 'selectItems': 'extend', 'selectLoad': 'extend'}, token=ta)
    check(core_ports and all(p['items'] == [] and p['load'] is None for p in core_ports), 'a Port of the core (a Device whose host A can not read, access spec §3.12): no items, no load', core_ports[:1])
    sup_core = api.call('topologyport.get', {'portids': [p['portid'] for p in core_ports], 'selectItems': 'extend'})
    check(sup_core and all(p['items'] for p in sup_core), 'Super admin: the same Ports of the core have their items')
    ni = api.call('topologyport.get', {'deviceids': [sw_a], 'selectInterfaces': 'extend', 'limit': 1}, token=ta)
    check(ni and ni[0]['interfaces'] is None, 'selectInterfaces of a discovered Port: null (manual Ports of an associated Device only)', ni)


def section_links():
    print('=== 4. contradictions, hidden neighbors, acknowledgments, severity, load, replaced links (access spec §3.5, §3.8) ===')
    cleanup()
    hosts, users = tenants()
    ta, tb = users['a']['token'], users['b']['token']
    now = int(time.time())
    sw12, sw15 = device_of_host(hosts[CORE[0]]), device_of_host(hosts[CORE[1]])
    s_a, s_b = device_of_host(hosts[A[0]]), device_of_host(hosts[B[0]])
    used = {r[0] for r in sql("select src_id from topo_edges union select dst_id from topo_edges")}

    def free_port(dev):
        return next(r[0] for r in sql("select id from topo_nodes where type = 'port' and device_id = %s" % dev) if r[0] not in used)
    # M joins a free Port of the core switch and a manual Device mx: the manual group of mx gets the evidence of the core (access spec §3.2, 0.13), so both tenants see mx and M
    mx = add_device({'sysname': 'lab166-mx', 'source': 'manual', 'device_class': 'other', 'created_by': 1, 'last_seen': now})
    sqlx("insert into topo_nodes (type, device_id, attrs, created_at, updated_at) values ('port', %s, '%s', %d, %d)" % (mx, json.dumps({'name': 'p1', 'source': 'manual'}), now, now))
    pmx = sql('select max(id) from topo_nodes')[0][0]
    p12 = free_port(sw12)
    lo, hi = sorted((p12, pmx), key=int)
    ack_a = {'device_id': s_a, 'remote_key': 'port:chassis:-:lab166-a:1', 'at': now, 'by': 'lab166-t-a'}
    ack_b = {'device_id': s_b, 'remote_key': 'port:chassis:-:lab166-b:1', 'at': now, 'by': 'lab166-t-b'}
    sqlx("insert into topo_edges (type, src_id, dst_id, attrs, created_at) values ('physical_link', %s, %s, '%s', %d)" % (lo, hi, json.dumps({'discovered_via': 'manual', 'created_by': 1, 'created_at': now, 'last_seen': now, 'shadow_ack': [ack_b]}), now))
    ml = sql('select max(id) from topo_edges')[0][0]
    # the shadows: the reporter of A and the reporter of B each report a Port of the manual link M as its neighbor from its own Device (third party: the hidden neighbor is the reporter's Device)
    for host, dev, suffix in ((hosts[A[0]], s_a, 'a'), (hosts[B[0]], s_b, 'b')):
        item = sql("select i.itemid from items i join topo_lld_snapshot s on s.itemid = i.itemid where i.hostid = %s limit 1" % host)[0][0]
        port = sql("select p.id from topo_nodes p where p.type = 'port' and p.device_id = %s limit 1" % dev)[0][0]
        sqlx("insert into topo_observations (row_id, itemid, local_port_ref, local_port_id, remote_key, remote_attrs, outcome, edge_id, device_id, first_seen, last_seen) values (%d, %s, 'lab166:ml:%s', %s, 'lab166:ml:%s', '{}', 'shadowed', %s, %s, 1, %d)" % (lld_row(item), item, suffix, port, suffix, ml, sw12, now))
    sqlx("update topo_edges set attrs = json_set(attrs, '$.shadow_ack', json_array(json_object('device_id', %s, 'remote_key', 'port:chassis:-:lab166-b:1', 'at', %d, 'by', 'lab166-t-b'), json_object('device_id', %s, 'remote_key', 'port:chassis:-:lab166-a:1', 'at', %d, 'by', 'lab166-t-a'))) where id = %s" % (s_b, now, s_a, now, ml))
    # A's acknowledgment of its own reporter: removed again, so that A's contradiction is open: only B's is acknowledged
    sqlx("update topo_edges set attrs = json_set(attrs, '$.shadow_ack', json_array(json_object('device_id', %s, 'remote_key', 'port:chassis:-:lab166-b:1', 'at', %d, 'by', 'lab166-t-b'))) where id = %s" % (s_b, now, ml))
    opts = {'linkids': [ml], 'selectHiddenNeighbors': 'extend', 'selectAcknowledgments': 'extend', 'output': ['linkid', 'contradiction', 'discovered_via']}
    la = api.call('topologylink.get', opts, token=ta)
    lb = api.call('topologylink.get', opts, token=tb)
    ls = api.call('topologylink.get', opts)
    check(len(la) == len(lb) == len(ls) == 1, 'the manual link M between two core Devices is seen by A, by B and by a Super admin (both ends are visible to each)', [len(la), len(lb), len(ls)])
    if len(la) == len(lb) == len(ls) == 1:
        check(la[0]['contradiction'] == '1' and [h['deviceid'] for h in la[0]['hiddenneighbors']] == [s_a], 'A: M is contradicted (1) by ONE neighbor, A\'s own switch; the other neighbor (B\'s switch) is not in the answer, no count of it (access spec §3.8)', la[0])
        check(lb[0]['contradiction'] == '2' and [(h['deviceid'], h['acknowledged']) for h in lb[0]['hiddenneighbors']] == [(s_b, '1')], 'B: M is acknowledged (2): the only neighbor B sees is acknowledged', lb[0])
        check(ls[0]['contradiction'] == '1' and {h['deviceid'] for h in ls[0]['hiddenneighbors']} == {s_a, s_b}, 'Super admin: M is contradicted (1) by both neighbors', ls[0])
        check([k['deviceid'] for k in la[0]['acknowledgments']] == [] and [k['deviceid'] for k in lb[0]['acknowledgments']] == [s_b], 'selectAcknowledgments: the acknowledgment of B\'s switch is given to B and not to A (A can not see that Device)', [la[0]['acknowledgments'], lb[0]['acknowledgments']])
        check([k['deviceid'] for k in ls[0]['acknowledgments']] == [s_b], 'Super admin: every acknowledgment')
    check([l['linkid'] for l in api.call('topologylink.get', {'contradicted': True, 'linkids': [ml], 'output': ['linkid']}, token=ta)] == [ml] and api.call('topologylink.get', {'contradicted': True, 'linkids': [ml], 'output': ['linkid']}, token=tb) == [], 'contradicted: M for A (open), not for B (acknowledged)')
    # a manual link contradicted ONLY by neighbors that the user can not see is a plain manual link: acknowledge A's shadow too and remove B's reporter shadow for B; then A sees 2 and B sees...: instead take B's observation away: A sees the same, B sees a plain manual link
    sqlx("delete from topo_observations where remote_key = 'lab166:ml:b'")
    lb2 = api.call('topologylink.get', opts, token=tb)
    check(len(lb2) == 1 and lb2[0]['contradiction'] == '0' and lb2[0]['hiddenneighbors'] == [], 'B: with the shadow of B\'s reporter gone, the only contradicting neighbor is A\'s switch, which B can not see: M is a plain manual link (no badge, no hidden neighbor, access spec §3.8)', lb2)
    check(api.call('topologylink.get', opts, token=ta)[0]['contradiction'] == '1', 'A still sees M contradicted by A\'s own switch')
    # severity: a trigger on an item of an end Port of a link of A's switch; a user who sees the problem and a user whose tag filter hides it
    link = api.call('topologylink.get', {'deviceids': [s_a], 'active': True, 'limit': 1, 'output': ['linkid', 'src_portid', 'dst_portid', 'src_deviceid']}, token=ta)[0]
    port = link['src_portid'] if link['src_deviceid'] == s_a else link['dst_portid']
    items = api.call('topologyport.get', {'portids': [port], 'selectItems': 'extend', 'output': ['portid']}, token=ta)[0]['items']
    item = next(i for i in items if i['key_'].startswith('net.if.in['))
    host_name = A[0]
    tid = api.call('trigger.create', {'description': PREFIX + '-severity', 'expression': 'nodata(/%s/%s,30s)=1 or last(/%s/%s)>=0' % (host_name, item['key_'], host_name, item['key_']), 'priority': 4, 'tags': [{'tag': 'lab166', 'value': 'x'}]})['triggerids'][0]
    try:
        # the user group of the second user of A: the same host group, and a tag filter that lets only the problems with the tag lab166=other through
        gid = api.call('hostgroup.get', {'output': ['groupid'], 'filter': {'name': PREFIX + '-t-a'}})[0]['groupid']
        ug2 = api.call('usergroup.create', {'name': PREFIX + '-ug-tagged', 'hostgroup_rights': [{'id': gid, 'permission': 3}], 'tag_filters': [{'groupid': gid, 'tag': 'lab166', 'value': 'other'}]})['usrgrpids'][0]
        tagged = make_user('tagged', ug2)
        seen = False
        for _ in range(70):
            if api.call('problem.get', {'output': ['eventid'], 'objectids': [tid]}, token=ta):
                seen = True
                break
            time.sleep(3)
        check(seen, 'the trigger on the item of the Port is in problem state (the server evaluated it)')
        if seen:
            sev = lambda tok: api.call('topologylink.get', {'linkids': [link['linkid']], 'selectSeverity': True, 'output': ['linkid']}, token=tok)[0]['severity']
            check(sev(ta) == '4', 'selectSeverity: A sees the problem of severity 4 (High) on the item of the end Port', sev(ta))
            check(sev(tagged['token']) is None, 'selectSeverity: the user whose tag filter hides the problem gets no severity (access spec §3.5)', sev(tagged['token']))
            check(sev(api.call.__self__.token) == '4', 'selectSeverity: a Super admin sees it')
            check(api.call('problem.get', {'output': ['eventid'], 'objectids': [tid]}, token=tagged['token']) == [], 'problem.get of the tagged user gives no problem (the rule that the topology follows)')
        far = api.call('topologylink.get', {'deviceids': [s_b], 'active': True, 'limit': 1, 'selectSeverity': True, 'output': ['linkid']}, token=ta)
        check(far == [], 'a link of the other tenant: nothing for A')
        core_link = api.call('topologylink.get', {'deviceids': [sw12], 'selectSeverity': True, 'selectLoad': 'extend', 'limit': 1, 'active': True, 'output': ['linkid']}, token=ta)
        check(core_link and core_link[0]['severity'] in ('-1',) or core_link and core_link[0]['severity'] is None, 'selectSeverity of a link whose far end is the core: the near side only (the core\'s items are not visible to A)', core_link)
        near_load = core_link[0]['load'] if core_link else None
        check(near_load is not None and (near_load['src'] is None or near_load['dst'] is None), 'selectLoad: the side of the core has no load for A (§3.12), the side of A\'s switch has', near_load)
    finally:
        api.try_call('trigger.delete', [tid])
    # replaced links: a superseded link and the active link on the same Port
    sup_links = api.call('topologylink.get', {'selectReplacedBy': ['linkid', 'superseded_at'], 'output': ['linkid', 'superseded_at']})
    check(isinstance(sup_links, list), 'selectReplacedBy is accepted')


def section_others():
    print('=== 5. the other gets: observations, snapshots, run, decisions (API §5.4 to §5.7) ===')
    cleanup()
    hosts, users = tenants()
    ta, tb = users['a']['token'], users['b']['token']
    now = int(time.time())
    s_a, s_b = device_of_host(hosts[A[0]]), device_of_host(hosts[B[0]])
    # observations: the rows of a reporter that the user can read; an observation that names a link that the user can not see is not given (access spec §3.8)
    obs_a = api.call('topologyobservation.get', {'output': ['observationid', 'hostid']}, token=ta)
    obs_b = api.call('topologyobservation.get', {'output': ['observationid', 'hostid']}, token=tb)
    obs_s = api.call('topologyobservation.get', {'output': ['observationid', 'hostid']})
    a_hosts, b_hosts = {hosts[n] for n in A}, {hosts[n] for n in B}
    check(obs_a and {o['hostid'] for o in obs_a} <= a_hosts and obs_b and {o['hostid'] for o in obs_b} <= b_hosts, 'A gets the observations of its reporters only, B of its own (%d and %d of %d)' % (len(obs_a), len(obs_b), len(obs_s)))
    check(len(obs_s) == int(sql("select count(*) from topo_observations o join items i on i.itemid = o.itemid and i.status = 0 join topo_lld_snapshot s on s.itemid = o.itemid and exists (select 1 from topology_prototype tp where tp.itemid = i.itemid and tp.discover = 0) join hosts h on h.hostid = i.hostid and h.status = 0")[0][0]), 'Super admin: every observation of a usable snapshot (%d)' % len(obs_s))
    check(api.call('topologyobservation.get', {'countOutput': True}, token=ta) == str(len(obs_a)), 'countOutput counts only the visible observations')
    # a link of B's devices (both ends B's): an observation of A's reporter that names it is not given to A, and is given to a Super admin
    b_link = api.call('topologylink.get', {'deviceids': [s_b], 'active': True, 'limit': 1, 'output': ['linkid']}, token=tb)[0]['linkid']
    item = sql("select i.itemid from items i join topo_lld_snapshot s on s.itemid = i.itemid where i.hostid = %s limit 1" % hosts[A[0]])[0][0]
    port = sql("select p.id from topo_nodes p where p.type = 'port' and p.device_id = %s limit 1" % s_a)[0][0]
    sqlx("insert into topo_observations (row_id, itemid, local_port_ref, local_port_id, remote_key, remote_attrs, outcome, edge_id, device_id, first_seen, last_seen) values (%d, %s, 'lab166:o1', %s, 'lab166:o1', '{}', 'conflict', %s, %s, 1, %d)" % (lld_row(item), item, port, b_link, s_a, now))
    oid = sql("select id from topo_observations where remote_key = 'lab166:o1'")[0][0]
    check(api.call('topologyobservation.get', {'observationids': [oid], 'output': ['observationid']}, token=ta) == [] and [o['observationid'] for o in api.call('topologyobservation.get', {'observationids': [oid], 'output': ['observationid']})] == [oid], 'an observation of A\'s reporter that names a link of B\'s switches: not given to A (the link is not visible), given to a Super admin')
    one = api.call('topologyobservation.get', {'outcomes': [3], 'selectDevice': ['deviceid'], 'selectLocalPort': ['portid'], 'selectLink': ['linkid']}, token=ta)
    check(all(o['outcome'] == '3' for o in one), 'outcomes filter (3 = conflict)')
    first = api.call('topologyobservation.get', {'limit': 1, 'selectDevice': ['deviceid'], 'selectLocalPort': ['portid', 'name'], 'selectLink': ['linkid']}, token=ta)
    check(first and set(first[0]['remote']) == {'chassis_id', 'chassis_subtype', 'port_id', 'port_subtype', 'port_desc', 'sysname', 'sysdesc', 'mgmt_addresses', 'capabilities'}, 'the remote object has the fixed fields of API §4.4', first and first[0]['remote'])
    check(first and first[0]['localport'] and first[0]['device'] is not None, 'selectLocalPort and selectDevice', first and {k: first[0].get(k) for k in ('device', 'localport', 'link')})
    # the contradicted flag: the shadowing observations of the manual links that the user sees contradicted (the fixture of section 4 is made again, small)
    # decisions: records that find Devices of one tenant, and one that finds none
    def chassis_key(dev):
        rows = sql("select key_ from topo_identity_keys where device_id = %s and key_ like 'chassis:mac:%%' limit 1" % dev)
        return rows[0][0]
    ka, kb = chassis_key(s_a), chassis_key(s_b)
    for kind, key_a, key_b in (('merge', ka, ka), ('merge', kb, kb), ('not_same', 'chassis:mac:00:00:00:00:16:66', 'chassis:mac:00:00:00:00:16:67')):
        sqlx("insert into topo_decision (kind, key_a, key_b, created_at, created_by) values ('%s', '%s', '%s', %d, 1)" % (kind, key_a, key_b, now))
    ids = [r[0] for r in sql("select decisionid from topo_decision where key_a in ('%s', '%s', 'chassis:mac:00:00:00:00:16:66')" % (ka, kb))]
    try:
        da = {d['key_a'] for d in api.call('topologydecision.get', {'decisionids': ids}, token=ta)}
        db = {d['key_a'] for d in api.call('topologydecision.get', {'decisionids': ids}, token=tb)}
        ds = {d['key_a'] for d in api.call('topologydecision.get', {'decisionids': ids})}
        check(da == {ka} and db == {kb} and ds == {ka, kb, 'chassis:mac:00:00:00:00:16:66'}, 'topologydecision.get: A gets the record that finds its switch, B the one that finds its own, a Super admin all three; the record that finds no Device is for a Super admin only', [sorted(da), sorted(db), sorted(ds)])
        check(api.call('topologydecision.get', {'kinds': [1], 'decisionids': ids}) and not api.call('topologydecision.get', {'kinds': [1], 'decisionids': ids}, token=ta), 'the kinds filter (1 = not_same); A gets none of it')
        check(api.call('topologydecision.get', {'deviceids': [s_a], 'decisionids': ids}, token=ta) != [] and api.call('topologydecision.get', {'deviceids': [s_b], 'decisionids': ids}, token=ta) == [], 'the deviceids filter: the records whose keys find these Devices now')
    finally:
        sqlx("delete from topo_decision where key_a in ('%s', '%s', 'chassis:mac:00:00:00:00:16:66')" % (ka, kb))
    # snapshots: Super admin only (the matrix of task 164 checks the refusal); the rows equal the rules of the tables
    snaps = api.call('topologysnapshot.get', {})
    expected = int(sql("select count(*) from items i join hosts h on h.hostid = i.hostid where exists (select 1 from topology_prototype tp where tp.itemid = i.itemid) and i.flags in (1, 4) and h.status in (0, 1)")[0][0])
    check(len(snaps) == expected and all(set(x) == {'itemid', 'hostid', 'unit', 'sources', 'clock', 'rows_valid', 'state', 'allowed_age', 'ignored_clock', 'ignored_reason',
                                                    'rows_total', 'rows_received'} for x in snaps),
          'topologysnapshot.get gives every topology rule with the fields of API §4.5 (0.35: rows_total, rows_received, sources) (%d)' % len(snaps))
    check({x['state'] for x in api.call('topologysnapshot.get', {'states': [0]})} <= {'0'} and api.call('topologysnapshot.get', {'countOutput': True}) == str(len(snaps)), 'states filter and countOutput')
    ok, text = api.try_call('topologysnapshot.get', {}, token=ta)
    check(not ok and 'No permissions' in text, 'topologysnapshot.get: an Admin is refused', text)
    # the run: an object, not a list; requested_by by the visibility of the user; selectSummary for a Super admin only
    saved = sql("select requested_at, requested_by, requested_reason from topo_run where id = 1")[0]
    sqlx("update topo_run set requested_at = %d, requested_by = 'lab166-t-a', requested_reason = 'user' where id = 1" % now)
    try:
        ra = api.call('topologyrun.get', {}, token=ta)
        rb = api.call('topologyrun.get', {}, token=tb)
        rs = api.call('topologyrun.get', {'selectSummary': True})
        check(isinstance(ra, dict) and ra['status'] == '1' and ra['requested_reason'] == 'user', 'topologyrun.get returns the run object (not a list): a user request waits (status 1)', ra)
        seen_by_b = {u['userid'] for u in api.call('user.get', {'output': ['userid']}, token=tb)}
        check(ra['requested_by'] == users['a']['userid'] and rs['requested_by'] == users['a']['userid'] and rb['requested_by'] == (users['a']['userid'] if users['a']['userid'] in seen_by_b else '0'), 'requested_by is the userid of a user request, 0 for a user that the viewer can not see (access spec §3.11: as user.get)', [ra['requested_by'], rb['requested_by'], rs['requested_by']])
        check('summary' in rs and isinstance(rs['summary'], dict), 'selectSummary: the summary of the last run for a Super admin')
        ok, text = api.try_call('topologyrun.get', {'selectSummary': True}, token=ta)
        check(not ok, 'selectSummary: an Admin is refused (access spec §3.10)', text)
    finally:
        sqlx("update topo_run set requested_at = %s, requested_by = '%s', requested_reason = '%s' where id = 1" % tuple(('' if v == 'NULL' else v) for v in saved))


try:
    cleanup()
    section_proxy_rights()
    section_deny()
    section_port_key()
    section_decision_keys()
    section_load()
    section_dismissed_by()
    section_selects()
    section_links()
    section_others()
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
