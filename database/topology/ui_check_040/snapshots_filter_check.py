#!/usr/bin/env python3
"""Task 155 (model 2.142 §12.7 "Snapshots"; FR-C 0.70 V-26; D38; cases C-255, C-256, C-257, C-283): the filter row of the Snapshots view on the real page.

One row under the page header with Hosts (multiselect), Snapshot (Any, Fresh, Old, Not used, No data), State (Any, Normal, Not supported), Apply and Reset; each field and Apply; the filter that Apply keeps in
the profile of the user (`web.topology.snapshots.filter.*`, read from the table `profiles` by the check) and that the view shows when it opens with no filter in the URL; a link with a filter that shows it and
does not change the kept one; Reset; the width (1 460 px and the minimum page width, 1 432 px = the 1 200 px of content of the theme and the open menu of 232 px: no control cut, no horizontal scroll; a page shot of each in /tmp/topo_t_snapshots_filter_<width>.png).
Needs ZBX_UI_USER, ZBX_UI_PASSWORD, google-chrome and R1 in the lab. The profile rows of the view are deleted at the end. Exit code 1 when a check fails."""
import base64, json, os, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import page_shot as P

if not os.environ.get('ZBX_UI_USER') or not os.environ.get('ZBX_UI_PASSWORD'):
    print('ZBX_UI_USER and ZBX_UI_PASSWORD are needed')
    sys.exit(2)
cookie = P.login()
failed = 0
LIST = "document.readyState === 'complete' && !!document.getElementById('topology-snapshot-list') && !!document.getElementById('topology-snapshots-filter')"


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail)))
    failed += 0 if condition else 1


def sql(statement):
    return subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', statement], capture_output=True, text=True).stdout.strip()


def kept():
    return sql("SELECT COUNT(*) FROM profiles WHERE idx LIKE 'web.topology.snapshots.%' AND userid = (SELECT userid FROM users WHERE username = '" + os.environ['ZBX_UI_USER'].replace("'", '') + "')")


STATE = """(() => ({snapshot: (document.querySelector('input[name=filter_snapshot_state]:checked') || {}).value, state: (document.querySelector('input[name=filter_state]:checked') || {}).value,
    rows: Array.from(document.querySelectorAll('#topology-snapshot-list tbody tr')).map(tr => ({host: tr.children[0].textContent.trim(), state: (tr.children[3] || {textContent: ''}).textContent.trim()})),
    row_text: document.getElementById('topology-snapshots-filter').textContent, url: location.search}))()"""
hostid, host = (sql("SELECT hostid, name FROM hosts WHERE host LIKE 'SW14%' ORDER BY hostid LIMIT 1") + '\t').split('\t')[:2]
chrome = None
try:
    chrome, ws, js = P.open_page(cookie, 'snapfilter', 9700, width=1460, action='topology.view&view=snapshots&filter_rst=1', ready=LIST)

    def go(query, expect):
        js("location.href = 'zabbix.php?action=topology.view&view=snapshots%s'" % query)
        P.wait_state(ws, js, "%s && %s" % (expect, LIST), 'the view %s is open' % query)
        return js(STATE)

    print('=== the row ===')
    layout = js("""(() => { const f = document.getElementById('topology-snapshots-filter'), l = document.getElementById('topology-snapshot-list'), r = f.getBoundingClientRect(), lr = l.getBoundingClientRect();
        return {form_top: r.top, form_bottom: r.bottom, list_top: lr.top, labels: Array.from(f.querySelectorAll('label')).map(e => e.textContent.trim()),
            snapshot: Array.from(document.querySelectorAll('input[name=filter_snapshot_state]')).map(e => e.value), state: Array.from(document.querySelectorAll('input[name=filter_state]')).map(e => e.value),
            buttons: Array.from(f.querySelectorAll('button, input[type=submit]')).map(e => (e.textContent || e.value).trim()), multiselect: !!f.querySelector('.multiselect'),
            links: Array.from(document.querySelectorAll('a')).map(a => a.textContent.trim()).filter(x => ['All', 'Fresh', 'Old', 'Not used', 'None', 'Not supported'].includes(x))}; })()""")
    check(layout['form_bottom'] <= layout['list_top'] and layout['form_top'] > 0, 'the filter is one row above the list, under the header', layout)
    check(layout['multiselect'] and layout['snapshot'] == ['any', 'fresh', 'old', 'not_used', 'none'] and layout['state'] == ['any', 'normal', 'not_supported'], 'Hosts is a multiselect; Snapshot has five values and State has three', layout)
    check('Apply' in layout['buttons'] and 'Reset' in layout['buttons'] and layout['links'] == [], 'Apply and Reset; no row of links', layout)
    s = js(STATE)
    check(s['snapshot'] == 'any' and s['state'] == 'any' and len(s['rows']) > 0, 'with no filter: Any and Any, every rule listed', s['rows'][:2])
    check('No data' in js("Array.from(document.querySelectorAll('input[name=filter_snapshot_state]')).map(e => e.parentElement.textContent).join(' ')") and 'None' not in layout['labels'], 'the state none is shown as "No data" in the filter')

    print('=== each field and Apply ===')
    js("document.getElementById('topology-snapshot-state-old').click(); document.getElementById('topology-snapshots-apply').click()")
    P.wait_state(ws, js, "location.search.includes('filter_snapshot_state=old') && " + LIST, 'Snapshot Old applied')
    s = js(STATE)
    check(s['snapshot'] == 'old' and all(r['state'].startswith('Old') for r in s['rows'] if r['host'] != 'No data found'), 'Snapshot Old: only old rules (R1 has none: the list says "No data found", which is an empty list, not a row)', s)
    check(int(kept()) >= 1, 'Apply keeps the filter in the profile (web.topology.snapshots.filter.*)', kept())
    js("document.getElementById('topology-snapshot-state-any').click(); document.getElementById('topology-rule-state-normal').click(); document.getElementById('topology-snapshots-apply').click()")
    P.wait_state(ws, js, "location.search.includes('filter_state=normal') && " + LIST, 'State Normal applied')
    s = js(STATE)
    check(s['state'] == 'normal' and s['snapshot'] == 'any' and len(s['rows']) > 0 and not any('Not supported' in r['state'] for r in s['rows']), 'State Normal: the rules that are supported', s['rows'][:2])
    s = go('&filter_set=1&filter_hostids[]=' + hostid, "location.search.includes('filter_set')")
    check(host in s['row_text'] and len(s['rows']) > 0 and all(r['host'] == host for r in s['rows']), 'Hosts: the multiselect shows the host and only its rules are listed', s['rows'][:2])

    print('=== the kept filter ===')
    js("document.getElementById('topology-snapshot-state-fresh').click(); document.getElementById('topology-snapshots-apply').click()")
    P.wait_state(ws, js, "location.search.includes('filter_snapshot_state=fresh') && " + LIST, 'Snapshot Fresh applied')
    s = go('', "!location.search.includes('filter_') && !location.search.includes('filter_set')")
    check(s['snapshot'] == 'fresh' and host in s['row_text'], 'the view opens with the filter of the last Apply (no filter in the URL)', s)
    s = go('&filter_snapshot_state=none', "location.search.includes('filter_snapshot_state=none')")
    check(s['snapshot'] == 'none' and s['state'] == 'any' and host not in s['row_text'], 'a link with a filter shows that filter alone (the fields it does not name are Any)', s)
    s = go('', "!location.search.includes('filter_')")
    check(s['snapshot'] == 'fresh' and host in s['row_text'], 'and the link did not change the kept filter', s)
    js("document.getElementById('topology-snapshots-reset').click()")
    P.wait_state(ws, js, "location.search.includes('filter_rst') && " + LIST, 'Reset')
    s = js(STATE)
    check(s['snapshot'] == 'any' and s['state'] == 'any' and host not in s['row_text'] and len(s['rows']) > 0 and kept() == '0', 'Reset clears the filter and the profile keys', [s['snapshot'], s['state'], kept()])
    s = go('', "!location.search.includes('filter_')")
    check(s['snapshot'] == 'any' and s['state'] == 'any', 'the view opens with no filter after Reset')

    print('=== the width ===')
    # the minimum page width: the content area of the Zabbix theme has --min-content-size 1200 px, and the menu (open) takes 232 px: the window is 1432 px wide at the minimum (a narrower window scrolls
    # sideways in Zabbix itself, whatever the page shows)
    for width in (1460, 1432):
        chrome.close()
        chrome, ws, js = P.open_page(cookie, 'snapfilter', 9700, width=width, action='topology.view&view=snapshots&filter_rst=1', ready=LIST)
        fit = js("""(() => { const f = document.getElementById('topology-snapshots-filter'), r = f.getBoundingClientRect(), cut = [];
            f.querySelectorAll('label, input, button, .multiselect, .radio-list-control').forEach(e => { const b = e.getBoundingClientRect(); if (b.width > 0 && (b.right > r.right + 1 || b.left < r.left - 1 || b.right > innerWidth + 1)) { cut.push((e.id || e.className || e.tagName) + ':' + Math.round(b.right)); } });
            return {inner: innerWidth, scroll: document.documentElement.scrollWidth, form_right: Math.round(r.right), cut: cut, rows: new Set(Array.from(f.children).map(e => Math.round(e.getBoundingClientRect().top))).size}; })()""")
        check(fit['cut'] == [] and fit['scroll'] <= fit['inner'], 'at %d px no control is cut and there is no horizontal scroll (the row has %d line(s))' % (width, fit['rows']), fit)
        with open('/tmp/topo_t_snapshots_filter_%d.png' % width, 'wb') as f:
            f.write(base64.b64decode(ws.call('Page.captureScreenshot', format='png')['data']))
finally:
    if chrome is not None:
        try:
            js("fetch('zabbix.php?action=topology.view&view=snapshots&filter_rst=1')")
        except Exception:
            pass
        chrome.close()
    sql("DELETE FROM profiles WHERE idx LIKE 'web.topology.snapshots.%' AND userid = (SELECT userid FROM users WHERE username = '" + os.environ['ZBX_UI_USER'].replace("'", '') + "')")
    check(kept() == '0', 'the UI user keeps no filter of the view at the end', kept())
print('\nALL OK' if not failed else '\n%d FAILED' % failed)
sys.exit(1 if failed else 0)
