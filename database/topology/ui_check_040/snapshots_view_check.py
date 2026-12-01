#!/usr/bin/env python3
"""The Snapshots view on the real page (topology-1-model.md 2.140 §12.7; FR-C 0.69 V-26, V-19, A-6; task 153 part 3): the switch of the page header has three items for the Super admin (Graph, Last run, Snapshots);
a click on Snapshots opens view=snapshots with the list of the rules and the filters; the Last run view has the run summary and the observation list and no list of snapshots; a click on Graph comes back.
The part "two items for an Admin" is not here: the page of release 1 is for the Super admin (the page refuses every other user), and the check has the login of the Super admin only; the controller test
(`test_graph_endpoint.php` section 8) says what the switch has for each user type. Real page, real clicks. Needs ZBX_UI_USER, ZBX_UI_PASSWORD, google-chrome and the office stand data (R1).
Exit code 1 when a check fails."""
import json, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import page_shot as P

if not os.environ.get('ZBX_UI_USER') or not os.environ.get('ZBX_UI_PASSWORD'):
    print('ZBX_UI_USER and ZBX_UI_PASSWORD are needed')
    sys.exit(2)
cookie = P.login()
failed = 0
LAST = "document.readyState === 'complete' && !!document.getElementById('topology-lastrun-summary') && !!document.getElementById('topology-run-line')"
SNAP = "document.readyState === 'complete' && !!document.getElementById('topology-snapshot-list') && !!document.getElementById('topology-run-line')"


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail)))
    failed += 0 if condition else 1


chrome, ws, js = P.open_page(cookie, 'snapview', 9690, action='topology.view&view=lastrun', ready=LAST)
try:
    SWITCH = "(() => { const r = Array.from(document.querySelectorAll('input[type=radio][name=view]')); return {values: r.map(e => e.value), selected: (r.find(e => e.checked) || {}).value || null, labels: r.map(e => (e.labels && e.labels[0] || {}).textContent) }; })()"
    NO_ERROR = "(() => ({boxes: Array.from(document.querySelectorAll('.msg-bad, .msg-details')).map(e => e.textContent.trim()), unsupported: document.body.textContent.includes('unsupported option')}))()"
    e = js(NO_ERROR)
    check(e['boxes'] == [] and not e['unsupported'], 'the Last run view shows no error message box', e)
    s = js(SWITCH)
    check(s['values'] == ['graph', 'lastrun', 'snapshots'] and s['selected'] == 'lastrun' and s['labels'] == ['Graph', 'Last run', 'Snapshots'], 'the switch has three items for the Super admin: Graph, Last run, Snapshots', s)
    check(js("!document.getElementById('topology-snapshot-list') && !!document.getElementById('topology-lastrun-summary')"), 'the Last run view has the run summary and no list of snapshots (they moved)')
    js("document.querySelector('input[type=radio][name=view][value=snapshots]').click()")
    P.wait_state(ws, js, "location.search.includes('view=snapshots') && " + SNAP, 'the Snapshots view is open')
    e = js(NO_ERROR)
    check(e['boxes'] == [] and not e['unsupported'], 'the Snapshots view shows no error message box (the host filter of the view had an option that the multiselect does not support: found by Dima)', e)
    s = js(SWITCH)
    check(s['selected'] == 'snapshots', 'a click on Snapshots opens view=snapshots; the switch shows it selected', s)
    t = js("""(() => { const t = document.getElementById('topology-snapshot-list'); return {head: Array.from(t.querySelectorAll('thead th')).map(e => e.textContent.trim()), rows: t.querySelectorAll('tbody tr').length,
        links: Array.from(document.querySelectorAll('a')).map(a => a.textContent.trim()).filter(x => ['All', 'Fresh', 'Old', 'Not used', 'None', 'Not supported'].includes(x)),
        row: !!document.getElementById('topology-snapshots-filter'), snapshot: Array.from(document.querySelectorAll('input[name=filter_snapshot_state]')).map(e => e.value), state: Array.from(document.querySelectorAll('input[name=filter_state]')).map(e => e.value),
        has_observations: !!document.getElementById('topology-lastrun-list'), has_summary: !!document.getElementById('topology-lastrun-summary')}; })()""")
    check(t['head'] == ['Host', 'Rule', 'Topology type', 'State', 'Snapshot time', 'Valid rows', 'Allowed age', 'Value not used'] and t['rows'] > 0, 'the Snapshots view has the list with its columns and rows', t)
    check(t['row'] and t['snapshot'] == ['any', 'fresh', 'old', 'not_used', 'none'] and t['state'] == ['any', 'normal', 'not_supported'] and t['links'] == [] and not t['has_observations'] and not t['has_summary'],
          'the filter is one row (Snapshot: five values, State: three), the row of links is gone, and nothing of the last run (task 155)', t)
    js("document.querySelector('input[type=radio][name=view][value=graph]').click()")
    P.wait_state(ws, js, "!location.search.includes('view=snapshots') && typeof view !== 'undefined' && view.first_load_done", 'the graph is open again')
    check(js("!!document.getElementById('topology-canvas')"), 'a click on Graph comes back to the graph')
finally:
    chrome.kill()
print('\nALL OK' if not failed else '\n%d FAILED' % failed)
sys.exit(1 if failed else 0)
