"""task 238 part 1 (API 0.43 §6.3, model §9.1 F-3, D149 item 8): a real click on Unlink ("Delete link" of the line) of two Ports that have an ACTIVE and a SUPERSEDED link between them: only the active link goes, the
superseded one stays superseded (superseded_at is still on it, and it is not active again). On the office stand: a manual link between a free Port of SW12 and one of SW13 is made through the Ports section (the
pickers, as stack_check.py does), then a superseded link between the same two Ports is put in the other direction (the model keeps one row per direction; the row is a copy of the manual link with superseded_at
and superseded_by). Needs ZBX_UI_USER, ZBX_UI_PASSWORD, google-chrome and the office stand data. Cleans up the rows it made. Exit code 1 when a check fails."""
import json, os, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import topo_ids  # noqa: E402
import page_shot as P


def sql(statement):
    r = subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', topo_ids.with_id(statement)], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stderr)
    return r.stdout.strip()


def manual_edge_ids():
    return {int(x) for x in sql("select id from topo_edges where json_unquote(json_extract(attrs, '$.discovered_via')) = 'manual'").split() if x.isdigit()}


if not os.environ.get('ZBX_UI_USER') or not os.environ.get('ZBX_UI_PASSWORD'):
    print('ZBX_UI_USER and ZBX_UI_PASSWORD are needed')
    sys.exit(2)
cookie = P.login()
failed = 0
MADE = set()


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail)))
    failed += 0 if condition else 1


chrome, ws, js = P.open_page(cookie, 'panel', 9700)
try:
    def click_node(label):
        js("""(label => { const g = Array.from(document.querySelectorAll('#topology-canvas g.topology-node')).find(e => String(e.__data__.label).startsWith(label));
            g.querySelector('rect.topology-shape').dispatchEvent(new MouseEvent('click', {bubbles: true})); })(%s)""" % json.dumps(label))
        P.after_input(js)

    OPEN = "Array.from(document.querySelectorAll('#topology-details details.topology-port-group')).forEach(d => { d.open = true; })"
    FREE = "document.querySelector('#topology-details details[data-group=\"no_neighbor\"] tbody tr .topology-link-button').click()"
    P.after_input(js)
    js("window.confirm = () => true; window.alert = text => { window.__alert = text; }")
    js("(() => { view.unfolded.clear(); view.render(); })()")
    before = manual_edge_ids()
    click_node('SW12')
    js(OPEN)
    js(FREE)
    click_node('SW13')
    js(OPEN)
    js(FREE)
    P.after_input(js)
    made = manual_edge_ids() - before
    MADE.update(made)
    check(len(made) == 1, 'the Link made one active manual link (id %s)' % sorted(made), [sorted(made), sorted(before)])
    edge = sorted(made)[0]
    src, dst, typ = sql('select src_id, dst_id, type from topo_edges where id = %d' % edge).split('\t')
    now = int(time.time())
    # the superseded link between the same two Ports, the other direction: a copy of the active one that discovery replaced
    sql("insert into topo_edges (type, src_id, dst_id, attrs, created_at) select type, dst_id, src_id, json_set(attrs, '$.discovered_via', 'lldp', '$.superseded_at', %d, '$.superseded_by', %d), %d from topo_edges where id = %d"
        % (now, edge, now, edge))
    old = int(sql('select id from topo_edges where src_id = %s and dst_id = %s' % (dst, src)))
    MADE.add(old)
    check(sql("select json_extract(attrs, '$.superseded_at') is not null from topo_edges where id = %d" % old) == '1', 'the other direction is a superseded link (id %d)' % old)
    # the page reads the view again, then the real click: the menu of the line, "Delete link", the confirmation accepted
    js("document.getElementById('topology-filter-apply').click()")
    P.after_input(js)
    P.line_menu(js, "view.line_entries.find(e => e.link && String(e.link.edge_id) === '%d')" % edge, choose='Delete link')
    P.after_input(js)
    check(js("Array.from(document.querySelectorAll('.msg-good')).some(e => e.textContent.includes('Link deleted'))"), 'the standard success message "Link deleted"')
    check(sql('select count(*) from topo_edges where id = %d' % edge) == '0', 'the active link is gone')
    check(sql('select count(*) from topo_edges where id = %d' % old) == '1', 'the superseded link of the two Ports is still there')
    check(sql("select json_extract(attrs, '$.superseded_at') = %d and json_extract(attrs, '$.superseded_by') = %d from topo_edges where id = %d" % (now, edge, old)) == '1',
          'the superseded link is still superseded (superseded_at and superseded_by unchanged)')
finally:
    for edge_id in MADE:
        subprocess.run(['mysql', '-uzabbix', 'zabbix', '-e', 'delete from topo_edges where id = %d' % edge_id], capture_output=True)
    chrome.kill()
print('\n%s' % ('%d check(s) FAILED' % failed if failed else 'All Unlink with a superseded link checks passed.'))
sys.exit(1 if failed else 0)
