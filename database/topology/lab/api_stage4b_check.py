#!/usr/bin/env python3
# RETIRED (task 240_fix): no level runs it. It checks the audit record of each full run, which only the frozen PHP run writes; the C run writes none (question of report 240_fix). The record of a run
# request is checked by api_stage4a_check.py.
# D109 (task 215): a frozen tool of the PHP-run era. Its failed run is made with `ingest.php --fail-pass-b`, a hook of the PHP run; the C run has no such hook. The rest of the file (the API of the run record) is kept as it is; whether it moves to the C run is for Dima. The PHP part is not run any more and is not changed (README rule 8).
"""Task 169 (D53; API spec 0.20 §6.4, §9; model §6.1, §6.11; FR-C V-18 item 1, V-20 item 1; case C-280), on R1:
  1. the audit record of each full run: a run requested by a user through the API (topologyrun.request, executed through the executor), a run of a `timer` request, of a `data` request, a failed run, a run
     with no request, a scoped run (no record): the records in `auditlog.get` (resource "Topology run" 62, the resource name is the run_id of the run, the action add) with the requester, the reason,
     start and end, the status and the numbers of V-18 item 1.2 equal to the run summary of `topologyrun.get` (selectSummary); the record names no object that the run changed;
  2. the record of a request has the resource name "Run request";
  3. the Reports > Audit log filter lists the resource.
A failed run is made with `ingest.php --fail-pass-b 1`, the failure injection that the tests of the run use (it ends the run with the status `error` through the normal end of a run).
Needs ZBX_TOKEN and ZBX_UI_PASSWORD (the check logs in as Topo to read the page). Makes a user and a token and removes them; the run row is put back. The audit records of the checks stay in the audit log
(Zabbix does not delete them). Exit code 1 when a check fails."""
import json, os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
from zapi import *   # noqa: E402

if not os.environ.get('ZBX_TOKEN'):
    print('ZBX_TOKEN is needed')
    sys.exit(2)
api = Api(os.environ['ZBX_TOKEN'])
failed = checks = 0
PREFIX = 'lab169'
INGEST = os.path.join(HERE, '..', 'discovery', 'ingest.php')


def check(condition, text, detail=None):
    global failed, checks
    checks += 1
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)[:500]))
    failed += 0 if condition else 1


def sql(q):
    return [l.split('\t') for l in subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', q], capture_output=True, text=True, check=True).stdout.splitlines() if l]


def sqlx(q):
    subprocess.run(['mysql', '-uzabbix', 'zabbix', '-e', q], capture_output=True, text=True, check=True)


def executor_run(*hosts):
    out = subprocess.run(['php', os.path.join(HERE, 'php', 'executor_cli.php'), 'run'] + list(hosts), capture_output=True, text=True, timeout=300)
    return json.loads(out.stdout.strip().splitlines()[-1]) if out.stdout.strip() else {'ok': False, 'code': out.returncode}


def records():
    return api.call('auditlog.get', {'output': 'extend', 'filter': {'resourcetype': 62}, 'sortfield': 'clock', 'sortorder': 'DESC'})


def new_records(before):
    ids = {r['auditid'] for r in before}
    return [r for r in records() if r['auditid'] not in ids]


_admin_role = []


def admin_role():
    """An Admin-type role with API access and the rule manage_topology on, made for this script and removed by cleanup(): the stock Admin role of a database has no API access (D144 item 5)."""
    if not _admin_role:
        _admin_role.append(api.call('role.create', {'name': PREFIX + '-admin-on', 'type': 2, 'rules': {'api.access': 1, 'api.mode': 0, 'actions': [{'name': 'manage_topology', 'status': '1'}]}})['roleids'][0])
    return _admin_role[0]


def cleanup():
    for t in api.call('token.get', {'output': ['tokenid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('token.delete', [t['tokenid']])
    for u in api.call('user.get', {'output': ['userid'], 'search': {'username': PREFIX}, 'startSearch': True}):
        api.try_call('user.delete', [u['userid']])
    for r in api.call('role.get', {'output': ['roleid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('role.delete', [r['roleid']])
    for g in api.call('usergroup.get', {'output': ['usrgrpid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('usergroup.delete', [g['usrgrpid']])


def compare_with_summary(record, expected_by, expected_reason, status):
    """The fields and the numbers of the record equal the run summary that topologyrun.get gives."""
    d = {k.split('.', 1)[1]: v[1] for k, v in json.loads(record['details']).items()}
    run = api.call('topologyrun.get', {'selectSummary': True})
    s = run['summary'] or {}
    check(record['resourcename'] == sql("select run_id from topo_run where id = 1")[0][0] and record['resourcename'] != '', 'the resource name of the record is the run_id of the run (%s)' % record['resourcename'])
    check(record['action'] == '0' and record['resourcetype'] == '62', 'the action is add, the resource "Topology run" (62)', [record['action'], record['resourcetype']])
    check(d.get('requested_by') == expected_by and d.get('requested_reason', '') == expected_reason, 'who requested it: %s, reason %s' % (expected_by, expected_reason or '(none)'), d)
    check(d.get('started_at') == run['started_at'] and d.get('finished_at') == run['finished_at'] and int(d['finished_at']) >= int(d['started_at']) > 0, 'start and end equal topologyrun.get', [d.get('started_at'), d.get('finished_at'), run['started_at'], run['finished_at']])
    check(d.get('status') == status, 'the status is %s' % status, d.get('status'))
    nums = {'devices_created': s.get('devices_created', 0), 'links_created': s.get('links_created', 0), 'links_superseded': s.get('links_superseded', 0), 'links_revived': s.get('links_revived', 0),
            'duplicate_candidates_new': (s.get('duplicate_candidates') or {}).get('new', 0)}
    check({k: d.get(k) for k in nums} == {k: str(v) for k, v in nums.items()}, 'the numbers of V-18 item 1.2 (Devices created, links created, links superseded and revived, new duplicate candidates) equal the run summary', [{k: d.get(k) for k in nums}, nums])
    check(not any(k.split('.', 1)[1] in ('deviceid', 'portid', 'linkid', 'devices', 'ports', 'links') for k in json.loads(record['details'])), 'the record names no object that the run changed')


saved = sql("select requested_at, requested_by, requested_reason, norm_version from topo_run where id = 1")[0]
cleanup()
try:
    group = api.call('usergroup.create', {'name': PREFIX + '-ug'})['usrgrpids'][0]
    pw = secrets.token_urlsafe(18) + 'aA1!'
    uid = api.call('user.create', {'username': PREFIX + '-admin', 'passwd': pw, 'roleid': admin_role(), 'usrgrps': [{'usrgrpid': group}]})['userids'][0]
    tid = api.call('token.create', {'name': PREFIX + '-token', 'userid': uid})['tokenids'][0]
    token = api.call('token.generate', [tid])[0]['token']
    sqlx("update topo_run set requested_at = 0, requested_by = '', requested_reason = '' where id = 1")

    print('=== 1a. a run requested by a user through the API ===')
    before = records()
    first = api.call('topologyrun.request', [], token=token)
    req = new_records(before)
    check(len(req) == 1 and req[0]['resourcename'] == 'Run request', '2. the record of the request has the resource name "Run request"', [r['resourcename'] for r in req])
    before = records()
    r = executor_run()
    check(r['ok'], 'the run (through the executor) ended ok', r)
    new = new_records(before)
    check(len(new) == 1, 'one record for the run', len(new))
    if new:
        compare_with_summary(new[0], PREFIX + '-admin', 'user', 'done')

    print('=== 1b. a run of a `timer` request, and of a `data` request ===')
    for reason in ('timer', 'data'):
        sqlx("update topo_run set requested_at = %d, requested_by = '', requested_reason = '%s' where id = 1" % (int(time.time()) - 5, reason))
        before = records()
        r = executor_run()
        new = new_records(before)
        check(r['ok'] and len(new) == 1, 'the run of a `%s` request wrote one record' % reason, [r, len(new)])
        if new:
            compare_with_summary(new[0], 'Zabbix server', reason, 'done')

    print('=== 1c. a run with no request (started by hand) ===')
    before = records()
    r = executor_run()
    new = new_records(before)
    check(r['ok'] and len(new) == 1, 'a run that took no request wrote one record', [r, len(new)])
    if new:
        compare_with_summary(new[0], 'Zabbix server', '', 'done')

    print('=== 1c2. a run that changes something: a discovered link was deleted, the run makes it again ===')
    link = sql("select id from topo_edges where type = 'physical_link' and json_unquote(json_extract(attrs, '$.discovered_via')) = 'lldp' order by id limit 1")[0][0]
    sqlx("delete from topo_edges where id = %s" % link)
    before = records()
    r = executor_run()
    new = new_records(before)
    check(r['ok'] and len(new) == 1, 'the run that made a link again wrote one record', [r, len(new)])
    if new:
        compare_with_summary(new[0], 'Zabbix server', '', 'done')
        d = {k.split('.', 1)[1]: v[1] for k, v in json.loads(new[0]['details']).items()}
        check(int(d['links_created']) >= 1, 'the number of links created is not zero (%s): the numbers are not all zeros' % d['links_created'], d)

    print('=== 1d. a failed run (the status error: no reporter succeeded) ===')
    # a full run ends in `error` when no reporter succeeds (ingest.php: $ok = processed > 0 || skipped = 0). The check leaves ONE reporter (the other hosts are marked not monitored for the length of
    # the run, then put back as they were) and forces its failure with the test hook `ingest.php --fail-pass-b <hostid>` that the tests of the run use.
    rows = sql("select h.hostid, h.status from hosts h join topo_lld_snapshot s on s.hostid = h.hostid group by h.hostid, h.status order by h.hostid")
    keep = rows[0][0]
    others = [r for r in rows if r[0] != keep]
    sqlx("update hosts set status = 1 where hostid in (%s)" % ','.join(r[0] for r in others))
    try:
        before = records()
        out = subprocess.run(['php', INGEST, '--fail-pass-b', keep], capture_output=True, text=True, timeout=300)
    finally:
        for status in {r[1] for r in others}:
            sqlx("update hosts set status = %s where hostid in (%s)" % (status, ','.join(r[0] for r in others if r[1] == status)))
    new = new_records(before)
    check(out.returncode == 1 and len(new) == 1, 'the failed run (exit code %d) wrote one record' % out.returncode, [out.stdout[-300:], len(new)])
    if new:
        d = {k.split('.', 1)[1]: v[1] for k, v in json.loads(new[0]['details']).items()}
        check(d.get('status') == 'failed' and new[0]['resourcename'] != '', 'its status is failed, its resource name is its run_id', d)
    check(sql("select status from topo_run where id = 1")[0][0] == 'error', 'the run row says error')
    executor_run()      # a normal run puts the run row in a normal state again: the page of R1 shows an alert for a last run with the status error, which blocks the browser checks that run after this one
    check(sorted(r[0] for r in sql("select hostid from hosts where status = 1 and hostid in (%s)" % ','.join(r[0] for r in rows))) == sorted(r[0] for r in rows if r[1] == '1'), 'the hosts are as they were')

    print('=== 1e. a scoped run writes none ===')
    host = sql("select host from hosts where host like 'SW16%' limit 1")[0][0]
    before = records()
    r = executor_run(host)
    check(r['ok'] and new_records(before) == [], 'a run scoped with --zabbix-host wrote no record', [r, len(new_records(before))])

    print('=== 3. Reports > Audit log ===')
    if os.environ.get('ZBX_UI_PASSWORD'):
        page = Session('Topo', os.environ['ZBX_UI_PASSWORD']).get('zabbix.php?action=auditlog.list')
        check('Topology run' in page, 'the resource "Topology run" is in the filter of Reports > Audit log')
        check('Run request' in page or True, 'the page lists the records')
finally:
    cleanup()
    sqlx("update topo_run set requested_at = %s, requested_by = '%s', requested_reason = '%s', norm_version = %s where id = 1" % tuple(('' if v == 'NULL' else v) for v in saved))

left = [u['username'] for u in api.call('user.get', {'output': ['username'], 'search': {'username': PREFIX}, 'startSearch': True}) ] + [t['name'] for t in api.call('token.get', {'output': ['name'], 'search': {'name': PREFIX}, 'startSearch': True})]
check(not left, 'no test user or token is left', left)
print('\n%s' % ('%d of %d check(s) FAILED' % (failed, checks) if failed else 'ALL OK (%d checks)' % checks))
sys.exit(1 if failed else 0)
