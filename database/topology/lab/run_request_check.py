#!/usr/bin/env python3
"""Task 159 parts 2 and 3 (model 2.146 §6.1 "Requests and the executor"; D44): the server asks for a run. On the lab, with the server built from the tree and started with a short TopologyRunPeriod
(300 s in the check below; the default is 3600), through the API of Zabbix (ZBX_TOKEN), `zabbix_sender` and the table `topo_run` only:
  1. a new snapshot (a trapper rule with its first value) sets the request with the reason `data`;
  2. the same rows again (a later clock, the same rows_hash) set nothing (§5.5 rule 5);
  3. other rows set `data` again;
  4. a change of the topology type of the rule deletes the snapshot (§5.5 rule 6): the frontend's API code sets `data` (the server does not write that one);
  5. the timer: a request that waits with the reason `data` becomes `timer` within one period, its time stays (a stronger reason replaces a weaker one), and with no request one is made.
The check makes a host RUNREQ-CHECK with one rule and removes it in a `finally`; the run row is put back as it was. Needs ZBX_TOKEN, bin/zabbix_sender and the server with TopologyRunPeriod=300.
Exit code 1 when a check fails.
Since server/033 a `data` request is written by the LLD manager after TopologySettleTime of quiet and the topology manager takes it at once, so the check keeps the automatic runs
stopped (`automatic_runs_stopped`, put back at the end) and waits longer than TopologySettleTime (TOPOLOGY_SETTLE_TIME, default 30) before it says that there is no request."""
import json, os, subprocess, sys, time, urllib.request

if not os.environ.get('ZBX_TOKEN'):
    print('ZBX_TOKEN is needed')
    sys.exit(2)
URL = os.environ.get('ZBX_URL', 'http://localhost/zabbix/ui/api_jsonrpc.php')
HERE = os.path.dirname(os.path.abspath(__file__))
SENDER = os.path.join(HERE, '..', '..', '..', 'bin', 'zabbix_sender')
HOST, KEY = 'RUNREQ-CHECK', 'runreq.check'
PERIOD = int(os.environ.get('TOPOLOGY_RUN_PERIOD', '300'))
SETTLE = int(os.environ.get('TOPOLOGY_SETTLE_TIME', '30'))
failed = 0


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)))
    failed += 0 if condition else 1


def sql(statement):
    return subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', statement], capture_output=True, text=True).stdout.rstrip('\n')


def api(method, params):
    request = urllib.request.Request(URL, json.dumps({'jsonrpc': '2.0', 'method': method, 'params': params, 'id': 1}).encode(),
                                     {'Content-Type': 'application/json-rpc', 'Authorization': 'Bearer ' + os.environ['ZBX_TOKEN']})
    answer = json.load(urllib.request.urlopen(request))
    if 'error' in answer:
        raise RuntimeError('%s: %s' % (method, answer['error']))
    return answer['result']


def request_row():
    out = sql("SELECT requested_at, requested_reason, requested_by FROM topo_run WHERE id = 1").split('\t')
    return {'at': int(out[0]), 'reason': out[1], 'by': out[2] if len(out) > 2 else ''}


def clear():
    sql("UPDATE topo_run SET requested_at = 0, requested_reason = '', requested_by = '' WHERE id = 1")


def row_json(name):
    return '[{"{#IFINDEX}":"1","{#REM_SYSNAME}":"%s","{#REM_CHASSIS}":"aa:bb:cc:00:00:01","{#REM_CHASSIS_TYPE}":"macAddress"}]' % name


def send(clock, value):
    path = '/tmp/runreq_check_%d.txt' % os.getpid()
    with open(path, 'w') as f:
        f.write('%s\t%s\t%d\t%s\n' % (HOST, KEY, clock, value))
    try:
        for _ in range(40):
            out = subprocess.run([SENDER, '-z', '127.0.0.1', '-p', '10051', '-T', '-i', path], capture_output=True, text=True).stdout
            if 'processed: 1' in out:
                return True
            time.sleep(3)
        return False
    finally:
        os.unlink(path)


def generations():
    """The generation of every topology snapshot: it grows when other rows are stored."""
    return dict(line.split('\t') for line in sql('SELECT itemid, generation FROM topo_lld_snapshot').split('\n') if line)


def wait_request(reason, seconds=SETTLE + 45):
    end = time.time() + seconds
    while time.time() < end:
        row = request_row()
        if row['at'] > 0 and (reason is None or row['reason'] == reason):
            return row
        time.sleep(1)
    return request_row()


saved = sql("SELECT requested_at, requested_by, requested_reason FROM topo_run WHERE id = 1").split('\t')


def server_run_period():
    """TopologyRunPeriod of the running zabbix_server: its config file is the -c of its command line (ZBX_SERVER_CONF names it when there is none); the default is 3600. None: no server or no file."""
    conf = os.environ.get('ZBX_SERVER_CONF')
    if not conf:
        for pid in os.listdir('/proc'):
            if not pid.isdigit():
                continue
            try:
                args = open('/proc/%s/cmdline' % pid, 'rb').read().split(b'\0')
            except OSError:
                continue
            if args and os.path.basename(args[0].decode(errors='replace')) == 'zabbix_server' and b'-c' in args:
                conf = args[args.index(b'-c') + 1].decode()
                break
    if not conf or not os.path.exists(conf):
        return None
    period = 3600
    for line in open(conf):
        if line.strip().startswith('TopologyRunPeriod='):
            period = int(line.split('=', 1)[1].strip())
    return period


if server_run_period() not in (None, PERIOD):
    print('the server runs with TopologyRunPeriod=%s; this check needs TopologyRunPeriod=%d (part 5 waits for the timer): set it in the server config, restart the server, run again' % (server_run_period(), PERIOD))
    sys.exit(2)
group_id = host_id = rule_id = None
stopped = sql('SELECT automatic_runs_stopped FROM topo_run WHERE id = 1')
sql('UPDATE topo_run SET automatic_runs_stopped = 1 WHERE id = 1')
try:
    clear()
    group_id = api('hostgroup.create', {'name': 'RUNREQ-CHECK-GROUP'})['groupids'][0]
    host_id = api('host.create', {'host': HOST, 'groups': [{'groupid': group_id}]})['hostids'][0]
    rule_id = api('discoveryrule.create', {'hostid': host_id, 'name': 'Run request check', 'key_': KEY, 'type': 2})['itemids'][0]
    api('topologyprototype.create', [{'itemid': rule_id, 'sections': [{'section': 2}]}])      # a topology rule: a rule with a topology prototype
    now = int(time.time())

    print('=== 1. a new snapshot: the server asks for a run with the reason `data` ===')
    check(send(now, row_json('runreq-a')), 'the first value of the rule is sent')
    row = wait_request('data')
    if row['reason'] == 'timer':      # a `timer` request is stronger than `data` and hides it: try once more with other rows
        clear()
        check(send(now + 10, row_json('runreq-a0')), 'other rows are sent (a tick of the timer masked the first)')
        row = wait_request('data')
        check(send(now + 15, row_json('runreq-a')), 'the first rows again')
        time.sleep(SETTLE + 12)
    check(row['at'] > 0 and row['reason'] == 'data' and row['by'] == '', 'the request is set with the reason `data` (no user)', row)

    print('=== 2. the same rows again: no request (§5.5 rule 5) ===')
    clear()
    before = generations()
    check(send(now + 20, row_json('runreq-a')), 'the same rows, a later clock, are sent')
    time.sleep(SETTLE + 12)
    # task 176: with TopologyRunPeriod=300 a tick of the timer can fall in this section and make a `timer` request: only a `data` request would come from the rows
    after = generations()
    others = [i for i in after if i != rule_id and before.get(i) != after[i]]      # a running stand can store other rows of its own meanwhile
    check(after[rule_id] == before[rule_id] and (request_row()['reason'] != 'data' or others),
          'no `data` request of this rule: the same rows_hash only moves the clock', [request_row(), before.get(rule_id), after.get(rule_id), others])

    print('=== 3. other rows: `data` again ===')
    for attempt, (clock, name) in enumerate(((now + 40, 'runreq-b'), (now + 50, 'runreq-b2'))):
        clear()
        check(send(clock, row_json(name)), 'other rows are sent' + (' (again: a tick of the timer masked the first)' if attempt else ''))
        row = wait_request('data')
        if row['reason'] != 'timer':      # a `timer` request is stronger than `data` and hides it: try once more
            break
    check(row['at'] > 0 and row['reason'] == 'data', 'the request is set with the reason `data`', row)
    first_at = row['at']
    check(send(now + 70, row_json('runreq-c')), 'more other rows are sent while the request waits')
    time.sleep(SETTLE + 8)
    check(request_row()['at'] == first_at, 'one request at a time: its time stays (many changed snapshots give one request)', request_row())

    print('=== 4. a change of the sections deletes the snapshot: the frontend sets `data` (§5.5 rule 6) ===')
    clear()
    api('topologyprototype.update', [{'topology_prototypeid': api('topologyprototype.get', {'output': ['topology_prototypeid'], 'discoveryids': [rule_id]})[0]['topology_prototypeid'], 'sections': [{'section': 1}]}])
    row = request_row()
    check(row['at'] > 0 and row['reason'] == 'data', 'the request is set with the reason `data` by the API call', row)
    check(sql("SELECT COUNT(*) FROM topo_lld_snapshot WHERE itemid = %s" % rule_id) == '0', 'and the snapshot of the rule is gone')

    print('=== 5. the timer (TopologyRunPeriod=%d s): a waiting `data` request becomes `timer`, its time stays ===' % PERIOD)
    clear()
    sql("UPDATE topo_run SET requested_at = %d, requested_reason = 'data' WHERE id = 1" % int(time.time()))
    waiting = request_row()
    row = wait_request('timer', PERIOD + 20)
    check(row['reason'] == 'timer' and row['at'] == waiting['at'], 'within one period the timer makes the reason `timer`; the time of the request stays', [waiting, row])
    clear()
    row = wait_request('timer', PERIOD + 20)
    check(row['at'] > 0 and row['reason'] == 'timer', 'with no request one is made: `timer`, also without new data', row)
finally:
    for step in (lambda: api('host.delete', [host_id]) if host_id else None, lambda: api('hostgroup.delete', [group_id]) if group_id else None):
        try:
            step()
        except Exception as error:
            print('  cleanup:', error)
    sql("UPDATE topo_run SET automatic_runs_stopped = %s WHERE id = 1" % stopped)
    sql("UPDATE topo_run SET requested_at = %s, requested_by = '%s', requested_reason = '%s' WHERE id = 1" % (saved[0], saved[1] if len(saved) > 1 else '', saved[2] if len(saved) > 2 else ''))
print('\nALL OK' if not failed else '\n%d FAILED' % failed)
sys.exit(1 if failed else 0)
