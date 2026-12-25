#!/usr/bin/env python3
"""Task 242 part 4 (D164; API spec §9; FR-C V-20): the C run writes the audit record "Topology run" of the runs that D164 names, and no other.

  1. a run that a user requested: one record, with the fields of API §9;
  2. a `timer` run that changes nothing: no record;
  3. a `data` run that creates a Device (a Device is deleted first, the run makes it again): one record;
  4. a run with a failed reporter (a database trigger of the check refuses the write of a node): one record, not "done";
  5. with "Log system actions" off (D180): a `data` run that creates a Device writes no record, a user run still writes one;
  6. a run whose resolve stage fails (a trigger refuses the insert of a link) ends with `error`, the counts of that stage are 0, the record says "failed" (D180);
  7. with the audit log switched off: a user run writes no record.

Needs ZBX_TOKEN, R1 up and the server with StartTopologyManagers=1. It puts R1 back (a last user run), the trigger and the setting are removed also when a check fails. Exit code 1 when a check fails."""
import atexit, json, os, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from labsim import db, model, runner, zbx   # noqa: E402

RUN_RESOURCE = 62       # CAudit::RESOURCE_TOPOLOGY_RUN
FIELDS = ['id', 'name', 'status', 'requested_by', 'requested_reason', 'started_at', 'finished_at', 'devices_created', 'links_created', 'links_superseded',
          'links_revived', 'duplicate_candidates_new']
TRIGGER = 'topology_audit_check'
failed = 0


def check(ok, text, detail=None):
    global failed
    print(('  ok: ' if ok else '  FAIL: ') + text + ('' if ok else ' ' + json.dumps(detail, default=str)[:600]), flush=True)
    failed += 0 if ok else 1


lab = model.load_lab(None).settings
api = zbx.Api(lab['zabbix']['url'])
conn = db.connect(lab)


def sql(statement, params=()):
    cursor = conn.cursor()
    cursor.execute(statement, params)
    rows = cursor.fetchall() if cursor.with_rows else []
    cursor.close()
    conn.commit()
    return rows


def records(run_id):
    return sql('select userid, username, action, ip, resourceid, details from auditlog where resourcetype = %s and resourcename = %s', (RUN_RESOURCE, run_id))


def run_row():
    return sql('select run_id, status, started_at, finished_at, started_reason, summary, started_by from topo_run where id = 1')[0]


def server_run(reason):
    """A run that the server itself would request (`timer`, `data`): the request is written as the server writes it, and the run is waited for."""
    wait_idle()
    before = run_row()[0]
    sql('update topo_run set requested_at = %s, requested_reason = %s, requested_by = %s where id = 1', (int(time.time()), reason, ''))
    for _ in range(600):
        row = run_row()
        if row[0] != before and row[1] != 'running' and row[4] == reason:
            time.sleep(1)       # the record is written after the final status of the run
            return row
        time.sleep(1)
    raise model.LabError('the %s run did not finish' % reason)


def wait_idle():
    for _ in range(600):
        if not sql("select 1 from topo_run where id = 1 and (owner <> '' or requested_at <> 0)"):
            return
        time.sleep(1)
    raise model.LabError('a topology run stays active')


def user_run():
    result = runner.run_ingest(lab)
    time.sleep(1)
    return result


def remove_trigger():
    sql('drop trigger if exists ' + TRIGGER)


atexit.register(remove_trigger)

# 1. a user's run
result = user_run()
found = records(result['run_id'])
check(len(found) == 1, 'a user run writes one record', found)
if found:
    userid, username, action, ip, resourceid, details = found[0]
    details = json.loads(details)
    values = {key.split('.', 1)[1]: value[1] for key, value in details.items()}
    check((userid, username, action, ip, resourceid) == (None, 'Zabbix server', 0, '', 1), 'it is an "add" of Zabbix server', found[0][:5])
    check(list(details) == ['topologyrun.' + f for f in FIELDS] and all(v[0] == 'add' for v in details.values()), 'the fields of API §9 in the format of the PHP record', details)
    check(values.get('name') == result['run_id'] and values.get('status') == 'done' and values.get('requested_reason') == 'user' and values.get('requested_by') == run_row()[6]
          and values.get('started_at') == str(result['started_at']) and values.get('finished_at') == str(result['finished_at']), 'their values are those of the run', [values, result])

# 2. a timer run that changes nothing
row = server_run('timer')
summary = json.loads(row[5])
check(row[1] == 'done' and not summary.get('attention') and not any(summary.get(k) for k in ('devices_created', 'links_created', 'links_superseded', 'links_revived')),
      'a timer run of the unchanged stand is done and changes nothing', [row[1], summary])
check(records(row[0]) == [], 'a timer run that changes nothing writes no record', records(row[0]))

# 3. a data run that creates a Device: one that only the neighbor rows of others name is deleted, the run makes it again


def delete_a_device():
    device = sql("""select d.id from topo_nodes d where d.type = 'device' and d.represented_by_node_id is null and d.host_ref is null
        and not exists (select 1 from topo_edges e join topo_nodes p on p.id in (e.src_id, e.dst_id) where p.device_id = d.id and e.type <> 'physical_link')
        and exists (select 1 from topo_edges e join topo_nodes p on p.id in (e.src_id, e.dst_id) where p.device_id = d.id)
        and not exists (select 1 from topo_edges e join topo_nodes p on p.id in (e.src_id, e.dst_id) join topo_edges o on p.id in (o.src_id, o.dst_id)
            or o.src_id in (select q.id from topo_nodes q where q.device_id = p.device_id) or o.dst_id in (select q.id from topo_nodes q where q.device_id = p.device_id)
            where p.device_id = d.id and json_extract(o.attrs, '$.superseded_at') is not null)
        and not exists (select 1 from topo_edges s join topo_edges t on t.id = json_value(s.attrs, '$.superseded_by') join topo_nodes p on p.id in (t.src_id, t.dst_id)
            where p.device_id = d.id) order by d.id desc limit 1""")      # not the far end of a link that replaced one: the run makes it with a new id and the cause would name no link
    if not device:
        raise model.LabError('the stand has no discovered Device that can be deleted')
    wait_idle()
    api.call('topologydevice.delete', [str(device[0][0])])


delete_a_device()
row = server_run('data')
summary = json.loads(row[5])
check(summary.get('devices_created', 0) > 0, 'the data run creates a Device', {k: summary.get(k) for k in ('devices_created', 'ports_created', 'links_created')})
found = records(row[0])
check(len(found) == 1 and json.loads(found[0][5])['topologyrun.requested_reason'][1] == 'data'
      and json.loads(found[0][5])['topologyrun.requested_by'][1] == 'Zabbix server'
      and json.loads(found[0][5])['topologyrun.devices_created'][1] == str(summary['devices_created']), 'a data run that creates a Device writes one record', found)

# 4. a run with a failed reporter: the run that would make a deleted Device again cannot write it
remove_trigger()
delete_a_device()
sql("create trigger %s before insert on topo_nodes for each row signal sqlstate '45000' set message_text = 'audit check'" % TRIGGER)
row = server_run('timer')
remove_trigger()
summary = json.loads(row[5])
check((summary.get('reporters_failed') or {}).get('count', 0) > 0, 'the run has a failed reporter', [row[1], summary.get('reporters_failed')])
found = records(row[0])
check(len(found) == 1 and json.loads(found[0][5])['topologyrun.status'][1] in ('done with warnings', 'failed'), 'a run with a failed reporter writes one record', [row[1], found])

# 5. "Log system actions" off
saved = api.call('settings.get', {'output': ['auditlog_mode']})['auditlog_mode']
try:
    api.call('settings.update', {'auditlog_mode': '0'})
    delete_a_device()
    row = server_run('data')
    check(json.loads(row[5]).get('devices_created', 0) > 0 and records(row[0]) == [], 'with "Log system actions" off a data run that creates a Device writes no record',
          [row[1], records(row[0])])
    result = user_run()
    check(len(records(result['run_id'])) == 1, 'and a user run still writes one', records(result['run_id']))
finally:
    api.call('settings.update', {'auditlog_mode': saved})

# 6. the resolve stage fails
delete_a_device()
sql("create trigger %s before insert on topo_edges for each row signal sqlstate '45000' set message_text = 'audit check'" % TRIGGER)
row = server_run('data')
remove_trigger()
summary = json.loads(row[5])
check(row[1] == 'error', 'a run whose resolve stage fails ends with error', row[:2])
check(not any(summary.get(k) for k in ('links_created', 'links_superseded', 'links_revived')) and not any((summary.get('observations') or {}).values()),
      'the counts of the stage that was rolled back are 0', {k: summary.get(k) for k in ('devices_created', 'links_created', 'observations')})
found = records(row[0])
check(len(found) == 1 and json.loads(found[0][5])['topologyrun.status'][1] == 'failed', 'and it is recorded as failed', found)

# 7. the audit log switched off
saved = api.call('settings.get', {'output': ['auditlog_enabled']})['auditlog_enabled']
try:
    api.call('settings.update', {'auditlog_enabled': '0'})
    result = user_run()
    check(records(result['run_id']) == [], 'with the audit log switched off a user run writes no record', records(result['run_id']))
finally:
    api.call('settings.update', {'auditlog_enabled': saved})

user_run()
print('%s: %d failure(s)' % ('OK' if not failed else 'FAILED', failed))
sys.exit(1 if failed else 0)
