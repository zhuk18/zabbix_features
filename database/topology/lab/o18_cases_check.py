#!/usr/bin/env python3
"""Task 176 level 3 (FR-C O-18; model 2.159, 2.160 §6.1; cases C-295, C-296, C-303): the alarms of the internal item on the real paths that task 173 did not check, on the copy of the run row
that timer #1 keeps (task 176 part 3).

The items are on a lab host lab176-o18 with an interval of 5 s (the template has 1 m), with the triggers of the template; the trigger of C-295 has a shorter threshold, 60 s instead of 10 minutes (the
case allows it). The template Zabbix server health of the tree is imported first (configuration.import of templates/app/zabbix_server/template_app_zabbix_server.yaml), and its two new items
(devices_created, links_superseded) are checked on the host that has the template.
  --c295-c296 (R1 up): C-295: the worker stopped, a `user` request made through the page (topology.ingest.run, the Super admin of ZBX_UI_USER): request_wait grows, the trigger fires after 60 s; the worker
              started: the run takes the request, the item is 0, the problem is resolved. C-296: the worker started with --memory-limit 8M (an R1 run needs about 10 MB): the run of a `user` request
              dies of the memory limit, the status is 3 (error) and "Last topology run failed" fires; the worker started again with the default limit: the next run ends done (2) and resolves it.
  --c303     (the office stand down; scenario S14 of the default lab): three cables move in one step and the run supersedes three links: links_superseded 3 and a trigger links_superseded > 2 fires;
              the run again with no change: links_superseded 0 and the problem resolves (once: one problem event).
The worker is left stopped. Needs ZBX_TOKEN (and ZBX_UI_USER, ZBX_UI_PASSWORD for C-295, C-296). Exit code 1 when a check fails."""
import json, os, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
from zapi import Api, Session   # noqa: E402

api = Api(os.environ['ZBX_TOKEN'])
WORKER = os.path.join(HERE, 'setup', 'topology-worker.sh')
LABSIM = [os.path.expanduser('~/work/labenv/bin/python'), '-m', 'labsim']
failed = 0


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)[:500]), flush=True)
    failed += 0 if condition else 1


def sql(q):
    return [l.split('\t') for l in subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', q], capture_output=True, text=True, check=True).stdout.splitlines() if l]


def worker(action, opts=''):
    env = dict(os.environ, TOPOLOGY_WORKER_OPTS=('--worker-poll 2 --worker-min-interval 0 ' + opts).strip())
    return subprocess.run(['bash', WORKER, action], capture_output=True, text=True, env=env).stdout.strip()


def value(itemid, want, wait=90):
    end = time.time() + wait
    r = None
    while time.time() < end:
        r = api.call('item.get', {'itemids': [itemid], 'output': ['lastvalue', 'lastclock', 'state', 'error']})[0]
        if r['lastclock'] != '0' and r['state'] == '0' and want(int(r['lastvalue'])):
            return r
        time.sleep(2)
    return r


def problem(trigid, want, wait=120):
    end = time.time() + wait
    while time.time() < end:
        if (len(api.call('problem.get', {'objectids': [trigid], 'output': ['eventid']})) > 0) == want:
            return True
        time.sleep(3)
    return False


def page_request():
    web = Session(os.environ['ZBX_UI_USER'], os.environ['ZBX_UI_PASSWORD'])
    return web.post('topology.ingest.run', {})


# the template of the tree in the database
yaml = open(os.path.join(REPO, 'templates', 'app', 'zabbix_server', 'template_app_zabbix_server.yaml')).read()
rules = {k: {'createMissing': True, 'updateExisting': True} for k in ('templates', 'items', 'triggers', 'valueMaps', 'discoveryRules', 'graphs', 'httptests', 'templateDashboards')}
ok, answer = api.try_call('configuration.import', {'format': 'yaml', 'source': yaml, 'rules': rules})
check(ok, 'the template Zabbix server health of the tree is imported', answer)
tpl = api.call('template.get', {'output': ['templateid'], 'filter': {'host': 'Zabbix server health'}})
keys = {i['key_'] for i in api.call('item.get', {'output': ['key_'], 'templateids': [tpl[0]['templateid']], 'search': {'key_': 'topology'}})} if tpl else set()
check({'zabbix[topology,devices_created]', 'zabbix[topology,links_superseded]'} <= keys, 'the template has the items devices_created and links_superseded (and no trigger on them)', sorted(keys))
trig = api.call('trigger.get', {'output': ['description'], 'templateids': [tpl[0]['templateid']], 'search': {'expression': 'topology,links_superseded'}, 'expandExpression': True}) if tpl else []
check(trig == [], 'no trigger on links_superseded in the template (the user sets one)', trig)

for h in api.call('host.get', {'output': ['hostid'], 'filter': {'host': ['lab176-o18']}}):
    api.call('host.delete', [h['hostid']])
group = api.call('hostgroup.get', {'output': ['groupid'], 'filter': {'name': 'Test'}})[0]['groupid']
hostid = api.call('host.create', {'host': 'lab176-o18', 'groups': [{'groupid': group}]})['hostids'][0]
saved_run = sql("select requested_at, requested_by, requested_reason from topo_run where id = 1")[0]
try:
    items = {m: api.call('item.create', {'name': 'lab176 ' + m, 'key_': 'zabbix[topology,%s]' % m, 'hostid': hostid, 'type': 5, 'value_type': 3, 'delay': '5s'})['itemids'][0]
             for m in ('request_wait', 'status', 'devices_created', 'links_superseded')}
    t_wait = api.call('trigger.create', {'description': 'lab176 runs do not start', 'expression': 'last(/lab176-o18/zabbix[topology,request_wait])>60', 'priority': 3})['triggerids'][0]
    t_fail = api.call('trigger.create', {'description': 'lab176 last run failed', 'expression': 'last(/lab176-o18/zabbix[topology,status])=3', 'recovery_mode': 1,
                                         'recovery_expression': 'last(/lab176-o18/zabbix[topology,status])=2', 'priority': 2})['triggerids'][0]
    t_big = api.call('trigger.create', {'description': 'lab176 large change', 'expression': 'last(/lab176-o18/zabbix[topology,links_superseded])>2', 'priority': 2})['triggerids'][0]
    time.sleep(70)      # the configuration cache gets the new items (CacheUpdateFrequency)

    if '--c295-c296' in sys.argv:
        print('=== C-295: the worker is stopped, a user request waits ===')
        worker('stop')
        check(worker('status').startswith('not running') or 'stopped' in worker('status') or 'not' in worker('status'), 'the worker is stopped', worker('status'))
        sql("update topo_run set requested_at = 0, requested_reason = '', requested_by = '' where id = 1")
        answer = page_request()
        row = sql("select requested_at, requested_reason, requested_by from topo_run where id = 1")[0]
        check(row[0] != '0' and row[1] == 'user', 'the page makes a `user` request (by %s)' % row[2], [answer, row])
        r1 = value(items['request_wait'], lambda v: v > 0)
        r2 = value(items['request_wait'], lambda v: v > int(r1['lastvalue']) + 10, wait=60)
        check(int(r2['lastvalue']) > int(r1['lastvalue']), 'request_wait grows from the request (%s s, then %s s)' % (r1['lastvalue'], r2['lastvalue']), [r1, r2])
        check(problem(t_wait, True, wait=150), 'the trigger "Topology runs do not start" (threshold 60 s for the lab) fires')
        print(worker('start'))
        r = value(items['request_wait'], lambda v: v == 0, wait=120)
        check(int(r['lastvalue']) == 0, 'the worker takes the request: request_wait 0', r)
        check(problem(t_wait, False), 'the problem is resolved')
        r = value(items['status'], lambda v: v == 2)
        check(r['lastvalue'] == '2', 'the run ended done (status 2)', r)

        print('=== C-296: a run that really fails (the memory limit) ===')
        worker('stop')
        print(worker('start', '--memory-limit 8M'))
        page_request()
        r = value(items['status'], lambda v: v == 3, wait=120)
        row = sql("select status, left(coalesce(error, ''), 160) from topo_run where id = 1")[0]
        check(r['lastvalue'] == '3', 'the run with --memory-limit 8M ends with an error: status 3 (the row: %s, "%s")' % (row[0], row[1]), [r, row])
        log = subprocess.run(['tail', '-30', '/tmp/topology-worker.log'], capture_output=True, text=True).stdout
        check('memory' in (row[1] + log).lower(), 'the cause is the memory limit (the error of the row or the log of the worker)', [row, log[-600:]])
        check(problem(t_fail, True), 'the trigger "Last topology run failed" fires')
        worker('stop')
        print(worker('start'))
        page_request()
        r = value(items['status'], lambda v: v == 2, wait=120)
        check(r['lastvalue'] == '2', 'the next run with the default limit ends done (status 2)', r)
        check(problem(t_fail, False), 'the problem is resolved by the run that ended done')
        worker('stop')

    if '--c303' in sys.argv:
        print('=== C-303: three cables move (scenario S14 of the default lab) ===')
        out = subprocess.run(LABSIM + ['show', 'S14', '--step', '1', '--reset'], cwd=HERE, capture_output=True, text=True, timeout=1800)
        check(out.returncode == 0, 'labsim show S14 --step 1 --reset', out.stdout[-800:] + out.stderr[-800:])
        summary = json.loads(sql("select summary from topo_run where id = 1")[0][0])
        r1 = value(items['links_superseded'], lambda v: v == 3)
        r2 = value(items['devices_created'], lambda v: v == int(summary.get('devices_created', -1)))
        check(r1['lastvalue'] == '3', 'links_superseded is 3 after the run of the step', r1)
        check(r2['lastvalue'] == str(summary.get('devices_created')), 'devices_created is the number of the run summary (%s)' % summary.get('devices_created'), r2)
        check(problem(t_big, True), 'a trigger on links_superseded > 2 fires')
        out = subprocess.run(LABSIM + ['show', 'S14', '--step', '1', '--ingest-only'], cwd=HERE, capture_output=True, text=True, timeout=600)
        check(out.returncode == 0, 'the run again with no change (labsim show --ingest-only)', out.stdout[-500:] + out.stderr[-500:])
        r1 = value(items['links_superseded'], lambda v: v == 0)
        r2 = value(items['devices_created'], lambda v: v == 0)
        check(r1['lastvalue'] == '0' and r2['lastvalue'] == '0', 'after the second run both are 0', [r1, r2])
        check(problem(t_big, False), 'the problem is resolved')
        events = api.call('event.get', {'objectids': [t_big], 'output': ['eventid', 'value'], 'value': 1})
        check(len(events) == 1, 'the trigger fired once (one problem event)', events)
        subprocess.run(LABSIM + ['down'], cwd=HERE, capture_output=True, text=True)
finally:
    worker('stop')
    api.try_call('host.delete', [hostid])
    sql("update topo_run set requested_at = %s, requested_by = '%s', requested_reason = '%s' where id = 1" % tuple(saved_run)) if '--c295-c296' not in sys.argv else \
        sql("update topo_run set requested_at = 0, requested_by = '', requested_reason = '' where id = 1")
print('\n%s' % ('ALL OK' if not failed else '%d FAILED' % failed))
sys.exit(1 if failed else 0)
