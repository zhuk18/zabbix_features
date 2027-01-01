#!/usr/bin/env python3
"""Task 181 (D88; FR-C O-18; topology-10 section 4, D248): the numbers of each run as modes of zabbix[topology,<mode>], on R1, by API token.

Modes `devices_created`, `links_created`, `links_removed`, from the summary of the last run that ended done, in the copy that timer #1 keeps.
  1. the real last run (R1): each mode gives the number of the summary that topologyrun.get (selectSummary) gives; with --cold-run a cold full run is made first (the topology tables are emptied, the
     snapshots stay), so that links_created is not zero; R1 is restored with --reset afterwards;
  2. the numbers of a summary set in the run row; keys that the summary lacks are 0;
  3. a run that ends with an error does not change them, a run that works neither; the next run done replaces them;
  4. the key: a removed or unknown mode and a third parameter are not supported.
Needs ZBX_TOKEN, R1 up and, without --cold-run, the server started with StartTopologyProcessor=0 (a processor finds a crash in the running rows that the check writes). Makes a host with items (interval 5 s) and removes it; puts the run row back. Exit code 1 when a check fails."""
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
    keys = {m: 'zabbix[topology,%s]' % m for m in ('links_created', 'devices_created', 'links_removed', 'status', 'request_wait', 'lastrun')}
    # D248: no third parameter, and the modes reporters_skipped, neighbors, executor_lastaccess and stopped are gone
    bad = {m: 'zabbix[topology,%s]' % m for m in ('reporters_skipped', 'neighbors', 'executor_lastaccess', 'stopped', 'observations')}
    third = {m: 'zabbix[topology,%s]' % m for m in ('links_created,applied', 'status,', ',applied', 'neighbors,applied')}
    bad.update(third)
    items = {n: api.call('item.create', {'name': 'lab181 ' + n, 'key_': k, 'hostid': hostid, 'type': 5, 'value_type': 3, 'delay': '5s'})['itemids'][0] for n, k in {**keys, **bad}.items()}
    time.sleep(70)      # the cache gets the items

    if COLD:
        print('=== a cold full run (the topology tables are emptied; the snapshots stay) ===')
        sqlx("SET FOREIGN_KEY_CHECKS = 0; DELETE FROM topo_identity_keys; DELETE FROM topo_link_state; DELETE FROM topo_link; DELETE FROM topo_nodes; SET FOREIGN_KEY_CHECKS = 1")
        runner.run_ingest(model.load_lab(None).settings)      # raises when the run does not end done

    print('=== 1. the real last run: each mode gives the number of its summary ===')
    # with the processor off a request is never taken and the API would say "requested"; the saved row comes back at the end
    sqlx("update topo_run set requested_at = 0, requested_by = '', requested_reason = '' where id = 1")
    run = api.call('topologyrun.get', {'selectSummary': 'extend'})
    s = run['summary']
    check(run['status'] == '3' and isinstance(s, dict), 'the last run is done and has a summary (API: status %s)' % run['status'], run['status'])
    want = {'links_created': s['links_created'], 'devices_created': s['devices_created'], 'links_removed': s['links_removed']}
    time.sleep(12)      # one read of timer #1 and one check of the items
    for name, number in want.items():
        r = last(items[name], want=str(number))
        check(r['state'] == '0' and r['lastvalue'] == str(number), '%s = %s (the summary)' % (keys[name], number), r)
    print('  the numbers: %s' % json.dumps(want))
    if COLD:
        check(want['links_created'] > 0, 'the cold run has links created (not zero)', want)

    print('=== 2. the numbers of a summary set in the run row ===')
    summary = {'devices_created': 7, 'links_removed': 3, 'links_created': 9}
    run_row('done', 'lab181a', summary)
    for name, number in summary.items():
        r = last(items[name], want=str(number))
        check(r['lastvalue'] == str(number), '%s = %s' % (keys[name], number), r)
    run_row('done', 'lab181b', {'links_created': 2})
    for name, number in (('links_created', 2), ('devices_created', 0), ('links_removed', 0)):
        r = last(items[name], want=str(number))
        check(r['lastvalue'] == str(number), 'a key that the summary lacks is 0: %s = %s' % (keys[name], number), r)

    print('=== 3. a run that ends with an error, a run that works ===')
    run_row('done', 'lab181c', summary)
    last(items['links_created'], want='9')
    run_row('running', 'lab181d', None)
    last(items['status'], want='1')
    time.sleep(12)
    got = {n: last(items[n])['lastvalue'] for n in summary}
    check(got == {n: str(v) for n, v in summary.items()}, 'a run that works (no summary in its row): the numbers of the run before stay', got)
    run_row('error', 'lab181d', {'links_created': 100, 'devices_created': 100, 'links_removed': 100})
    last(items['status'], want='3')
    time.sleep(12)
    got = {n: last(items[n])['lastvalue'] for n in summary}
    check(got == {n: str(v) for n, v in summary.items()}, 'a run that ends with an error does not change them (D72)', got)
    run_row('done', 'lab181e', {'links_created': 1, 'devices_created': 4, 'links_removed': 2})
    for name, number in (('links_created', 1), ('devices_created', 4), ('links_removed', 2)):
        r = last(items[name], want=str(number))
        check(r['lastvalue'] == str(number), 'the next run done replaces them: %s = %s' % (keys[name], number), r)

    print('=== 4. the key ===')
    for name in bad:
        error = 'Invalid number of parameters' if name in third else 'Invalid second parameter'
        r = unsupported(items[name])
        check(r['state'] == '1' and error in r['error'], '%s is not supported: %s' % (bad[name], error), r)
    run_row('done', 'lab181f', summary)
    r = last(items['status'], want='2')
    check(r['lastvalue'] == '2', 'status of a run done is 2', r)
    r = last(items['lastrun'])
    check(r['state'] == '0' and r['lastvalue'] != '' and last(items['request_wait'])['state'] == '0', 'lastrun and request_wait are supported', r)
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
