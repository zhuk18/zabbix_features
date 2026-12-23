#!/usr/bin/env python3
"""Page header of the topology page (topology-1-model.md 2.98, §12.1 "Page header", §12.7): one header for the graph view and the last run view.

Checks on the real page: the same title and controls in both views, the switch (selected value, a click opens the other view, Back returns to the graph with its filter),
the links "Neighbor reports", the warning box of an executor that does not run, kiosk mode, the width (no horizontal scroll, the controls on one line). All waits are for a
state of the page (task 116). Needs ZBX_UI_USER, ZBX_UI_PASSWORD, google-chrome and the office stand data. Exit code 1 when a check fails.
"""
import json, os, re, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import page_shot as P

if not os.environ.get('ZBX_UI_USER') or not os.environ.get('ZBX_UI_PASSWORD'):
    print('ZBX_UI_USER and ZBX_UI_PASSWORD are needed')
    sys.exit(2)
cookie = P.login()
failed = 0
RUN_TEXT = r'^(\d+ reporters? ha(s|ve) new data since the last run · )?Last run: \d{4}-\d\d-\d\d '

GRAPH_READY = "document.readyState === 'complete' && typeof view !== 'undefined' && view.first_load_done && view.drawn_nodes && view.drawn_nodes.length > 0 && !!document.getElementById('hostid')"
LASTRUN_READY = "document.readyState === 'complete' && !!document.getElementById('topology-lastrun-summary') && !!document.getElementById('topology-run-line')"
HEADER = """(() => { const nav = document.querySelector('nav[aria-label="Content controls"]'); const items = nav ? Array.from(nav.querySelectorAll(':scope > ul > li')) : [];
    const radio = Array.from(document.querySelectorAll('input[type=radio][name=view]')).find(e => e.checked);
    return {title: (document.querySelector('h1') || {}).textContent, items: items.map(li => ({text: li.textContent.trim(), top: Math.round(li.getBoundingClientRect().top), cls: (li.firstElementChild || {}).className || ''})),
        switch_text: (document.getElementById('topology-switch-row') || {}).textContent, switch_top: Math.round(((document.getElementById('topology-switch-row') || {getBoundingClientRect: () => ({top: -1})}).getBoundingClientRect()).top),
        dot: !!document.querySelector('#topology-run-line .topology-run-dot'), state: (document.getElementById('topology-run-line') || {dataset: {}}).dataset.state, run_disabled: (document.getElementById('topology-ingest-run') || {}).disabled,
        selected: radio ? radio.value : null, values: Array.from(document.querySelectorAll('input[type=radio][name=view]')).map(e => e.value),
        run_line_grey: !!document.querySelector('#topology-run-line.grey'), button: (document.getElementById('topology-ingest-run') || {}).textContent,
        kiosk_icon: !!document.querySelector('nav[aria-label="Content controls"] button[class*=btn-kiosk], nav[aria-label="Content controls"] .btn-kiosk'),
        old_title: /Topology prototype|Topology: last run|Physical topology/.test(document.body.innerText), scroll: document.documentElement.scrollWidth - document.documentElement.clientWidth,
        box_visible: (() => { const b = document.getElementById('topology-executor-missing'); return !!b && b.getBoundingClientRect().height > 0; })()}; })()"""


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail)))
    failed += 0 if condition else 1


def sql(statement):
    return subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', statement], capture_output=True, text=True).stdout.strip()


def graph(width=1452, height=900, extra=''):
    return P.open_page(cookie, 'hdr', 9500, width, height, action='topology.view' + (extra or P.r1_filter()), ready=GRAPH_READY)      # the page starts empty: the check names its filter itself, not the one that an earlier check left in the profile (task 188)


def lastrun(width=1452, height=1000, extra=''):
    return P.open_page(cookie, 'hdr', 9500, width, height, action='topology.view&view=lastrun' + extra, ready=LASTRUN_READY)


def menu(js, mode):
    js("(() => { const s = document.querySelector('.sidebar'); s.classList.toggle('is-compact', %s); s.classList.remove('is-hidden'); window.dispatchEvent(new Event('resize')); })()" % ('true' if mode == 'collapsed' else 'false'))
    P.next_frames(js)


# task 160 part 4: the checks of the header say "nothing requested" and "the executor works": the run row is put in that state first (an earlier check may have left a request: a user request waiting
# with no executor shows "Run requested" and the warning box, as it should since 2.146) and back at the end
import atexit
_saved_run = sql("select requested_at, requested_by, requested_reason, executor_seen_at from topo_run where id = 1").split('\t')
sql("update topo_run set requested_at = 0, requested_by = '', requested_reason = '', executor_seen_at = unix_timestamp() where id = 1")
atexit.register(lambda: sql("update topo_run set requested_at = %s, requested_by = '%s', requested_reason = '%s', executor_seen_at = %s where id = 1" % (_saved_run[0], _saved_run[1], _saved_run[2], _saved_run[3])) if len(_saved_run) == 4 else None)

print('=== the same header in both views (1452 px, menu open) ===')
chrome, ws, js = graph()
g = js(HEADER)
chrome.close()
chrome, ws, js = lastrun()
l = js(HEADER)
chrome.close()
check(g['title'] == 'Topology' and l['title'] == 'Topology', 'the title is "Topology" in both views', [g['title'], l['title']])
check(not g['old_title'] and not l['old_title'], 'no "Topology prototype", "Topology: last run" or "Physical topology" in either view', [g['old_title'], l['old_title']])
# server/055 part 4 (UI 0.16 §12.12): the graph view has "Discover network" after the run state; the last run view has not; "Run reconciliation" follows in both
g_texts = [i['text'] for i in g['items'] if i['text'] != 'Discover network']
check(g_texts[1:2] == [i['text'] for i in l['items']][1:2] == ['Run reconciliation'] and g_texts[-1] == '' and l['items'][-1]['text'] == '' and g['switch_text'] == l['switch_text'] == 'GraphLast runSnapshots',
      'the same controls in the same order: run state with its dot, "Run reconciliation" (["Create device" in the graph view,] kiosk icon last); the switch is a row of its own under the header (task 188)', [g['items'], l['items'], g['switch_text']])
check(g['switch_top'] > max(i['top'] for i in g['items']) and l['switch_top'] > max(i['top'] for i in l['items']) and g['dot'] and l['dot'] and g['state'] in ('idle', 'new-data') and l['state'] in ('idle', 'new-data') and g['run_disabled'] is False,
      'the switch is under the header; the run state has a dot (sheet 11: idle or new data, with the time of the last run) and the button is enabled', [g['switch_top'], g['state'], l['state'], g['run_disabled']])
check(g['run_line_grey'] and l['run_line_grey'] and re.match(RUN_TEXT, g['items'][0]['text']) and re.match(RUN_TEXT, l['items'][0]['text']),
      'the run state is grey text "[<N> reporters have new data since the last run · ]Last run: <time>", not a link', [g['items'][0], l['items'][0]])
check(g['selected'] == 'graph' and l['selected'] == 'lastrun' and g['values'] == l['values'] == ['graph', 'lastrun', 'snapshots'], 'the selected value of the switch is the current view', [g['selected'], l['selected']])
check(g['button'] == 'Run reconciliation' and l['button'] == 'Run reconciliation', 'the button is "Run reconciliation"', [g['button'], l['button']])
check(len({i['top'] for i in g['items']}) == 1 and len({i['top'] for i in l['items']}) == 1, 'the controls are on one line at 1452 px', [g['items'], l['items']])
check(g['scroll'] <= 0 and l['scroll'] <= 0, 'no horizontal scroll at 1452 px, menu open', [g['scroll'], l['scroll']])
check(not g['box_visible'] and not l['box_visible'], 'no warning box while the executor works (nothing requested)', [g['box_visible'], l['box_visible']])

print('=== the width with the menu collapsed (1268 px) ===')
chrome, ws, js = graph(1268, 900)
menu(js, 'collapsed')
g = js(HEADER)
chrome.close()
chrome, ws, js = lastrun(1268, 1000)
menu(js, 'collapsed')
l = js(HEADER)
chrome.close()
check(g['scroll'] <= 0 and l['scroll'] <= 0, 'no horizontal scroll at 1268 px, menu collapsed', [g['scroll'], l['scroll']])
check(len({i['top'] for i in g['items']}) == 1 and len({i['top'] for i in l['items']}) == 1, 'the controls are on one line at 1268 px', [g['items'], l['items']])

print('=== the switch, the URL and Back ===')
chrome, ws, js = graph()
js("""(() => { const h = Array.from(view.nodes.values()).find(n => n.type === 'host' && n.label === 'SW13-10-ACC-6000-48G'); jQuery('#hostid').multiSelect('addData', [{id: h.hostid, name: h.name}]);
    document.getElementById('topology-filter-hops').value = '2'; document.getElementById('topology-filter-apply').click(); return 1; })()""")
P.until(js, "view.idle && view.loads_done >= 2", 'the filter is applied')
before = js("({url: location.search, hostid: (jQuery('#hostid').multiSelect('getData')[0] || {}).id, hops: document.getElementById('topology-filter-hops').value, nodes: view.drawn_nodes.length, k: Math.round(view.zoom_transform.k * 1000) / 1000})")
check('hostid=' in before['url'] and 'hops=2' in before['url'], 'Apply writes the filter into the URL', before)
js("document.querySelector('input[type=radio][name=view][value=lastrun]').click()")
P.until(js, "location.search.includes('view=lastrun') && document.readyState === 'complete' && !!document.getElementById('topology-lastrun-summary')", 'the last run view is open')
now = js(HEADER)
check(now['selected'] == 'lastrun' and now['title'] == 'Topology', 'a click on "Last run" opens the last run view; the switch shows "Last run"', now['selected'])
js("history.back()")
P.until(js, GRAPH_READY + " && location.search.includes('hostid=')", 'Back: the graph is open again with its filter in the URL')
P.idle(js)
back = js("({url: location.search, hostid: (jQuery('#hostid').multiSelect('getData')[0] || {}).id, hops: document.getElementById('topology-filter-hops').value, nodes: view.drawn_nodes.length, k: Math.round(view.zoom_transform.k * 1000) / 1000, selected: document.querySelector('input[type=radio][name=view]:checked').value})")
check(back['hostid'] == before['hostid'] and back['hops'] == before['hops'] and back['nodes'] == before['nodes'] and back['k'] == before['k'] and back['selected'] == 'graph',
      'Back returns to the graph with the same filter, the same nodes and the same fit', [before, back])
chrome.close()

print('=== "Neighbor reports" (menu of the label of a Device, menu of a line) opens the last run view with the list filtered ===')
chrome, ws, js = graph()
P.node_menu(js, 'SW12-10-CORE-6000-48G', choose=None, node_type='host')
js("Array.from(document.querySelectorAll('.menu-popup-item')).find(e => e.textContent.trim() === 'Neighbor reports').click()")
P.until(js, "location.search.includes('view=lastrun') && location.search.includes('device_id=') && document.readyState === 'complete' && !!document.getElementById('topology-lastrun-summary')", 'the last run view of the Device is open')
now = js(HEADER)
chips = js("document.body.innerText.includes('Device: ')")
check(now['selected'] == 'lastrun' and chips, 'the item "Neighbor reports" of the label menu opens the last run view with the Device in its filter; the switch shows "Last run"', [now['selected'], chips])
chrome.close()
chrome, ws, js = graph()
P.line_menu(js, "view.line_entries.find(e => e.link && e.link.type === 'physical_link' && e.menu)", choose=None)
js("Array.from(document.querySelectorAll('.menu-popup-item')).find(e => e.textContent.trim().startsWith('Neighbor reports')).click()")
P.until(js, "location.search.includes('view=lastrun') && location.search.includes('port_id=') && document.readyState === 'complete' && !!document.getElementById('topology-lastrun-summary')", 'the last run view of the port is open')
check(js("document.body.innerText.includes('Port: ')"), 'the item "Neighbor reports" of the menu of a line opens the last run view with the Port in its filter')
chrome.close()

print('=== the executor does not run: a warning box in both views ===')
saved_stop = sql('select automatic_runs_stopped from topo_run where id = 1')


def waiting(open_page):
    """The page opened while a request waits and the executor was not seen for 10 minutes. The request is a `timer` one with the automatic runs stopped: no server takes it. A running server writes
    executor_seen_at every 10 s, so the state is seeded again right before each load, and a load that it got in between is done again."""
    for attempt in range(4):
        sql("update topo_run set automatic_runs_stopped = 1, requested_at = unix_timestamp() - 600, requested_by = '', requested_reason = 'timer', executor_seen_at = unix_timestamp() - 600 where id = 1")
        chrome, ws, js = open_page()
        state = js(HEADER)
        text = js("(document.getElementById('topology-executor-missing') || {}).textContent")
        chrome.close()
        if state['box_visible']:
            break
    return state, text


try:
    # a request waits and the executor was not seen for 2 minutes (2.146, 2.147): the warning box
    g, text = waiting(graph)
    l = waiting(lastrun)[0]
    check(g['box_visible'] and l['box_visible'] and text == 'The reconciliation does not run. Check that StartTopologyManagers=1 is set in the configuration file of Zabbix server and that the server runs.', 'a request waits and the executor was not seen for 2 minutes: the warning box shows in both views', [g['box_visible'], l['box_visible'], text])
    check(not any('does not run' in i['text'] for i in g['items'] + l['items']), 'the warning is not part of the header text', [g['items'], l['items']])
    never = graph()
    never_text = never[2]("(document.getElementById('topology-never-ran') || {}).textContent")
    never[0].close()
    check(never_text == 'The reconciliation has never run. Check that StartTopologyManagers=1 is set in the configuration file of Zabbix server, or click Run reconciliation.', 'the warning "never run" names the option (the box is in the page also while it is hidden)', never_text)
finally:
    sql("update topo_run set automatic_runs_stopped = %d, requested_at = 0, requested_by = '', requested_reason = '', executor_seen_at = unix_timestamp() where id = 1" % int(saved_stop))

print('=== the controls of the graph area (task 117 section 2) ===')
chrome, ws, js = graph()
k0 = js("view.zoom_transform.k")
js("document.getElementById('topology-zoom-in').click()")
P.next_frames(js)
k1 = js("view.zoom_transform.k")
js("document.getElementById('topology-zoom-out').click(); document.getElementById('topology-zoom-out').click()")
P.next_frames(js)
k2 = js("view.zoom_transform.k")
js("document.getElementById('topology-fit').click()")
P.next_frames(js)
k3 = js("view.zoom_transform.k")
check(k1 > k0 and k2 < k1 and 0 < k3 <= 2, 'zoom in enlarges, zoom out reduces, Fit sets the scale that shows the whole graph (the page check "Fit" measures it)', [k0, k1, k2, k3])
check(js("!document.getElementById('topology-toolbar') && !document.getElementById('topology-legend-button')"), 'no toolbar row and no Legend button above the graph')
legend0 = js("document.getElementById('topology-legend').classList.contains('topology-legend-collapsed')")
js("document.getElementById('topology-legend-head').click()")
P.idle(js)
chrome.close()
chrome, ws, js = graph()
legend1 = js("document.getElementById('topology-legend').classList.contains('topology-legend-collapsed')")
check(legend0 != legend1, 'the collapsed state of the legend is kept for the user (read again after a reload)', [legend0, legend1])
js("document.getElementById('topology-legend-head').click()")      # back to what it was
P.idle(js)
chrome.close()

print('=== the graph area reaches the standard footer, at 1366 x 768 and 1920 x 1080, and follows a resize (task 117 section 5) ===')
FOOT = """(() => { const r = e => e.getBoundingClientRect(); const p = r(document.querySelector('.topology-prototype')), f = r(document.querySelector('footer')), panel = r(document.getElementById('topology-panel')), w = document.querySelector('.wrapper');
    return {gap: Math.round(f.top - p.bottom), panel_to_page: Math.round(p.bottom - panel.bottom), footer_visible: f.bottom <= innerHeight + 1, scroll_y: w.scrollHeight - w.clientHeight, win: innerHeight}; })()"""
for width, height in ((1366, 768), (1920, 1080)):
    chrome, ws, js = graph(width, height)
    st = js(FOOT)
    # the menu open takes 232 px: at 1366 the content is narrower than the minimum width of Zabbix, so the page has its own horizontal scroll bar; the footer is then above it
    check(0 <= st['gap'] <= 16 and st['panel_to_page'] <= 2 and st['scroll_y'] <= 0, 'at %d x %d the graph area and the panel end at the footer (the room of main only: %s px)' % (width, height, st['gap']), st)
    chrome.close()
chrome, ws, js = graph(1920, 1080)
ws.call('Emulation.setDeviceMetricsOverride', width=1366, height=700, deviceScaleFactor=1, mobile=False)
P.until(js, "innerHeight === 700", 'the window is 700 px high')
P.until(js, "(() => { const p = document.querySelector('.topology-prototype').getBoundingClientRect(), f = document.querySelector('footer').getBoundingClientRect(); return Math.abs(f.top - p.bottom) <= 16; })()", 'the graph area follows the resize down to the footer')
st = js(FOOT)
check(st['win'] == 700 and 0 <= st['gap'] <= 16, 'the graph area follows a resize of the window (1920 x 1080 to 1366 x 700)', st)
chrome.close()

print('=== kiosk mode ===')
KIOSK_ON = "document.readyState === 'complete' && !!document.querySelector('.layout-mode[data-layout-mode=\"0\"]')"      # the button "Normal view" is there
KIOSK_OFF = "document.readyState === 'complete' && !!document.querySelector('.layout-mode[data-layout-mode=\"1\"]') && !!document.querySelector('#topology-switch-row input[type=radio][name=view]')"
try:
    for name, opener in (('graph', graph), ('last run', lastrun)):
        chrome, ws, js = opener()
        js("document.querySelector('.layout-mode[data-layout-mode=\"1\"]').click()")      # the page saves the mode in the user profile and reloads
        P.until(js, KIOSK_ON, 'kiosk mode is on (%s view)' % name)
        if name == 'graph':
            P.until(js, GRAPH_READY, 'the graph is loaded in kiosk mode')
            P.idle(js)
            fit = js("(() => { const p = document.querySelector('.topology-prototype'); const b = p.getBoundingClientRect(); return {kiosk_class: p.classList.contains('topology-kiosk'), bottom: Math.round(b.bottom), inner: innerHeight}; })()")
            check(fit['kiosk_class'] and fit['inner'] - fit['bottom'] < 60, 'kiosk mode, graph view: the view fills the window', fit)
        else:
            P.until(js, "document.readyState === 'complete' && !!document.getElementById('topology-lastrun-summary')", 'the last run view is loaded in kiosk mode (the header is not drawn)')
        js("document.querySelector('.layout-mode[data-layout-mode=\"0\"]').click()")
        P.until(js, KIOSK_OFF, 'leaving kiosk mode (%s view)' % name)
        back = js(HEADER)
        check(back['title'] == 'Topology' and len(back['items']) >= 3, 'leaving kiosk mode (%s view) restores the header' % name, back['title'])
        chrome.close()
finally:
    # the mode is a setting of the user profile: never leave it on
    sql("delete from profiles where idx = 'web.layout.mode' and userid = (select userid from users where username = '%s')" % os.environ['ZBX_UI_USER'].replace("'", ''))

print('\n%s' % ('%d check(s) FAILED' % failed if failed else 'All header checks passed.'))
sys.exit(1 if failed else 0)
