#!/usr/bin/env python3
"""test_snapshot_result.py — the snapshot keeps the result of the collection (task 174 part 3; D56; model 2.156 §5.4, §5.5 rules 2 and 5; LLD spec 2.25 §3.3, §3.4,
§4.3; FR-B D-58; case C-300), against a live server. In the harness (area `native`, next to test_snapshot_clock.py).

Needs a running zabbix_server built from this tree, ZBX_TOKEN in the environment, bin/zabbix_sender and the MySQL login of the lab (`mysql -uzabbix zabbix`: the columns are read from
`topo_lld_snapshot`, the run request from `topo_run`). Makes a host SNAPRESULT-CHECK-<pid> with one Zabbix trapper discovery rule of the topology type Ports and an LLD filter
({#IFNAME} matches ^keep) and removes it in a `finally`; the run request (`topo_run.requested_*`) is put back as it was.

  a bare array (a rule without the native step): mib_state 0, rows_dropped 0; rows_received the rows before the LLD filter, rows_total after it
  the same rows as the object of the step, found with 2 dropped rows: the same rows_hash (rule 5), the result is written, no run is requested
  an object without `topology`: 0 and 0; with the old key `source` or a value that is not found or not_found: 0 and 0
  C-300: [] with the MIB, then as not_found, then found again: one rows_hash, the clock and the result change each time, no run is requested by the result alone
         (a new hash does request one: the control)
  the LLD worker: two values of one batch with the same rows and another result are not a duplicate: the last one is written
Usage: ZBX_TOKEN=... test_snapshot_result.py        Exit code 1 when a check fails.
"""
import json, os, subprocess, sys, tempfile, time, urllib.request

URL = os.environ.get('ZBX_URL', 'http://localhost/zabbix/ui/api_jsonrpc.php')
REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..'))
SENDER = os.path.join(REPO, 'bin', 'zabbix_sender')
# A name of its own for each run: for some seconds after host.delete the server's cache still has the deleted host, and a value sent to a host of the same name
# goes to the deleted item and is lost ("processed: 1" all the same).
PREFIX, KEY, GROUP = 'SNAPRESULT-CHECK', 'snapresult.ports', 'SNAPRESULT-CHECK-GROUP'
HOST = '%s-%d' % (PREFIX, os.getpid())
if not os.environ.get('ZBX_TOKEN'):
    print('ZBX_TOKEN is needed')
    sys.exit(2)
failures = 0


def check(ok, text, detail=''):
    global failures
    print(('  ok: ' if ok else '  FAIL: ') + text + ('' if ok or not detail else '\n        ' + str(detail)))
    failures += 0 if ok else 1


def api(method, params):
    request = urllib.request.Request(URL, json.dumps({'jsonrpc': '2.0', 'method': method, 'params': params, 'id': 1}).encode(),
                                     {'Content-Type': 'application/json-rpc', 'Authorization': 'Bearer ' + os.environ['ZBX_TOKEN']})
    answer = json.load(urllib.request.urlopen(request, timeout=60))
    if 'error' in answer:
        raise SystemExit('%s: %s' % (method, answer['error']))
    return answer['result']


def sql(query):
    return subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', query], capture_output=True, text=True).stdout.rstrip('\n')


def port(index, name):
    return {'{#IFINDEX}': str(index), '{#IFNAME}': name, '{#IFTYPE}': '6', '{#LOC_CHASSIS}': 'aa:bb:cc:00:00:01'}


ROWS = [port(1, 'keep1'), port(2, 'keep2'), port(3, 'drop3')]     # the filter keeps two


def obj(data, mib=None, dropped=0):
    value = {'data': data}
    if mib is not None:
        value['topology'] = {'sources': [{'source': 'ports', 'mib': mib, 'dropped': dropped}]}
    return json.dumps(value, separators=(',', ':'))


def snapshot(item=None):
    """{clock, rows_hash, rows_total, rows_valid, mib_state, rows_dropped, rows_received} of the rule, or None; the result of the step is in topo_lld_source
    (no row: 0 and 0)."""
    names = ['clock', 'rows_hash', 'rows_total', 'rows_valid', 'mib_state', 'rows_dropped', 'rows_received']
    columns = ['coalesce((select %s(%s) from topo_lld_source o where o.itemid=s.itemid),0)' % ('max' if n == 'mib_state' else 'sum', n)
               if n in ('mib_state', 'rows_dropped') else n for n in names]
    out = sql('select %s from topo_lld_snapshot s where itemid=%s' % (','.join(columns), item or itemid))
    return dict(zip(names, (int(v) if v.isdigit() and n != 'rows_hash' else v for n, v in zip(names, out.split('\t'))))) if out else None


def run_request():
    out = sql('select requested_at, requested_reason, requested_by from topo_run where id=1')
    return tuple(out.split('\t')) if out else None


def send(lines, settle, key=KEY, item=None):
    """Values of one batch [(timestamp, value)], each with its timestamp (-T); a rule the server does not know yet is tried again. `settle`: a function of the snapshot
    that says the server has processed the batch (polled up to 40 s)."""
    for _ in range(40):
        with tempfile.NamedTemporaryFile('w', suffix='.txt') as f:
            for ts, value in lines:
                f.write('%s\t%s\t%d\t%s\n' % (HOST, key, ts, value))
            f.flush()
            out = subprocess.run([SENDER, '-z', '127.0.0.1', '-p', '10051', '-T', '-i', f.name], capture_output=True, text=True).stdout
        if 'failed: 0' in out:
            break
        time.sleep(3)
    else:
        return False
    end = time.time() + 40
    while time.time() < end:
        s = snapshot(item)
        if s is not None and settle(s):
            return True
        time.sleep(1)
    return False


def no_request(action):
    """Runs `action` with no waiting run request (requested_at 0): True when none is waiting afterwards, or the one waiting is the timer's (not the data's)."""
    sql('update topo_run set requested_at=0,requested_reason=\'\',requested_by=\'\' where id=1')
    ok = action()
    at, reason = run_request()[:2]
    return ok, at == '0' or reason != 'data', (at, reason)


for h in api('host.get', {'search': {'host': PREFIX}, 'startSearch': True, 'output': ['hostid']}):
    api('host.delete', [h['hostid']])
groups = api('hostgroup.get', {'filter': {'name': [GROUP]}, 'output': ['groupid']})
groupid = groups[0]['groupid'] if groups else api('hostgroup.create', {'name': GROUP})['groupids'][0]
hostid = api('host.create', {'host': HOST, 'groups': [{'groupid': groupid}]})['hostids'][0]
itemid = api('discoveryrule.create', {'hostid': hostid, 'name': 'Snapshot result', 'key_': KEY, 'type': 2,
                                      'filter': {'evaltype': 0, 'conditions': [{'macro': '{#IFNAME}', 'value': '^keep', 'operator': 8}]}})['itemids'][0]
api('topologyprototype.create', [{'itemid': itemid, 'sections': [{'section': 1}]}])      # a topology rule is a rule with a topology prototype
saved_request = run_request()
try:
    t = int(time.time()) - 1000

    print('=== a bare array: a rule without the native step (LLD spec 2.25 §3.3) ===')
    check(send([(t, json.dumps(ROWS))], lambda s: s['clock'] == t), 'the first value makes the snapshot')
    first = snapshot()
    check((first['mib_state'], first['rows_dropped']) == (0, 0), 'mib_state 0 (not checked) and rows_dropped 0', first)
    check((first['rows_received'], first['rows_total'], first['rows_valid']) == (3, 2, 2), 'rows_received 3 (before the LLD filter), rows_total 2, rows_valid 2', first)

    print('=== the same rows as the object of the step: rule 5 writes the result ===')
    t += 10
    ok, quiet, request = no_request(lambda: send([(t, obj(ROWS, 'found', 2))], lambda s: s['clock'] == t))
    s = snapshot()
    check(ok and s['rows_hash'] == first['rows_hash'], 'the same rows_hash (the object carries the same rows)', s)
    check((s['mib_state'], s['rows_dropped'], s['rows_received']) == (1, 2, 3), 'mib_state 1 (found), rows_dropped 2, rows_received 3', s)
    check(quiet, 'no run is requested: only the result changed', request)

    print('=== an object without topology ===')
    t += 10
    check(send([(t, obj(ROWS))], lambda s: s['clock'] == t) and (snapshot()['mib_state'], snapshot()['rows_dropped']) == (0, 0),
          'mib_state 0 and rows_dropped 0 again', snapshot())

    print('=== the old key is not accepted (LLD spec 2.27 §3.3, D81: no release has it) ===')
    t += 10
    old_form = json.dumps({'data': ROWS, 'topology': {'source': 'present', 'dropped': 5}}, separators=(',', ':'))
    ok = send([(t, old_form)], lambda s: s['clock'] == t)
    check(ok and (snapshot()['mib_state'], snapshot()['rows_dropped']) == (0, 0), '"source":"present" gives mib_state 0 and rows_dropped 0 (the result is not read)', snapshot())
    t += 10
    bad_value = json.dumps({'data': ROWS, 'topology': {'sources': [{'source': 'ports', 'mib': 'present', 'dropped': 5}]}}, separators=(',', ':'))
    ok = send([(t, bad_value)], lambda s: s['clock'] == t)
    check(ok and (snapshot()['mib_state'], snapshot()['rows_dropped']) == (0, 0), '"mib":"present" (not found or not_found) gives 0 and 0', snapshot())

    print('=== C-300: the same rows, another result ===')
    t += 10
    ok, _, request = no_request(lambda: send([(t, obj([], 'found', 0))], lambda s: s['clock'] == t))
    empty = snapshot()
    check(ok and empty['rows_hash'] != first['rows_hash'] and empty['rows_total'] == 0 and empty['mib_state'] == 1,
          'an empty snapshot with the MIB: rows_total 0, mib_state 1 (found)', empty)
    # task 233 part 2 (D134): the LLD manager asks for the run when the topology data has settled (server/033: TopologySettleTime, default 30 s, then the request is written), not at the push.
    # The control waits for it as that code writes it: up to TopologySettleTime + 20 s (the manager looks about once a second); no request in that time is a defect, not a stale test.
    settle = int(os.environ.get('TOPOLOGY_SETTLE_TIME', '30'))
    end = time.time() + settle + 20
    while request[0] == '0' and time.time() < end:
        time.sleep(1)
        request = run_request()
    check(request[0] != '0', 'control: new rows request a run, after the settle time of %d s (%s)' % (settle, request))
    for source, state in (('not_found', 2), ('found', 1)):
        t += 10
        ok, quiet, request = no_request(lambda: send([(t, obj([], source, 0))], lambda s: s['clock'] == t))
        s = snapshot()
        check(ok and s['rows_hash'] == empty['rows_hash'] and s['clock'] == t and s['mib_state'] == state and s['rows_received'] == 0,
              'mib %s: the same rows_hash, the clock is the new one, mib_state %d' % (source, state), s)
        check(quiet, 'mib %s: no run is requested by the change of the result alone' % source, request)

    print('=== the LLD worker: the same rows with another result in one batch are not a duplicate ===')
    t += 10
    check(send([(t, obj([], 'found', 0)), (t + 1, obj([], 'not_found', 0)), (t + 2, obj([], 'found', 3))], lambda s: s['clock'] == t + 2),
          'the last value of the batch is written (its clock)', snapshot())
    s = snapshot()
    check((s['mib_state'], s['rows_dropped']) == (1, 3), 'with its result: found, 3 dropped', s)
    t += 10
    check(send([(t, obj([], 'found', 3)), (t + 1, obj([], 'found', 3))], lambda s: s['clock'] >= t), 'two equal values of one batch are processed')
    time.sleep(3)
    check(snapshot()['clock'] in (t, t + 1), 'equal values stay one duplicate or two writes; nothing else changes', snapshot())

    print('=== a mapped LLD macro that the row does not have: the field is missing, the macro is not kept as text (task 242 part 6, LLD spec §2.2, D155) ===')
    mapped = api('discoveryrule.create', {'hostid': hostid, 'name': 'Mapped macros', 'key_': KEY + '.mapped', 'type': 2})['itemids'][0]
    api('topologyprototype.create', [{'itemid': mapped, 'sections': [{'section': 1, 'fields': [{'name': '{#IFNAME}', 'value': 'p-{#PORTNAME}'},
                                                                                            {'name': '{#IFTYPE}', 'value': '{#KIND}'},
                                                                                            {'name': '{#IFINDEX}', 'value': '{#IDX}'}]}]}])
    rows = [dict(port(1, 'x'), **{'{#PORTNAME}': 'a', '{#KIND}': '6', '{#IDX}': '1'}), dict(port(2, 'x'), **{'{#PORTNAME}': 'b', '{#IDX}': '2'}),
            dict(port(3, 'x'), **{'{#PORTNAME}': '', '{#KIND}': '6', '{#IDX}': '3'}), dict(port(4, 'x'), **{'{#PORTNAME}': 'd'}),      # no {#IDX}: the required field is missing
            dict(port(5, 'x'), **{'{#PORTNAME}': 'e', '{#IDX}': ''})]
    t += 10
    check(send([(t, json.dumps(rows))], lambda s: s['clock'] == t, KEY + '.mapped', mapped), 'the rows are processed', snapshot(mapped))
    stored = [json.loads(line) for line in sql('select row_json from topo_lld_row where itemid=%s order by if_index' % mapped).split('\n') if line]
    got = [(row.get('if_index'), row.get('name'), row.get('if_type')) for row in stored]
    check(got == [(1, 'p-a', '6'), (2, 'p-b', None), (3, None, '6')],
          'a row without an optional macro has no such field (the default macro is not used); a row without the required one is skipped', got)
    check(all('{#' not in json.dumps(row) for row in stored), 'no row keeps a macro as text', stored)

    rule = api('discoveryrule.get', {'itemids': [itemid], 'output': ['state', 'error']})[0]
    check(rule['state'] == '0', 'the rule stays supported', rule)
finally:
    api('host.delete', [hostid])
    api('hostgroup.delete', [groupid])
    if saved_request is not None:
        sql('update topo_run set requested_at=%s,requested_reason=\'%s\',requested_by=\'%s\' where id=1' % tuple(v.replace("'", "''") for v in (saved_request + ('',) * 3)[:3]))
print('\n%s' % ('All snapshot result tests passed.' if not failures else '%d FAILED' % failures))
sys.exit(1 if failures else 0)
