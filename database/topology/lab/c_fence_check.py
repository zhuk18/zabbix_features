#!/usr/bin/env python3
"""task 192 (D101): the fence of the C run, topo_run_mark.owner, on the live stand (the server of this machine, the stand that is up: R1 is enough).

Usage: ZBX_TOKEN=... CF_SERVER_ROOT=<repository root> [CF_SERVER_CONF=etc/zabbix_server.conf] [CF_SERVER_BIN=sbin/zabbix_server] python3 c_fence_check.py OUTDIR

The server must be built with -DZBX_TOPOLOGY_PROCESSOR_DEBUG (the failpoint `sleep:N` pauses the run for N seconds before each step, after the mark of the step is written, so a second connection can change
the fence BETWEEN two steps). Build it in place, without a second build tree:
    cd src/zabbix_server && touch topology/topology_processor.c
    make CFLAGS="$(make -pn | sed -n 's/^CFLAGS = //p' | head -1) -DZBX_TOPOLOGY_PROCESSOR_DEBUG" && cp zabbix_server ../../sbin/zabbix_server
and put the normal binary back afterwards (touch the file, make, cp). The script stops the server it finds (the one this machine started: `pkill -x zabbix_server`), starts it with
ZBX_TOPOLOGY_FAILPOINT=sleep:1 and ZBX_TOPOLOGY_FENCE_WAIT=6, and starts it again with neither at the end. A script that finds no failpoint in the binary says so and stops.

The checks (each fails before parts 2 and 3 of task 192):
  1. a run whose token is not in the fence writes nothing and stops at its next step (the row is changed by a second connection between two steps)
  2. a takeover: owner A holds an open step transaction (the fence row locked); the run takes the lease and its fence write waits until A commits; nothing is written before; the run completes;
     A's next step fails the check
  3. the fence write times out while A's transaction stays open: the run frees the lease and does not start; the run row is as it was (task 194, D103 item 7) and the request is back; the next poll takes it and the run completes
Never writes a token or a password anywhere."""
import json, os, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
out = sys.argv[1] if len(sys.argv) > 1 else '/tmp/c_fence_check'
sys.argv = [sys.argv[0], 'fence', out]
sys.path.insert(0, HERE)
import c_full_compare as cf
from labsim import db

cf.parse_args()
root = os.environ['CF_SERVER_ROOT']
conf = os.environ.get('CF_SERVER_CONF', 'etc/zabbix_server.conf')
binary = os.environ.get('CF_SERVER_BIN', 'sbin/zabbix_server')
log_path = None
for line in open(os.path.join(root, conf), encoding='utf-8'):
    if line.startswith('LogFile='):
        log_path = line.strip().split('=', 1)[1]
failed = checks = 0


def check(condition, text, detail=None):
    global failed, checks
    checks += 1
    failed += 0 if condition else 1
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)), flush=True)


def connect():
    c = db.connect(cf.settings)
    c.autocommit = True
    return c


me = connect()


def one(sql, conn=None):
    cur = (conn or me).cursor()
    cur.execute(sql)
    row = cur.fetchone()
    cur.close()
    return row


def run_row():
    names = ('status', 'owner', 'error', 'requested_at', 'requested_reason', 'requested_by', 'started_at', 'finished_at', 'started_by', 'started_reason', 'run_id', 'summary', 'heartbeat')
    r = one("SELECT %s FROM topo_run WHERE id=1" % ','.join(names))
    return dict(zip(names, r))


def fence():
    return one('SELECT owner FROM topo_run_mark WHERE id=1')[0]


def until(condition, seconds, step=0.1):
    end = time.time() + seconds
    while time.time() < end:
        value = condition()
        if value:
            return value
        time.sleep(step)
    return condition()


def server_stop():
    subprocess.run(['pkill', '-TERM', '-x', 'zabbix_server'])
    for _ in range(120):
        if subprocess.run(['pgrep', '-x', 'zabbix_server'], capture_output=True).returncode != 0:
            return
        time.sleep(1)
    raise RuntimeError('the server does not stop')


def server_start(env):
    subprocess.Popen([os.path.join(root, binary), '-c', conf], cwd=root, env=dict(os.environ, **env), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    for _ in range(60):
        time.sleep(2)
        try:
            cf.api.call('topologyrun.get', {'output': 'extend'})
            return
        except Exception:
            pass
    raise RuntimeError('the server does not start')


def log_size():
    return os.path.getsize(log_path)


def log_since(offset):
    with open(log_path, 'rb') as f:
        f.seek(offset)
        return f.read().decode('utf-8', 'replace')


def idle():
    """no run, no request: a run of the server itself is over first"""
    ok = until(lambda: run_row()['owner'] == '' and run_row()['status'] not in ('running',) and not run_row()['requested_at'], 600, 1)
    if not ok:
        raise RuntimeError('topo_run is not idle: %r' % run_row())


def reset_run():
    me.cursor().execute("UPDATE topo_run SET status='idle',owner='',heartbeat=0,requested_at=0,requested_by='',requested_reason='',error=NULL WHERE id=1")
    me.cursor().execute('UPDATE topo_run_mark SET crash_mark=NULL')


def fp():
    cf.conn.commit()      # a new snapshot of the connection of the comparison tools
    return cf.fingerprint()


def request():
    cf.api.call('topologyrun.request', {})


if subprocess.run(['grep', '-c', 'ZBX_TOPOLOGY_FAILPOINT', os.path.join(root, binary)], capture_output=True, text=True).stdout.strip() in ('', '0'):
    raise SystemExit('the server binary has no failpoint: build it with -DZBX_TOPOLOGY_PROCESSOR_DEBUG (see the header of this file)')

server_stop()
reset_run()
server_start({'ZBX_TOPOLOGY_FAILPOINT': 'sleep:1', 'ZBX_TOPOLOGY_FENCE_WAIT': '6'})
try:
    idle()
    # a first run, so that the stand has its model (nothing to compare otherwise)
    request()
    until(lambda: run_row()['status'] == 'done', 900, 1)
    idle()

    print('\n=== 1. a run whose token is not in the fence writes nothing and stops at its next step ===')
    me.cursor().execute("UPDATE topo_run_mark SET owner=''")
    mark = log_size()
    request()
    check(until(lambda: run_row()['status'] == 'running' and one('SELECT crash_mark IS NOT NULL FROM topo_run_mark WHERE id=1')[0] == 1, 120, 0.05), 'the run works: its first step is marked (and paused by the failpoint before its transaction)')
    token = run_row()['owner']
    check(fence() == token and token != '', 'the fence is the token of the run (the lease and the fence agree)', [fence(), token])
    me.cursor().execute("UPDATE topo_run_mark SET owner='intruder:1:x' WHERE id=1")      # a second connection, between two steps
    before = fp()
    check(until(lambda: 'lost the run lock at the fence' in log_since(mark), 60), 'the next step finds another token: the log has "lost the run lock at the fence"')
    time.sleep(2)
    after = fp()
    d = [e for t in ('nodes', 'keys', 'edges', 'observations', 'run_input') for e in cf.diff(before[t], after[t], t)]
    check(not d, 'nothing was written to the model after the fence changed', d[:3])
    r = run_row()
    check(fence() == 'intruder:1:x' and r['status'] == 'error' and r['error'].startswith('The run lost its lock') and r['owner'] == token,
          'the fence is as the second connection set it; the run ended its own row as an error and left the owner (task 260)', [fence(), r])
    check(one('SELECT automatic_runs_stopped, crash_mark IS NULL FROM topo_run WHERE id=1') == (0, 1), 'a lost lock is no crash: the automatic runs go on')
    reset_run()
    idle()

    print('\n=== 2. a takeover: A holds an open step transaction, the run takes the lease and waits for the fence ===')
    me.cursor().execute("UPDATE topo_run_mark SET owner='A:1:x' WHERE id=1")
    a = connect()
    a.autocommit = False
    cura = a.cursor()
    cura.execute('SELECT owner FROM topo_run_mark WHERE id=1 FOR UPDATE')      # A's step in progress
    cura.fetchall()
    before = fp()
    mark = log_size()
    started = int(time.time())
    request()
    check(until(lambda: run_row()['owner'] != '' and run_row()['status'] == 'running', 30, 0.1), 'the run takes the lease while A is in its step', run_row())
    time.sleep(3)
    r = run_row()
    after = fp()
    d = [e for t in ('nodes', 'keys', 'edges', 'observations', 'run_input') for e in cf.diff(before[t], after[t], t)]
    check(r['status'] == 'running' and fence() == 'A:1:x' and not d and one('SELECT crash_mark IS NULL FROM topo_run_mark WHERE id=1')[0] == 1, 'the run waits: the fence is still A\'s, no mark, nothing written to the model', [r, fence(), d[:3]])
    a.commit()
    check(until(lambda: fence() != 'A:1:x' and fence() == run_row()['owner'], 10, 0.1), 'A commits: the fence write goes through, the fence is the token of the run', [fence(), run_row()])
    check(until(lambda: run_row()['status'] == 'done', 900, 1), 'the run completes (done)', run_row())
    cur = a.cursor()
    cur.execute('SELECT owner FROM topo_run_mark WHERE id=1 FOR UPDATE')
    seen = cur.fetchall()[0][0]
    a.rollback()
    check(seen != 'A:1:x', 'A\'s next step reads another token: it fails the check and writes nothing', seen)
    a.close()
    idle()

    print('\n=== 3. the fence write times out while A\'s transaction stays open ===')
    me.cursor().execute("UPDATE topo_run_mark SET owner='A:2:y' WHERE id=1")
    a = connect()
    a.autocommit = False
    cura = a.cursor()
    cura.execute('SELECT owner FROM topo_run_mark WHERE id=1 FOR UPDATE')
    cura.fetchall()
    before = fp()
    mark = log_size()
    # task 194 (D103 item 7): the row of the run that finished before (scenario 2: done, with its summary) must come back as it was
    row_before = run_row()
    check(row_before['status'] == 'done' and row_before['summary'], 'the row before the take is a finished run with its summary', row_before)
    request()
    check(until(lambda: 'could not write the fence' in log_since(mark), 60, 0.1), 'after the wait (6 s) the run did not start (the log says so)')
    check(until(lambda: run_row()['owner'] == '' and int(run_row()['requested_at']) > 0, 10, 0.1), 'the lease is free and the request is back', run_row())
    r = run_row()
    columns = ('status', 'started_at', 'finished_at', 'started_by', 'started_reason', 'run_id', 'error', 'summary', 'heartbeat')
    check(all(r[c] == row_before[c] for c in columns), 'every column of the last run is as before the take (status, start, end, started_by, started_reason, run_id, error, summary): no `interrupted`, no new text',
          {c: (row_before[c], r[c]) for c in columns if r[c] != row_before[c]})
    check(r['requested_reason'] == 'user', 'the request is back with its reason', r)
    api = cf.api.call('topologyrun.get', {'output': 'extend'})
    check(api['status'] == '1', 'topologyrun.get: status 1 (requested): the request that came back waits', api['status'])
    after = fp()
    d = [e for t in ('nodes', 'keys', 'edges', 'observations', 'run_input') for e in cf.diff(before[t], after[t], t)]
    check(fence() == 'A:2:y' and not d, 'the fence is still A\'s and nothing was written to the model', [fence(), d[:3]])
    check('could not write the fence' in log_since(mark), 'the log has the line "could not write the fence"')
    a.rollback()
    a.close()
    check(until(lambda: run_row()['status'] == 'done', 900, 1), 'A ends its step: the next poll takes the request that came back and the run completes (done)', run_row())
finally:
    server_stop()
    server_start({})
    print('\nthe server is started again without the failpoint', flush=True)

print(('\n%d of %d check(s) FAILED' % (failed, checks)) if failed else ('\nALL OK (%d checks)' % checks))
sys.exit(1 if failed else 0)
