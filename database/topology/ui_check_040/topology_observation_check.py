#!/usr/bin/env python3
"""task 221: the list "Topology observations" of a host (topologyobservation.list): its columns and its filter, neither with the type, on a host of R1.
The result column (UI spec §12.11): nothing for a value that is not set, a dash for a Port and a Device row, "no result yet" for a Neighbor row that waits for a run.
Writes one row of its own and removes it; the filter is in the URL. Needs ZBX_UI_USER and ZBX_UI_PASSWORD (a Super admin) and R1. `--shots DIR` writes the screenshots. Exit code 1 when a check fails."""
import atexit, base64, json, os, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import page_shot as P

for var in ('ZBX_UI_USER', 'ZBX_UI_PASSWORD'):
    if not os.environ.get(var):
        print('%s is needed' % var)
        sys.exit(2)
SHOTS = sys.argv[sys.argv.index('--shots') + 1] if '--shots' in sys.argv else None
HOST = 'SW12-10-CORE-6000-48G'
failed = 0


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail)[:600]))
    failed += 0 if condition else 1


hostid = subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', "SELECT hostid FROM hosts WHERE host = '%s'" % HOST], capture_output=True, text=True, check=True).stdout.strip()
check(hostid != '', 'R1 has the host %s' % HOST)
READY = "document.readyState === 'complete' && !!document.querySelector('form[name=topology_observations]')"
TABLE = """(() => { const t = document.querySelector('form[name=topology_observations] table'); return {head: Array.from(t.querySelectorAll('thead th')).map(e => e.textContent.trim()),
    cells: Array.from(t.querySelectorAll('tbody tr')).map(r => r.children.length), names: Array.from(t.querySelectorAll('tbody tr td:nth-child(2)')).map(e => e.textContent.trim()),
    results: Array.from(t.querySelectorAll('tbody tr')).map(r => [r.children[1].textContent.trim(), r.children[5].textContent.trim()])}; })()"""
# a Neighbor row that no run has processed (R1 has none): an own row of the neighbor rule, removed at the end
UNPROCESSED = 'observation-check unprocessed'


def sql(statement):
    return subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', statement], capture_output=True, text=True, check=True).stdout.strip()


atexit.register(lambda: sql("DELETE FROM topo_lld_row WHERE raw_key = '%s'" % UNPROCESSED))
sql("INSERT INTO topo_lld_row (topo_lld_rowid, itemid, raw_key, section, name, row_json) SELECT 9000000000200, i.itemid, '%s', 2, '%s', '{}' FROM items i JOIN topology_prototype p ON p.itemid = i.itemid JOIN topology_prototype_section ps ON ps.topology_prototypeid = p.topology_prototypeid "
    "WHERE i.hostid = %s AND ps.section = 2 ORDER BY i.itemid LIMIT 1" % (UNPROCESSED, UNPROCESSED, hostid))
cookie = P.login()
action = 'topologyobservation.list&hostid=%s' % hostid
chrome, ws, js = P.open_page(cookie, 'tobs', 9310, action=action, ready=READY)
got = js(TABLE)
head = ['', 'Name', 'Discovery rule', 'Status', 'Last seen', 'Result', 'State']
check(got['head'] == head, 'the columns of the list, none of the type', got['head'])
check(len(got['cells']) > 0 and set(got['cells']) == {len(head)}, 'every row has a cell for each column', got['cells'][:5])
results = dict(got['results'])
check(not any('(0)' in r or '0 level' in r for r in results.values()), 'a reason or a precision that is not set shows nothing', [r for r in results.items() if '(0' in r[1] or '0 level' in r[1]][:5])
ports = [r for n, r in results.items() if n.startswith(('Port ', 'Device '))]
check(len(ports) > 1 and set(ports) == {'—'}, 'a Port and a Device row have no result: a dash', sorted(set(ports)))
neighbors = [r for n, r in results.items() if n.startswith('LLDP: ')]
check(len(neighbors) > 0 and all(r.startswith('Applied') for r in neighbors), 'the Neighbor rows of the run have their result', neighbors[:5])
check(results.get(UNPROCESSED) == 'no result yet', 'a Neighbor row that no run has processed: "no result yet"', results.get(UNPROCESSED))
FILTER = """(() => { const f = document.querySelector('z-select[name=filter_status]').closest('form'); return {labels: Array.from(f.querySelectorAll('.form-grid > label')).map(e => e.textContent.trim()),
    inputs: Array.from(f.querySelectorAll('.form-grid input, .form-grid z-select')).map(e => e.getAttribute('name')).filter(n => n !== null)}; })()"""
got_filter = js(FILTER)
check(got_filter['labels'] == ['Name', 'Status', 'State'] and 'filter_kind' not in got_filter['inputs'], 'the filter has Name, Status and State, no field of the type', got_filter)
if SHOTS:
    P.next_frames(js, 3)
    os.makedirs(SHOTS, exist_ok=True)
    with open(os.path.join(SHOTS, 'observation_list.png'), 'wb') as f:
        f.write(base64.b64decode(ws.call('Page.captureScreenshot', format='png')['data']))
    js("(() => { const t = Array.from(document.querySelectorAll('a, button')).find(e => e.textContent.trim() === 'Filter'); if (document.querySelector('z-select[name=filter_status]').offsetParent === null) { t.click(); } })()")
    P.next_frames(js, 10)
    box = js("(() => { const b = document.querySelector('z-select[name=filter_status]').closest('.filter-space, .filter-container, form').getBoundingClientRect(); return {x: b.left, y: Math.max(0, b.top - 30), width: b.width, height: b.height + 30}; })()")
    with open(os.path.join(SHOTS, 'observation_filter.png'), 'wb') as f:
        f.write(base64.b64decode(ws.call('Page.captureScreenshot', format='png', clip=dict(box, scale=1))['data']))
chrome.close()
# a link or a bookmark with the former field of the type: it is ignored
chrome, ws, js = P.open_page(cookie, 'tobs', 9310, action=action + '&filter_set=1&filter_kind=1', ready=READY)
old = js(TABLE)
check(old['names'] == got['names'] and old['head'] == head, 'an old filter value of the type is ignored: the whole list', [len(old['names']), len(got['names'])])
chrome.close()
print('All checks passed' if not failed else '%d check(s) FAILED' % failed)
sys.exit(1 if failed else 0)
