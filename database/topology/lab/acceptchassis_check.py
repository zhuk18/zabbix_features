#!/usr/bin/env python3
"""Task 178 level 2 (API spec 0.26 §6.1; access spec §2.4): topologydevice.acceptchassis as Admin A of the lab of task 165 (access_probe/setup.py: lab143-a has read-write on tenant-a, read on core), on R1.
  1. a visible Device with no chassis change (its own switch SW16; the core switch SW12, read only): "This Device has no chassis change to accept.";
  2. a Device that A can't see, and an id that does not exist: the same permission error;
  3. a reporter with a chassis change (lab step: the candidate `reporter_chassis_change` written into the attrs of the Device of SW16, put back after): the rights decide first as before: A (read-write on
     SW16) passes them and gets the page's refusal of the change itself; on the core switch with a change, A (read only on SW12) gets the permission error.
Needs ZBX_TOKEN, R1 up, mysql as the zabbix user. The lab users and groups are removed in a `finally`. Exit code 1 when a check fails."""
import json, os, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
import evidence as EV            # noqa: E402
import setup as S                # noqa: E402
import writes as W               # noqa: E402
from zapi import Api             # noqa: E402

api = Api(os.environ['ZBX_TOKEN'])
NO_CHANGE = 'This Device has no chassis change to accept.'
failed = 0


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)[:400]), flush=True)
    failed += 0 if condition else 1


def sql(q):
    return [l.split('\t') for l in subprocess.run(['mysql', '-N', '--raw', '-uzabbix', 'zabbix', '-e', q], capture_output=True, text=True, check=True).stdout.splitlines() if l]


def device_of(host):
    return sql("select d.id from topo_nodes d join topo_nodes h on h.id = d.represented_by_node_id where h.host_ref = (select hostid from hosts where host = '%s')" % host)[0][0]


def with_change(device_id):
    attrs = json.loads(sql('select attrs from topo_nodes where id = %s' % device_id)[0][0])
    attrs['duplicate_candidates'] = (attrs.get('duplicate_candidates') or []) + [{'device_id': None, 'key': 'chassis', 'reason': 'reporter_chassis_change', 'value': '02:17:80:00:00:02'}]
    subprocess.run(['mysql', '-uzabbix', 'zabbix'], input="update topo_nodes set attrs = '%s' where id = %s" % (json.dumps(attrs).replace("'", "''"), device_id), text=True, check=True)


state = S.setup()
dump = W.snapshot()
try:
    a = state['users']['a']['token']
    call = lambda dev: api.try_call('topologydevice.acceptchassis', {'deviceid': str(dev)}, token=a)
    sw16, sw12 = device_of('SW16-09-ACC-2530-48G'), device_of('SW12-10-CORE-6000-48G')
    ev, rh, rep = EV.evidence()
    readable = set(state['hosts'][n] for n in S.A + S.CORE)
    hidden = next((d for d in ev if ev[d] and not ev[d] & readable), None)
    seen = {x['deviceid'] for x in api.call('topologydevice.get', {'output': ['deviceid']}, token=a)}
    check(sw16 in seen and sw12 in seen and hidden is not None and hidden not in seen, 'lab143-a sees SW16 (tenant-a) and SW12 (core), not Device %s (evidence only outside its groups)' % hidden, [sw16 in seen, sw12 in seen, hidden])

    print('=== 1. a visible Device with no chassis change ===')
    for name, dev in (('SW16 (read-write)', sw16), ('SW12, the core (read only)', sw12)):
        r = call(dev)
        check(not r[0] and NO_CHANGE in str(r[1]), '%s: "%s"' % (name, NO_CHANGE), r)

    print('=== 2. a Device that A can not see, an id that does not exist ===')
    r_hidden, r_none = call(hidden), call(999999999)
    check(not r_hidden[0] and not r_none[0] and 'No permissions' in str(r_hidden[1]) and str(r_hidden[1]) == str(r_none[1]), 'the same permission error for both', [r_hidden, r_none])

    print('=== 3. a reporter with a chassis change (lab step) ===')
    with_change(sw16)
    r = call(sw16)
    check(not r[0] and 'No permissions' not in str(r[1]) and NO_CHANGE not in str(r[1]), 'SW16 with a change: A passes the rights (read-write on the reporter host); the refusal is about the change itself', r)
    with_change(sw12)
    r = call(sw12)
    check(not r[0] and 'No permissions' in str(r[1]), 'SW12 with a change: A (read only on the reporter host) gets the permission error, as before', r)
finally:
    W.restore(dump)
    errors = S.teardown(state)
print('the tables are restored; lab users removed%s' % (' (errors: %s)' % errors if errors else ''))
print('\n%s' % ('ALL OK' if not failed else '%d FAILED' % failed))
sys.exit(1 if failed else 0)
