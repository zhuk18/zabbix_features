#!/usr/bin/env python3
"""Junction "Convert to device" (FR-C O-20, FR-0 1.48, D161), the API method `topologydevice.convertjunction` and the page's controller `topology.junction.convert`.
Checked: all or nothing (a Junction that is not the one shown, a Device more or less, an unknown anchor Port, an empty name: nothing is made); the rights (a User type, an Admin without write evidence
on the Devices of the anchor Ports: refused, nothing made); the result (a manual Device of class switch, one Port and one manual link for each anchor Port and for each Device without one (D179), `Keep manual` on each anchor link for every Device of
the segment at once, before the next run hides any of them); the Junction is gone; one audit record for each object made; the same through the controller of the page; after the next run no new link is
contradicted by a Device of the Junction and the acknowledgments are still there; a second call with the same Junction is refused. Then the undo (D162): one `topologydevice.delete` takes the Device and its manual links, and after a run the Junction is back. Needs ZBX_TOKEN (Super admin) and a Junction on the stand (a reporter
Port with two or more Devices behind it, no manual link on it). Users, a role, a group and tokens with the prefix lab056j and the new Device (its links first) are removed in a `finally`.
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
PREFIX = 'lab056j'
NAME = 'lab056j switch'


def check(condition, text, detail=None):
    global failed, checks
    checks += 1
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)[:600]))
    failed += 0 if condition else 1


def sql(text):
    out = subprocess.run(['mysql', '-uzabbix', 'zabbix', '-N', '-e', text], capture_output=True, text=True).stdout
    return [line.split('\t') for line in out.splitlines()]


def devices():
    return api.call('topologydevice.get', {'output': ['deviceid', 'name', 'source']})


def mine():
    return [d for d in devices() if d['name'] == NAME]


def cleanup_device():
    for d in mine():
        links = api.call('topologylink.get', {'output': ['linkid'], 'deviceids': [d['deviceid']]})
        if links:
            api.try_call('topologylink.delete', [l['linkid'] for l in links])
        api.try_call('topologydevice.delete', [d['deviceid']])


def cleanup():
    sql('drop trigger if exists %s_fail' % PREFIX)
    cleanup_device()
    for t in api.call('token.get', {'output': ['tokenid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('token.delete', [t['tokenid']])
    for u in api.call('user.get', {'output': ['userid'], 'search': {'username': PREFIX}, 'startSearch': True}):
        api.try_call('user.delete', [u['userid']])
    for g in api.call('usergroup.get', {'output': ['usrgrpid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('usergroup.delete', [g['usrgrpid']])
    for r in api.call('role.get', {'output': ['roleid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('role.delete', [r['roleid']])


def junction_of(session):
    ids = [d['deviceid'] for d in devices()]
    for one in ids:
        view = session.json('topology.devices.get', **{'include[]': one})
        if view.get('junctions'):
            return view['junctions'][0]
    return None


def parts_of(j):
    if len(j.get('parts', [])) > 1:
        return [{'portid': str(p['port_id']), 'deviceids': [str(i) for i in p['device_ids']]} for p in j['parts']]
    return [{'portid': str(j['port_id']), 'deviceids': [str(d['id']) for d in j['devices']]}]


def unacknowledged(view, linkids):
    # the contradictions that the page would draw as a ghost line: a hidden neighbor that no acknowledgment of the link names
    bad = []
    for c in view.get('contradictions', []):
        if str(c.get('edge_id')) in set(linkids):
            acked = {str(a['device_id']) for a in c.get('acks', [])}
            bad += [s for s in c.get('shadows', []) if str(s.get('hidden_device_id')) not in acked]
    return bad


def run_and_wait():
    asked = int(time.time())
    api.call('topologyrun.request', [])
    for _ in range(60):
        time.sleep(3)
        status = sql("select status, started_at from topo_run where id = 1")[0]
        if status[0] == 'done' and int(status[1]) >= asked:      # a run that started after the request
            return


def made():
    return len(mine())


cleanup()
try:
    super_role = api.call('role.get', {'output': ['roleid'], 'filter': {'type': 3}})[0]['roleid']
    admin_role = api.call('role.create', {'name': PREFIX + '-admin', 'type': 2, 'rules': {'api.access': 1, 'api.mode': 0, 'actions': [{'name': 'manage_topology', 'status': '1'}]}})['roleids'][0]
    user_role = api.call('role.create', {'name': PREFIX + '-user', 'type': 1, 'rules': {'api.access': 1, 'api.mode': 0}})['roleids'][0]
    group = api.call('usergroup.create', {'name': PREFIX + '-g'})['usrgrpids'][0]      # no host group: no write evidence on any Device of a host
    admins = api.call('usergroup.get', {'output': ['usrgrpid'], 'filter': {'name': 'Zabbix administrators'}})[0]['usrgrpid']
    pw = password()
    users = {}
    for key, role, grp in (('super', super_role, admins), ('admin', admin_role, group), ('user', user_role, group)):
        uid = api.call('user.create', {'username': PREFIX + '-' + key, 'passwd': pw, 'roleid': role, 'usrgrps': [{'usrgrpid': grp}]})['userids'][0]
        tid = api.call('token.create', {'name': PREFIX + '-t-' + key, 'userid': uid})['tokenids'][0]
        users[key] = Api(api.call('token.generate', [tid])[0]['token'])
    S = Session(PREFIX + '-super', pw)
    audit_before = int(sql("select count(*) from auditlog where resourcetype in (59,60,61)")[0][0])

    j = junction_of(S)
    check(j is not None, 'the stand has a Junction')
    parts = parts_of(j)
    segment = sorted({i for p in parts for i in p['deviceids']})
    anchors = [p['portid'] for p in parts]

    def silent_of(parts):
        # the Devices of the segment that have no anchor Port: each gets a link of its own (D179)
        reporters = {sql("select device_id from topo_nodes where id = %s" % p['portid'])[0][0] for p in parts}
        return sorted({i for p in parts for i in p['deviceids']} - reporters, key=int)

    silent = silent_of(parts)
    n = len(parts) + len(silent)
    check(len(silent) >= 2, 'the Junction of the stand has two or more Devices without an anchor Port', silent)

    print('=== refused: nothing is made ===')
    ok, m = api.try_call('topologydevice.convertjunction', {'sysname': NAME, 'parts': [dict(parts[0], deviceids=parts[0]['deviceids'][:-1])] + parts[1:]})
    check(not ok and 'changed' in m and made() == 0, 'a Device less than shown: refused, nothing made', m)
    ok, m = api.try_call('topologydevice.convertjunction', {'sysname': NAME, 'parts': [dict(parts[0], deviceids=parts[0]['deviceids'] + [parts[0]['portid']])] + parts[1:]})
    check(not ok and made() == 0, 'a Device more than shown: refused, nothing made', m)
    ok, m = api.try_call('topologydevice.convertjunction', {'sysname': NAME, 'parts': parts[:-1]} if len(parts) > 1 else {'sysname': NAME, 'parts': [{'portid': '999999999', 'deviceids': ['1']}]})
    check(not ok and made() == 0, 'one anchor Port less (or an unknown one): refused, nothing made', m)
    ok, m = api.try_call('topologydevice.convertjunction', {'sysname': '  ', 'parts': parts})
    check(not ok and made() == 0, 'an empty name: refused', m)
    ok, m = api.try_call('topologydevice.convertjunction', {'sysname': NAME, 'parts': parts}, token=users['user'].token)
    check(not ok and made() == 0, 'a User type gets nothing', m)
    ok, m = api.try_call('topologydevice.convertjunction', {'sysname': NAME, 'parts': parts}, token=users['admin'].token)
    check(not ok and made() == 0 and 'permissions' in m.lower(), 'an Admin without write evidence on the Devices of the anchor Ports: refused as a whole, nothing made', m)

    print('=== an error in the middle of the transaction: nothing stays ===')
    def state():
        return sql("select (select count(*) from topo_nodes), (select count(*) from topo_edges), (select count(*) from auditlog where resourcetype in (59,60,61))")[0]
    before = state()
    # the last write of the action: the acknowledgments of "Keep manual"; the Device, its Ports and the links are written before it
    # through stdin with a delimiter of its own (the body has semicolons), and an error stops the check: without the trigger it would prove nothing
    subprocess.run(['mysql', '-uzabbix', 'zabbix'], text=True, check=True, input="delimiter //\ncreate trigger %s_fail before update on topo_edges for each row "
                   "begin if json_contains_path(new.attrs, 'one', '$.shadow_ack') then signal sqlstate '45000' set message_text = 'forced by the check'; end if; end//\n" % PREFIX)
    try:
        ok, m = api.try_call('topologydevice.convertjunction', {'sysname': NAME, 'parts': parts})
    finally:
        sql('drop trigger if exists %s_fail' % PREFIX)
    check(not ok, 'the call fails', m)
    check(made() == 0 and state() == before, 'no Device, Port, link or audit record stays', [before, state(), made()])

    print('=== convert (the API) ===')
    r = api.call('topologydevice.convertjunction', {'sysname': NAME, 'parts': parts})
    check(len(r['deviceids']) == 1 and len(r['portids']) == n and len(r['linkids']) == n, 'one Device, a Port and a link for each anchor Port and each Device without one', r)
    new = mine()
    check(len(new) == 1 and str(new[0]['source']) in ('manual', '1'), 'a manual Device', new)
    dev = api.call('topologydevice.get', {'output': 'extend', 'deviceids': r['deviceids']})
    check(dev and str(dev[0].get('device_class')) in ('2', 'switch'), 'class switch', dev)
    ports = api.call('topologyport.get', {'output': 'extend', 'deviceids': r['deviceids']})
    check(len(ports) == n, 'one Port for each link', ports)
    ids = ','.join(r['linkids'])
    rows = sql("select id, json_unquote(json_extract(attrs,'$.discovered_via')) from topo_edges where id in (%s) order by id" % ids)
    check(len(rows) == n and all(x[1] == 'manual' for x in rows), 'the links are manual', rows)
    anchor_links, silent_links = r['linkids'][:len(parts)], r['linkids'][len(parts):]
    ends = [sql("select type, src_id, dst_id from topo_edges where id = %s" % link)[0] for link in silent_links]
    check(ends == [['device_link', str(port), device] for port, device in zip(r['portids'][len(parts):], silent)], 'from a Port of the new Device to each Device without an anchor Port', ends)
    want = {}
    for p, link in zip(parts, anchor_links):
        reporter = sql("select device_id from topo_nodes where id = %s" % p['portid'])[0][0]
        want[link] = sorted(set(segment) - {reporter})
    got = {link: sorted(x[0] for x in sql("select jt.d from topo_edges e, json_table(e.attrs, '$.shadow_ack[*]' columns (d bigint path '$.device_id')) jt where e.id = %s" % link)) for link in anchor_links}
    check(got == want, 'Keep manual on each link for every Device of the segment, at once', {'got': got, 'want': want})
    view = S.json('topology.devices.get', **{'include[]': j['device_id']})
    check(not any(str(x['port_id']) in set(anchors) for x in view.get('junctions', [])), 'the Junction is gone', view.get('junctions'))
    check(not unacknowledged(view, r['linkids']), 'no new link is contradicted by a Device of the Junction right after the action', unacknowledged(view, r['linkids']))
    after = int(sql("select count(*) from auditlog where resourcetype in (59,60,61)")[0][0])
    check(after - audit_before >= 3, 'audit records were written for the objects made (%d new records of the resources 59, 60, 61)' % (after - audit_before), after - audit_before)
    last = sql("select resourcetype, resourceid, action from auditlog where resourcetype in (59,60,61) order by clock desc, auditid desc limit %d" % (2 + n * 2))
    check({x[0] for x in last} >= {'59', '60', '61'}, 'one record of each kind: Device, Port, link', last)
    link_audit = sql("select action, details from auditlog where resourcetype = 61 and resourceid in (%s) order by clock, auditid" % ids)
    adds = [x for x in link_audit if x[0] == '0']
    check({x[0] for x in sql("select resourceid from auditlog where resourcetype = 61 and action = 0 and resourceid in (%s)" % ids)} == set(map(str, r['linkids'])), 'an add record names each link')
    check(adds and all(('topologylink.type' in x[1] or 'dst_deviceid' in x[1]) and 'superseded_linkids' in x[1] or 'dst_deviceid' in x[1] for x in adds), 'the audit object of the links is the one of topologylink.create (type, dst_deviceid)', link_audit[:1])
    check(any(x[0] == '1' and 'acks' in x[1] for x in link_audit), 'and the acknowledgments are one record of update', link_audit[-1:])
    ok, m = api.try_call('topologydevice.convertjunction', {'sysname': NAME, 'parts': parts})
    check(not ok and 'changed' in m and made() == 1, 'the same Junction again: refused (it is gone), nothing more made', m)

    print('=== the next run ===')
    run_and_wait()
    view = S.json('topology.devices.get', **{'include[]': j['device_id']})
    check(not unacknowledged(view, r['linkids']), 'after the next run no new link is contradicted by a Device of the Junction', unacknowledged(view, r['linkids']))
    still = sql("select count(*) from topo_edges where id in (%s) and json_length(attrs,'$.shadow_ack') > 0" % ids)[0][0]
    check(int(still) == len(parts), 'the acknowledgments are still there', still)
    drawn = api.call('topologylink.get', {'output': 'extend', 'deviceids': r['deviceids']})
    check(set(silent) <= {str(l.get('dst_deviceid')) for l in drawn}, 'after the run the Devices without an anchor Port are still linked', drawn)
    view = S.json('topology.devices.get', **{'include[]': j['device_id']})
    check(not any(str(x['port_id']) in set(anchors) for x in view.get('junctions', [])), 'the Junction is still gone after the run', view.get('junctions'))

    print('=== undo: one topologydevice.delete (D162), then a run ===')
    ok, m = api.try_call('topologydevice.delete', r['deviceids'], token=users['admin'].token)
    check(not ok and made() == 1 and len(sql("select id from topo_edges where id in (%s)" % ids)) == n, 'without write evidence on the ends of the links: refused, nothing deleted', m)
    answer = S.post('topology.devices.delete', {'id': r['deviceids'][0], 'preview': 1})
    check(answer.get('manual_links') == n and made() == 1, 'the confirmation of the page: the number of manual links, nothing deleted', answer)
    last_audit = int(sql("select count(*) from auditlog where resourcetype = 61 and action = 2")[0][0])
    device_audit = int(sql("select count(*) from auditlog where resourcetype = 59 and action = 2")[0][0])
    api.call('topologydevice.delete', r['deviceids'])
    check(made() == 0 and not sql("select id from topo_edges where id in (%s)" % ids), 'the Device and its manual links (with their acknowledgments) are gone', sql("select id from topo_edges where id in (%s)" % ids))
    check(int(sql("select count(*) from auditlog where resourcetype = 61 and action = 2")[0][0]) - last_audit == n
          and int(sql("select count(*) from auditlog where resourcetype = 59 and action = 2")[0][0]) - device_audit == 1, 'one delete record for each link and one for the Device')
    run_and_wait()

    print('=== a discovered Device with a manual link stays refused, also with the other end in the same call (D162) ===')
    a, b = (api.call('topologydevice.create', [{'sysname': NAME, 'device_class': '2', 'ports': [{'name': 'p1'}]}])['deviceids'][0] for _ in range(2))
    pa, pb = (sql("select id from topo_nodes where type = 'port' and device_id = %s" % d)[0][0] for d in (a, b))
    link = api.call('topologylink.create', [{'src_portid': pa, 'dst_portid': pb}])['linkids'][0]
    sql("update topo_nodes set attrs = json_set(attrs, '$.source', 'lldp') where id = %s" % a)      # stands for a discovered Device without a host
    ok, m = api.try_call('topologydevice.delete', [a])
    check(not ok and 'manual link' in m, 'alone: refused', m)
    ok, m = api.try_call('topologydevice.delete', [b, a])
    check(not ok and 'manual link' in m and len(sql("select id from topo_nodes where id in (%s,%s)" % (a, b))) == 2 and sql("select id from topo_edges where id = %s" % link),
          'after the manual end in one call: refused, both Devices and the link stay', m)
    sql("update topo_nodes set attrs = json_set(attrs, '$.source', 'manual') where id = %s" % a)
    ok, m = api.try_call('topologydevice.delete', [b, a])
    check(ok and made() == 0 and not sql("select id from topo_edges where id = %s" % link), 'two manual Devices linked to each other: one call deletes both and the link', m)

    print('=== the page: the controller calls the same method ===')
    j = junction_of(S)
    check(j is not None, 'the Junction is back after the Device is deleted and a run')
    parts = parts_of(j)
    answer = S.post('topology.junction.convert', {'name': NAME, 'parts': [{'port_id': p['portid'], 'device_ids': p['deviceids']} for p in parts]})
    check(answer.get('success') is True and answer.get('device_id') and len(answer.get('links', [])) == len(parts) + len(silent_of(parts)), 'the controller converts', answer)
    answer = S.post('topology.junction.convert', {'name': NAME, 'parts': [{'port_id': parts[0]['portid'], 'device_ids': parts[0]['deviceids'][:-1]}] + [{'port_id': p['portid'], 'device_ids': p['deviceids']} for p in parts[1:]]})
    check('error' in answer and made() == 1, 'the controller shows the refusal', answer)
finally:
    cleanup()
print('%d checks, %d failed' % (checks, failed))
sys.exit(1 if failed else 0)
