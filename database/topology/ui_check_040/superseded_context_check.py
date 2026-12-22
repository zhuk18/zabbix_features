#!/usr/bin/env python3
"""Superseded links on the real page (topology-1-model.md 2.138, D135 / model 2.185 §12.3, §12.5; UI 0.13; FR-C V-5, V-14; cases C-202 and C-301): on R1 a superseded link is never drawn. With the
view of the host group of R1 and with the focus on SW15 (1 hop), before the selection, with SW15 selected and after the selection ended: no superseded line, and no node that only a superseded line
reaches (the old NA12501003431); the page does not ask for the superseded context any more. The panel of SW15 has the folded group "Replaced links" with a row for the link and the Links section has none
(C-301: "replaced at <time> by a link to <the Device of superseded_by>, reported by <the host of superseded_reporter>"). The legend says "Faded: stale".
Real page, real clicks on the labels; waits are for states of the page. Needs ZBX_UI_USER, ZBX_UI_PASSWORD, google-chrome and the office stand data (R1 step 3, the old NA12501003431). Exit code 1 when a check fails.
Before D135 (task 150, task 176) the check had the line drawn faded in the context of the selected node and its tooltip; both are gone.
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
STATE = """(() => ({superseded_links: view.links.filter(l => l.superseded_at).length, old_in_view: view.nodes.has(%s), old_drawn: view.drawn_nodes.some(n => String(n.id) === %s),
    drawn_superseded: view.drawn_links.filter(l => l.superseded_at).length, context_nodes: [...view.nodes.values()].filter(n => n.context).length,
    context_links: view.links.filter(l => l.context).length, panel: view.details.innerText}))()""" % (json.dumps(old), json.dumps(old))


def no_superseded(state, text):
    check(state['superseded_links'] == 0 and not state['old_drawn'] and state['drawn_superseded'] == 0 and state['context_nodes'] == 0 and state['context_links'] == 0, text, state)


def select_sw15():
    js("(async () => { const n = [...view.nodes.values()].find(n => n.type === 'host' && n.label === 'SW15-10-POE-6000-24G'); await view.selectNode(n); })()")
    P.until(js, "view.selected_node && view.idle", 'the panel of SW15 is open')


def panel_checks(where):
    panel = js("""(() => { const d = view.details.querySelector('.topology-replaced'); return {found: !!d, open: d ? d.hasAttribute('open') : null, rows: view.details.querySelectorAll('.topology-replaced-row').length,
        links_have_it: Array.from(view.details.querySelectorAll('.topology-links .topology-link-row')).some(r => /NA12501003431/.test(r.innerText) && /replaced/i.test(r.innerText))}; })()""")
    check(panel['found'] and panel['open'] is False and panel['rows'] >= 1 and not panel['links_have_it'], where + ': the panel has the folded "Replaced links" with the row, and the Links section has no superseded row', panel)
    row = js("(() => { const r = Array.from(view.details.querySelectorAll('.topology-replaced-row')).find(r => /NA12501003431/.test(r.textContent)); return r ? r.textContent.replace(/\\s+/g, ' ') : null; })()")
    check(row is not None and ('by a link to %s' % by_name) in row and ('reported by %s' % reporter) in row, where + ': the row of Replaced links: replaced at <time> by a link to %s, reported by %s' % (by_name, reporter), row)


# 1. the view of the host group of R1 (nothing selected, then SW15 selected, then the selection ended)
chrome, ws, js = P.open_page(cookie, 'ctx', 9650)
before = js(STATE)
no_superseded(before, 'group view, nothing selected: no superseded line, the old NA12501003431 is not drawn')
select_sw15()
no_superseded(js(STATE), 'group view, SW15 selected: no superseded line and no context node (before D135 the line and the old node were drawn)')
panel_checks('group view')
js("view.clearSelection()")
P.until(js, "view.idle", 'the selection ended')
no_superseded(js(STATE), 'group view, the selection ended: still none')
legend = js("(document.getElementById('topology-legend') || {}).textContent || ''")
check('Faded: stale' in legend and 'replaced links' not in legend, 'the legend says "Faded: stale" and no more (model 2.139 -> D135)', legend[:300])
chrome.close()

# 2. the focus on SW15 (1 hop): the same, before, during and after the selection
chrome, ws, js = P.open_page(cookie, 'ctx2', 9750, action='topology.view&hostid=' + sw15 + '&hops=1')
no_superseded(js(STATE), 'focus SW15, nothing selected: none')
select_sw15()
no_superseded(js(STATE), 'focus SW15, SW15 selected: none')
panel_checks('focus SW15')
js("view.clearSelection()")
P.until(js, "view.idle", 'the selection ended')
no_superseded(js(STATE), 'focus SW15, the selection ended: none')
print('\nALL OK' if not failed else '\n%d FAILED' % failed)
sys.exit(1 if failed else 0)
