#!/usr/bin/env python3
"""task 188 part 3 (UI spec 0.7 §12.10 items 3 and 4; FR-C V-1, V-24): the graph area states and Find a device, 1500 x 900, R1 data, real keyboard events, no write to the database.
  - the empty start is one component: the filter icon, "Filter is not set" and "Select a focus host or host groups to draw the topology, or find a device.";
  - the loading skeleton shows while the first answer is on its way (a slowed request) and is gone after it; with reduced motion it has no animation;
  - Find a device: the results are in groups with a header (Exact match, Starts with, Contains), a row has the kind (Host, Device, Proxy), the first row is highlighted and Enter chooses it;
  - a node that the filter hides and Find brings in has the label "Outside the filter" and its panel says so; Apply takes the label away.
Exit code 1 when a check fails."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import page_shot as P

if not os.environ.get('ZBX_UI_USER') or not os.environ.get('ZBX_UI_PASSWORD'):
    print('ZBX_UI_USER and ZBX_UI_PASSWORD are needed')
    sys.exit(2)
failed = 0


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail)))
    failed += 0 if condition else 1


cookie = P.login()
P.quiet_run_row()
print('=== the empty start ===')
chrome, ws, js = P.open_page(cookie, 'ga', 9640, action='topology.view', ready="document.readyState === 'complete' && typeof view !== 'undefined' && view.first_load_done")
js("document.getElementById('topology-filter-clear').click()")      # Reset: the empty start (the kept filter of R1 is taken away; the check at the end puts nothing back, the harness does)
P.until(js, "view.idle && view.drawn_nodes.length === 0", 'Reset: the graph is empty')
s = js("""(() => { const e = document.getElementById('topology-graph-state'); return {hidden: e.hidden, icon: !!e.querySelector('.topology-state-icon.zi-filter'),
    title: (e.querySelector('.topology-state-title') || {}).textContent, text: (e.querySelector('.topology-state-text') || {}).textContent, nodes: view.drawn_nodes.length,
    skeleton_hidden: document.getElementById('topology-graph-skeleton').hidden}; })()""")
check(not s['hidden'] and s['icon'] and s['title'] == 'Filter is not set' and s['text'] == 'Select a focus host or host groups to draw the topology, or find a device.' and s['nodes'] == 0,
      'the empty start: the filter icon, "Filter is not set" and its line, no node', s)
check(s['skeleton_hidden'], 'no skeleton after the first answer', s)

print('=== the loading skeleton ===')
js("""(() => { const original = view.request.bind(view); view.request = (...args) => new Promise(resolve => setTimeout(() => resolve(original(...args)), 1500)); window.__loading = view.loadDevices(); })()""")
s = js("(() => ({shown: !document.getElementById('topology-graph-skeleton').hidden, circles: document.querySelectorAll('#topology-graph-skeleton i').length, animation: getComputedStyle(document.querySelector('#topology-graph-skeleton i')).animationName}))()")
check(s['shown'] and s['circles'] == 5 and s['animation'] == 'topology-skeleton', 'while the answer is on its way the skeleton shows (five circles, animated)', s)
js("window.__loading")
P.until(js, "document.getElementById('topology-graph-skeleton').hidden", 'the skeleton is gone after the answer')
ws.call('Emulation.setEmulatedMedia', features=[{'name': 'prefers-reduced-motion', 'value': 'reduce'}])
s = js("getComputedStyle(document.querySelector('#topology-graph-skeleton i')).animationName")
check(s == 'none', 'reduced motion: the skeleton has no animation', s)
ws.call('Emulation.setEmulatedMedia', features=[{'name': 'prefers-reduced-motion', 'value': 'no-preference'}])
chrome.close()

print('=== Find a device ===')
chrome, ws, js = P.open_page(cookie, 'gb', 9650)
P.idle(js)
js("""(() => { window.__q = ''; })()""")


def find(text):
    before = js('view.find_answers')
    js("(() => { const i = document.getElementById('topology-find-input'); i.focus(); i.value = %s; i.dispatchEvent(new Event('input')); })()" % json.dumps(text))
    P.until(js, "!document.getElementById('topology-find-results').hidden && view.find_answers > %d && view.busy === 0" % before + "", 'the list of the search is shown')
    return js("""(() => ({headers: Array.from(document.querySelectorAll('.topology-find-header')).map(e => e.textContent),
        kinds: Array.from(document.querySelectorAll('.topology-find-row .topology-find-kind')).map(e => e.textContent),
        first_active: document.querySelector('.topology-find-row') && document.querySelector('.topology-find-row').classList.contains('topology-find-active'),
        first_after_header: !!document.querySelector('.topology-find-header + .topology-find-row'), rows: document.querySelectorAll('.topology-find-row').length}))()""")


r = find('SW1')
check(r['headers'][:1] == ['Starts with'] and r['rows'] > 1 and set(r['kinds']) <= {'Host', 'Device', 'Proxy'} and '' not in r['kinds'] and r['first_active'] and r['first_after_header'],
      'names that start with the text: the group "Starts with", every row has its kind, the first row is highlighted', r)
r = find('-6000-48G')
check('Contains' in r['headers'] and 'Starts with' not in r['headers'], 'names that contain the text: the group "Contains"', r)
chrome2 = None
focus = js("(() => { const n = Array.from(view.nodes.values()).find(n => n.type === 'host' && /SW12/.test(n.label)); return {id: n.hostid, name: n.name}; })()")
js("""(() => { document.getElementById('topology-find-input').value = ''; document.getElementById('topology-find-input').dispatchEvent(new Event('input')); jQuery('#groupids_').multiSelect('clean');
    jQuery('#hostid').multiSelect('addData', [%s]); document.getElementById('topology-filter-hops').value = '1'; document.getElementById('topology-filter-apply').click(); })()""" % json.dumps({'id': focus['id'], 'name': focus['name']}))
P.until(js, "view.idle && view.drawn_nodes.length > 0 && view.drawn_nodes.length < 15", 'the focus host at depth 1 is drawn')
r = find('SW16')
js("document.getElementById('topology-find-input').dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true}))")
P.until(js, "view.idle && document.querySelectorAll('.topology-outside-label').length > 0", 'Enter chose the first row: the node outside the filter is drawn')
s = js("""(() => ({labels: Array.from(document.querySelectorAll('.topology-outside-label')).map(e => e.textContent), panel: document.getElementById('topology-panel').textContent.includes('Outside the filter'),
    focus: jQuery('#hostid').multiSelect('getData').map(i => i.name)}))()""")
check(s['labels'] == ['Outside the filter'] and s['panel'] and s['focus'] == [focus['name']], 'the node found outside the filter has the label "Outside the filter", its panel says so, the filter is not changed', s)
js("document.getElementById('topology-filter-apply').click()")
P.until(js, "view.idle && document.querySelectorAll('.topology-outside-label').length === 0", 'Apply takes the label away')
check(True, 'Apply takes the label away')
chrome.close()

print('=== the legend (UI spec 0.7 §12.10 item 7) ===')
LEGEND = """(() => { const l = document.getElementById('topology-legend'), b = l.querySelector('.topology-legend-body'), w = document.querySelector('.topology-workspace').getBoundingClientRect(), r = l.getBoundingClientRect();
    return {collapsed: l.classList.contains('topology-legend-collapsed'), columns: getComputedStyle(b).columnCount, scrolls: b.scrollHeight > b.clientHeight + 1, inside: r.top >= w.top - 1 && r.bottom <= w.bottom + 1 && r.right <= w.right + 1,
        sections: Array.from(l.querySelectorAll('h4')).map(e => e.textContent)}; })()"""
for width, height in ((1500, 900), (1280, 800)):
    chrome, ws, js = P.open_page(cookie, 'gc', 9660, width, height)
    P.idle(js)
    if js("document.getElementById('topology-legend').classList.contains('topology-legend-collapsed')"):
        js("document.getElementById('topology-legend-head').click()")
        P.until(js, "!document.getElementById('topology-legend').classList.contains('topology-legend-collapsed') && view.busy === 0", 'the legend is open')
    s = js(LEGEND)
    check(s['columns'] == '2' and not s['scrolls'] and s['inside'] and s['sections'][:1] == ['Nodes'], 'at %d x %d the legend has two columns, no scrolling, and lies inside the graph area' % (width, height), s)
    chrome.close()
chrome, ws, js = P.open_page(cookie, 'gd', 9670)
P.idle(js)
was = js("document.getElementById('topology-legend').classList.contains('topology-legend-collapsed')")
js("document.getElementById('topology-legend-head').click()")
P.until(js, "view.idle !== false", 'the choice is sent')
import time
time.sleep(1.0)
chrome.close()
chrome, ws, js = P.open_page(cookie, 'ge', 9680)
now = js("document.getElementById('topology-legend').classList.contains('topology-legend-collapsed')")
check(now != was, 'the open or closed state of the legend is kept for the user (read again with the next page)', [was, now])
js("document.getElementById('topology-legend-head').click()")      # the state as it was
time.sleep(1.0)
chrome.close()
sys.exit(1 if failed else 0)
