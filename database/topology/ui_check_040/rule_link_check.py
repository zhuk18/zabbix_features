#!/usr/bin/env python3
"""The link of a discovery rule in a Snapshots row opens the rule, not a 404 (task 150 part ... task 149 part 5, task 151 part 3): Last run → Snapshots, the rule of the first row, a real click on its link: the
page that opens is the form of the discovery rule (zabbix.php?action=popup&popup=lldrule.edit, as the list of discovery rules opens it) with the name of the rule. host_discovery.php, which the link used to
name, does not exist in this tree. Real page, real click. Needs ZBX_UI_USER, ZBX_UI_PASSWORD, google-chrome and the office stand data (R1). Exit code 1 when a check fails."""
import json, os, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import page_shot as P

if not os.environ.get('ZBX_UI_USER') or not os.environ.get('ZBX_UI_PASSWORD'):
    print('ZBX_UI_USER and ZBX_UI_PASSWORD are needed')
    sys.exit(2)
cookie = P.login()
failed = 0


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail)))
    failed += 0 if condition else 1


def sql(statement):
    return subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', statement], capture_output=True, text=True).stdout.strip()


hostid = sql("SELECT hostid FROM hosts WHERE host LIKE 'SW14%' ORDER BY hostid LIMIT 1")
LAST = "document.readyState === 'complete' && !!document.getElementById('topology-snapshot-list')"
chrome, ws, js = P.open_page(cookie, 'rulelink', 9680, action='topology.view&view=snapshots&filter_set=1&filter_hostids[]=' + hostid, ready=LAST)
try:
    link = js("""(() => { const a = document.querySelector('#topology-snapshot-list tbody tr td:nth-child(2) a'); return a ? {href: a.getAttribute('href'), text: a.textContent.trim()} : null; })()""")
    check(link is not None and 'action=popup' in link['href'] and 'popup=lldrule.edit' in link['href'] and 'host_discovery.php' not in link['href'], 'the rule link of the first Snapshots row is the popup lldrule.edit', link)
    status = js("fetch(%s).then(r => r.status)" % json.dumps(link['href']))
    check(status == 200, 'the URL answers 200 (host_discovery.php was a 404)', status)
    js("document.querySelector('#topology-snapshot-list tbody tr td:nth-child(2) a').click()")
    P.wait_state(ws, js, "location.search.includes('popup=lldrule.edit') && document.readyState === 'complete' && document.body.innerText.length > 200", 'the rule page is open')
    text = js("document.body.innerText")
    check(link['text'] in text and 'Page not found' not in text and 'not found' not in text.lower()[:400], 'the page that opens is the form of the rule: it names the rule, no 404', text[:300])
    form = js("!!document.querySelector('form[name=\"lldrule-form\"], .overlay-dialogue, [data-dialogueid], .overlay-dialogue-body')")
    check(form, 'the form of the discovery rule (the popup) is on the page', form)
finally:
    chrome.kill()
    sql("DELETE FROM profiles WHERE idx LIKE 'web.topology.snapshots.%' AND userid = (SELECT userid FROM users WHERE username = '" + os.environ['ZBX_UI_USER'].replace("'", '') + "')")
print('\nALL OK' if not failed else '\n%d FAILED' % failed)
sys.exit(1 if failed else 0)
