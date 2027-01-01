#!/usr/bin/env python3
"""Task 260 part A item 2 (topology-10 7.1 item 3, D227): a run that lost its lock ends its own run row as an error and stops no automatic run; a real crash is still found.

    ZBX_TOKEN=... CF_SERVER_ROOT=<repository root> [CF_SERVER_CONF=etc/zabbix_server.conf] [CF_SERVER_BIN=sbin/zabbix_server] python3 lost_lock_check.py

The server must be built with -DZBX_TOPOLOGY_PROCESSOR_DEBUG (the header of c_fence_check.py says how); `CHECK=lost_lock_check.py c_fence_run.sh` builds it, runs this file and puts the normal server back.
It stops and starts the server, and it EMPTIES THE TOPOLOGY TABLES of the lab database `zabbix`: take the stand down before, bring it back afterwards (`labsim run R1 --reset`). About 3 minutes.

A second connection plays the other owner. It takes the lock while the run sleeps before a step (the failpoint `sleep:N`), or it holds the run row with an open transaction, so that a write of the run waits
and then finds the new owner."""
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fixture_run as fr   # noqa: E402
from labsim import bench, db, model, zbx   # noqa: E402

LOST = 'The run lost its lock: the database did not answer for too long'
ACTION = 'action:lost-lock-check'
REPORTER = 'R101'
if not os.environ.get('ZBX_TOKEN'):
    raise SystemExit('ZBX_TOKEN is not set')
root = os.environ['CF_SERVER_ROOT']
conf = os.environ.get('CF_SERVER_CONF', 'etc/zabbix_server.conf')
binary = os.environ.get('CF_SERVER_BIN', 'sbin/zabbix_server')
settings = model.load_lab(None).settings
api = zbx.Api(settings['zabbix']['url'])
failed = checks = 0


def connect(autocommit=True):
    c = db.connect(settings)
    c.autocommit = autocommit
    return c


me = connect()


def execute(sql, args=(), conn=None):
    (conn or me).cursor().execute(sql, args)


def check(condition, text, detail=None):
    global failed, checks
    checks += 1
    failed += 0 if condition else 1
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' %r' % (detail,)), flush=True)


def row():
    return db.rows(me, 'SELECT status, owner, heartbeat, error, run_id, automatic_runs_stopped, crash_mark, requested_at FROM topo_run WHERE id = 1')[0]


def mark():
    return db.rows(me, 'SELECT crash_mark FROM topo_run_mark WHERE id = 1')[0]['crash_mark'] or ''


def until(condition, seconds, step=0.05):
    end = time.time() + seconds
    while time.time() < end:
        if condition():
            return True
        time.sleep(step)
    return bool(condition())


def server_stop(sig='TERM'):
    subprocess.run(['pkill', '-' + sig, '-x', 'zabbix_server'])
    if not until(lambda: subprocess.run(['pgrep', '-x', 'zabbix_server'], capture_output=True).returncode != 0, 120, 0.5):
        raise RuntimeError('the server does not stop')


def server_start(failpoint=None, **env):
    if failpoint:
        env['ZBX_TOPOLOGY_FAILPOINT'] = failpoint
    seen = int(time.time())
    subprocess.Popen([os.path.join(root, binary), '-c', conf], cwd=root, env=dict(os.environ, **env), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    if not until(lambda: db.rows(me, 'SELECT executor_seen_at AS t FROM topo_run WHERE id = 1')[0]['t'] > seen, 90, 0.5):
        raise RuntimeError('the topology processor does not start')


def free():
    """The other owner is ready; no run and no request."""
    execute("UPDATE topo_run SET status = 'idle', owner = '', heartbeat = 0, requested_at = 0, requested_by = '', requested_reason = '', error = NULL, crash_mark = NULL, automatic_runs_stopped = 0, run_id = ''"
            ' WHERE id = 1')
    execute("UPDATE topo_run_mark SET crash_mark = NULL, owner = '' WHERE id = 1")


def start_run():
    """A user request; returns the run row of the run, which sleeps before its first step."""
    free()
    api.call('topologyrun.request', {})
    if not until(lambda: row()['status'] == 'running' and mark() != '', 40):
        raise RuntimeError('the run does not start: %r' % row())
    return row()


def after_loss(what, owner, heartbeat):
    if not until(lambda: row()['status'] != 'running', 60):
        check(False, what + ': the run ends its row', row())
        return
    r = row()
    check(r['status'] == 'error' and r['error'] == LOST, what + ': the run row is an error that says so', r)
    check(r['owner'] == owner and r['heartbeat'] == heartbeat, 'the owner and the heartbeat of the new owner stay', r)
    seen = int(time.time())
    until(lambda: db.rows(me, 'SELECT executor_seen_at AS t FROM topo_run WHERE id = 1')[0]['t'] > seen + 1, 40, 0.5)
    r = row()
    check(r['error'] == LOST and r['automatic_runs_stopped'] == 0 and r['crash_mark'] is None, 'after the next look of the server: no crash, the automatic runs go on', r)


def take_lock(conn=None):
    now = int(time.time())
    execute('UPDATE topo_run SET owner = %s, heartbeat = %s WHERE id = 1', (ACTION, now), conn)
    return now


def next_run():
    execute("UPDATE topo_run SET owner = '', heartbeat = 0 WHERE id = 1 AND owner = %s", (ACTION,))
    api.call('topologyrun.request', {})
    check(until(lambda: row()['status'] == 'done', 60), 'the next run works', row())


def lost_at_a_step():
    start_run()
    after_loss('the lock is taken between two steps', ACTION, take_lock())
    next_run()


def lost_at_the_finish():
    start_run()
    other = connect(False)
    now = take_lock(other)      # not committed: the run reads its own token until its last write waits for this row
    check(until(lambda: '"finish"' in mark(), 60), 'the run comes to its last step', mark())
    time.sleep(1)
    other.commit()
    other.close()
    after_loss('the lock is taken at the finish', ACTION, now)
    next_run()


def lost_at_the_fence():
    r = start_run()
    execute("UPDATE topo_run_mark SET owner = 'other:1:x' WHERE id = 1")
    if until(lambda: row()['status'] != 'running', 60):
        check(row()['error'] == LOST and row()['owner'] == r['owner'], 'the fence has another token: the run row is an error that says so', row())
    else:
        check(False, 'the fence has another token: the run ends its row', row())


def lost_while_it_waits_for_the_fence():
    free()
    other = connect(False)
    execute('SELECT owner FROM topo_run_mark WHERE id = 1 FOR UPDATE', (), other)
    api.call('topologyrun.request', {})
    if not until(lambda: row()['status'] == 'running', 40):
        raise RuntimeError('the run does not take the lock')
    now = take_lock()
    after_loss('the lock is taken while the run waits for the fence', ACTION, now)
    other.close()


def another_run():
    start_run()
    now = int(time.time())
    execute("UPDATE topo_run SET owner = 'tokenofnode2:node2:1:1', run_id = 'tokenofnode2:node2:1:1', heartbeat = %s, started_at = %s WHERE id = 1", (now, now))
    execute("UPDATE topo_run_mark SET owner = 'tokenofnode2:node2:1:1', crash_mark = '{\"step\":\"node2\"}' WHERE id = 1")
    time.sleep(12)
    r = row()
    check(r['status'] == 'running' and r['run_id'] == 'tokenofnode2:node2:1:1' and r['heartbeat'] == now and r['error'] is None, 'another node has started a run: the old process does not touch its row', r)
    check(mark() == '{"step":"node2"}', 'and not its mark', mark())


def lost_at_the_heartbeat():
    """The server sleeps 14 s before each step: a heartbeat is written in the first sleep."""
    start_run()
    other = connect(False)
    now = take_lock(other)
    time.sleep(12)      # the heartbeat is due after 10 s and waits for the row
    other.commit()
    other.close()
    after_loss('the lock is taken at a heartbeat', ACTION, now)


def crash(text, what):
    if not until(lambda: row()['status'] != 'running', 60):
        check(False, what + ': the crash is found', row())
        return
    r = row()
    check(r['status'] == 'error' and r['automatic_runs_stopped'] == 1 and r['crash_mark'], what + ': a crash, the automatic runs stop', r)
    check(r['error'] == text, 'its text: ' + text, r['error'])


def kill_in_a_step():
    start_run()
    server_stop('KILL')
    server_start('sleep:1', ZBX_TOPOLOGY_FENCE_WAIT='6')
    crash('The run stopped at reporter %s while reading the Devices and ports, or right after it' % REPORTER, 'kill -9 in a step')
    start_run()
    server_stop('KILL')
    take_lock()
    server_start('sleep:1', ZBX_TOPOLOGY_FENCE_WAIT='6')
    crash('The run stopped at reporter %s while reading the Devices and ports, or right after it' % REPORTER, 'kill -9 in a step, then an action took the lock')


def crash_in_a_global_step():
    api.call('topologyrun.request', {})
    until(lambda: subprocess.run(['pgrep', '-x', 'zabbix_server'], capture_output=True).returncode != 0, 60, 0.5)
    server_start()
    crash('The run stopped while resolving the links, or right after it', 'the server stops itself in a global step')


if subprocess.run(['grep', '-q', 'ZBX_TOPOLOGY_FAILPOINT', os.path.join(root, binary)]).returncode != 0:
    raise SystemExit('the server binary has no failpoint: build it with -DZBX_TOPOLOGY_PROCESSOR_DEBUG')

try:
    server_stop()
    free()
    server_start('sleep:1', ZBX_TOPOLOGY_FENCE_WAIT='6')
    bench.remove(api, log=lambda *a: None)
    db.reset_topo(me)
    hostid = int(bench.provision(api, None, {'reporters': [{'host': REPORTER, 'ip': '10.228.9.1', 'cdp': False}]}, log=lambda *a: None)[REPORTER])
    itemids = {r['key_']: int(r['itemid']) for r in api.call('discoveryrule.get', {'hostids': [str(hostid)], 'output': ['itemid', 'key_']})}
    port = {'raw_key': 'p1', 'if_index': 1, 'row_json': {'if_index': 1, 'name': 'Gi0/1', 'loc_chassis': 'a0:5e:60:00:00:01'}}
    fr.load_rule(me, itemids[bench.RULES['ports'][0]], hostid, 1, {'clock': 'now', 'rows': [port]}, int(time.time()))
    for part in (lost_at_a_step, lost_at_the_finish, lost_at_the_fence, lost_while_it_waits_for_the_fence, another_run, kill_in_a_step):
        print('=== ' + part.__name__, flush=True)
        part()
    server_stop()
    free()
    server_start('sleep:14')
    print('=== lost_at_the_heartbeat', flush=True)
    lost_at_the_heartbeat()
    server_stop('KILL')      # the run of the failpoint may still sleep
    free()
    server_start('global:resolve')
    print('=== crash_in_a_global_step', flush=True)
    crash_in_a_global_step()
finally:
    if subprocess.run(['pgrep', '-x', 'zabbix_server'], capture_output=True).returncode == 0:
        server_stop()
    free()
    server_start()
    bench.remove(api, log=lambda *a: None)
    db.reset_topo(me)
    print('the server is started again without the failpoint', flush=True)

print(('%d of %d check(s) FAILED' % (failed, checks)) if failed else ('ALL OK (%d checks)' % checks))
sys.exit(1 if failed else 0)
