#!/usr/bin/env python3
"""Task 174, task 179 (D56, D81; FR-B D-58; FR-C V-26; model 2.167 §11, §12; cases C-298, C-299, C-300): the Snapshots view says why a snapshot is empty or partial, one line for each reason.

A host SNAPREASON-CHECK (its own host group) with six Zabbix trapper discovery rules; each gets the output of the real native step (step_golden/topo_step) on a golden walk, or rows of its own:
  nolldp    Neighbors, no LLDP-MIB with Missing MIB = Empty result      -> The walk has no LLDP MIB (the step of the rule is put in after the value: its source names the MIB)
  nocdp     Neighbors, a walk without the CDP MIB (source cdp, Empty result) -> The walk has no CDP MIB
  dropped   Neighbors, an lldpRemTable row with a 1-part index (F14)    -> 1 row dropped by the step
  filtered  Ports of a lab switch, an LLD filter that keeps one port     -> <N> rows removed by the LLD filter
  refused   Neighbors, rows without the remote identity                  -> 2 rows refused by the row contract
  own       Neighbors, the same rows as a bare array, no native step      -> 2 rows refused by the row contract, no line of the MIB and of the dropped rows (mib_state 0)
and the rules of R1 (C-298 on the real stand): SW12 has no CDP-MIB and no MNDP-MIB (one line for each: The walk has no CDP MIB, The walk has no MNDP MIB), SW14 has the CDP table without neighbors (no line), both supported and empty;
the LLDP rule of SW12 has rows refused by the contract. The lines are read in the table #topology-snapshot-list and the fields in GET /topo/snapshots; a screenshot of each part
(179-snapshots-reasons.png, 179-snapshots-r1.png in --shots, default the scratch folder of the run). Needs ZBX_TOKEN, ZBX_UI_USER, ZBX_UI_PASSWORD, google-chrome, bin/zabbix_sender,
step_golden/topo_step and R1. Removes its host and group in a `finally`. Exit code 1 when a check fails."""
import argparse, base64, json, os, subprocess, sys, tempfile, time, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import page_shot as P

if not os.environ.get('ZBX_UI_USER') or not os.environ.get('ZBX_UI_PASSWORD') or not os.environ.get('ZBX_TOKEN'):
    print('ZBX_UI_USER, ZBX_UI_PASSWORD and ZBX_TOKEN are needed')
    sys.exit(2)
ap = argparse.ArgumentParser()
ap.add_argument('--shots', default=tempfile.gettempdir())
args = ap.parse_args()
URL = os.environ.get('ZBX_URL', 'http://localhost/zabbix/ui/api_jsonrpc.php')
SENDER = os.path.join(HERE, '..', '..', '..', 'bin', 'zabbix_sender')
DISCOVERY = os.path.join(HERE, '..', 'discovery')
TOPO_STEP = os.path.join(DISCOVERY, 'step_golden', 'topo_step')
HOST, GROUP = 'SNAPREASON-CHECK', 'SNAPREASON-CHECK-GROUP'
failed = 0


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail)))
    failed += 0 if condition else 1


def api(method, params):
    request = urllib.request.Request(URL, json.dumps({'jsonrpc': '2.0', 'method': method, 'params': params, 'id': 1}).encode(),
                                     {'Content-Type': 'application/json-rpc', 'Authorization': 'Bearer ' + os.environ['ZBX_TOKEN']})
    answer = json.load(urllib.request.urlopen(request))
    if 'error' in answer:
        raise RuntimeError('%s: %s' % (method, answer['error']))
    return answer['result']


def step(walk, source, missing):
    out = subprocess.run([TOPO_STEP, walk, source, missing], capture_output=True, text=True)
    if out.returncode != 0:
        raise RuntimeError('topo_step %s %s: %s' % (walk, source, out.stdout))
    return out.stdout.strip()


def send(key, value):
    with tempfile.NamedTemporaryFile('w', suffix='.txt') as f:
        f.write('%s\t%s\t%d\t%s\n' % (HOST, key, int(time.time()), value))
        f.flush()
        for _ in range(40):
            out = subprocess.run([SENDER, '-z', '127.0.0.1', '-p', '10051', '-T', '-i', f.name], capture_output=True, text=True).stdout
            if 'processed: 1' in out:
                return True
            time.sleep(3)
    return False


def listed(js, hostids):
    """GET /topo/snapshots of each host (the endpoint takes one hostid)."""
    rows = []
    for hostid in hostids:
        rows += json.loads(js("fetch('zabbix.php?action=topology.snapshots.get&page_size=1000&hostid=%s').then(r => r.text())" % hostid))['snapshots']
    return rows


def table(js):
    """The rows of #topology-snapshot-list: host, rule and the reason lines of the Valid rows cell."""
    return js("""(() => { const t = document.getElementById('topology-snapshot-list');
        const head = Array.from(t.querySelectorAll('thead th')).map(e => e.textContent.trim()); const valid = head.indexOf('Valid rows');
        return Array.from(t.querySelectorAll('tbody tr')).filter(r => r.children.length > valid).map(r => ({host: r.children[0].textContent.trim(), rule: r.children[1].textContent.trim(),
            reasons: Array.from(r.children[valid].querySelectorAll('.topology-snapshot-reason')).map(e => e.textContent.trim())})); })()""")


def shot(ws, name):
    path = os.path.join(args.shots, name)
    with open(path, 'wb') as f:
        f.write(base64.b64decode(ws.call('Page.captureScreenshot', format='png', captureBeyondViewport=True)['data']))
    print('  screenshot: %s' % path)


cookie = P.login()
group_id = host_id = None
try:
    for h in api('host.get', {'filter': {'host': HOST}, 'output': ['hostid']}):
        api('host.delete', [h['hostid']])
    for g in api('hostgroup.get', {'filter': {'name': GROUP}, 'output': ['groupid']}):
        api('hostgroup.delete', [g['groupid']])
    group_id = api('hostgroup.create', {'name': GROUP})['groupids'][0]
    host_id = api('host.create', {'host': HOST, 'groups': [{'groupid': group_id}]})['hostids'][0]
    fixtures = os.path.join(DISCOVERY, 'step_golden', 'fixtures')
    ports = step(os.path.join(DISCOVERY, 'step_golden', 'fixtures', 'lab-switch1.walk'), 'ports', 'error')
    first_port = json.loads(ports)['data'][0]['{#IFNAME}']
    rules = {
        'nolldp': (2, step(os.path.join(fixtures, 'synthetic-lldp-nolldp.walk'), 'lldp', 'empty'), None),
        # a walk without the CDP MIB, the step with the source cdp: "The walk has no CDP MIB" (task 179, FR-C V-26 2.167)
        'nocdp': (2, step(os.path.join(DISCOVERY, 'step_golden', 'fixtures', 'lab-switch1.walk'), 'cdp', 'empty'), None),
        'dropped': (2, step(os.path.join(fixtures, 'synthetic-lldp-badindex.walk'), 'lldp', 'error'), None),
        'filtered': (1, ports, {'evaltype': 0, 'conditions': [{'macro': '{#IFNAME}', 'value': '^%s$' % first_port.replace('/', '\\/'), 'operator': 8}]}),
        'refused': (2, json.dumps({'data': [{'{#LOC_PORT_NUM}': '1', '{#SOURCE}': 'lldp'}, {'{#LOC_PORT_NUM}': '2', '{#SOURCE}': 'lldp'}],
                                   'topology': {'sources': [{'source': 'lldp', 'mib': 'found', 'dropped': 0}]}}, separators=(',', ':')), None),
        # a rule of an own topology type without the native step: a bare array (LLD spec 2.27 §3.3: mib_state 0 and rows_dropped 0)
        'own': (2, json.dumps([{'{#LOC_PORT_NUM}': '1', '{#SOURCE}': 'lldp'}, {'{#LOC_PORT_NUM}': '2', '{#SOURCE}': 'lldp'}], separators=(',', ':')), None)
    }
    for name, (topology_type, value, lld_filter) in rules.items():
        params = {'hostid': host_id, 'name': 'Reason ' + name, 'key_': 'reason.' + name, 'type': 2}
        if lld_filter:
            params['filter'] = lld_filter
        api('topologyprototype.create', [{'itemid': api('discoveryrule.create', params)['itemids'][0], 'sections': [{'section': topology_type}]}])
    # task 176: the configuration cache must have the new rules before the values are sent; a run right after another one made the host of the same name again, and before the next sync
    # zabbix_sender answered "processed: 1" for the items of the deleted host, so the new rules got no value
    root = os.path.join(HERE, '..', '..', '..')
    subprocess.run([os.path.join(root, 'sbin', 'zabbix_server'), '-c', os.path.join(root, 'conf', 'zabbix_server.conf'), '-R', 'config_cache_reload'], capture_output=True)
    time.sleep(5)
    for name, (_, value, _) in rules.items():
        check(send('reason.' + name, value), 'the value of the rule %s is sent' % name)
    # the step of the rule that names the MIB (a trapper rule runs no step on the value that was sent: it is put in after it; the snapshot stays, the topology type does not change)
    nolldp = [r for r in api('discoveryrule.get', {'hostids': [host_id], 'filter': {'key_': 'reason.nolldp'}, 'output': ['itemid']})][0]['itemid']
    api('discoveryrule.update', {'itemid': nolldp, 'preprocessing': [{'type': 31, 'params': 'lldp\nempty', 'error_handler': 0, 'error_handler_params': ''}]})
    nocdp = [r for r in api('discoveryrule.get', {'hostids': [host_id], 'filter': {'key_': 'reason.nocdp'}, 'output': ['itemid']})][0]['itemid']
    api('discoveryrule.update', {'itemid': nocdp, 'preprocessing': [{'type': 31, 'params': 'cdp\nempty', 'error_handler': 0, 'error_handler_params': ''}]})

    r1 = {h['host']: h['hostid'] for h in api('host.get', {'filter': {'host': ['SW12-10-CORE-6000-48G', 'SW14-10-ACC-6000-48G']}, 'output': ['hostid', 'host']})}
    check(len(r1) == 2, 'R1 has SW12 and SW14', r1)
    chrome, ws, js = P.open_page(cookie, 'snapreason', 9860, width=1600, height=700,
                                 action='topology.view&view=snapshots&filter_set=1&filter_hostids[]=' + host_id,
                                 ready="document.readyState === 'complete' && !!document.getElementById('topology-snapshot-list')")
    end = time.time() + 60
    mine = {}
    while time.time() < end:
        mine = {r['rule']: r for r in listed(js, [host_id])}
        if len(mine) == 6 and all(r['clock'] is not None for r in mine.values()):
            break
        time.sleep(2)
    check(len(mine) == 6 and all(r['clock'] is not None for r in mine.values()), 'the six rules have a snapshot', mine)

    print('=== GET /topo/snapshots: the fields of 2.156 §11, mib_state of 2.167 ===')
    want = {'Reason nolldp': (2, 0, 0, 0, 0), 'Reason nocdp': (2, 0, 0, 0, 0), 'Reason dropped': (1, 1, 2, 2, 2), 'Reason own': (0, 0, 2, 2, 0)}
    for rule, (state, dropped, received, total, valid) in want.items():
        r = mine.get(rule, {})
        # D121: the result of the step is per source; a rule of one source has one, a rule without the native step none
        r = dict(r, mib_state=max([s['mib_state'] for s in r.get('sources', [])], default=0), rows_dropped=sum(s['rows_dropped'] for s in r.get('sources', [])))
        check((r.get('mib_state'), r.get('rows_dropped'), r.get('rows_received'), r.get('rows_total'), r.get('rows_valid')) == (state, dropped, received, total, valid),
              '%s: mib_state %d, rows_dropped %d, rows_received %d, rows_total %d, rows_valid %d' % (rule, state, dropped, received, total, valid), r)
    f = mine.get('Reason filtered', {})
    check([s['mib_state'] for s in f.get('sources', [])] == [1] and f.get('rows_total') == 1 and f.get('rows_received', 0) > 1, 'Reason filtered: the filter keeps 1 of %s rows' % f.get('rows_received'), f)
    r = mine.get('Reason refused', {})
    check((r.get('rows_total'), r.get('rows_valid')) == (2, 0), 'Reason refused: 2 rows, none valid', r)

    print('=== the view: one line for each reason (FR-C V-26) ===')
    # a mark on the old page: the wait below must see the new page, not the old one that also has the six rows (task 176: the table was read while the new page was loading)
    js("window.__before_reload = true; location.reload()")
    P.until(js, "!window.__before_reload && document.readyState === 'complete' && document.querySelectorAll('#topology-snapshot-list tbody tr').length === 6", 'the six rules of the host are listed')
    rows = {r['rule']: r['reasons'] for r in table(js)}
    received = f.get('rows_received', 0)
    expected = {
        'Reason nolldp': ['The walk has no LLDP MIB'],
        'Reason nocdp': ['The walk has no CDP MIB'],
        'Reason dropped': ['1 row dropped by the step'],
        'Reason filtered': ['%d rows removed by the LLD filter' % (received - 1)],
        'Reason refused': ['2 rows refused by the row contract'],
        'Reason own': ['2 rows refused by the row contract']      # no native step: no line of the MIB and none of the dropped rows
    }
    for rule, lines in expected.items():
        check(rows.get(rule) == lines, '%s: %s' % (rule, ' | '.join(lines)), rows.get(rule))
    shot(ws, '179-snapshots-reasons.png')

    print('=== C-298 on R1: SW12 without CDP-MIB, SW14 with the CDP table and no neighbors ===')
    real = {(r['host'], r['rule']): r for r in listed(js, list(r1.values()))}
    # task 223: one rule with the sources device, ports, lldp and cdp
    sw12 = real.get(('SW12-10-CORE-6000-48G', 'Topology discovery'), {})
    sw14 = real.get(('SW14-10-ACC-6000-48G', 'Topology discovery'), {})
    states = lambda r: {s['source']: s['mib_state'] for s in r.get('sources', [])}
    check(states(sw12).get('cdp') == 2 and sw12.get('rows_total', 0) > 0 and not sw12.get('not_supported'), 'SW12: supported, the CDP MIB is not found', sw12)
    check(states(sw14).get('cdp') == 1 and not sw14.get('not_supported'), 'SW14: supported, the CDP MIB is found', sw14)
    ws.call('Page.navigate', url=P.BASE + 'zabbix.php?action=topology.view&view=snapshots&filter_set=1&' + '&'.join('filter_hostids[]=%s' % h for h in r1.values()))
    P.until(js, "document.readyState === 'complete' && location.search.includes('filter_hostids') && !!document.getElementById('topology-snapshot-list') && document.querySelectorAll('#topology-snapshot-list tbody tr').length >= 2",
            'the rules of SW12 and SW14 are listed')
    rows = {(r['host'], r['rule']): r['reasons'] for r in table(js)}
    refused = (sw12.get('rows_total') or 0) - (sw12.get('rows_valid') or 0)
    check(states(sw12).get('mndp') == 2, 'SW12: the MNDP MIB is not found', sw12)
    lines = ['The walk has no CDP MIB', 'The walk has no MNDP MIB'] + (['%d rows refused by the row contract' % refused] if refused > 0 else [])
    check(rows.get(('SW12-10-CORE-6000-48G', 'Topology discovery')) == lines, 'the view: SW12 says %s' % ' | '.join(lines), rows.get(('SW12-10-CORE-6000-48G', 'Topology discovery')))
    check('The walk has no CDP MIB' not in rows.get(('SW14-10-ACC-6000-48G', 'Topology discovery'), [None]), 'the view: SW14 has no line about CDP (no neighbors is not a reason)',
          rows.get(('SW14-10-ACC-6000-48G', 'Topology discovery')))
    shot(ws, '179-snapshots-r1.png')
    chrome.close()
finally:
    if host_id:
        api('host.delete', [host_id])
    if group_id:
        api('hostgroup.delete', [group_id])
print('\n%s' % ('All checks passed.' if not failed else '%d FAILED' % failed))
sys.exit(1 if failed else 0)
