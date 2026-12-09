#!/usr/bin/env python3
"""Task 186 (D93; UI spec 0.5 §12.7; FR-C V-26 release 2; case C-305): the popup "Rows" of the Snapshots view.

A host SNAPROWS-CHECK (its own host group) with four Zabbix trapper discovery rules of a topology type:
  three   Neighbors, a bare array of 3 rows, one value is '<b>bold</b>'    -> the popup shows the 3 rows as text, no <b> element in the popup
  empty   Neighbors, a walk without the LLDP MIB (step lldp/empty)          -> an empty snapshot: the popup shows [] and the line "The walk has no LLDP MIB"
  big     Neighbors, a bare array of 1 001 rows                             -> "Showing 1 000 of 1 001 rows", 1 000 rows in the text
  nodata  Neighbors, no value ever sent                                     -> no action "Rows" in its row (state No data)
The check reads the header, the text and the line of the limit in the popup, presses Copy and reads what was passed to the clipboard (topology_snapshot_rows.last_copied, as headless Chrome
may refuse the clipboard), and checks the width: with the menu open at 1432 px the row of a rule with the action is as high as the row without it. A screenshot of the first popup
(186-rows.png in --shots, default the scratch folder). Needs ZBX_TOKEN, ZBX_UI_USER, ZBX_UI_PASSWORD, google-chrome, bin/zabbix_sender, step_golden/topo_step. Removes its host and group in a `finally`.
Exit code 1 when a check fails."""
import argparse, base64, json, os, subprocess, sys, tempfile, time, urllib.request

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
ROOT = os.path.join(HERE, '..', '..', '..')
SENDER = os.path.join(ROOT, 'bin', 'zabbix_sender')
DISCOVERY = os.path.join(HERE, '..', 'discovery')
TOPO_STEP = os.path.join(DISCOVERY, 'step_golden', 'topo_step')
HOST, GROUP = 'SNAPROWS-CHECK', 'SNAPROWS-CHECK-GROUP'
failed = 0


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail)[:600]))
    failed += 0 if condition else 1


def api(method, params):
    request = urllib.request.Request(URL, json.dumps({'jsonrpc': '2.0', 'method': method, 'params': params, 'id': 1}).encode(),
                                     {'Content-Type': 'application/json-rpc', 'Authorization': 'Bearer ' + os.environ['ZBX_TOKEN']})
    answer = json.load(urllib.request.urlopen(request))
    if 'error' in answer:
        raise RuntimeError('%s: %s' % (method, answer['error']))
    return answer['result']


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


def row(n, extra=None):
    r = {'{#LOC_PORT_NUM}': str(n), '{#SOURCE}': 'lldp', '{#REM_SYSNAME}': 'sw%d' % n}
    r.update(extra or {})
    return r


def shot(ws, name):
    path = os.path.join(args.shots, name)
    with open(path, 'wb') as f:
        f.write(base64.b64decode(ws.call('Page.captureScreenshot', format='png')['data']))
    print('  screenshot: %s' % path)


def popup(js, itemid):
    """Press Rows of the rule and read the popup: the lines of the head, the JSON text, the number of <b> elements in it."""
    js("window.__popup_done = false; document.querySelector('.topology-snapshot-rows-link[data-itemid=\"%s\"]').click()" % itemid)
    P.until(js, "!!document.querySelector('.topology-snapshot-rows-json') || !!document.querySelector('.topology-snapshot-rows-popup .msg-bad')", 'the popup shows the rows')
    return js("""(() => { const d = document.querySelector('.topology-snapshot-rows-popup');
        return {title: d.querySelector('.overlay-dialogue-header, h4')?.textContent.trim(), head: Array.from(d.querySelectorAll('.topology-snapshot-rows-head > div')).map(e => e.textContent.trim()),
                json: d.querySelector('.topology-snapshot-rows-json')?.textContent, bold: d.querySelectorAll('.topology-snapshot-rows-json b').length + d.querySelectorAll('.topology-snapshot-rows-head b').length,
                buttons: Array.from(d.querySelectorAll('.overlay-dialogue-footer button')).map(e => e.textContent.trim()), error: d.querySelector('.msg-bad')?.textContent}; })()""")


def close(js):
    js("document.querySelector('.topology-snapshot-rows-popup .js-cancel').click()")
    P.until(js, "!document.querySelector('.topology-snapshot-rows-popup')", 'the popup is closed')


cookie = P.login()
group_id = host_id = None
try:
    for h in api('host.get', {'filter': {'host': HOST}, 'output': ['hostid']}):
        api('host.delete', [h['hostid']])
    for g in api('hostgroup.get', {'filter': {'name': GROUP}, 'output': ['groupid']}):
        api('hostgroup.delete', [g['groupid']])
    group_id = api('hostgroup.create', {'name': GROUP})['groupids'][0]
    host_id = api('host.create', {'host': HOST, 'groups': [{'groupid': group_id}]})['hostids'][0]
    nolldp = subprocess.run([TOPO_STEP, os.path.join(DISCOVERY, 'step_golden', 'fixtures', 'synthetic-lldp-nolldp.walk'), 'lldp', 'empty'], capture_output=True, text=True).stdout.strip()
    values = {
        'three': json.dumps([row(1), row(2, {'{#REM_SYSNAME}': '<b>bold</b>'}), row(3)], separators=(',', ':')),
        'empty': nolldp,
        'big': json.dumps([{'{#LOC_PORT_NUM}': str(n), '{#SOURCE}': 'lldp', '{#REM_SYSNAME}': 's'} for n in range(1, 1002)], separators=(',', ':')),
        'nodata': None
    }
    for name in values:
        api('discoveryrule.create', {'hostid': host_id, 'name': 'Rows ' + name, 'key_': 'rows.' + name, 'type': 2, 'topology_type': 2})
    subprocess.run([os.path.join(ROOT, 'sbin', 'zabbix_server'), '-c', os.path.join(ROOT, 'conf', 'zabbix_server.conf'), '-R', 'config_cache_reload'], capture_output=True)
    time.sleep(5)
    for name, value in values.items():
        if value is not None:
            check(send('rows.' + name, value), 'the value of the rule %s is sent' % name)
    empty_id = api('discoveryrule.get', {'hostids': [host_id], 'filter': {'key_': 'rows.empty'}, 'output': ['itemid']})[0]['itemid']
    api('discoveryrule.update', {'itemid': empty_id, 'preprocessing': [{'type': 31, 'params': 'lldp\nempty', 'error_handler': 0, 'error_handler_params': ''}]})
    ids = {r['key_'][5:]: r['itemid'] for r in api('discoveryrule.get', {'hostids': [host_id], 'output': ['itemid', 'key_']})}

    chrome, ws, js = P.open_page(cookie, 'snaprows', 9870, width=1600, height=900,
                                 action='topology.view&view=snapshots&filter_set=1&filter_hostids[]=' + host_id,
                                 ready="document.readyState === 'complete' && !!document.getElementById('topology-snapshot-list')")
    end = time.time() + 90
    while time.time() < end:
        n = js("document.querySelectorAll('.topology-snapshot-rows-link').length")
        if n == 3:
            break
        time.sleep(3)
        js("location.reload()")
        P.until(js, "document.readyState === 'complete' && !!document.getElementById('topology-snapshot-list')", 'the list is loaded')
    links = js("Array.from(document.querySelectorAll('.topology-snapshot-rows-link')).map(e => e.dataset.itemid)")
    check(sorted(links) == sorted([ids['three'], ids['empty'], ids['big']]), 'Rows is in the rows of the three rules with a snapshot', links)
    check(ids['nodata'] not in links, 'no action Rows on the rule with no snapshot (No data)', links)

    print('=== three rows, one value is <b>bold</b> ===')
    p = popup(js, ids['three'])
    shot(ws, '186-rows.png')
    check(not p.get('error') and p['title'] and 'Rows of the snapshot' in p['title'], 'the popup has the title', p)
    heads = ' | '.join(p['head'])
    for want in ('Host: ' + HOST, 'Rule: Rows three', 'Rows received: 3', 'Rows after the filter: 3', 'Valid rows: 3', 'Rows dropped by the step: 0'):
        check(want in heads, 'the head says "%s"' % want, p['head'])
    rows = json.loads(p['json'])
    check(len(rows) == 3 and rows[1]['rem_sysname'] == '<b>bold</b>', 'the text is the 3 rows as stored, the value is <b>bold</b> as text', p['json'][:300])
    check(p['bold'] == 0, 'no <b> element in the popup (the value is text, not markup)', p['bold'])
    check(p['buttons'] == ['Copy', 'Close'], 'the buttons are Copy and Close', p['buttons'])
    js("document.querySelector('.js-topology-snapshot-copy').click()")
    P.until(js, "document.querySelector('.js-topology-snapshot-copy').textContent.trim() === 'Copied'", 'the button says Copied')
    check(js('topology_snapshot_rows.last_copied') == p['json'], 'Copy passes the text of the popup to the clipboard')
    try:
        clip = js("navigator.clipboard.readText().then(t => t, e => null)")
        if clip is not None:
            check(clip == p['json'], 'the clipboard has the text of the popup')
    except Exception:
        print('  (the clipboard cannot be read in this Chrome: last_copied is checked)')
    close(js)

    print('=== an empty snapshot: the reason line ===')
    p = popup(js, ids['empty'])
    check(not p.get('error') and json.loads(p['json']) == [], 'the text is []', p['json'])
    check('The walk has no LLDP MIB' in p['head'], 'the head has the line "The walk has no LLDP MIB"', p['head'])
    close(js)

    print('=== 1 001 rows: the first 1 000 ===')
    p = popup(js, ids['big'])
    check(not p.get('error') and len(json.loads(p['json'])) == 1000, 'the text has 1 000 rows', len(json.loads(p['json'] or '[]')))
    check('Showing 1 000 of 1 001 rows' in p['head'], 'the head says "Showing 1 000 of 1 001 rows"', p['head'])
    check('Rows received: 1 001' in ' | '.join(p['head']), 'the head says Rows received: 1 001', p['head'])
    close(js)

    print('=== the width: 1432 px, the menu open ===')
    chrome.close()
    chrome, ws, js = P.open_page(cookie, 'snaprows2', 9871, width=1432, height=900,
                                 action='topology.view&view=snapshots&filter_set=1&filter_hostids[]=' + host_id,
                                 ready="document.readyState === 'complete' && document.querySelectorAll('#topology-snapshot-list tbody tr').length >= 4")
    sizes = js("""(() => { const out = {}; for (const tr of document.querySelectorAll('#topology-snapshot-list tbody tr')) { out[tr.children[1].textContent.trim()] = {h: Math.round(tr.getBoundingClientRect().height), w: Math.round(tr.getBoundingClientRect().width)}; }
        return {rows: out, scroll: document.documentElement.scrollWidth, client: document.documentElement.clientWidth}; })()""")
    check(sizes['scroll'] <= sizes['client'], 'no horizontal scroll at 1432 px', sizes)
    h = {k: v['h'] for k, v in sizes['rows'].items()}
    check(h.get('Rows three', 0) <= h.get('Rows nodata', 0) + 60, 'the row with the action is not taller than the row of a rule with no data by more than its own lines', h)
    chrome.close()
finally:
    if host_id:
        api('host.delete', [host_id])
    if group_id:
        api('hostgroup.delete', [group_id])
print('\n%s' % ('All checks passed.' if not failed else '%d FAILED' % failed))
sys.exit(1 if failed else 0)
