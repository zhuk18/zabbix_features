#!/usr/bin/env python3
"""task 119 sections 3 and 4 (model 2.100 §12.3 "Speed mismatch", FR-C V-25; §12.5 "Port alias", FR-C V-14): the mark "speed mismatch: <A> / <B>" in the tooltip, the link panel and the Links row,
and the port alias after the port name (grey, cut, the full text in the hint box; escaped), on the real page, 1500 x 900, real mouse events.
The check makes its own Devices (MM-A .. MM-F, with their ports and links; the names are not used by any scenario) and removes them in a `finally`:
  MM-A ge-1 (1000 Mbit/s, up, alias "uplink to core") - MM-B ge-2 (100 Mbit/s, up, alias with markup): the mark;
  MM-C - MM-D: equal speeds: no mark; MM-E (up) - MM-F (down), speeds differ: no mark; MM-G - MM-H: the port of MM-G has an alias of 90 characters and a port name of 40 characters: the alias is cut,
  the port name is not, the full text is in the hint box.
Screenshots when SHOTS_DIR is set: 119-speed-mismatch.png, 119-alias.png. Needs ZBX_UI_USER, ZBX_UI_PASSWORD, google-chrome, the office stand data and the database login of the harness.
Exit code 1 when a check fails."""
import atexit, json, os, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import page_shot as P
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import topo_ids  # noqa: E402

if not os.environ.get('ZBX_UI_USER') or not os.environ.get('ZBX_UI_PASSWORD'):
    print('ZBX_UI_USER and ZBX_UI_PASSWORD are needed')
    sys.exit(2)
cookie = P.login()
failed = 0
HTML_ALIAS = '<b>x</b> & "q"'
LONG_ALIAS = 'uplink to the core switch of the ninth floor, patch panel 14, cable 207, do not move without a ticket'
LONG_PORT = 'GigabitEthernet1/0/24-uplink-to-core-1'


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail)))
    failed += 0 if condition else 1


def db(statement):
    return subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', statement], capture_output=True, text=True).stdout.strip()


def sql_json(**values):
    return json.dumps(values).replace('\\', '\\\\').replace("'", "''")


def make_pair(left, right):
    """Two Devices with one port each and a physical link; `left`/`right` = (device name, port name, speed in Mbit/s, oper_status, alias). Returns the link id."""
    ports = []
    for name, port, speed, status, alias in (left, right):
        device = topo_ids.reserve_cli(db, 'topo_nodes')
        db("INSERT INTO topo_nodes (id, type, attrs, created_at, updated_at) VALUES (%d, 'device', '%s', 0, 0)" % (device, sql_json(sysname=name)))
        attrs = dict(if_index=1, name=port, pseudo=False, if_type='physical', admin_status='up', oper_status=status, speed=str(speed))
        if alias:
            attrs['alias'] = alias
        ports.append(str(topo_ids.reserve_cli(db, 'topo_nodes')))
        db("INSERT INTO topo_nodes (id, type, device_id, attrs, created_at, updated_at) VALUES (%s, 'port', %d, '%s', 0, 0)" % (ports[-1], device, sql_json(**attrs)))
    edgeid = topo_ids.reserve_cli(db, 'topo_edges')
    db("INSERT INTO topo_edges (id, type, src_id, dst_id, attrs, created_at) VALUES (%d, 'physical_link', %s, %s, '%s', %d)"
       % (edgeid, ports[0], ports[1], sql_json(discovered_via='lldp', last_seen=int(time.time())), int(time.time())))
    return str(edgeid)


def remove_data():
    # json-ok: a page-check fixture found and removed by its marker text, not a comparison of a typed value
    where = "attrs LIKE '%\"sysname\": \"MM-%' OR attrs LIKE '%\"sysname\":\"MM-%'"
    db("DELETE FROM topo_edges WHERE src_id IN (SELECT id FROM topo_nodes WHERE type = 'port' AND device_id IN (SELECT id FROM (SELECT id FROM topo_nodes WHERE type = 'device' AND (%s)) x))" % where)
    db("DELETE FROM topo_nodes WHERE type = 'port' AND device_id IN (SELECT id FROM (SELECT id FROM topo_nodes WHERE type = 'device' AND (%s)) x)" % where)
    db("DELETE FROM topo_nodes WHERE type = 'device' AND (%s)" % where)


def left_over():
    # json-ok: a page-check fixture found and removed by its marker text, not a comparison of a typed value
    return db("SELECT COUNT(*) FROM topo_nodes WHERE attrs LIKE '%MM-%'")


remove_data()
atexit.register(remove_data)
links = {
    'mismatch': make_pair(('MM-A', 'ge-1', 1000, 'up', 'uplink to core'), ('MM-B', 'ge-2', 100, 'up', HTML_ALIAS)),
    'equal': make_pair(('MM-C', 'ge-1', 1000, 'up', None), ('MM-D', 'ge-1', 1000, 'up', None)),
    'down': make_pair(('MM-E', 'ge-1', 1000, 'up', None), ('MM-F', 'ge-1', 100, 'down', None)),
    'long': make_pair(('MM-G', LONG_PORT, 1000, 'up', LONG_ALIAS), ('MM-H', 'ge-1', 1000, 'up', None)),
}
# a port of MM-A that has no link: the Ports section lists the ports that are not connected, with the alias
# json-ok: a page-check fixture found and removed by its marker text, not a comparison of a typed value
db("INSERT INTO topo_nodes (id, type, device_id, attrs, created_at, updated_at) SELECT %d, 'port', id, '%s', 0, 0 FROM topo_nodes WHERE type = 'device' AND attrs LIKE '%%\"MM-A\"%%'"
   % (topo_ids.reserve_cli(db, 'topo_nodes'), sql_json(if_index=7, name='ge-7', pseudo=False, if_type='physical', admin_status='up', oper_status='up', speed='1000', alias='spare uplink')))
chrome, ws, js = P.open_page(cookie, 'speed', 9850)
# task 151: the Devices of this check have no host and no host group, so the filter of R1 does not reach them (a scope walks links from hosts): ask for them as Find a device does (they are linked to each other)
# json-ok: a page-check fixture found by its marker text, not a comparison of a typed value
P.include_nodes(js, [row for row in db("SELECT id FROM topo_nodes WHERE type = 'device' AND attrs LIKE '%MM-%'").split('\n') if row], 'the Devices of the check are in the view')


def mouse(kind, x, y):
    ws.call('Input.dispatchMouseEvent', type=kind, x=x, y=y, button='left' if kind != 'mouseMoved' else 'none', buttons=1 if kind == 'mousePressed' else 0, clickCount=1)


def hover(x, y):
    ws.call('Input.dispatchMouseEvent', type='mouseMoved', x=x, y=y, button='none', buttons=0)


def shot(name):
    folder = os.environ.get('SHOTS_DIR')
    if folder:
        import base64
        with open(os.path.join(folder, name), 'wb') as f:
            f.write(base64.b64decode(ws.call('Page.captureScreenshot', format='png')['data']))


def entry(edge_id):
    return "view.line_entries.find(e => e.link && String(e.link.edge_id) === '%s')" % edge_id


def hint_of(edge_id):
    """Hover the middle of the line of a link and read the hint box (real mouse events)."""
    hover(5, 5)
    P.until(js, "!document.querySelector('.hintbox')", 'no hint box before the hover')
    # the line is brought to the middle of the graph area (the pan of the search: the graph is larger than the window)
    js("(() => { const e = %s; view.panToNode(String(e.link.source.id ?? e.link.source)); })()" % entry(edge_id))
    point = js("""(() => { const e = %s; const p = e.hit.getPointAtLength(e.hit.getTotalLength() * 0.5); const t = new DOMPoint(p.x, p.y).matrixTransform(e.hit.getScreenCTM()); return {x: t.x, y: t.y}; })()""" % entry(edge_id))
    hover(point['x'] - 3, point['y'] - 3)
    hover(point['x'], point['y'])
    P.until(js, "document.querySelector('.hintbox')", 'the hint box of the line is shown')
    return js("(() => { const h = document.querySelector('.hintbox'); return {text: h.textContent, divs: Array.from(h.querySelectorAll('.hintbox-container > div')).map(d => d.textContent), html: h.innerHTML}; })()")


def select(label):
    js("(async () => { const n = Array.from(view.nodes.values()).find(n => n.label === %s); await view.selectNode(n); return 1; })()" % json.dumps(label))
    P.idle(js)


def rows_text():
    """The text of the Links rows of the open panel: [[line1, line2 text, line2 html]]."""
    return js("""(() => Array.from(document.querySelectorAll('#topology-details .topology-link-row')).map(r => [r.querySelector('.topology-link-line1').textContent.trim(), r.querySelector('.topology-link-line2').textContent.trim(), r.querySelector('.topology-link-line2').innerHTML]))()""")


try:
    expected = js("view.speedMismatchText(1000000000, 100000000)")
    check(expected.startswith('speed mismatch: ') and ' / ' in expected, 'the mark text: "speed mismatch: <speed A> / <speed B>" with the unit of the load', expected)
    P.wait_state(ws, js, "Array.from(view.nodes.values()).some(n => n.label === 'MM-A')", 'the Devices of the check are in the view (they have a link)')
    js("view.load_all = 1")

    print('-- the tooltip')
    hint = hint_of(links['mismatch'])
    check('MM-A ge-1 · uplink to core ↔ MM-B ge-2 · ' + HTML_ALIAS in hint['divs'][0], 'the tooltip: the alias follows the port name, as text ("MM-A ge-1 · uplink to core ↔ MM-B ge-2 · <b>x</b> ...")', hint['divs'])
    check('<b>' not in hint['html'].replace('&lt;b&gt;', ''), 'the markup of the alias is escaped in the hint box', hint['html'][:300])
    check(any(d == expected for d in hint['divs']), 'the tooltip has the mark "speed mismatch: 1 Gbit/s / 100 Mbit/s"', hint['divs'])
    hover(5, 5)
    for name in ('equal', 'down'):
        hint = hint_of(links[name])
        check(not any('speed mismatch' in d for d in hint['divs']), 'no mark in the tooltip of the link with %s' % ('equal speeds' if name == 'equal' else 'one end down'), hint['divs'])
    hover(5, 5)

    print('-- the Links row and the Ports section')
    select('MM-A')
    rows = rows_text()
    check(len(rows) == 1 and 'speed mismatch' in rows[0][1] and expected not in rows[0][1], 'the Links row of MM-A has the short mark "speed mismatch" (task 120: the speeds are in its hint box)', rows)
    mark_hint = js("(() => { const m = document.querySelector('#topology-details .topology-link-mark'); return m ? (m.getAttribute('title') || m.dataset.hintboxHtml || '') : null; })()")
    check(expected in (mark_hint or ''), 'the hint box of the short mark has "speed mismatch: 1 Gbit/s / 100 Mbit/s"', mark_hint)
    check('ge-1 · uplink to core' in rows[0][1] and 'ge-2 · ' + HTML_ALIAS in rows[0][1], 'the row: "ge-1 · uplink to core ↔ ge-2 · <b>x</b> ..." (the alias after the port name, as text)', rows[0][1])
    check('<span class="grey topology-port-alias"' in rows[0][2] and '<b>' not in rows[0][2], 'the alias is grey and escaped (no element made of the markup)', rows[0][2][:300])
    ports_cell = js("(Array.from(document.querySelectorAll('#topology-details .topology-port-name')).map(c => c.textContent.trim()))")
    check(any(text.startswith('ge-7 · spare uplink') for text in ports_cell), 'the Ports section shows "ge-7 · spare uplink" (a port with no link)', ports_cell)
    shot('119-alias.png')
    select('MM-C')
    rows = rows_text()
    check(len(rows) == 1 and 'speed mismatch' not in rows[0][1], 'no mark in the Links row with equal speeds', rows)
    select('MM-E')
    rows = rows_text()
    check(len(rows) == 1 and 'speed mismatch' not in rows[0][1], 'no mark in the Links row when one end is down', rows)

    print('-- the link panel')
    js("(async () => { const l = view.links.find(l => String(l.edge_id) === '%s'); await view.selectLink(view.resolvedLink(l)); return 1; })()" % links['mismatch'])
    P.idle(js)
    panel = js("document.getElementById('topology-details').textContent")
    check(expected in panel, 'the link panel has the mark', panel[:400])
    # task 120 section 2: the rows of the link panel show their full text (the Note was cut: "speed mismatch: 1 Gbps / 1…")
    cut = js("Array.from(document.querySelectorAll('#topology-details td, #topology-details th')).filter(e => e.scrollWidth > e.clientWidth + 1).map(e => e.textContent)")
    check(cut == [], 'no row of the link panel is cut', cut)
    note = js("(() => { const row = Array.from(document.querySelectorAll('#topology-details tr')).find(r => r.querySelector('th').textContent === 'Note'); return row ? row.querySelector('td').textContent : null; })()")
    check(note == expected, 'the Note row has the full text of the mark', note)
    wrapped = js("(() => { const td = Array.from(document.querySelectorAll('#topology-details tr')).find(r => r.querySelector('th').textContent === 'Note').querySelector('td'); const s = getComputedStyle(td); return [s.whiteSpace, s.textOverflow]; })()")
    check(wrapped == ['normal', 'clip'], 'the Note cell wraps, no ellipsis', wrapped)
    shot('119-speed-mismatch.png')
    js("(async () => { const l = view.links.find(l => String(l.edge_id) === '%s'); await view.selectLink(view.resolvedLink(l)); return 1; })()" % links['equal'])
    P.idle(js)
    check('speed mismatch' not in js("document.getElementById('topology-details').textContent"), 'no mark in the link panel with equal speeds')

    print('-- a long alias is cut, the port name is not')
    select('MM-G')
    rows = rows_text()
    info = js("""(() => { const r = document.querySelector('#topology-details .topology-link-row'); const alias = r.querySelector('.topology-port-alias'); const ports = r.querySelector('.topology-link-ports');
        return {alias_text: alias ? alias.textContent : null, alias_title: alias ? alias.getAttribute('title') || alias.dataset.hintboxHtml || '' : null, ports_text: ports.textContent, ports_title: ports.getAttribute('title') || ports.dataset.hintboxHtml || ''}; })()""")
    check(info['alias_text'] is not None and info['alias_text'] != '· ' + LONG_ALIAS and '…' in info['alias_text'], 'the alias is cut in the middle', info)
    check(LONG_ALIAS in (info['alias_title'] or ''), 'the full alias is in the hint box', info)
    check(LONG_PORT in info['ports_text'], 'the port name is not cut', info)
    print('-- the interface name of a bound port is cut, the port name is not (task 119 section 5)')
    long_name = 'docker-bridge-network-with-a-very-long-interface-name-0'
    html = js("view.portSideHtml(%s, {name: %s, missing: false}, null)" % (json.dumps(LONG_PORT), json.dumps(long_name)))
    check(LONG_PORT in html and 'title="%s"' % long_name in html and '…' in html and long_name not in html.split('title="')[1].split('"', 1)[1], 'the port name is whole, the interface name is cut and its full text is in the hint box (title)', html)
    html = js("view.portSideHtml('p1', {name: 'docker0', missing: false}, null)")
    check('p1 → <span title="docker0">docker0</span>' in html, 'a short interface name is not cut: "p1 → docker0"', html)
    check('interface not found' in js("view.portSideHtml('p1', {name: 'eth0', missing: true}, null)"), 'a stale binding: "p1 (interface not found)"')
finally:
    chrome.close()
    remove_data()
left = left_over()
check(left == '0', 'nothing of the check is left in the database', left)
print('All speed mismatch and alias checks passed.' if not failed else '%d check(s) FAILED.' % failed)
sys.exit(1 if failed else 0)
