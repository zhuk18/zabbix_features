#!/usr/bin/env python3
"""Task 175 part 2 (D57 item 4; API spec §9): the audit record of a Device method is written in the transaction of its change, so a record that fails to be written rolls the change back.

Where: CTopologyDevice::<method> runs CTopologyDeviceWrites::<method> through CTopologyApiService::withRunLock, which closes the transaction of the API call, takes the run lock and opens a
transaction of its own (DBstart) for the action; CTopologyDeviceWrites calls CTopologyPrototype (which joins the open transaction) and then CAudit::log inside the same closure, before
withRunLock's DBend. The test hook is a MySQL trigger on `auditlog` (made here, dropped in a `finally`) that refuses the insert of a record of the resource Topology device (59) whose name
has `LAB175-HOOK` in its details (the new values of an add or an update: the name of an update record is the old one) or that is named `LAB175-DEL` with the action
delete (a delete record has no details). Then:
  create  LAB175-HOOK-C: the call fails, no Device has the name;
  update  a Device LAB175-CTRL renamed to LAB175-HOOK-U: the call fails, the name stays LAB175-CTRL;
  delete  a Device LAB175-DEL: the call fails, the Device is still there;
  control the same calls without the hook's names succeed and write their records.
Needs ZBX_TOKEN (a Super admin) and R1. Removes its Devices and the trigger in a `finally`; the audit records of the control calls stay. Exit code 1 when a check fails."""
import json, os, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
from zapi import Api   # noqa: E402

if not os.environ.get('ZBX_TOKEN'):
    print('ZBX_TOKEN is needed')
    sys.exit(2)
api = Api(os.environ['ZBX_TOKEN'])
TRIGGER = 'lab175_audit_hook'
START = int(__import__('time').time())
failed = 0


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)))
    failed += 0 if condition else 1


def sql(statement):
    p = subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', statement], capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr)
    return [line.split('\t') for line in p.stdout.strip().split('\n') if line]


def devices(name):
    return api.call('topologydevice.get', {'output': ['deviceid', 'sysname'], 'search': {'sysname': name}})


def records(name):
    """The records of this run of the check (the records of the control calls of earlier runs stay in the audit log)."""
    return sql("select action from auditlog where resourcetype = 59 and resourcename = '%s' and clock >= %d" % (name, START))


def cleanup():
    sql('DROP TRIGGER IF EXISTS %s' % TRIGGER)
    for d in devices('LAB175-'):
        api.try_call('topologydevice.delete', [d['deviceid']])


cleanup()
try:
    # the body has a `;` of its own: the statement goes through stdin with another delimiter
    p = subprocess.run(['mysql', '-uzabbix', 'zabbix'], input="""DELIMITER //
CREATE TRIGGER %s BEFORE INSERT ON auditlog FOR EACH ROW
IF NEW.resourcetype = 59 AND (NEW.details LIKE '%%LAB175-HOOK%%' OR (NEW.resourcename = 'LAB175-DEL' AND NEW.action = 2)) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'lab175 audit hook';
END IF//
DELIMITER ;
""" % TRIGGER, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr)
    row = {'device_class': '0', 'ports': [{'name': 'p1'}]}

    print('=== create ===')
    ok, answer = api.try_call('topologydevice.create', [dict(row, sysname='LAB175-HOOK-C')])
    check(not ok, 'the audit record of the new Device fails: the call fails', answer)
    check(devices('LAB175-HOOK-C') == [], 'no Device LAB175-HOOK-C: the change is rolled back')
    ok, answer = api.try_call('topologydevice.create', [dict(row, sysname='LAB175-CTRL')])
    check(ok and len(records('LAB175-CTRL')) == 1, 'control: LAB175-CTRL is created with its record', answer)
    ctrl = answer['deviceids'][0] if ok else None

    print('=== update ===')
    ok, answer = api.try_call('topologydevice.update', [{'deviceid': ctrl, 'sysname': 'LAB175-HOOK-U'}])
    check(not ok, 'the audit record of the renamed Device fails: the call fails', answer)
    check([d['sysname'] for d in devices('LAB175-CTRL')] == ['LAB175-CTRL'] and devices('LAB175-HOOK-U') == [], 'the name stays LAB175-CTRL: the change is rolled back')
    ok, answer = api.try_call('topologydevice.update', [{'deviceid': ctrl, 'sysname': 'LAB175-CTRL2'}])
    renamed = sql("select count(*) from auditlog where resourcetype = 59 and action = 1 and resourceid = %s and clock >= %d" % (ctrl, START))[0][0]
    check(ok and renamed == '1', 'control: the rename to LAB175-CTRL2 succeeds with its record (an update record is named by the old name: found by its resourceid)', [answer, renamed])

    print('=== delete ===')
    ok, answer = api.try_call('topologydevice.create', [dict(row, sysname='LAB175-DEL')])
    check(ok, 'LAB175-DEL is created (the hook refuses only its delete record)', answer)
    deleted = answer['deviceids'][0] if ok else None
    ok, answer = api.try_call('topologydevice.delete', [deleted])
    check(not ok, 'the audit record of the delete fails: the call fails', answer)
    check(len(devices('LAB175-DEL')) == 1, 'LAB175-DEL is still there: the delete is rolled back')
    ok, answer = api.try_call('topologydevice.delete', [ctrl])
    check(ok and devices('LAB175-CTRL2') == [] and ['2'] in records('LAB175-CTRL2'), 'control: the delete of LAB175-CTRL2 succeeds with its record', answer)
finally:
    cleanup()
check(sql("show triggers like 'auditlog'") == [] and devices('LAB175-') == [], 'the trigger and the Devices of the check are removed')
print('\n%s' % ('ALL OK' if not failed else '%d FAILED' % failed))
sys.exit(1 if failed else 0)
