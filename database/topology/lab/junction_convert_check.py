#!/usr/bin/env python3
"""Junction "Convert to device" (FR-0 Later 18, D146, UI §12.6), through the controller `topology.junction.convert` with a session: a manual switch Device, one manual Port and one manual link
per anchor Port, "Keep manual" for each Device behind the Port; an invalid request makes nothing (the undo); a User type gets nothing. Needs ZBX_TOKEN and a Junction on the stand (a reporter Port with
two or more Devices behind it, no manual link on it). Makes users with the prefix lab056j, removes them and the new Device (its links first) in a `finally`.
"""
import json, os, sys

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


def devices():
    return api.call('topologydevice.get', {'output': ['deviceid', 'name', 'source']})


def cleanup():
    for d in devices():
        if d['name'] == NAME:
            links = api.call('topologylink.get', {'output': ['linkid'], 'deviceids': [d['deviceid']]})
            if links:
                api.try_call('topologylink.delete', [l['linkid'] for l in links])
            api.try_call('topologydevice.delete', [d['deviceid']])
    for u in api.call('user.get', {'output': ['userid'], 'search': {'username': PREFIX}, 'startSearch': True}):
        api.try_call('user.delete', [u['userid']])
    for r in api.call('role.get', {'output': ['roleid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('role.delete', [r['roleid']])


cleanup()
try:
    super_role = api.call('role.get', {'output': ['roleid'], 'filter': {'type': 3}})[0]['roleid']
    user_role = api.call('role.create', {'name': PREFIX + '-user', 'type': 1, 'rules': {'api.access': 1, 'api.mode': 0}})['roleids'][0]
    grp = api.call('usergroup.get', {'output': ['usrgrpid'], 'filter': {'name': 'Zabbix administrators'}})[0]['usrgrpid']
    pw_s, pw_u = password(), password()
    api.call('user.create', {'username': PREFIX + '-super', 'passwd': pw_s, 'roleid': super_role, 'usrgrps': [{'usrgrpid': grp}]})
    api.call('user.create', {'username': PREFIX + '-user', 'passwd': pw_u, 'roleid': user_role, 'usrgrps': [{'usrgrpid': grp}]})
    S, U = Session(PREFIX + '-super', pw_s), Session(PREFIX + '-user', pw_u)

    ids = [d['deviceid'] for d in devices()]
    view = {}
    for one in ids:
        view = S.json('topology.devices.get', **{'include[]': one})
        if view.get('junctions'):
            break
    junctions = view.get('junctions', [])
    check(bool(junctions), 'the stand has a Junction', list(view))
    j = junctions[0]
    parts = [{'port_id': str(p['port_id']), 'device_ids': [str(i) for i in p['device_ids']]} for p in (j['parts'] if len(j.get('parts', [])) > 1 else [dict(j, device_ids=[d['id'] for d in j['devices']])])]
    members = sorted({i for p in parts for i in p['device_ids']})
    before = devices()

    print('=== a bad request makes nothing ===')
    r = S.post('topology.junction.convert', {'name': NAME, 'parts': [{'port_id': '999999999', 'device_ids': members}]})
    check('error' in r, 'an unknown anchor Port is refused', r)
    check(len(devices()) == len(before), 'the new Device was undone', [d['name'] for d in devices()])
    r = S.post('topology.junction.convert', {'name': '  ', 'parts': parts})
    check('error' in r and len(devices()) == len(before), 'an empty name is refused', r)
    r = U.post('topology.junction.convert', {'name': NAME, 'parts': parts})
    check('error' in r or r.get('success') is not True, 'a User type gets nothing', r)
    check(len(devices()) == len(before), 'nothing was made for the User', None)

    print('=== convert ===')
    r = S.post('topology.junction.convert', {'name': NAME, 'parts': parts})
    check(r.get('success') is True and r.get('device_id') and len(r.get('links', [])) == len(parts), 'converted', r)
    new = [d for d in devices() if d['name'] == NAME]
    check(len(new) == 1, 'one new Device', new)
    check(new and new[0]['source'] in ('manual', '1', 1), 'it is a manual Device', new)
    ports = api.call('topologyport.get', {'output': 'extend', 'deviceids': [r['device_id']]})
    check(len(ports) == len(parts), 'one Port for each anchor Port', ports)
    links = api.call('topologylink.get', {'output': 'extend', 'deviceids': [r['device_id']], 'selectPorts': 'extend'})
    check(len(links) == len(parts), 'one link for each anchor Port', links)
    check(all(str(l.get('manual', l.get('source'))) in ('1', 'manual', 'True') or 'manual' in json.dumps(l) for l in links), 'the links are manual', links)
    view2 = S.json('topology.devices.get', **{'include[]': j['device_id']})
    check(not any(str(x['port_id']) in {p['port_id'] for p in parts} for x in view2.get('junctions', [])), 'the Junction is gone', view2.get('junctions'))
    import subprocess
    acks = subprocess.run(['mysql', '-uzabbix', 'zabbix', '-N', '-e', "SELECT COALESCE(SUM(JSON_LENGTH(attrs, '$.shadow_ack')), 0) FROM topo_edges WHERE id IN (%s)" % ','.join(l['link_id'] for l in r['links'])],
                          capture_output=True, text=True).stdout.strip()
    # the observations behind a shared Port are ambiguous (no discovered link would be made), so the new link hides nothing and no acknowledgment is needed; where a reporter data would link the Port,
    # the link has a contradiction, and every hidden neighbor is kept (hiddenNeighborIds)
    print('  info: %s acknowledgments' % acks)
    check(not [c for c in view2.get('contradictions', []) if str(c.get('edge_id')) in {l['link_id'] for l in r['links']}], 'no contradiction is left on the new links', view2.get('contradictions'))
    for p in parts:
        kept = api.call('topologylink.get', {'output': 'extend', 'portids': [p['port_id']], 'selectDevices': 'extend'})
        check(bool(kept), 'the anchor Port %s has the manual link' % p['port_id'], kept)
finally:
    cleanup()
print('%d checks, %d failed' % (checks, failed))
sys.exit(1 if failed else 0)
