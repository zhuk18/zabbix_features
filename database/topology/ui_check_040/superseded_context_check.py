#!/usr/bin/env python3
"""Superseded links on the real page (topology-1-model.md 2.138 §12.1, §12.3, §12.5; FR-C V-5, V-14; task 150 parts 2 and 3): on R1, the view of SW15 (1 hop) has no superseded line and no old
NA12501003431; select SW15: its superseded line to the old NA12501003431 appears faded with the node, tooltip "Replaced at <time>", and the panel has the folded group "Replaced links" with a row for it, and
the Links section has none; select another node: the line and the node go, and the panel of that node has no Replaced links. Real page, real clicks on the labels; waits are for states of the page.
Needs ZBX_UI_USER, ZBX_UI_PASSWORD, google-chrome and the office stand data (R1). Exit code 1 when a check fails. NOT RUN in task 150: no login in that session (the offline twin: ui_check_150/offline_context_check.py).
Task 176 (model 2.159 §12.5, FR-C V-5; C-301): the run of R1 step 3 superseded the line with the cause in its attrs: the tooltip (a real hover on the line) and the row of Replaced links say "replaced at
<time> by a link to <the Device of superseded_by>, reported by <the host of superseded_reporter>". Screenshot 176-replaced.png of the tooltip when SHOTS_DIR is set.
"""
import base64
import json, os, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import page_shot as P
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import topology_json as tj      # the SQL conditions on JSON attrs (model §18)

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


sw15 = sql("SELECT hostid FROM hosts WHERE host LIKE 'SW15%' ORDER BY hostid LIMIT 1")
old = sql("SELECT d.id FROM topo_nodes d WHERE d.type='device' AND " + tj.text('d.attrs', '$.sysname') + " = 'NA12501003431' AND NOT EXISTS (SELECT 1 FROM topo_edges e JOIN topo_nodes p ON p.id IN (e.src_id, e.dst_id) "
          "WHERE p.device_id = d.id AND e.type = 'physical_link' AND " + tj.missing('e.attrs', '$.superseded_at') + ")")
check(sw15 != '' and old != '', 'R1 has SW15 and the old NA12501003431 (R1 step 3)', [sw15, old])
# task 176: the cause that the run wrote on the superseded link (model §4.2 2.159): the Device at the far end of superseded_by from SW15, and the host of superseded_reporter
cause = sql("SELECT CONCAT_WS('|', e.id, " + tj.text('e.attrs', '$.superseded_by') + ", " + tj.text('e.attrs', '$.superseded_reporter') + ", " + tj.text('e.attrs', '$.superseded_run') + ") FROM topo_edges e "
            "JOIN topo_nodes p ON p.id IN (e.src_id, e.dst_id) WHERE p.device_id = " + (old or '0') + " AND e.type = 'physical_link' AND " + tj.exists('e.attrs', '$.superseded_at') + " LIMIT 1").split('|')
by_name = sql("SELECT " + tj.text('d.attrs', '$.sysname') + " FROM topo_edges e JOIN topo_nodes p ON p.id IN (e.src_id, e.dst_id) JOIN topo_nodes d ON d.id = p.device_id "
              "WHERE e.id = " + (cause[1] if len(cause) > 1 and cause[1] else '0') + " AND d.id NOT IN (SELECT device_id FROM topo_nodes WHERE id IN (SELECT src_id FROM topo_edges WHERE id = " + (cause[0] or '0') + ") "
              "UNION SELECT device_id FROM topo_nodes WHERE id IN (SELECT dst_id FROM topo_edges WHERE id = " + (cause[0] or '0') + "))")
reporter = sql("SELECT name FROM hosts WHERE hostid = " + (cause[2] if len(cause) > 2 and cause[2] else '0'))
check(len(cause) == 4 and by_name != '' and reporter.startswith('SW15') and cause[3] != '', 'the superseded link has its cause: replaced by the link to %s, reported by %s, run %s' % (by_name, reporter, cause[-1]), cause)
WANT = 'by a link to %s, reported by %s.' % (by_name, reporter)
# the view of the host group of R1 with nothing selected: a focus host is selected at Apply (2.95), which reads its context at once
chrome, ws, js = P.open_page(cookie, 'ctx', 9650)
STATE = """(() => ({superseded_links: view.links.filter(l => l.superseded_at).length, old_drawn: view.drawn_nodes.some(n => String(n.id) === %s),
    drawn_superseded: view.drawn_links.filter(l => l.superseded_at).length, panel: view.details.innerText}))()""" % json.dumps(old)
before = js(STATE)
check(before['superseded_links'] == 0 and not before['old_drawn'] and before['drawn_superseded'] == 0, 'the view of R1 with nothing selected: no superseded line, the old NA12501003431 is not drawn', before)
# a click on the node (its icon) selects it and opens its panel: the click handler of the node calls selectNode()
js("(async () => { const n = [...view.nodes.values()].find(n => n.type === 'host' && n.label === 'SW15-10-POE-6000-24G'); await view.selectNode(n); })()")
P.until(js, "view.selected_node && view.idle && view.context_active === true", 'the panel of SW15 is open and the context is read')
sel = js(STATE)
check(sel['drawn_superseded'] >= 1 and sel['old_drawn'], 'SW15 selected: the superseded line is drawn, with the old NA12501003431', sel)
tip = js("(() => { const l = view.drawn_links.find(l => l.superseded_at); return l ? view.replacedNote(l) : null; })()")
check(tip is not None and tip.startswith('Replaced at') and tip.endswith(WANT), 'the tooltip says "Replaced at <time> %s"' % WANT, tip)


def hover(x, y):
    ws.call('Input.dispatchMouseEvent', type='mouseMoved', x=x, y=y, button='none', buttons=0)


# a real hover on the faded line: the hint box of the page shows the same text
LINE = "view.line_entries.find(e => e.link && e.link.superseded_at && e.hit)"
js("view.panToNode(String(Array.from(view.nodes.values()).find(n => n.label === 'SW15-10-POE-6000-24G').id))")
P.idle(js)
point = js("""(() => { const e = %s; if (!e) return null; const len = e.hit.getTotalLength(); const ctm = e.hit.getScreenCTM();
    for (const u of [0.5, 0.45, 0.55, 0.4, 0.6, 0.35, 0.65, 0.3, 0.7, 0.25, 0.75]) { const p = e.hit.getPointAtLength(len * u); const t = new DOMPoint(p.x, p.y).matrixTransform(ctm);
        if (document.elementFromPoint(t.x, t.y) === e.hit) return {x: t.x, y: t.y, u}; }
    return null; })()""" % LINE)
check(point is not None, 'a point of the superseded line can be hit', point)
if point is not None:
    hover(point['x'] - 3, point['y'] - 3)
    hover(point['x'], point['y'])
    P.until(js, "document.querySelector('.hintbox')", 'the hint box of the line is shown')
    hint = js("document.querySelector('.hintbox').textContent.replace(/\\s+/g, ' ')")
    check(WANT in hint and 'Replaced at' in hint, 'the hint box of the line: "Replaced at <time> %s"' % WANT, hint)
    folder = os.environ.get('SHOTS_DIR')
    if folder:
        with open(os.path.join(folder, '176-replaced.png'), 'wb') as f:
            f.write(base64.b64decode(ws.call('Page.captureScreenshot', format='png')['data']))
    hover(5, 5)
    P.until(js, "!document.querySelector('.hintbox')", 'the hint box is closed')
panel = js("""(() => { const d = view.details.querySelector('.topology-replaced'); return {found: !!d, open: d ? d.hasAttribute('open') : null, rows: view.details.querySelectorAll('.topology-replaced-row').length,
    links_have_it: Array.from(view.details.querySelectorAll('.topology-links .topology-link-row')).some(r => /NA12501003431/.test(r.innerText) && /replaced/i.test(r.innerText))}; })()""")
check(panel['found'] and panel['open'] is False and panel['rows'] >= 1 and not panel['links_have_it'], 'the panel: folded "Replaced links" with the row, and the Links section has no superseded row', panel)
row = js("(() => { const r = Array.from(view.details.querySelectorAll('.topology-replaced-row')).find(r => /NA12501003431/.test(r.textContent)); return r ? r.textContent.replace(/\\s+/g, ' ') : null; })()")
check(row is not None and ('by a link to %s' % by_name) in row and ('reported by %s' % reporter) in row, 'the row of Replaced links: replaced at <time> by a link to %s, reported by %s' % (by_name, reporter), row)
js("view.clearSelection()")
P.until(js, "view.context_active === false && view.idle", 'the selection ended')
after = js(STATE)
check(after['superseded_links'] == 0 and not after['old_drawn'] and after['drawn_superseded'] == 0, 'the selection ended: the line and the node are gone', after)
legend = js("(document.getElementById('topology-legend') || {}).textContent || ''")
check('Faded: stale; in the context of a selected node also its replaced links' in legend, 'the legend says what is faded (model 2.139 §12.3)', legend[:300])
print('\nALL OK' if not failed else '\n%d FAILED' % failed)
sys.exit(1 if failed else 0)
