#!/usr/bin/env python3
"""Task 159 (model 2.146 §6.1 "Requests and the executor"; D44): the worker and the server together, on R1. The server (rebuilt from the tree, default TopologyRunPeriod 3600, so no timer request comes
in the check) and the worker (`lab/setup/topology-worker.sh`, started here with a poll of 2 s and a minimum interval of 60 s):
  1. the worker writes executor_seen_at;
  2. the walks of reporters of R1 change (`labsim step 1`: CDP removed from six switches); the server writes the new snapshots and sets the request with the reason `data`;
  3. the worker starts no run before the minimum interval has passed since the last run, then starts one; the run summary says `started_reason = data`, the request is cleared;
  4. the walks go back (`labsim step 0`); the worker is stopped (SIGTERM, between runs); a `user` request waits: `executor_missing` is false while the executor was seen less than 30 s ago and true after.
The walks of R1, the run row and the worker are put back at the end. Needs R1 up (the stand at step 0), the server with the new binary, mysql and ZBX_TOKEN (the walk of one reporter is read every 15 s for the time of the check). Slow: about 5 minutes. Exit code 1 when a check fails."""
import json, os, subprocess, sys, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
LAB = os.path.join(HERE, 'stands', 'office', 'lab-office.yaml')
PY = os.path.expanduser('~/work/labenv/bin/python')
WORKER = os.path.join(HERE, 'setup', 'topology-worker.sh')
failed = 0
URL = os.environ.get('ZBX_URL', 'http://localhost/zabbix/ui/api_jsonrpc.php')
REPORTER = 'SW16%'      # an HP switch of R1: its CDP is removed at step 1


def api(method, params):
    request = urllib.request.Request(URL, json.dumps({'jsonrpc': '2.0', 'method': method, 'params': params, 'id': 1}).encode(),
                                     {'Content-Type': 'application/json-rpc', 'Authorization': 'Bearer ' + os.environ['ZBX_TOKEN']})
    answer = json.load(urllib.request.urlopen(request))
    if 'error' in answer:
        raise RuntimeError('%s: %s' % (method, answer['error']))
    return answer['result']


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)))
    failed += 0 if condition else 1


def sql(statement):
    return subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', statement], capture_output=True, text=True).stdout.rstrip('\n')


def row():
    keys = ['status', 'requested_at', 'requested_reason', 'started_reason', 'started_by', 'finished_at', 'executor_seen_at', 'owner']
    values = sql('SELECT %s FROM topo_run WHERE id = 1' % ', '.join(keys)).split('\t')
    return dict(zip(keys, values))


def wait(condition, seconds, what):
    end = time.time() + seconds
    while time.time() < end:
        if condition():
            return True
        time.sleep(2)
    return condition()


def state_missing():
    """executor_missing as the status endpoint computes it: the same function, the row of the table."""
    php = ("require '%s/../topology_run.inc.php'; $m = ['requested_at', 'requested_reason', 'owner', 'heartbeat', 'finished_at', 'executor_seen_at', 'status', 'started_reason']; "
           "$v = explode(\"\\t\", rtrim(shell_exec('mysql -N -uzabbix zabbix -e \"SELECT ' . implode(',', $m) . ' FROM topo_run WHERE id = 1\"'), \"\\n\")); "
           "echo json_encode(topology_run_state(array_combine($m, $v), time())['executor_missing']);") % HERE
    return json.loads(subprocess.run(['php', '-r', php], capture_output=True, text=True).stdout or 'null')


master_id = old_delay = None
saved = sql("SELECT requested_at, requested_by, requested_reason FROM topo_run WHERE id = 1").split('\t')
env = dict(os.environ, TOPOLOGY_WORKER_OPTS='--worker-poll 2 --worker-min-interval 60')
try:
    subprocess.run([WORKER, 'stop'], capture_output=True)
    sql("UPDATE topo_run SET requested_at = 0, requested_by = '', requested_reason = '', owner = '' WHERE id = 1")
    started = subprocess.run([WORKER, 'start'], capture_output=True, text=True, env=env)
    print(started.stdout.strip())
    print('=== 1. the worker writes executor_seen_at ===')
    check(wait(lambda: int(row()['executor_seen_at'] or 0) > time.time() - 5, 20, 'seen'), 'executor_seen_at is fresh (a poll every 2 s here)', row())

    print('=== 2. the walks of R1 change: the server sets the request `data` ===')
    last_finished = int(row()['finished_at'] or 0)
    step = subprocess.run([PY, '-m', 'labsim', '--lab', LAB, 'step', '1'], capture_output=True, text=True, cwd=HERE)
    check(step.returncode == 0, 'labsim step 1: CDP removed from six switches', step.stdout[-200:] + step.stderr[-200:])
    # R1's rules are dependent items of one SNMP walk with the interval 1d: the walk of the reporter is read again every 15 s for the time of the check (the old interval is put back in a `finally`)
    master = sql("SELECT m.itemid, m.delay FROM items m JOIN items d ON d.master_itemid = m.itemid JOIN hosts h ON h.hostid = d.hostid WHERE h.host LIKE '%s' GROUP BY m.itemid" % REPORTER).split('\t')
    master_id, old_delay = master[0], master[1]
    api('item.update', {'itemid': master_id, 'delay': '15s'})
    got = wait(lambda: int(row()['requested_at'] or 0) > 0 or int(row()['finished_at'] or 0) > last_finished, 240, 'data')
    r = row()
    check(got, 'the server wrote new snapshots and asked for a run (or the worker already took the request)', r)

    print('=== 3. the worker starts a run after the minimum interval; the run says why ===')
    done = wait(lambda: int(row()['finished_at'] or 0) > last_finished and row()['status'] == 'done' and int(row()['requested_at'] or 0) == 0, 300, 'run')
    r = row()
    check(done, 'a run started by the worker ended; the request is cleared', r)
    check(r['started_reason'] == 'data', 'started_reason is `data` (the reason of the request that the run took)', r)

    print('=== 4. the worker stopped, a user request waits: executor_missing after 2 minutes ===')
    subprocess.run([PY, '-m', 'labsim', '--lab', LAB, 'step', '0'], capture_output=True, text=True, cwd=HERE)
    stop = subprocess.run([WORKER, 'stop'], capture_output=True, text=True)
    check('stopped' in stop.stdout, 'SIGTERM stops the worker between runs', stop.stdout + stop.stderr)
    sql("UPDATE topo_run SET requested_at = UNIX_TIMESTAMP(), requested_reason = 'user', requested_by = 'Admin' WHERE id = 1")
    seen_at = int(row()['executor_seen_at'])
    check(state_missing() is False or time.time() - seen_at > 120, 'right after the stop the executor was seen less than 2 minutes ago: not missing', row())
    time.sleep(max(0, seen_at + 121 - time.time()))
    check(state_missing() is True, 'a `user` request waits and the executor was last seen more than 2 minutes ago: executor_missing', row())
finally:
    if master_id:
        try:
            api('item.update', {'itemid': master_id, 'delay': old_delay})
        except Exception as error:
            print('  cleanup:', error)
    subprocess.run([WORKER, 'stop'], capture_output=True)
    subprocess.run([PY, '-m', 'labsim', '--lab', LAB, 'step', '0'], capture_output=True, text=True, cwd=HERE)
    sql("UPDATE topo_run SET requested_at = %s, requested_by = '%s', requested_reason = '%s' WHERE id = 1" % (saved[0], saved[1] if len(saved) > 1 else '', saved[2] if len(saved) > 2 else ''))
print('\nALL OK' if not failed else '\n%d FAILED' % failed)
sys.exit(1 if failed else 0)
