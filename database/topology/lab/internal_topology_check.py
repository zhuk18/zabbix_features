#!/usr/bin/env python3
"""Task 173 (D55; model §6.1 "Internal item"; FR-C O-18): zabbix[topology,<mode>] and the timer, on R1, by API token. Part A (fast): every mode returns the value of the run row; a wrong mode is
not supported; the three triggers fire and resolve (the third: the mode stopped, topology-10 §7.1 item 6) (thresholds are the real ones: the row is set to the state by SQL, the item interval is 5 s on the check host); an item on a host
monitored by a proxy is not evaluated by the server. Part B (about 12 minutes, needs the server started with TopologyRunPeriod=300 and the worker stopped): with all topology rules disabled the
timer makes no `timer` request for two periods; with one rule enabled again the next period makes a request.
Task 176 (D59, D60; model 2.159, 2.160 §6.1): the item reads the copy of the run row that timer #1 keeps in the configuration cache every 5 seconds, and opens no database connection (part A
counts the connections of the database while the items are checked every 5 s and the check makes no call); the modes devices_created and links_superseded give the numbers of the summary of the last
run that ended done (0 before the first; kept while a run works and after a run that failed; the next run done replaces them).
Needs ZBX_TOKEN. Makes a host, items, a proxy and triggers and removes them; puts the rules and the run row back. Exit code 1 when a check fails."""
import json, os, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
from zapi import *   # noqa: E402
api = Api(os.environ['ZBX_TOKEN'])
failed = 0
PART_B = '--no-timer' not in sys.argv
PERIOD = 300


def check(c, t, d=None):
    global failed
    print(('  ok: ' if c else '  FAIL: ') + t + ('' if c else ' ' + json.dumps(d, default=str)[:300]))
    failed += 0 if c else 1


def sql(q):
    return [l.split('\t') for l in subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', q], capture_output=True, text=True, check=True).stdout.splitlines() if l]


def sqlx(q):
    subprocess.run(['mysql', '-uzabbix', 'zabbix', '-e', q], capture_output=True, text=True, check=True)


def last(itemid, wait=40, want=None):
    end = time.time() + wait
    v = None
    while time.time() < end:
        r = api.call('item.get', {'itemids': [itemid], 'output': ['lastvalue', 'lastclock', 'state', 'error']})[0]
        v = r
        if r['lastclock'] != '0' and (want is None or r['lastvalue'] == want or (callable(want) and want(r['lastvalue']))):
            return r
        time.sleep(2)
    return v


def problems(trigid):
    return len(api.call('problem.get', {'objectids': [trigid], 'output': ['eventid']}))


def wait_problem(trigid, want, wait=60):
    end = time.time() + wait
    while time.time() < end:
        if (problems(trigid) > 0) == want:
            return True
        time.sleep(3)
    return False


saved_rows = {r[0]: r[1] for r in sql("select itemid, status from items i where flags = 1 and exists (select 1 from topology_prototype tp where tp.itemid = i.itemid)")}
saved_run = sql("select requested_at, requested_by, requested_reason, status, finished_at, executor_seen_at, owner, heartbeat, run_id from topo_run where id = 1")[0]
# --raw: the summary as stored (the batch output of mysql escapes a backslash), restored as an SQL literal at the end
saved_stopped = sql("select automatic_runs_stopped from topo_run where id = 1")[0][0]
saved_summary = subprocess.run(['mysql', '-N', '--raw', '-uzabbix', 'zabbix', '-e', "select coalesce(summary, 'NULL') from topo_run where id = 1"], capture_output=True, text=True, check=True).stdout.rstrip('\n')
hostid = proxy = pxhost = None
try:
    for h in api.call('host.get', {'output': ['hostid'], 'search': {'host': 'lab173'}, 'startSearch': True}):
        api.try_call('host.delete', [h['hostid']])
    group = api.call('hostgroup.get', {'output': ['groupid'], 'filter': {'name': 'Test'}})[0]['groupid']
    hostid = api.call('host.create', {'host': 'lab173-srv', 'groups': [{'groupid': group}]})['hostids'][0]
    if '--only-timer' not in sys.argv:
        items = {}
        for mode in ('request_wait', 'status', 'lastrun', 'executor_lastaccess', 'devices_created', 'links_superseded', 'stopped', ''):
            key = 'zabbix[topology,%s]' % mode if mode else 'zabbix[topology]'
            items[mode or 'default'] = api.call('item.create', {'name': 'lab173 ' + (mode or 'default'), 'key_': key, 'hostid': hostid, 'type': 5, 'value_type': 3, 'delay': '5s'})['itemids'][0]
        items['wrong'] = api.call('item.create', {'name': 'lab173 wrong', 'key_': 'zabbix[topology,nonsense]', 'hostid': hostid, 'type': 5, 'value_type': 3, 'delay': '5s'})['itemids'][0]
        t_wait = api.call('trigger.create', {'description': 'lab173 runs do not start', 'expression': 'last(/lab173-srv/zabbix[topology,request_wait])>10m', 'priority': 3})['triggerids'][0]
        t_fail = api.call('trigger.create', {'description': 'lab173 last run failed', 'expression': 'last(/lab173-srv/zabbix[topology,status])=3', 'recovery_mode': 1, 'recovery_expression': 'last(/lab173-srv/zabbix[topology,status])=2', 'priority': 2})['triggerids'][0]

        t_stop = api.call('trigger.create', {'description': 'lab173 runs stopped', 'expression': 'last(/lab173-srv/zabbix[topology,stopped])=1', 'priority': 4})['triggerids'][0]

        if '--only-timer' in sys.argv:
            items = {}
        print('=== every mode returns the value of the run row ===')
        sqlx("update topo_run set requested_at = 0, requested_reason = '', requested_by = '', status = 'done', finished_at = 1700000123, executor_seen_at = 1700000456, owner = '', heartbeat = 0 where id = 1")
        r = last(items['request_wait'], want='0')
        check(r['lastvalue'] == '0' and r['state'] == '0', 'request_wait is 0 without a request', r)
        r = last(items['default'], want='0')
        check(r['lastvalue'] == '0', 'no mode: the default is request_wait', r)
        r = last(items['status'], want='2')
        check(r['lastvalue'] == '2', 'status: done is 2', r)
        r = last(items['lastrun'], want='1700000123')
        check(r['lastvalue'] == '1700000123', 'lastrun is finished_at', r)
        r = last(items['executor_lastaccess'], want='1700000456')
        check(r['lastvalue'] == '1700000456', 'executor_lastaccess is executor_seen_at', r)
        r = last(items['wrong'], wait=15)
        check(r['state'] == '1' and 'Invalid second parameter' in r['error'], 'a wrong mode is not supported', r)
        sqlx("update topo_run set requested_at = unix_timestamp() - 100 where id = 1")
        r = last(items['request_wait'], want=lambda v: 95 <= int(v) <= 140)
        check(95 <= int(r['lastvalue']) <= 140, 'request_wait is now minus requested_at (about 100)', r)
        for state, want in (('idle', '0'), ('running', '1'), ('error', '3'), ('done', '2')):
            sqlx("update topo_run set status = '%s', heartbeat = unix_timestamp() where id = 1" % state)
            r = last(items['status'], want=want)
            check(r['lastvalue'] == want, 'status %s is %s' % (state, want), r)
        sqlx("update topo_run set status = 'running', heartbeat = unix_timestamp() - 200 where id = 1")
        r = last(items['status'], want='3')
        check(r['lastvalue'] == '3', 'status running with a heartbeat older than 120 s is an error (3)', r)

        print('=== the counters of the last run that ended (2.159) ===')
        def run_row(status, run_id, summary):
            sqlx("update topo_run set status = '%s', heartbeat = unix_timestamp(), run_id = '%s', summary = %s where id = 1" % (status, run_id, 'NULL' if summary is None else "'%s'" % json.dumps(summary)))
        # task 181 (D88): the summary also has the numbers of the new modes (links_created, reporters_skipped as a map by reason, the observations per outcome): the old modes give what they gave
        run_row('done', 'lab176a', {'devices_created': 7, 'links_superseded': 3, 'links_created': 9, 'reporters_skipped': {'error': 1}, 'observations': {'applied': 40, 'conflict': 2}})
        r1, r2 = last(items['devices_created'], want='7'), last(items['links_superseded'], want='3')
        check(r1['lastvalue'] == '7' and r2['lastvalue'] == '3', 'a run that ended done: devices_created 7, links_superseded 3 from its summary', [r1, r2])
        run_row('running', 'lab176b', None)
        r = last(items['status'], want='1')
        time.sleep(12)
        r1, r2 = last(items['devices_created']), last(items['links_superseded'])
        check(r1['lastvalue'] == '7' and r2['lastvalue'] == '3', 'while the next run works (no summary in the row): the numbers of the run before stay', [r1, r2])
        run_row('error', 'lab176b', {'devices_created': 1, 'links_superseded': 0, 'links_created': 5, 'reporters_skipped': {'error': 9}, 'observations': {'applied': 1}})
        r = last(items['status'], want='3')
        time.sleep(12)
        r1, r2 = last(items['devices_created']), last(items['links_superseded'])
        check(r1['lastvalue'] == '7' and r2['lastvalue'] == '3', 'a run that ended with an error does not change them: the numbers of the last run done stay (Dima, answer 2 of report 176)', [r1, r2])
        run_row('done', 'lab176c', {'links_created': 2})
        r1, r2 = last(items['devices_created'], want='0'), last(items['links_superseded'], want='0')
        check(r1['lastvalue'] == '0' and r2['lastvalue'] == '0', 'a summary without the keys: 0', [r1, r2])
        run_row('done', 'lab176d', {'devices_created': 2, 'links_superseded': 5})
        changed = time.time()
        r = last(items['links_superseded'], want='5', wait=30)
        check(r['lastvalue'] == '5' and int(r['lastclock']) - changed <= 5 + 5 + 3, 'the copy follows the row within the 5 s of timer #1 and the 5 s of the item (%.0f s)' % (int(r['lastclock']) - changed), r)

        print('=== no database connection at the check (D60 item 2) ===')
        def connections():
            return int(sql("show global status like 'Connections'")[0][1])
        time.sleep(5)
        c0, t0 = connections(), time.time()
        time.sleep(60)
        c1 = connections()
        checks = 8 * int((time.time() - t0) / 5)
        # each check of task 173 opened one connection: about 96 in a minute for these eight items; the frontend, the API and this check also connect (one connection each mysql command)
        check(c1 - c0 < checks / 2, '%d connections of the database in %.0f s while the eight items were checked about %d times (task 173: one connection for each check)' % (c1 - c0, time.time() - t0, checks), [c0, c1])

        print('=== the triggers ===')
        sqlx("update topo_run set status = 'done', heartbeat = 0, requested_at = unix_timestamp() - 700 where id = 1")
        check(wait_problem(t_wait, True), 'request_wait over 10 minutes: "Topology runs do not start" fires')
        sqlx("update topo_run set requested_at = 0 where id = 1")
        check(wait_problem(t_wait, False), 'the request is taken: it resolves')
        sqlx("update topo_run set status = 'error' where id = 1")
        check(wait_problem(t_fail, True), 'status error: "Last topology run failed" fires')
        sqlx("update topo_run set status = 'idle' where id = 1")
        time.sleep(12)
        check(problems(t_fail) > 0, 'status idle (0) does not resolve it (recovery needs done)')
        sqlx("update topo_run set status = 'done' where id = 1")
        check(wait_problem(t_fail, False), 'status done (2): it resolves')

        sqlx("update topo_run set automatic_runs_stopped = 1 where id = 1")
        r = last(items['stopped'], want='1')
        check(r['lastvalue'] == '1' and wait_problem(t_stop, True), 'runs stopped after a crash: stopped is 1 and the trigger fires', r)
        sqlx("update topo_run set automatic_runs_stopped = 0 where id = 1")
        r = last(items['stopped'], want='0')
        check(r['lastvalue'] == '0' and wait_problem(t_stop, False), 'the stop ends: stopped is 0 and it resolves', r)

        print('=== a host monitored by a proxy ===')
        proxy = api.call('proxy.create', {'name': 'lab173-proxy', 'operating_mode': 0})['proxyids'][0]
        pxhost = api.call('host.create', {'host': 'lab173-px', 'groups': [{'groupid': group}], 'monitored_by': 1, 'proxyid': proxy})['hostids'][0]
        pxitem = api.call('item.create', {'name': 'lab173 px', 'key_': 'zabbix[topology,status]', 'hostid': pxhost, 'type': 5, 'value_type': 3, 'delay': '5s'})['itemids'][0]
        time.sleep(25)
        r = api.call('item.get', {'itemids': [pxitem], 'output': ['lastclock', 'state', 'error']})[0]
        check(r['lastclock'] == '0', 'the item is not evaluated by the server (the proxy has to: it does not know the key, so it is not supported there; no proxy runs in the lab)', r)

    if PART_B:
        print('=== the timer (about 12 minutes; the server period is %d s, the worker is stopped) ===' % PERIOD)
        sqlx("update topo_run set requested_at = 0, requested_by = '', requested_reason = '' where id = 1")
        ids = ','.join(saved_rows)
        sqlx("update items set status = 1 where itemid in (%s)" % ids)
        # the cache learns of the change at its next sync (CacheUpdateFrequency)
        time.sleep(150)      # the cache sync on this loaded VM takes up to a minute; a tick before it still sees the rules
        sqlx("update topo_run set requested_at = 0, requested_by = '', requested_reason = '' where id = 1")
        start = time.time()
        waited = []
        while time.time() - start < 2 * PERIOD + 40:
            row = sql("select requested_at, requested_reason from topo_run where id = 1")[0]
            if row[0] != '0':
                waited.append(row)
                break
            time.sleep(10)
        check(not waited, 'all topology rules disabled: no timer request for two periods (%d s watched)' % (time.time() - start), waited)
        # a rule of a monitored host (task 176: the smallest itemid is a rule of the template Topology by SNMP, whose host is a template: enabling it makes no topology rule on a monitored host)
        one = sql("select min(i.itemid) from items i join hosts h on h.hostid = i.hostid where exists (select 1 from topology_prototype tp where tp.itemid = i.itemid) and i.flags = 1 and h.status = 0")[0][0]
        sqlx("update items set status = 0 where itemid = %s" % one)
        time.sleep(70)
        got = None
        start = time.time()
        while time.time() - start < PERIOD + 40:
            row = sql("select requested_at, requested_reason from topo_run where id = 1")[0]
            if row[0] != '0':
                got = row
                break
            time.sleep(10)
        check(got is not None and got[1] == 'timer', 'one rule enabled again: the next period makes a timer request', got)
finally:
    sqlx("update items set status = 0 where itemid in (%s)" % ','.join(k for k, v in saved_rows.items() if v == '0')) if saved_rows else None
    sqlx("update topo_run set requested_at = %s, requested_by = '%s', requested_reason = '%s', status = '%s', finished_at = %s, executor_seen_at = %s, owner = '%s', heartbeat = %s, run_id = '%s' where id = 1" % tuple(('' if v == 'NULL' else v) for v in saved_run))
    sqlx("update topo_run set automatic_runs_stopped = %s where id = 1" % saved_stopped)
    sqlx("update topo_run set summary = %s where id = 1" % ('NULL' if saved_summary == 'NULL' else "'" + saved_summary.replace('\\', '\\\\').replace("'", "\\'") + "'"))
    for h in (pxhost, hostid):
        if h:
            api.try_call('host.delete', [h])
    if proxy:
        api.try_call('proxy.delete', [proxy])
print('\n%s' % ('%d check(s) FAILED' % failed if failed else 'ALL OK'))
sys.exit(1 if failed else 0)
