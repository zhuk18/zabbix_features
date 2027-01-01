#!/usr/bin/env python3
"""Task 128 part 6 (model §12.4; cases C-020, C-205; report 122 proposal 2): a real contradiction on the page, with real mouse clicks. It runs next to badge_check.py (which keeps the injected entry: it tests the click on
the "!" badge alone, with no data); this check has no injected state.

On R1, as an operator would: a manual link M from the port of a discovered link L to a free port (the page's own endpoint topology.ports.link), then one run of the server: discovery
contradicts M, L is superseded, the neighbor is hidden. The page shows the "!" badge on the line of M and the "!" badge on the hidden neighbor; a real click on the line badge opens the menu of the ghost line; a real
click on "Keep manual" acknowledges the neighbor (both badges go); "Revoke" (the panel's action, by the endpoint) brings it back; a real click on "Accept discovery" marks M as accepted and requests a run (task 158, D42: nothing is deleted in the request; M is drawn as accepted, "Replaced at the next run"); the next run deletes M lets discovery take
the port (the port of L gets a discovered link again, with a new id). M is removed in a `finally` when it is still there. Needs R1, ZBX_UI_USER, ZBX_UI_PASSWORD, google-chrome. Exit code 1 when a check fails."""
import json, os, re, subprocess, sys, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import page_shot as P
import topology_json as tj

if not os.environ.get('ZBX_UI_USER') or not os.environ.get('ZBX_UI_PASSWORD'):
    print('ZBX_UI_USER and ZBX_UI_PASSWORD are needed')
    sys.exit(2)
DSN = os.environ.get('TOPOLOGY_PDO_DSN', 'mysql:unix_socket=/run/mysqld/mysqld.sock;dbname=zabbix')
cookie = P.login()
failed = 0


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)))
    failed += 0 if condition else 1


def sql(query):
    out = subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', query], capture_output=True, text=True).stdout.rstrip('\n')
    return [line.split('\t') for line in out.split('\n')] if out else []


def http(action, body=None):
    headers = {'Cookie': 'zbx_session=' + cookie.value}
    if body is not None:
        page = urllib.request.urlopen(urllib.request.Request(P.BASE + 'zabbix.php?action=topology.view', headers=headers)).read().decode()
        token = re.search(r'"_csrf_token"\]?:\s*"([0-9a-f]+)"', page)
        headers['Content-Type'] = 'application/json'
        body = json.dumps(dict(body, _csrf_token=token.group(1) if token else '')).encode()
    return json.loads(urllib.request.urlopen(urllib.request.Request(P.BASE + 'zabbix.php?action=' + action, body, headers)).read().decode())


def run_row():
    return sql('select requested_at, status, run_id, owner, executor_seen_at from topo_run where id = 1')[0]


def wait_row(condition, what, seconds=180):
    end = time.time() + seconds
    while True:
        row = run_row()
        if condition(row):
            return row
        if time.time() > end:
            raise RuntimeError('not reached: ' + what + ' ' + repr(row))
        time.sleep(0.2)


def stop_automatic():
    """The end of a user's run clears the stop of the automatic runs: set again after each run of the check."""
    sql('update topo_run set automatic_runs_stopped = 1 where id = 1')


def ingest():
    """A run as the page asks for it, made by the server (the C run): asks, then waits for the state of the run row (no sleep of a fixed length)."""
    before = wait_row(lambda r: r[1] != 'running', 'no run is running')[2]
    check(http('topology.ingest.run', {}).get('status') in ('requested', 'running'), 'a run is requested')
    row = wait_row(lambda r: r[0] == '0' and r[1] != 'running' and r[2] != before and r[3] == '', 'the server ran the request')
    check(row[1] == 'done', 'the run is done', row)
    stop_automatic()


def hold_after_poll():
    """Right after the processor's poll (it writes executor_seen_at): the next one is 10 s away, time to click and to take the lock of the run."""
    seen = run_row()[4]
    wait_row(lambda r: r[4] != seen and r[1] != 'running', 'the server polls', 60)


def entry(edge_id):
    return next((c for c in http('topology.devices.get' + P.r1_filter(page=False))['contradictions'] if str(c['edge_id']) == str(edge_id)), None)


def real_click(ws, pos):
    ws.call('Input.dispatchMouseEvent', type='mouseMoved', x=pos['x'], y=pos['y'], button='none', buttons=0)
    ws.call('Input.dispatchMouseEvent', type='mousePressed', x=pos['x'], y=pos['y'], button='left', buttons=1, clickCount=1)
    ws.call('Input.dispatchMouseEvent', type='mouseReleased', x=pos['x'], y=pos['y'], button='left', buttons=0, clickCount=1)


def center(js, selector, text=None):
    return js("""(() => { const list = Array.from(document.querySelectorAll(%s)).filter(e => %s); if (!list.length) return null; const b = list[0].getBoundingClientRect();
        return {x: b.left + b.width / 2, y: b.top + b.height / 2}; })()""" % (json.dumps(selector), ("e.textContent.trim() === %s" % json.dumps(text)) if text else 'true'))


def open_view():
    chrome, ws, js = P.open_page(cookie, 'contra', 9880)
    js("document.getElementById('topology-legend').style.display = 'none'; window.confirm = () => true;")
    js("view.unfolded.clear(); view.render()")
    P.idle(js)
    return chrome, ws, js


def counts(js):
    return js("({line: document.querySelectorAll('#topology-canvas g.topology-contradiction-badge').length, hidden: document.querySelectorAll('#topology-canvas g.topology-hidden-badge').length})")


def line_menu(ws, js):
    """A real click on the "!" badge of the line. The badge can lie under a label of a Device, so the points of the badge circle are tried in turn (what a person would do: click where the badge shows)."""
    box = js("""(() => { const b = document.querySelector('#topology-canvas g.topology-contradiction-badge circle').getBoundingClientRect();
        return {x: b.left + b.width / 2, y: b.top + b.height / 2, r: b.width / 2}; })()""")
    tried = []
    for dx, dy in [(0, 0), (0, -0.6), (0, 0.6), (-0.6, 0), (0.6, 0), (0.45, -0.45), (-0.45, 0.45)]:
        pos = {'x': box['x'] + dx * box['r'], 'y': box['y'] + dy * box['r']}
        top = js("(() => { const e = document.elementFromPoint(%f, %f); return e ? (e.tagName + '.' + (e.getAttribute('class') || '') + ' in ' + ((e.closest('g[class]') || {}).getAttribute ? e.closest('g[class]').getAttribute('class') : '')) : null; })()" % (pos['x'], pos['y']))
        tried.append(top)
        if top is None or ('contradiction-badge' not in top and 'topology-hit-layer' not in top):      # the hit area of a line is drawn above the badge: a click there is a click on the line (2.103)
            continue
        real_click(ws, pos)
        try:
            P.until(js, "document.querySelector('.menu-popup-item')", 'the line menu is open', 5)
            return js("Array.from(document.querySelectorAll('.menu-popup-item')).map(e => e.textContent.trim())")
        except P.WaitTimeout:
            pass
    check(False, 'a click on the badge opens the line menu', {'badge': box, 'elements at the points': tried})
    return []


def badge_clickable(js):
    return js("""(() => { const c = document.querySelector('#topology-canvas g.topology-contradiction-badge circle'); if (!c) return false; const b = c.getBoundingClientRect(); const r = b.width / 2;
        return [[0, 0], [0, -0.6], [0, 0.6], [-0.6, 0], [0.6, 0]].some(([dx, dy]) => { const e = document.elementFromPoint(b.left + r + dx * r, b.top + r + dy * r); return !!(e && e.closest('g.topology-contradiction-badge, g.topology-hit-layer')); }); })()""")


def panel_button(ws, js, kind):
    """The real click on a button of the link panel of M ("Keep manual", "Accept discovery"). The panel is reached as an operator does: the "!" badge of M, "Link details" of its menu. (The same two actions are
    in the menu of the ghost line; a click on the ghost line takes the line nearest to the pointer, and the ghost is drawn on the discovered link of the same neighbor, so the check does not use that menu.)"""
    real_click(ws, center(js, '.menu-popup-item', 'Link details'))
    P.until(js, "document.querySelector('button[data-topology-manual=\"%s\"]')" % kind, 'the link panel of M has the button %s' % kind, 30)
    js("document.querySelector('button[data-topology-manual=\"%s\"]').scrollIntoView({block: 'center'})" % kind)
    P.idle(js)
    real_click(ws, center(js, 'button[data-topology-manual="%s"]' % kind))


manual = 0
l_id = 0
saved_stop = sql('select automatic_runs_stopped from topo_run where id = 1')[0][0]
try:
    stop_automatic()
    row = sql("select l.topo_linkid, l.src_portid from topo_link l where l.dst_portid is not null and l.discovered_via <> 'manual' order by l.topo_linkid limit 1")
    # the free port is on a Device that is neither end of L: the line of M is then long enough for its badge to lie clear of the node shapes (a badge at the middle of a short line lies under a node and cannot be clicked)
    free = sql("select p.id from topo_nodes p where p.type = 'port' and " + tj.is_false('p.attrs', '$.pseudo') + " and not exists (select 1 from topo_link x where x.src_portid = p.id or x.dst_portid = p.id) "
               "and p.device_id not in (select s.device_id from topo_nodes s where s.id = %s) and p.device_id not in (select d.device_id from topo_nodes d join topo_link l on l.dst_portid = d.id where l.topo_linkid = %s) order by p.id desc limit 12" % (row[0][1], row[0][0]) if row else "select 1 where 0")
    check(bool(row) and bool(free), 'R1 has a discovered link L and a free port', [row, free])
    l_id, l_src = row[0]
    print('=== as an operator: a manual link M from the port of L to a free port, then a run ===')
    # The badge lies at the middle of the line and the nodes are drawn above it: for some free ports the badge of M lies under the shape or the label of another node (the layout is deterministic, so the
    # same candidate gives the same result). A person would take another pair; so does the check: the first free port whose badge can be clicked at some point of its circle (the element there is the badge
    # or the hit area of a line, which the page draws above the badge and which acts as a click on the line).
    chrome = None
    for cand in [r[0] for r in free[:12]]:
        made = http('topology.ports.link', {'id': l_src, 'dst_id': cand})
        manual = int(made.get('edge_id') or 0)
        check(manual > 0, 'M is made through the endpoint of the page (topology.ports.link, free port %s)' % cand, made)
        ingest()
        e = entry(manual)
        check(e is not None and e.get('contradicted'), 'discovery contradicts M (the view has a contradicted entry with a hidden neighbor)', e)
        print('=== the page: the badges ===')
        chrome, ws, js = open_view()
        if badge_clickable(js):
            break
        print('  note: the badge of M to port %s lies under another node on this layout; another free port is taken' % cand)
        chrome.close()
        chrome = None
        http('topology.link.remove', {'id': str(manual)})
        manual = 0
        ingest()
    check(chrome is not None, 'a free port gives a badge that can be clicked (tried %d)' % len(free[:12]))
    if chrome is None:
        raise SystemExit(1)
    try:
        c = counts(js)
        check(c['line'] >= 1, 'the "!" badge is on the line of M', c)
        check(c['hidden'] >= 1, 'the "!" badge is on the hidden neighbor', c)
        menu = line_menu(ws, js)
        check('Link details' in menu and 'Delete link' in menu and 'Keep manual' not in menu, 'a real click on the "!" badge of M opens the menu of the line of M (Link details, Delete link)', menu)
        print('=== Keep manual by a real mouse click (the link panel of M) ===')
        panel_button(ws, js, 'keep')
        P.until(js, "document.querySelectorAll('#topology-canvas g.topology-contradiction-badge').length === 0 && !document.querySelector('.menu-popup')", 'the badge on the line is gone after Keep manual', 60)
        P.idle(js)
        c = counts(js)
        check(c['line'] == 0 and c['hidden'] == 0, 'after Keep manual: no badge on the line and none on the neighbor', c)
        e = entry(manual)
        shadows = (e or {}).get('shadows', [])
        check(bool(shadows) and all(s.get('acknowledged') for s in shadows) and not e.get('contradicted'), 'the neighbor is acknowledged (kept by the operator), M is not contradicted', e)
    finally:
        chrome.close()
    print('=== Revoke (the endpoint of the panel), then Accept discovery by a real mouse click ===')
    hidden_id = next(s['hidden_device_id'] for s in shadows)
    check(http('topology.manual.revoke', {'edge_id': str(manual), 'device_id': str(hidden_id)}).get('success') is True, 'the acknowledgement is revoked')
    chrome, ws, js = open_view()
    try:
        c = counts(js)
        check(c['line'] >= 1 and c['hidden'] >= 1, 'after Revoke both badges are back', c)
        line_menu(ws, js)
        # the request of Accept discovery must still wait while the page is checked: the check holds the lock of the run (as a run or an action does) from right after the click until the checks are done
        hold_after_poll()
        panel_button(ws, js, 'accept')
        # task 158 (D42, model 2.145 §9.6): Accept discovery marks M as accepted and requests a run; nothing is deleted and nothing runs in the request. The page tells it and draws M as accepted.
        said_boxes = "Array.from(document.querySelectorAll('.msg-good')).map(e => e.textContent).filter(t => t.includes('A run is requested'))"
        P.until(js, said_boxes + '.length === 1', 'the page tells that a run is requested', 120)
        sql("update topo_run set owner = 'contradiction_check', heartbeat = unix_timestamp() where id = 1 and owner = ''")
        check(run_row()[3] == 'contradiction_check' and run_row()[0] != '0', 'the request waits (the check holds the lock of the run)', run_row())
        said = js(said_boxes)[0]
        check('A run is requested' in said and 'replaced at the next run' in said, 'the message says that a run is requested and that M is replaced at the next run', said)
        P.idle(js)
        e = entry(manual)
        check(e is not None and e.get('accepted_at') and e.get('contradicted'), 'the entry of M says accepted, and it still lists the hidden neighbor (the ghost line stays until the run)', e)
        c = counts(js)
        check(c['line'] >= 1 and c['hidden'] >= 1, 'the badges of M and of the hidden neighbor are still drawn until the run', c)
        menu = line_menu(ws, js)
        check('Link details' in menu and 'Accept discovery' not in menu and 'Keep manual' not in menu, 'the menu of the accepted M has no Accept discovery and no Keep manual', menu)
        real_click(ws, center(js, '.menu-popup-item', 'Link details'))
        P.until(js, "document.body.innerText.includes('Replaced at the next run')", 'the panel of M says "Replaced at the next run"', 30)
        check(js("!document.querySelector('button[data-topology-manual=\"accept\"]') && !document.querySelector('button[data-topology-manual=\"keep\"]')"), 'and has no Accept discovery and no Keep manual button')
        shown = js("(() => { const l = (typeof view !== 'undefined' ? Array.from(view.links) : []).find(l => String(l.edge_id) === '%s'); return l ? {accepted_at: l.accepted_at} : null; })()" % manual)
        check(shown is not None and shown['accepted_at'], 'the link M in the graph data of the page has accepted_at (drawn as accepted)', shown)
    finally:
        chrome.close()
    still = sql("select count(*) from topo_link where topo_linkid = %d" % manual)[0][0] == '1'
    check(still, 'Accept discovery deleted nothing: M is still there until the run')
    req = sql("select requested_at from topo_run order by id desc limit 1")
    check(bool(req) and int(req[0][0] or 0) > 0, 'Accept discovery requested a run', req)
    print('=== the run: M is deleted at its start, the port of L gets a discovered link again, with a new id (D236, D256) ===')
    sql("update topo_run set owner = '' where id = 1 and owner = 'contradiction_check'")
    ingest()
    gone = sql("select count(*) from topo_link where topo_linkid = %d" % manual)[0][0] == '0'
    check(gone, 'the run deleted M')
    again = sql("select topo_linkid from topo_link where (src_portid = %s or dst_portid = %s) and discovered_via <> 'manual'" % (l_src, l_src))
    check(len(again) == 1 and int(again[0][0]) > manual > int(l_id), 'a new discovered link on the port of L, with a new id', [again, l_id, manual])
    req = sql("select requested_at from topo_run order by id desc limit 1")
    check(bool(req) and int(req[0][0] or 0) == 0, 'the run took the request', req)
    manual = 0
finally:
    sql("update topo_run set owner = '' where id = 1 and owner = 'contradiction_check'")
    sql('update topo_run set automatic_runs_stopped = %d where id = 1' % int(saved_stop))
    if manual and sql("select count(*) from topo_link where topo_linkid = %d" % manual)[0][0] != '0':
        http('topology.link.remove', {'id': str(manual)})
print('FAILED: %d' % failed if failed else 'OK: all checks passed')
sys.exit(1 if failed else 0)
