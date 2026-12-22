#!/usr/bin/env python3
"""Task 150 parts 2 and 3: the real view script and the real answers of the data endpoints (live R1: the default view of SW15 and the superseded links of its node), in headless Chrome with fetch() stubbed.
No login, no Zabbix frontend (the harness of ui_check_037). It is NOT the page check on the real page (that needs ZBX_UI_USER and ZBX_UI_PASSWORD): it checks what the script does with the answers.

  python3 offline_context_check.py [SW15]          exit 1 when a check fails
"""
import json, os, re, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'ui_check_037'))
import render_view as RV

host = sys.argv[1] if len(sys.argv) > 1 else 'SW15'
data = json.loads(subprocess.run(['php', os.path.join(HERE, 'dump_context.php'), host], capture_output=True, text=True, check=True).stdout)
dump = os.path.join(RV.S, 'ctx-dump.json')
open(dump, 'w').write(json.dumps(data['graph']))
page = RV.build('ctx', RV.REPO + '/ui/app/views/js/monitoring.topology.view.js.php', RV.REPO + '/ui/app/views/monitoring.topology.graph.php', dump)
html = open(page).read()
routes = {'topology.links.superseded': data['superseded'], 'topology.ports.get': data['ports'], 'topology.neighbors.get': {'neighbors': []}, 'topology.addresses.get': {'addresses': []},
          'topology.problems.get': {'problems': []}}
html = html.replace("const payload = action === 'topology.devices.get' ? DUMP : (action === 'topology.ingest.status' ? {status: 'idle'} : {});",
                    "const ROUTES = %s; const payload = action === 'topology.devices.get' ? DUMP : (action === 'topology.ingest.status' ? {status: 'idle'} : (ROUTES[action] ?? {}));" % json.dumps(routes))
html = html.replace('<svg id="topology-canvas"></svg>', '<svg id="topology-canvas"></svg><div id="topology-graph-state" hidden></div>', 1)
# the skeleton of the harness is older than the page: an element that it lacks is made on the first use (hidden), so that init() runs; the elements that the check reads are in the skeleton
html = html.replace('<script>view.init();</script>', '<script>{const get = document.getElementById.bind(document); document.getElementById = id => get(id) ?? (() => { const e = document.createElement(\'div\'); e.id = id; e.hidden = true; document.body.appendChild(e); return e; })();}</script><script>view.init();</script>', 1)
check_js = '''
<pre id="check-result"></pre>
<script>
(async () => {
  const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
  const out = {};
  try {
    const SUPERSEDED_EDGES = %s;
    for (let i = 0; i < 400 && !view.first_load_done; i++) { await sleep(50); }
    const state = () => ({
      superseded_links: view.links.filter(link => link.superseded_at).length,
      context_links: view.links.filter(link => link.context).length,
      context_nodes: [...view.nodes.values()].filter(node => node.context).map(node => node.id),
      drawn: (view.drawn_nodes ?? []).map(node => String(node.id)),
      drawn_superseded: (view.drawn_links ?? []).filter(link => link.superseded_at).length,
      faded_lines: document.querySelectorAll('#topology-canvas .topology-link').length
    });
    out.before = state();
    out.debug = {nodes: view.nodes.size, loads: view.loads_done, first: view.first_load_done, hosts: [...view.nodes.values()].filter(n => n.type === 'host').map(n => [n.id, n.hostid])};
    const host = [...view.nodes.values()].find(node => node.type === 'host' && String(node.hostid) === %s);
    out.host_found = !!host;
    await view.selectNode(host);
    await sleep(300);
    out.selected = state();
    const panel = view.details;
    out.panel = {
      replaced_rows: panel.querySelectorAll('.topology-replaced-row').length,
      replaced_summary: panel.querySelector('.topology-replaced > summary')?.textContent ?? null,
      replaced_open: panel.querySelector('.topology-replaced')?.hasAttribute('open') ?? null,
      replaced_text: panel.querySelector('.topology-replaced-row')?.textContent ?? null,
      links_rows: panel.querySelectorAll('.topology-links .topology-link-row').length,
      links_with_old: [...panel.querySelectorAll('.topology-links .topology-link-row')].filter(row => (row.dataset.edges ?? '').split(',').some(id => SUPERSEDED_EDGES.includes(id))).length,
      after_ports: (panel.querySelector('.topology-ports')?.compareDocumentPosition(panel.querySelector('.topology-replaced') ?? panel) & Node.DOCUMENT_POSITION_FOLLOWING) ? true : false
    };
    view.clearSelection();
    await sleep(300);
    out.after = state();
  } catch (error) { out.error = String(error && error.stack || error); }
  document.getElementById('check-result').textContent = JSON.stringify(out);
})();
</script>''' % (json.dumps([str(r['edge_id']) for r in data['ports']['replaced']]), json.dumps(data['hostid']))
html = html.replace('</body>', check_js + '</body>')
open(page, 'w').write(html)
run = subprocess.run(['google-chrome', '--headless=new', '--no-sandbox', '--disable-gpu', '--virtual-time-budget=30000', '--dump-dom', 'file://' + page], capture_output=True, text=True, timeout=120)
m = re.search(r'<pre id="check-result">(.*?)</pre>', run.stdout, re.S)
if not m or not m.group(1).strip():
    print('no result from the page'); print(run.stderr[-600:]); sys.exit(1)
r = json.loads(m.group(1).replace('&quot;', '"').replace('&amp;', '&'))
failed = 0
def check(ok, what, detail=None):
    global failed
    print(('  ok: ' if ok else '  FAIL: ') + what + ('' if ok or detail is None else ' ' + json.dumps(detail)))
    failed += 0 if ok else 1
check('error' not in r, 'the script ran', r.get('error'))
if 'error' not in r:
    old = [n['id'] for n in data['superseded']['devices'] if n['type'] == 'device']
    check(r['host_found'], 'the Host node of %s is in the default view' % host)
    check(r['before']['superseded_links'] == 0 and r['before']['context_links'] == 0 and not (set(old) & set(r['before']['drawn'])), 'before the selection: no superseded link and the old neighbor is not drawn', r['before'])
    check(r['selected']['context_links'] == 0 and r['selected']['superseded_links'] == 0 and not r['selected']['context_nodes'], 'selected: the graph has no superseded link and no context node (D135 item 4)', r['selected'])
    check(bool(old) and not (set(old) & set(r['selected']['drawn'])), 'selected: the node at the other end of the superseded link is not drawn (D135 item 4)', [old, r['selected']['drawn']])
    check(r['before']['drawn_superseded'] == 0 and r['selected']['drawn_superseded'] == 0 and r['after']['drawn_superseded'] == 0, 'no superseded line is drawn (view.drawn_links), also while the node is selected (D135 item 4)', [r['before']['drawn_superseded'], r['selected']['drawn_superseded'], r['after']['drawn_superseded']])
    check(r['panel']['replaced_rows'] == len(data['ports']['replaced']) >= 1 and r['panel']['replaced_open'] is False and 'Replaced links (%d)' % len(data['ports']['replaced']) in (r['panel']['replaced_summary'] or ''), 'part 3: the panel has the folded group Replaced links with one row for each superseded link', r['panel'])
    check('replaced at' in (r['panel']['replaced_text'] or '') and 'NA12501003431' in (r['panel']['replaced_text'] or ''), 'part 3: the row has the old neighbor and "replaced at <time>"', r['panel']['replaced_text'])
    check(r['panel']['links_with_old'] == 0 and r['panel']['after_ports'], 'part 3: the Links section has no superseded row, and the group is below the port groups', r['panel'])
check(r['after']['superseded_links'] == 0 and r['after']['context_links'] == 0 and not r['after']['context_nodes'] and not (set(old) & set(r['after']['drawn'])), 'selection ended: the line and the node are gone', r['after'])
print(json.dumps(r.get('debug')))
print('\nALL OK' if not failed else '\n%d FAILED' % failed)
sys.exit(1 if failed else 0)
