#!/usr/bin/env python3
"""Task 168 (API stage 4, part 1; API spec 0.19 §4.6, §5.6, §6.4, §7.2, §9; model §6.1; FR-C O-14, V-20), on R1, by API token:
  1. `topologyrun.request`: an Admin with the rule `run_topology_reconciliation` (recorded: `requested_by` is the userid, `requested_reason` `user`), an Admin without it and a User (refused), a second
     request while one waits (the same request is returned, nothing is recorded again), a Super admin;
  2. the worker then executes the request, and `topologyrun.get` shows `started_by` 1 and the reason `user`;
  3. the audit record of a request, in Reports > Audit log (the resource "Topology run") and by `auditlog.get`: the resource, the user, the action add;
  4. the run lock that the write methods will take (cases C-241 and C-242): `lab/php/run_lock_check.php`, the real runs started through the executor.
Needs ZBX_TOKEN (a Super admin) and the worker script of the lab. It makes users, roles and tokens and removes them in a `finally`; the worker is stopped at the end; the run row is put back. The audit
records of the checks stay in the audit log (Zabbix does not delete them). Tokens and passwords stay in memory. Exit code 1 when a check fails."""
import json, os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
from zapi import *   # noqa: E402

if not os.environ.get('ZBX_TOKEN'):
    print('ZBX_TOKEN is needed')
    sys.exit(2)
api = Api(os.environ['ZBX_TOKEN'])
failed = checks = 0
PREFIX = 'lab168'
RUN = 'run_topology_reconciliation'


def check(condition, text, detail=None):
    global failed, checks
    checks += 1
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)[:400]))
    failed += 0 if condition else 1


def sql(q):
    return [l.split('\t') for l in subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', q], capture_output=True, text=True, check=True).stdout.splitlines() if l]


def sqlx(q):
    subprocess.run(['mysql', '-uzabbix', 'zabbix', '-e', q], capture_output=True, text=True, check=True)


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
    for g in api.call('usergroup.get', {'output': ['usrgrpid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('usergroup.delete', [g['usrgrpid']])
    for r in api.call('role.get', {'output': ['roleid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('role.delete', [r['roleid']])


def make_user(key, roleid, usrgrpid):
    password = secrets.token_urlsafe(18) + 'aA1!'
    userid = api.call('user.create', {'username': PREFIX + '-' + key, 'passwd': password, 'roleid': roleid, 'usrgrps': [{'usrgrpid': usrgrpid}]})['userids'][0]
    tokenid = api.call('token.create', {'name': PREFIX + '-token-' + key, 'userid': userid})['tokenids'][0]
    return {'key': key, 'userid': userid, 'name': PREFIX + '-' + key, 'token': api.call('token.generate', [tokenid])[0]['token']}


def worker(action, opts=''):
    env = dict(os.environ, TOPOLOGY_WORKER_OPTS=opts)
    return subprocess.run(['bash', os.path.join(HERE, 'setup', 'topology-worker.sh'), action], capture_output=True, text=True, env=env).stdout.strip()


saved = sql("select requested_at, requested_by, requested_reason from topo_run where id = 1")[0]
cleanup()
try:
    print('=== 1. topologyrun.request by token (API §6.4, §7.2) ===')
    group = api.call('usergroup.create', {'name': PREFIX + '-ug'})['usrgrpids'][0]
    off = api.call('role.create', {'name': PREFIX + '-admin-off', 'type': 2, 'rules': {'api.access': 1, 'api.mode': 0, 'actions': [{'name': RUN, 'status': '0'}]}})['roleids'][0]
    user_role = api.call('role.create', {'name': PREFIX + '-user-api', 'type': 1, 'rules': {'api.access': 1, 'api.mode': 0}})['roleids'][0]
    admin = make_user('admin', admin_role(), group)
    admin_off = make_user('admin-off', off, group)
    user = make_user('user', user_role, group)
    sqlx("update topo_run set requested_at = 0, requested_by = '', requested_reason = '' where id = 1")
    before = len(api.call('auditlog.get', {'output': ['auditid'], 'filter': {'resourcetype': 62}}))
    for who, u in (('Admin without the rule', admin_off), ('User', user)):
        ok, text = api.try_call('topologyrun.request', [], token=u['token'])
        check(not ok and 'No permissions' in text, '%s: topologyrun.request is refused with the permission error' % who, text)
    check(sql("select requested_at from topo_run where id = 1")[0][0] == '0', 'a refused call records nothing')
    ok, first = api.try_call('topologyrun.request', [], token=admin['token'])
    check(ok and first['status'] == '1' and int(first['requested_at']) > 0, 'Admin with the rule: the request is recorded and {status, requested_at} is returned', first)
    row = sql("select requested_at, requested_by, requested_reason from topo_run where id = 1")[0]
    check(row[1] == admin['name'] and row[2] == 'user' and row[0] == first['requested_at'], 'the run row: requested_by is the user, the reason `user`, the time of the call', row)
    got = api.call('topologyrun.get', {}, token=admin['token'])
    check(isinstance(got, dict) and got['status'] == '1' and got['requested_by'] == admin['userid'] and got['requested_reason'] == 'user' and got['requested_at'] == first['requested_at'], 'topologyrun.get (through the executor): a request waits, requested_by is the userid, the reason `user`', got)
    time.sleep(1.2)
    ok, second = api.try_call('topologyrun.request', [], token=admin['token'])
    check(ok and second == first, 'a second request while one waits: the same request is returned (the first time stays), no error', second)
    ok, third = api.try_call('topologyrun.request', [])
    check(ok and third['requested_at'] == first['requested_at'], 'Super admin: the request that waits is returned', third)
    check(api.call('topologyrun.get', {})['requested_by'] == admin['userid'], 'the waiting request is still the Admin\'s (an equal reason replaces nothing)')
    ok, text = api.try_call('topologyrun.request', {'x': 1}, token=admin['token'])
    check(not ok, 'topologyrun.request takes no parameters', text)

    print('=== 3. the audit record of a request (API §9, FR-C V-20 item 1) ===')
    records = api.call('auditlog.get', {'output': 'extend', 'filter': {'resourcetype': 62}, 'sortfield': 'clock', 'sortorder': 'DESC'})
    new = records[:len(records) - before]
    check(len(new) == 1, 'one audit record for the two calls that changed the run row (the Admin\'s request; the repeated requests recorded nothing)', len(new))
    if new:
        r = new[0]
        details = json.loads(r['details'])
        check(r['username'] == admin['name'] and r['userid'] == admin['userid'] and r['action'] == '0' and r['resourcetype'] == '62', 'the record: resource "Topology run" (62), the user, the action add (0)', r)
        check(details.get('topologyrun.requested_reason') == ['add', 'user'] and details.get('topologyrun.requested_by') == ['add', admin['name']] and details.get('topologyrun.status') == ['add', 'requested'], 'its details: who requested, the reason, the status', details)
    page = Session('Topo', os.environ.get('ZBX_UI_PASSWORD', '')).get('zabbix.php?action=auditlog.list') if os.environ.get('ZBX_UI_PASSWORD') else ''
    if page:
        check('Topology run' in page, 'Reports > Audit log: the resource "Topology run" is in the filter')

    print('=== 2. the worker executes the request (model §6.1) ===')
    check(worker('status') == 'not running', 'the worker is stopped before the check')
    out = worker('start', '--worker-poll 2 --worker-min-interval 60')
    deadline = time.time() + 90
    done = None
    while time.time() < deadline:
        g = api.call('topologyrun.get', {})
        if g['status'] == '3' and g['started_reason'] == 'user' and g['requested_at'] == '0':
            done = g
            break
        time.sleep(2)
    worker('stop')
    check(done is not None, 'the worker started a run for the request and it ended done', api.call('topologyrun.get', {}))
    if done:
        check(done['started_by'] == '1' and done['started_reason'] == 'user', 'topologyrun.get: started_by 1 (a user request) and started_reason `user`', done)
        row = sql("select started_by from topo_run where id = 1")[0]
        check(row[0] == admin['name'], 'the run row: started_by is the user who requested (%s)' % row[0], row)
    check(worker('status') == 'not running', 'the worker is stopped at the end')

    print('=== 4. the run lock for the write methods (C-241, C-242; API spec §6, §8; model §6.1) ===')
    proc = subprocess.run(['php', os.path.join(HERE, 'php', 'run_lock_check.php')], capture_output=True, text=True, timeout=300)
    lines = proc.stdout.splitlines()
    for line in lines:
        if line.startswith('  ok:') or line.startswith('  FAIL:'):
            check(line.startswith('  ok:'), 'run_lock_check.php' + line[4 if line.startswith('  ok') else 6:].replace(': ', ': ', 1)[:200], line)
    check(proc.returncode == 0 and any(l.startswith('ALL OK') for l in lines), 'run_lock_check.php: ALL OK', lines[-3:])
finally:
    worker('stop')
    cleanup()
    sqlx("update topo_run set requested_at = %s, requested_by = '%s', requested_reason = '%s' where id = 1" % tuple(('' if v == 'NULL' else v) for v in saved))

left = [u['username'] for u in api.call('user.get', {'output': ['username'], 'search': {'username': PREFIX}, 'startSearch': True})]
left += [r['name'] for r in api.call('role.get', {'output': ['name'], 'search': {'name': PREFIX}, 'startSearch': True})]
left += [t['name'] for t in api.call('token.get', {'output': ['name'], 'search': {'name': PREFIX}, 'startSearch': True})]
check(not left, 'no test user, role or token is left', left)
print('\n%s' % ('%d of %d check(s) FAILED' % (failed, checks) if failed else 'ALL OK (%d checks)' % checks))
sys.exit(1 if failed else 0)
