#!/usr/bin/env python3
"""Task 137 part 1 (model 2.112 F20, §12.7; task 135): the kind `rows_chassis_invalid` ("Rows with a chassis ID that is not a MAC") in the list "Needs attention" of the last run view.

The page is the real page of the stand (R1). The run side is checked in discovery/test_scenario_catalog.php (I-17: a 5-octet MAC is kept as a row without a chassis and counts in rows_chassis_invalid);
this check is the page side. It writes the summary of the last run (topo_run) with `rows_chassis_invalid` for one real NEIGHBORS rule of R1 and its list "Needs attention" made by the code of the
page (`CTopologyRunSummary::attention()`, with the host and name of the rule as the database has them), opens the last run view, and checks the line: the host and the rule are links (host menu and
rule form), the problem text names the kind and the reason, the count is the number of rows. The summary is put back in a `finally`. Needs ZBX_UI_USER, ZBX_UI_PASSWORD, google-chrome, php, R1.
Exit code 1 when a check fails."""
import json, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import page_shot as P

if not os.environ.get('ZBX_UI_USER') or not os.environ.get('ZBX_UI_PASSWORD'):
    print('ZBX_UI_USER and ZBX_UI_PASSWORD are needed')
    sys.exit(2)
SUMMARY_CLASS = os.path.join(HERE, '..', '..', '..', 'ui', 'include', 'classes', 'topology', 'CTopologyRunSummary.php')
failed = 0


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)))
    failed += 0 if condition else 1


def db(statement):
    return subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', statement], capture_output=True, text=True).stdout.rstrip('\n')


original = db("select hex(summary) from topo_run where id = 1")
rule = db("select i.itemid, h.hostid, h.host, i.name from items i join hosts h on h.hostid = i.hostid join topology_prototype tp on tp.itemid = i.itemid join topology_prototype_section ps on ps.topology_prototypeid = tp.topology_prototypeid where ps.section = 2 and h.host like 'SW1%' order by i.itemid limit 1").split('\t')
chrome = None
try:
    check(original != '' and len(rule) == 4, 'R1 has a last run and a NEIGHBORS rule', [bool(original), rule])
    itemid, hostid, host, name = rule
    summary = json.loads(bytes.fromhex(original).decode())
    summary['rows_chassis_invalid'] = {itemid: 3}
    php = ('require %s; $s = json_decode($argv[1], true); $s["attention"] = CTopologyRunSummary::attention($s, [(int) $argv[2] => ["hostid" => $argv[3], "host" => $argv[4], "rule" => $argv[5]]]);'
           ' echo json_encode($s);' % json.dumps(os.path.abspath(SUMMARY_CLASS)))
    out = subprocess.run(['php', '-r', php, '--', json.dumps(summary), itemid, hostid, host, name], capture_output=True, text=True)
    check(out.returncode == 0 and out.stdout.startswith('{'), 'the page code makes the list "Needs attention" of the summary', out.stderr[:200])
    written = json.loads(out.stdout)
    lines = [l for l in written['attention'] if l['kind'] == 'rows_chassis_invalid']
    check(len(lines) == 1 and lines[0]['count'] == 3 and lines[0]['host'] == host and str(lines[0]['itemid']) == itemid, 'the list has one line of the kind rows_chassis_invalid for the rule, with the count 3', lines)
    db("update topo_run set summary = unhex('%s') where id = 1" % json.dumps(written, separators=(',', ':')).encode().hex())
    chrome, ws, js = P.open_page(cookie := P.login(), 'chassis', 9870, action='topology.view&view=lastrun&filter_rst=1',
                                 ready="document.readyState === 'complete' && !!document.getElementById('topology-lastrun-list')")
    row = js("""(() => { const b = document.getElementById('topology-lastrun-attention-block'); if (!b) return null;
        const r = Array.from(b.querySelectorAll('tbody tr')).find(tr => tr.textContent.includes('chassis ID')); if (!r) return {rows: b.textContent.slice(0, 300)};
        return {cells: Array.from(r.children).map(c => c.textContent.trim()), links: Array.from(r.querySelectorAll('a')).map(a => a.getAttribute('href'))}; })()""")
    check(row is not None and 'cells' in row, 'the last run view has the line in "Needs attention"', row)
    if row and 'cells' in row:
        c = row['cells']
        check(c[0] == host and name in c[1], 'the line names the host and the rule', c)
        check(c[2].startswith('Rows with a chassis ID that is not a MAC') and 'rows_chassis_invalid' in c[2], 'the problem text names the kind (a chassis ID that is not a MAC) and the reason', c)
        check(c[3] == '3', 'the count is the number of rows (3)', c)
        check(len(row['links']) == 2 and 'host.edit' in row['links'][0] and 'lldrule.edit' in row['links'][1], 'the host links to its form and the rule to its form', row['links'])
    # the page escapes the text of the line (a host name is text)
    check(js("document.querySelectorAll('#topology-lastrun-attention-block script, #topology-lastrun-attention-block img').length") == 0, 'no element is made from the text of the line')
finally:
    if original:
        db("update topo_run set summary = unhex('%s') where id = 1" % original)
    if chrome is not None:
        chrome.close()
check(not original or db("select hex(summary) from topo_run where id = 1") == original, 'the summary of the last run is put back')
print('\nAll rows_chassis_invalid page checks passed.' if failed == 0 else '\n%d rows_chassis_invalid page check(s) FAILED.' % failed)
sys.exit(1 if failed else 0)
