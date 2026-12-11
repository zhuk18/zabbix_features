#!/usr/bin/env python3
"""The kept filter of the graph on the real page (topology-1-model.md 2.117, 2.118 §12.7 "Filter in the profile"; FR-C V-1 decision 7; task 151 part 3): Reset (the empty start, the hint), Apply a host group (the graph
draws, the profile keeps it), open the page again from the menu (no filter in the URL: the group is back and the graph draws), open it by a link with another filter (that filter is shown, the kept one is
unchanged), Reset (the empty start; the profile has no filter; the page opened again from the menu is empty too). At the end the UI user keeps no filter. Real page, real clicks on the controls.
Needs ZBX_UI_USER, ZBX_UI_PASSWORD, google-chrome and the office stand data (R1). Exit code 1 when a check fails."""
import json, os, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import page_shot as P

if not os.environ.get('ZBX_UI_USER') or not os.environ.get('ZBX_UI_PASSWORD'):
    print('ZBX_UI_USER and ZBX_UI_PASSWORD are needed')
    sys.exit(2)
cookie = P.login()
failed = 0
READY = "document.readyState === 'complete' && typeof view !== 'undefined' && view.first_load_done && !!document.getElementById('hostid') && view.idle"


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail)))
    failed += 0 if condition else 1


def sql(statement):
    return subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', statement], capture_output=True, text=True).stdout.strip()


def kept():
    """The keys of the filter in the profile of the UI user (ZBX_UI_USER, not Admin: D46): idx => values. The row `.active` is the open or closed state of the filter panel (task 188), not a filter field."""
    rows = sql("SELECT idx, value_id, value_str, value_int FROM profiles WHERE idx LIKE 'web.topology.filter.%' AND idx <> 'web.topology.filter.active' AND userid = (SELECT userid FROM users WHERE username = '" + os.environ['ZBX_UI_USER'].replace("'", '') + "') ORDER BY idx")
    return {line.split('\t')[0]: line.split('\t')[1:] for line in rows.split('\n') if line}


def go(ws, js, query):
    """Open the page by a URL (the menu item has none)."""
    js("window.__old_page = true")      # a marker of the page that is left: the new page does not have it (a wait for the ready state alone is true on the old page before the navigation commits)
    ws.call('Page.navigate', url=P.BASE + 'zabbix.php?action=topology.view' + query)
    P.wait_state(ws, js, "typeof window.__old_page === 'undefined' && " + READY, 'the page is loaded and idle')


STATE = """(() => ({nodes: view.drawn_nodes.length, hint: (document.getElementById('topology-graph-state') || {}).textContent || '', hint_visible: !!document.getElementById('topology-graph-state') && !document.getElementById('topology-graph-state').hidden,
    groups: jQuery('#groupids_').multiSelect('getData').map(i => i.name), host: (jQuery('#hostid').multiSelect('getData')[0] || {}).name || null}))()"""
group = sql("SELECT groupid, name FROM hstgrp WHERE name = 'Test'").split('\t')
sw12 = sql("SELECT hostid, name FROM hosts WHERE host LIKE 'SW12%' ORDER BY hostid LIMIT 1").split('\t')
chrome, ws, js = P.open_page(cookie, 'kept', 9660, action='topology.view' + P.r1_filter())
try:
    print('=== Reset: the empty start ===')
    js("document.getElementById('topology-filter-clear').click()")
    P.until(js, "view.idle && view.drawn_nodes.length === 0", 'Reset: the graph is empty')
    s = js(STATE)
    check(s['nodes'] == 0 and s['hint_visible'] and s['hint'] == 'Filter is not setSelect a focus host or host groups to draw the topology, or find a device.', 'Reset: no node and the empty start "Filter is not set" with its line (task 188 part 3)', s)
    check(kept() == {}, 'Reset: the profile has no filter', kept())

    print('=== Apply a host group ===')
    js("""(() => { jQuery('#groupids_').multiSelect('addData', [%s]); document.getElementById('topology-filter-hops').value = '2'; document.getElementById('topology-filter-apply').click(); })()""" % json.dumps({'id': group[0], 'name': group[1]}))
    P.until(js, "view.idle && view.drawn_nodes.length > 0", 'Apply: the graph draws')
    s = js(STATE)
    check(s['nodes'] > 0 and not s['hint_visible'], 'Apply: the graph draws and the hint is gone', s)
    P.until(js, "true", 'the request that keeps the filter has been sent')
    import time
    for _ in range(50):
        if kept().get('web.topology.filter.groupids'):
            break
        time.sleep(0.2)
    k = kept()
    check(k.get('web.topology.filter.groupids', [''])[0] == group[0] and k.get('web.topology.filter.hops', ['', '', ''])[1] == '2', 'Apply: the profile keeps the host group and the depth (web.topology.filter.*)', k)

    print('=== open the page again from the menu (no filter in the URL) ===')
    go(ws, js, '')
    P.until(js, "view.drawn_nodes.length > 0", 'the kept filter draws the graph')
    s = js(STATE)
    check(s['groups'] == [group[1]] and s['nodes'] > 0 and not s['hint_visible'], 'the page opened from the menu has the kept host group and draws the graph', s)

    print('=== a link with another filter ===')
    before = kept()
    go(ws, js, '&hostid=%s&hops=1' % sw12[0])
    P.until(js, "view.drawn_nodes.length > 0", 'the link draws its own filter')
    s = js(STATE)
    check(s['host'] == sw12[1] and s['groups'] == [] and s['nodes'] > 0, 'the link shows its own filter (the focus host SW12, no host group)', s)
    check(kept() == before, 'and the kept filter is unchanged', [before, kept()])
    go(ws, js, '')
    P.until(js, "jQuery('#groupids_').multiSelect('getData').length > 0 || view.drawn_nodes.length > 0", 'the kept filter is shown (the page is reloaded)', timeout=20.0)
    s = js(STATE)
    check(s['groups'] == [group[1]] and s['host'] is None, 'the menu item again: the kept filter, not the one of the link', [s, kept()])

    print('=== Reset ===')
    js("document.getElementById('topology-filter-clear').click()")
    P.until(js, "view.idle && view.drawn_nodes.length === 0", 'Reset: the graph is empty')
    for _ in range(50):
        if kept() == {}:
            break
        time.sleep(0.2)
    check(kept() == {}, 'Reset: the profile has no filter', kept())
    go(ws, js, '')
    s = js(STATE)
    check(s['nodes'] == 0 and s['hint_visible'] and s['groups'] == [], 'the page opened again from the menu is the empty start', s)
finally:
    chrome.kill()
    sql("DELETE FROM profiles WHERE idx LIKE 'web.topology.filter.%' AND userid = (SELECT userid FROM users WHERE username = '" + os.environ['ZBX_UI_USER'].replace("'", '') + "')")      # the UI user keeps no filter
print('\nALL OK' if not failed else '\n%d FAILED' % failed)
sys.exit(1 if failed else 0)
