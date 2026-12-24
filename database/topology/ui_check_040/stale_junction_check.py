#!/usr/bin/env python3
"""Task 140 part 3 (model 2.128, §12.6 "Old snapshot"; FR-C V-9 item 4): the page draws a Junction of old data as stale.

The page is the real page of the office stand (R1; the MikroTik of SW18 port 6 has the Junction). The observations of the Port (every rule that has rows on it) are made `old_snapshot` in the database
(what a run does when the snapshot of the reporter is older than the threshold, task 078: the observation keeps its Device, 2.128), then:
  - the read `topology.devices.get` has the Junction, with the same Devices, and `stale` true;
  - the page draws the node, the line from the reporter and a line to each Device, all faded (opacity 0.45, as a stale link, FR-C V-5);
  - the panel of the Junction says it is stale.
The observations are put back in a `finally`; then the Junction is not stale and its lines are not faded. Needs ZBX_UI_USER, ZBX_UI_PASSWORD, google-chrome, php, R1. Exit code 1 when a check fails."""
import json, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import page_shot as P

if not os.environ.get('ZBX_UI_USER') or not os.environ.get('ZBX_UI_PASSWORD'):
    print('ZBX_UI_USER and ZBX_UI_PASSWORD are needed')
    sys.exit(2)
failed = 0


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)))
    failed += 0 if condition else 1


def db(statement):
    return subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', statement], capture_output=True, text=True).stdout.rstrip('\n')


STATE = """(() => {
    const j = view.junctions.find(j => String(j.port_id) === '%s');
    if (!j) return null;
    const id = 'junction:%s';
    const links = view.drawn_links.filter(l => l.source.id === id || l.target.id === id);
    const opacity = Array.from(document.querySelectorAll('#topology-canvas path, #topology-canvas line')).filter(e => links.includes(e.__data__)).map(e => e.style.opacity);
    return {stale: j.stale, devices: j.devices.map(d => d.name).sort(), links: links.length, link_types: links.map(l => l.type).sort(), faded: opacity.filter(o => o === '0.45').length, drawn: opacity.length};
})()"""

# the Junction of R1 and the observations that make it
row = db("select o.local_port_id, w.itemid from topo_link_state o join topo_lld_row w on w.topo_lld_rowid = o.row_id join topo_nodes p on p.id = o.local_port_id where o.outcome = 'ambiguous' and o.device_id is not null "
         "group by w.itemid, o.local_port_id having count(distinct o.device_id) > 1 order by count(*) desc limit 1").split('\t')
chrome = None
changed = False
try:
    check(len(row) == 2 and row[0] != '', 'R1 has a Junction made by one rule', row)
    port_id, itemid = row
    cookie = P.login()
    chrome, ws, js = P.open_page(cookie, 'stale-junction', 9880)
    P.idle(js)
    before = js(STATE % (port_id, port_id))
    check(before is not None and before['stale'] is False and before['faded'] == 0, 'current data: the Junction is not stale and its lines are not faded', before)
    chrome.close()
    chrome = None
    db("update topo_link_state set outcome = 'old_snapshot' where local_port_id = %s and device_id is not null and outcome = 'ambiguous'" % port_id)
    changed = True
    chrome, ws, js = P.open_page(cookie, 'stale-junction', 9880)
    P.idle(js)
    after = js(STATE % (port_id, port_id))
    check(after is not None and after['stale'] is True, 'old data: the read has the Junction and it is stale', after)
    check(after is not None and after['devices'] == before['devices'] and len(after['devices']) >= 2, 'with the same Devices behind it (the observations keep them)', [before, after])
    check(after is not None and after['links'] == len(after['devices']) + 1 and after['faded'] >= after['links'],
          'the line from the reporter and the line to each Device are drawn, all faded (opacity 0.45)', after)
    text = js("""(async () => { const n = view.drawn_nodes.find(n => n.id === 'junction:%s'); if (!n) return null; view.showJunction(n);
        const p = document.querySelector('#topology-details .topology-junction-stale'); return p ? p.textContent : null; })()""" % port_id)
    check(text is not None and text.startswith('Stale'), 'the panel of the Junction says it is stale', text)
finally:
    if changed:
        db("update topo_link_state set outcome = 'ambiguous' where local_port_id = %s and outcome = 'old_snapshot'" % port_id)
    if chrome is not None:
        chrome.close()
print('\nAll stale Junction checks passed.' if failed == 0 else '\n%d stale Junction check(s) FAILED.' % failed)
sys.exit(1 if failed else 0)
