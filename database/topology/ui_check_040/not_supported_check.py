#!/usr/bin/env python3
"""A topology rule that is not supported, on the real page (topology-1-model.md 2.137 §12.7 part 3; FR-C V-18 item 3; task 151 part 3): Last run → Snapshots: the row of the rule shows "Not supported" and the
error of the rule as Zabbix keeps it (escaped: the error is a text from the network), the other rows do not; the filter "Not supported" lists it and only it; topology.snapshots.get has the flag and the error;
the rule is put back at the end. Real page, real clicks.
HOW THE RULE IS MADE UNSUPPORTED: a wrong SNMP port on the host interface does not do it (measured in task 151: after 150 s the walk and the rules of the host were still supported; Zabbix marks the interface
unavailable, not the item), so the check writes the state and the error of the rule in `item_rtdata` (where Zabbix keeps them: state 1, the error) and writes the old values back in a `finally`.
Needs ZBX_UI_USER, ZBX_UI_PASSWORD, google-chrome and the office stand data (R1). Exit code 1 when a check fails."""
import json, os, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import page_shot as P

if not os.environ.get('ZBX_UI_USER') or not os.environ.get('ZBX_UI_PASSWORD'):
    print('ZBX_UI_USER and ZBX_UI_PASSWORD are needed')
    sys.exit(2)
cookie = P.login()
failed = 0
ERROR = 'Timeout while connecting to "192.0.2.4:1699" <b id="not-supported-injected">x</b>'


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail)))
    failed += 0 if condition else 1


def sql(statement):
    return subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', statement], capture_output=True, text=True).stdout.strip()


row = sql("SELECT i.itemid, i.name, h.name, h.hostid FROM items i JOIN hosts h ON h.hostid = i.hostid JOIN topology_prototype tp ON tp.itemid = i.itemid WHERE h.host LIKE 'SW14%' AND i.flags IN (1, 4) AND i.status = 0 ORDER BY i.itemid LIMIT 1").split('\t')
itemid, rule, host, hostid = row
old = (sql("SELECT state, error FROM item_rtdata WHERE itemid = %s" % itemid) + '\t').split('\t')[:2]
check(old[0] == '0' and len(old) == 2, 'the rule %s of %s is supported now (state 0)' % (rule, host), old)
chrome = None
try:
    sql("UPDATE item_rtdata SET state = 1, error = '%s' WHERE itemid = %s" % (ERROR.replace("'", "''"), itemid))
    LAST = "document.readyState === 'complete' && !!document.getElementById('topology-snapshot-list')"
    # the list of rules has 100 rows and pages: the filter of the host (Last run keeps it in the profile; the check clears it at the end) puts the rules of SW14 on the page; other hosts of R1 have rules that
    # are not supported for their own reasons (host D), so the checks that say 'only' are about the rows of this host
    chrome, ws, js = P.open_page(cookie, 'unsup', 9670, action='topology.view&view=snapshots&filter_set=1&filter_hostids[]=' + hostid, ready=LAST)
    ROWS = """(() => Array.from(document.querySelectorAll('#topology-snapshot-list tbody tr')).map(tr => ({host: tr.children[0].textContent.trim(), rule: tr.children[1].textContent.trim(),
        state: tr.children[3].textContent.trim(), html_injected: !!tr.querySelector('#not-supported-injected')})))()"""
    rows = js(ROWS)
    mine = [r for r in rows if r['host'] == host and r['rule'] == rule]
    check(len(mine) == 1 and 'Not supported' in mine[0]['state'] and 'Timeout while connecting to "192.0.2.4:1699"' in mine[0]['state'], 'the row of the rule shows "Not supported" and the error', mine)
    check(mine and not mine[0]['html_injected'] and '<b id=' in mine[0]['state'], 'the error is text: a tag in it is shown, not made (escaped)', mine)
    check(sum(1 for r in rows if 'Not supported' in r['state']) == 1 and all(r['host'] == host for r in rows), 'the other rules of the host do not say "Not supported"', [r for r in rows if 'Not supported' in r['state']])
    # task 155 (D38): "Not supported" is the State filter of the row under the header (a radio and Apply), not a link
    js("document.getElementById('topology-rule-state-not_supported').click(); document.getElementById('topology-snapshots-apply').click()")
    P.wait_state(ws, js, "location.search.includes('filter_state=not_supported') && " + LAST, 'the page filtered to State Not supported')
    rows = js(ROWS)
    check(len(rows) == 1 and rows[0]['host'] == host and rows[0]['rule'] == rule, 'the filter "Not supported" lists the rule and only it (of the host in the filter)', rows)
    all_hosts = js("""fetch('zabbix.php?action=topology.view&view=snapshots&filter_state=not_supported').then(r => r.text()).then(t => (t.match(/Not supported: /g) || []).length)""")
    check(all_hosts >= 1, 'the filter "Not supported" without the host filter lists the rule among the others that Zabbix keeps as not supported', all_hosts)
    answer = js("""fetch('zabbix.php?action=topology.snapshots.get&page_size=1000').then(r => r.json()).then(d => d.snapshots.filter(s => s.itemid === '%s').map(s => ({not_supported: s.not_supported, error: s.error})))""" % itemid)
    check(len(answer) == 1 and answer[0]['not_supported'] is True and answer[0]['error'] == ERROR, 'topology.snapshots.get has not_supported and the error of the rule', answer)
finally:
    if chrome is not None:
        try:
            js("fetch('zabbix.php?action=topology.view&view=snapshots&filter_rst=1')")      # the host filter of Last run is kept in the profile: cleared
        except Exception:
            pass
        chrome.kill()
    sql("UPDATE item_rtdata SET state = %s, error = '%s' WHERE itemid = %s" % (old[0], (old[1] if len(old) > 1 else '').replace("'", "''"), itemid))
    check(sql("SELECT state FROM item_rtdata WHERE itemid = %s" % itemid) == old[0], 'the rule is put back (state %s)' % old[0])
print('\nALL OK' if not failed else '\n%d FAILED' % failed)
sys.exit(1 if failed else 0)
