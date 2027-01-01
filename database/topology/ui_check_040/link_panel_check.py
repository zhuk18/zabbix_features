#!/usr/bin/env python3
"""task 189 part 2 (UI spec 0.8 §12.10 items 10 and 12; FR-D O-2): the link panel and the menu of a line, 1500 x 900, R1 data, no write to the database.
  - the header of the link panel: the line icon, "A ↔ B", and under it where the link comes from ("Discovered · LLDP" or "Manual"); no outer title;
  - the problems on the link ports come first (a link with a severity), then the section Link details with one fact per row; a manual link has "Delete link" under the table, a discovered one none (UI spec §12.3);
  - a link with no severity has no problems section;
  - the menu of a line: "Topology" (Link details, Neighbors of both ends), for a manual link a separator (a section of its own) and "Delete link".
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
chrome, ws, js = P.open_page(cookie, 'lp', 9760)
P.idle(js)
OPEN = """(async severity => { const link = view.links.find(l => l.type === 'link' && l.target_port_id && l.discovered_via !== 'manual' && l.source_port_id && l.target_port_id); const l = view.resolvedLink(link);
    if (severity) { l.severity = 4; l.severity_name = 'High'; l.color = 'E97659'; } else { l.severity = null; l.severity_name = null; }
    view.selectLink(l); return true; })(%s)"""
STRUCTURE = """(() => { const d = document.getElementById('topology-details'), kids = Array.from(d.children), title = document.getElementById('topology-details-title');
    const table = d.querySelector('details.topology-link-details-section table'), del = d.querySelector('.topology-delete-link-button');
    return {first: kids[0] && kids[0].className, header: (d.querySelector('.topology-link-head .topology-node-title') || {textContent: ''}).textContent, icon: !!d.querySelector('.topology-link-head svg.topology-node-icon'),
        origin: (d.querySelector('.topology-link-head .topology-node-summary') || {textContent: ''}).textContent.trim(), title_hidden: title.hidden, sections: Array.from(d.querySelectorAll(':scope > details')).map(e => e.className.replace('topology-section', '').replace(/topology-/g, '').trim() + (e.open ? '+' : '-')),
        rows: table ? table.querySelectorAll('tbody tr').length : 0, one_fact: table ? Array.from(table.querySelectorAll('tbody tr')).every(r => r.children.length === 2) : false,
        delete_after_table: !!(table && del && (table.compareDocumentPosition(del) & Node.DOCUMENT_POSITION_FOLLOWING)), badge: (d.querySelector('.topology-link-problems .topology-severity-badge') || {textContent: null}).textContent}; })()"""
js(OPEN % 'true')
P.after_input(js)
r = js(STRUCTURE)
check(r['icon'] and '↔' in r['header'] and r['title_hidden'], 'the header of the link panel: the line icon and "A ↔ B", no outer title', r)
check(r['origin'].startswith('Discovered'), 'under the header: where the link comes from ("Discovered · LLDP")', r['origin'])
check(r['sections'][:2] == ['link-problems+', 'link-details-section+'], 'a link with a severity: "Problems on the link ports" first, then "Link details", both open', r['sections'])
check(r['badge'] == 'High', 'the problems section has the severity badge', r)
check(r['rows'] >= 5 and r['one_fact'] and not r['delete_after_table'], 'Link details: one fact per row (a label and a value); a discovered link has no "Delete link"', r)
# R1 has no manual link: a copy of the discovered one, said to be manual, is shown (nothing is written)
js("""(() => { const link = view.links.find(l => l.type === 'link' && l.target_port_id && l.discovered_via !== 'manual' && l.source_port_id); view.selectLink({...view.resolvedLink(link), discovered_via: 'manual'}); })()""")
P.after_input(js)
r = js(STRUCTURE)
check(r['origin'].startswith('Manual') and r['delete_after_table'], 'a manual link: "Manual" under the header, "Delete link" under the table', r)
js(OPEN % 'false')
P.after_input(js)
r = js(STRUCTURE)
check(r['sections'][:1] == ['link-details-section+'] and r['badge'] is None, 'a link with no severity: no problems section, Link details is first', r['sections'])
# the menu of a line
text = P.line_menu(js, "view.line_entries.find(e => e.link && e.link.type === 'link' && e.link.target_port_id && e.link.discovered_via !== 'manual' && e.menu)")
items = js("Array.from(document.querySelectorAll('.menu-popup-item')).map(e => e.textContent.trim())")
check(items[:1] == ['Link details'] and sum(1 for i in items if i.startswith('Neighbors')) == 2 and 'Delete link' not in items, 'the menu of a discovered line: Link details, Neighbors of both ends, no Delete link', items)
js("document.body.click()")
P.until(js, "!document.querySelector('.menu-popup')", 'the menu is closed')
P.line_menu(js, "(() => { const e = view.line_entries.find(e => e.link && e.link.type === 'link' && e.link.target_port_id && e.link.discovered_via !== 'manual' && e.menu); e.link.discovered_via = 'manual'; return e; })()")
items = js("Array.from(document.querySelectorAll('.menu-popup-item')).map(e => e.textContent.trim())")
check(items[-1] == 'Delete link', 'the menu of a manual line ends with Delete link', items)
check(js("(() => { const m = document.querySelector('.menu-popup'); const last = m && m.lastElementChild, before = last && last.previousElementSibling; return !!(before && before.querySelector('div') && !before.querySelector('a')); })()"), 'Delete link is below a separator line of the menu')
if os.environ.get('DUMP'):
    print(js("document.querySelector('.menu-popup') ? document.querySelector('.menu-popup').outerHTML : null"))
chrome.close()
print('\n%s' % ('%d check(s) FAILED' % failed if failed else 'All link panel checks passed.'))
sys.exit(1 if failed else 0)
