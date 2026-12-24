#!/usr/bin/env python3
"""Task 181 (D88; requirements FR-C O-18; reconciliation service 0.5 §2 "Internal item"; model §6.11, §7.2): the numbers of each run as modes of zabbix[topology,<mode>,<outcome>], on R1, by API token.

Modes `links_created`, `reporters_skipped`, `discovered_links` (with an optional third parameter `<outcome>`: applied | device_only | conflict | ambiguous | local_port_unresolved | old_snapshot |
port_limit | shadowed; without it, all observations), from the summary of the last run that ended done, as `devices_created` and `links_superseded` (task 176); the copy that timer #1 keeps holds them.
  1. the real last run (R1): each mode gives the number of the summary that topologyrun.get (selectSummary) gives, and the old modes give theirs; with --cold-run a cold full run is made first
     (the topology tables are emptied, the snapshots stay; a run of the server), so that links_created and the outcomes are not all zero; R1 is restored with --reset afterwards;
  2. the numbers of a summary set in the run row: each outcome, all observations (the sum), `reporters_skipped` (the sum over its reasons; [] is 0), keys that the summary lacks are 0;
  3. a run that ends with an error does not change them (the numbers of the last run done stay), a run that works neither; the next run done replaces them;
  4. the key: an outcome with another mode, an unknown outcome and a fourth parameter are not supported with an error that names the parameter; an empty third parameter is all observations; the old modes
     (request_wait, status, lastrun, executor_lastaccess, devices_created, links_superseded) give what they gave.
Needs ZBX_TOKEN and R1 up. Makes a host with items (interval 5 s) and removes it; puts the run row back. Exit code 1 when a check fails."""
import json, os, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
from zapi import *   # noqa: E402
sys.path.insert(0, HERE)
from labsim import model, runner   # noqa: E402

api = Api(os.environ['ZBX_TOKEN'])
failed = 0
OUTCOMES = ['applied', 'device_only', 'conflict', 'ambiguous', 'local_port_unresolved', 'old_snapshot', 'port_limit', 'shadowed']
COLD = '--cold-run' in sys.argv


def check(c, t, d=None):
    global failed
    print(('  ok: ' if c else '  FAIL: ') + t + ('' if c else ' ' + json.dumps(d, default=str)[:400]), flush=True)
    failed += 0 if c else 1


def sql(q):
    return [l.split('\t') for l in subprocess.run(['mysql', '-N', '--raw', '-uzabbix', 'zabbix', '-e', q], capture_output=True, text=True, check=True).stdout.splitlines() if l]


def sqlx(q):
    subprocess.run(['mysql', '-uzabbix', 'zabbix', '-e', q], capture_output=True, text=True, check=True)


def last(itemid, want=None, wait=40):
    end = time.time() + wait
    v = None
    while time.time() < end:
        v = api.call('item.get', {'itemids': [itemid], 'output': ['lastvalue', 'lastclock', 'state', 'error']})[0]
        if v['lastclock'] != '0' and (want is None or v['lastvalue'] == want):
            return v
        time.sleep(2)
    return v


def unsupported(itemid, wait=25):
    end = time.time() + wait
    v = None
    while time.time() < end:
        v = api.call('item.get', {'itemids': [itemid], 'output': ['lastvalue', 'lastclock', 'state', 'error']})[0]
        if v['state'] == '1' and v['error']:
            return v
        time.sleep(2)
    return v


def run_row(status, run_id, summary):
    sqlx("update topo_run set status = '%s', heartbeat = unix_timestamp(), run_id = '%s', summary = %s where id = 1" %
         (status, run_id, 'NULL' if summary is None else "'%s'" % json.dumps(summary)))


saved_run = sql("select requested_at, requested_by, requested_reason, status, finished_at, executor_seen_at, owner, heartbeat, run_id from topo_run where id = 1")[0]
saved_summary = subprocess.run(['mysql', '-N', '--raw', '-uzabbix', 'zabbix', '-e', "select coalesce(summary, 'NULL') from topo_run where id = 1"], capture_output=True, text=True, check=True).stdout.rstrip('\n')
hostid = None
try:
    for h in api.call('host.get', {'output': ['hostid'], 'filter': {'host': 'lab181-srv'}}):
        api.try_call('host.delete', [h['hostid']])
    group = api.call('hostgroup.get', {'output': ['groupid'], 'filter': {'name': 'Test'}})[0]['groupid']
    hostid = api.call('host.create', {'host': 'lab181-srv', 'groups': [{'groupid': group}]})['hostids'][0]
    keys = {'links_created': 'zabbix[topology,links_created]', 'reporters_skipped': 'zabbix[topology,reporters_skipped]', 'observations': 'zabbix[topology,discovered_links]',
            'devices_created': 'zabbix[topology,devices_created]', 'links_superseded': 'zabbix[topology,links_superseded]', 'status': 'zabbix[topology,status]',
            'request_wait': 'zabbix[topology,request_wait]', 'lastrun': 'zabbix[topology,lastrun]', 'executor_lastaccess': 'zabbix[topology,executor_lastaccess]',
            'observations_empty': 'zabbix[topology,discovered_links,]'}
    for o in OUTCOMES:
        keys['obs_' + o] = 'zabbix[topology,discovered_links,%s]' % ('old_data' if o == 'old_snapshot' else o)
    bad = {'outcome_with_links_created': 'zabbix[topology,links_created,applied]', 'outcome_with_status': 'zabbix[topology,status,applied]', 'outcome_without_mode': 'zabbix[topology,,applied]',
           'unknown_outcome': 'zabbix[topology,discovered_links,nonsense]', 'upper_outcome': 'zabbix[topology,discovered_links,Applied]', 'fourth': 'zabbix[topology,discovered_links,applied,x]',
           'old_mode': 'zabbix[topology,observations]', 'old_outcome': 'zabbix[topology,discovered_links,old_snapshot]'}
    items = {n: api.call('item.create', {'name': 'lab181 ' + n, 'key_': k, 'hostid': hostid, 'type': 5, 'value_type': 3, 'delay': '5s'})['itemids'][0] for n, k in {**keys, **bad}.items()}
    time.sleep(70)      # the cache gets the items

    if COLD:
        print('=== a cold full run (the topology tables are emptied; the snapshots stay) ===')
        sqlx("SET FOREIGN_KEY_CHECKS = 0; DELETE FROM topo_identity_keys; DELETE FROM topo_link_state; DELETE FROM topo_edges; DELETE FROM topo_nodes; SET FOREIGN_KEY_CHECKS = 1")
        runner.run_ingest(model.load_lab(None).settings)      # raises when the run does not end done

    print('=== 1. the real last run: each mode gives the number of its summary ===')
    run = api.call('topologyrun.get', {'selectSummary': 'extend'})
    s = run['summary']
    check(run['status'] == '3' and isinstance(s, dict), 'the last run is done and has a summary (API: status %s)' % run['status'], run['status'])
    skipped = s['reporters_skipped']
    want = {'links_created': s['links_created'], 'reporters_skipped': sum(skipped.values()) if isinstance(skipped, dict) else 0, 'observations': sum(s['observations'].values()),
            'devices_created': s['devices_created'], 'links_superseded': s['links_superseded']}
    for o in OUTCOMES:
        want['obs_' + o] = s['observations'].get(o, 0)
    want['observations_empty'] = want['observations']
    time.sleep(12)      # one read of timer #1 and one check of the items
    for name, number in want.items():
        r = last(items[name], want=str(number))
        check(r['state'] == '0' and r['lastvalue'] == str(number), '%s = %s (the summary)' % (keys[name], number), r)
    print('  the numbers: links_created %s, reporters_skipped %s, observations %s %s' % (want['links_created'], want['reporters_skipped'], want['observations'], json.dumps(s['observations'])))
    if COLD:
        check(want['links_created'] > 0 and want['observations'] > 0 and want['obs_applied'] > 0, 'the cold run has links created and applied observations (not all zero)', want)

    print('=== 2. the numbers of a summary set in the run row ===')
    summary = {'devices_created': 7, 'links_superseded': 3, 'links_created': 9, 'reporters_skipped': {'no_snapshot': 2, 'error': 1},
               'observations': {'applied': 40, 'device_only': 1, 'shadowed': 2, 'conflict': 3, 'ambiguous': 4, 'old_snapshot': 5, 'port_limit': 6, 'local_port_unresolved': 7}}
    run_row('done', 'lab181a', summary)
    expect = {'links_created': 9, 'reporters_skipped': 3, 'observations': 68, 'devices_created': 7, 'links_superseded': 3, 'obs_applied': 40, 'obs_device_only': 1, 'obs_shadowed': 2,
              'obs_conflict': 3, 'obs_ambiguous': 4, 'obs_old_snapshot': 5, 'obs_port_limit': 6, 'obs_local_port_unresolved': 7, 'observations_empty': 68}
    for name, number in expect.items():
        r = last(items[name], want=str(number))
        check(r['lastvalue'] == str(number), '%s = %s' % (keys[name], number), r)
    run_row('done', 'lab181b', {'links_created': 2, 'reporters_skipped': [], 'observations': {'applied': 5}})
    for name, number in (('links_created', 2), ('reporters_skipped', 0), ('observations', 5), ('obs_applied', 5), ('obs_conflict', 0), ('devices_created', 0)):
        r = last(items[name], want=str(number))
        check(r['lastvalue'] == str(number), 'an empty reporters_skipped ([]) and the keys that the summary lacks: %s = %s' % (keys[name], number), r)

    print('=== 3. a run that ends with an error, a run that works ===')
    run_row('done', 'lab181c', summary)
    last(items['links_created'], want='9')
    run_row('running', 'lab181d', None)
    last(items['status'], want='1')
    time.sleep(12)
    got = {n: last(items[n])['lastvalue'] for n in ('links_created', 'reporters_skipped', 'observations', 'obs_applied')}
    check(got == {'links_created': '9', 'reporters_skipped': '3', 'observations': '68', 'obs_applied': '40'}, 'a run that works (no summary in its row): the numbers of the run before stay', got)
    run_row('error', 'lab181d', {'links_created': 100, 'reporters_skipped': {'error': 50}, 'observations': {'applied': 1000}})
    last(items['status'], want='3')
    time.sleep(12)
    got = {n: last(items[n])['lastvalue'] for n in ('links_created', 'reporters_skipped', 'observations', 'obs_applied')}
    check(got == {'links_created': '9', 'reporters_skipped': '3', 'observations': '68', 'obs_applied': '40'}, 'a run that ends with an error does not change them (D72)', got)
    run_row('done', 'lab181e', {'links_created': 1, 'reporters_skipped': {'error': 4}, 'observations': {'applied': 2, 'conflict': 1}})
    for name, number in (('links_created', 1), ('reporters_skipped', 4), ('observations', 3), ('obs_conflict', 1), ('obs_applied', 2)):
        r = last(items[name], want=str(number))
        check(r['lastvalue'] == str(number), 'the next run done replaces them: %s = %s' % (keys[name], number), r)

    print('=== 4. the key ===')
    for name, parameter in (('outcome_with_links_created', 'third'), ('outcome_with_status', 'third'), ('outcome_without_mode', 'third'), ('unknown_outcome', 'third'), ('upper_outcome', 'third')):
        r = unsupported(items[name])
        check(r['state'] == '1' and parameter in r['error'].lower() and 'parameter' in r['error'].lower(), '%s is not supported, the error names the %s parameter' % (bad[name], parameter), r)
    r = unsupported(items['outcome_with_links_created'])
    check('observations' in r['error'], 'the error of an outcome with another mode names the mode that accepts it ("observations")', r)
    r = unsupported(items['unknown_outcome'])
    check('applied' in r['error'] and 'shadowed' in r['error'], 'the error of an unknown outcome lists the outcomes', r)
    r = unsupported(items['fourth'])
    check(r['state'] == '1' and 'number of parameters' in r['error'].lower(), '%s: Invalid number of parameters' % bad['fourth'], r)
    old = {'status': '2', 'devices_created': None, 'links_superseded': None}
    r = last(items['status'], want='2')
    check(r['lastvalue'] == '2', 'the old modes give what they gave: status of a run done is 2', r)
    r = last(items['lastrun'])
    check(r['state'] == '0' and r['lastvalue'] != '', 'lastrun, request_wait and executor_lastaccess are supported', [r, last(items['request_wait'])['state'], last(items['executor_lastaccess'])['state']])
finally:
    sqlx("update topo_run set requested_at = %s, requested_by = '%s', requested_reason = '%s', status = '%s', finished_at = %s, executor_seen_at = %s, owner = '%s', heartbeat = %s, run_id = '%s' where id = 1" %
         tuple(('' if v == 'NULL' else v) for v in saved_run))
    sqlx("update topo_run set summary = %s where id = 1" % ('NULL' if saved_summary == 'NULL' else "'" + saved_summary.replace('\\', '\\\\').replace("'", "\\'") + "'"))
    if hostid:
        api.try_call('host.delete', [hostid])
print('\n%s' % ('%d check(s) FAILED' % failed if failed else 'ALL OK'))
if COLD:
    print('restore R1 with --reset (the topology tables were emptied and made again by the run)')
sys.exit(1 if failed else 0)
