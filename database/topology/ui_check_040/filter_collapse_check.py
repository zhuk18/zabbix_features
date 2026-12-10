#!/usr/bin/env python3
"""Task 188 part 2 (UI spec 0.7 §12.10 item 2; D96 item 3): the filter of the graph is the filter of the other Monitoring pages: a button "Filter" at the right of the switch (level with it), the form opens
below in two columns (Host groups, Focus host, Depth | Possible duplicates only, Show devices without links) with Apply and Reset; the filter opens and closes and the state is kept for the user
(web.topology.filter.active, as the other filters). The profile keys of the filter, the URL filter, Apply and Reset do not change: selection_check.py, selection_after_apply and the filter checks of the
page (kept filter rows, Reset) run unchanged in the same harness; here only that Apply writes the same keys. Needs ZBX_UI_USER and ZBX_UI_PASSWORD. Exit code 1 when a check fails."""
import json, os, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import page_shot as P

if not os.environ.get('ZBX_UI_USER') or not os.environ.get('ZBX_UI_PASSWORD'):
    print('ZBX_UI_USER and ZBX_UI_PASSWORD are needed')
    sys.exit(2)
P.FILTER_OPEN = True
cookie = P.login()
failed = 0
USER = os.environ['ZBX_UI_USER'].replace("'", "''")


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail)))
    failed += 0 if condition else 1


def profile(idx):
    return subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', "select value_int from profiles where idx = '%s' and userid = (select userid from users where username = '%s')" % (idx, USER)],
                          capture_output=True, text=True).stdout.strip()


def sql(statement):
    subprocess.run(['mysql', '-uzabbix', 'zabbix', '-e', statement], check=True)


GEOMETRY = """(() => { const box = e => { const b = e.getBoundingClientRect(); return {l: Math.round(b.left), t: Math.round(b.top), r: Math.round(b.right), b: Math.round(b.bottom), w: Math.round(b.width), h: Math.round(b.height)}; };
    const trig = document.querySelector('#topology-filter-wrap .filter-trigger'), sw = document.getElementById('topology-switch-row'), form = document.querySelector('#topology-filter-wrap .filter-container');
    const cells = Array.from(document.querySelectorAll('#topology-filter-wrap .row > .cell')).map(box);
    const labels = Array.from(document.querySelectorAll('#topology-filter-wrap .filter-container label')).map(e => e.textContent.trim()).filter(t => t !== '');
    return {trigger: trig && box(trig), switch: sw && box(sw), form_visible: !!form && form.getBoundingClientRect().height > 0, cells, labels,
        apply: !!document.getElementById('topology-filter-apply'), reset: !!document.getElementById('topology-filter-clear'), scroll: document.documentElement.scrollWidth - document.documentElement.clientWidth}; })()"""
READY = "document.readyState === 'complete' && typeof view !== 'undefined' && view.first_load_done && !!document.querySelector('#topology-filter-wrap .filter-trigger')"

sql("delete from profiles where idx = 'web.topology.filter.active' and userid = (select userid from users where username = '%s')" % USER)
print('=== the first visit: the filter is open, two columns ===')
chrome, ws, js = P.open_page(cookie, 'fcol', 9900, 1500, 900, action='topology.view', ready=READY)
g = js(GEOMETRY)
check(g['form_visible'] and len(g['cells']) == 2 and abs(g['cells'][0]['t'] - g['cells'][1]['t']) < 4 and g['cells'][0]['l'] < g['cells'][1]['l'], 'the filter is open and has two columns side by side', g['cells'])
check(g['labels'][:3] == ['Host groups', 'Focus host', 'Depth'] and g['labels'][3:5] == ['Possible duplicates only', 'Show devices without links'], 'left column: Host groups, Focus host, Depth; right column: Possible duplicates only, Show devices without links', g['labels'])
check(g['apply'] and g['reset'], 'Apply and Reset are in the filter')
check(g['trigger']['l'] > g['switch']['r'] and abs((g['trigger']['t'] + g['trigger']['h'] / 2) - (g['switch']['t'] + g['switch']['h'] / 2)) < 10 and g['trigger']['r'] > 1400,
      'the button Filter is level with the switch and at the right', [g['trigger'], g['switch']])
check(g['scroll'] <= 0, 'no horizontal scroll at 1500 px', g['scroll'])
print('=== close and open: kept for the user ===')
js("document.querySelector('#topology-filter-wrap .filter-trigger').click()")
P.until(js, "document.querySelector('#topology-filter-wrap .filter-container').getBoundingClientRect().height === 0", 'the filter is closed')
P.until(js, "true", 'settled')
import time; time.sleep(1)
check(profile('web.topology.filter.active') == '0', 'closing keeps web.topology.filter.active = 0', profile('web.topology.filter.active'))
chrome.close()
P.FILTER_OPEN = None      # the next visit reads the profile as the page wrote it
chrome, ws, js = P.open_page(cookie, 'fcol2', 9901, 1500, 900, action='topology.view', ready=READY)
g = js(GEOMETRY)
check(not g['form_visible'], 'the next visit: the filter is closed', g['form_visible'])
js("document.querySelector('#topology-filter-wrap .filter-trigger').click()")
P.until(js, "document.querySelector('#topology-filter-wrap .filter-container').getBoundingClientRect().height > 0", 'the filter is open again')
time.sleep(1)
check(profile('web.topology.filter.active') in ('1', ''), 'opening writes web.topology.filter.active = 1 (the default 1 may also leave no row)', profile('web.topology.filter.active'))
print('=== Apply writes the same keys as before ===')
js("document.getElementById('topology-filter-hops').value = '2'; document.getElementById('topology-filter-duplicates').checked = true")
sql("delete from profiles where idx like 'web.topology.filter.%%' and idx <> 'web.topology.filter.active' and userid = (select userid from users where username = '%s')" % USER)
js("document.getElementById('topology-filter-apply').click()")
time.sleep(3)
rows = subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', "select idx from profiles where idx like 'web.topology.filter.%%' and userid = (select userid from users where username = '%s') order by idx" % USER],
                      capture_output=True, text=True).stdout.split()
check({'web.topology.filter.hops', 'web.topology.filter.duplicates'} <= set(rows) and all(r in ('web.topology.filter.active', 'web.topology.filter.groupids', 'web.topology.filter.hostid', 'web.topology.filter.hops',
      'web.topology.filter.duplicates', 'web.topology.filter.unlinked') for r in rows), 'Apply keeps the filter in web.topology.filter.hops, .duplicates, .groupids, .hostid, .unlinked (no other key)', rows)
js("document.getElementById('topology-filter-clear').click()")
time.sleep(3)
rows = subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', "select idx from profiles where idx like 'web.topology.filter.%%' and idx <> 'web.topology.filter.active' and userid = (select userid from users where username = '%s')" % USER],
                      capture_output=True, text=True).stdout.split()
check(rows == [], 'Reset clears the kept filter (only the open/closed state stays)', rows)
chrome.close()
sql("delete from profiles where idx like 'web.topology.filter.%%' and userid = (select userid from users where username = '%s')" % USER)
print('\n%s' % ('All checks passed.' if not failed else '%d FAILED' % failed))
sys.exit(1 if failed else 0)
