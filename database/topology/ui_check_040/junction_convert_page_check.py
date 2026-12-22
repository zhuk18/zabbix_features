"""server/240 follow-up (FR-C O-20, D161, UI §12.6): "Convert to device" on the real page, 1500 x 900. The panel of a Junction has the button; it opens the form (the name, Convert, Cancel); with the name of
a manual Device that exists the form asks (D147 item 6): Cancel makes nothing, Continue goes on; Convert makes one manual Device, the Junction is gone and the new Device is drawn and selected in its
panel; Delete Device then names the number of its manual links and deletes it with them (D162). The stand decides which Junction exists (the biggest one is used). The Device is removed at the end (its links first) and a run is requested so that the Junction comes back.
Needs ZBX_UI_USER, ZBX_UI_PASSWORD, google-chrome and a stand with a Junction in the database. Exit code 1 when a check fails.
"""
import json, os, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import page_shot as P

NAME = 'lab240 switch'

if not os.environ.get('ZBX_UI_USER') or not os.environ.get('ZBX_UI_PASSWORD'):
    print('ZBX_UI_USER and ZBX_UI_PASSWORD are needed')
    sys.exit(2)
failed = 0


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)[:500]))
    failed += 0 if condition else 1


def sql(statement):
    return subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', statement], capture_output=True, text=True).stdout.strip()


def remove_made():
    ids = sql("SELECT id FROM topo_nodes WHERE type = 'device' AND JSON_UNQUOTE(JSON_EXTRACT(attrs, '$.sysname')) = '%s'" % NAME).split()  # json-ok: a JSON string compared with a string of the check
    for i in ids:
        sql("DELETE FROM topo_edges WHERE src_id IN (SELECT id FROM topo_nodes WHERE device_id = %s) OR dst_id IN (SELECT id FROM topo_nodes WHERE device_id = %s)" % (i, i))
        sql("DELETE FROM topo_nodes WHERE type = 'port' AND device_id = %s" % i)
        sql("DELETE FROM topo_nodes WHERE id = %s" % i)
    return len(ids)


def made():
    return int(sql("SELECT COUNT(*) FROM topo_nodes WHERE type = 'device' AND JSON_UNQUOTE(JSON_EXTRACT(attrs, '$.sysname')) = '%s'" % NAME) or 0)  # json-ok: a JSON string compared with a string of the check


remove_made()
cookie = P.login()
chrome, ws, js = P.open_page(cookie, 'panel', 9710, action='topology.view', ready="document.readyState === 'complete' && typeof view !== 'undefined' && view.first_load_done")
try:
    # the stand has no group filter of the office stand: the Devices of the database are put in the view
    ids = sql("SELECT id FROM topo_nodes WHERE type = 'device'").split()
    js("(async () => { %s.forEach(id => view.include_ids.add(id)); await view.loadDevices(); return 1; })()" % json.dumps(ids))
    P.after_input(js)
    junctions = js("view.junctions.map(j => ({port_id: String(j.port_id), port: j.port_name, device: j.device_name, devices: j.devices.map(d => d.name)}))")
    check(len(junctions) >= 1, 'the page has a Junction on the stand', junctions)
    junction = max(junctions, key=lambda j: len(j['devices']))
    node_id = 'junction:' + junction['port_id']

    print('=== the button and the form ===')
    js("""(() => { const g = Array.from(document.querySelectorAll('g.topology-node.junction')).find(e => e.__data__.id === '%s'); g.querySelector('rect.topology-shape').dispatchEvent(new MouseEvent('click', {bubbles: true})); return 1; })()""" % node_id)
    P.after_input(js)
    check(js("document.querySelector('#topology-details [data-junction-convert=\"open\"]')?.textContent") == 'Convert to device', 'the panel of the Junction has the button "Convert to device"')
    js("document.querySelector('#topology-details [data-junction-convert=\"open\"]').click()")
    P.after_input(js)
    check(js("!!document.querySelector('#topology-details .topology-junction-convert-name')") and js("!!document.querySelector('#topology-details [data-junction-convert=\"go\"]')")
          and js("!!document.querySelector('#topology-details [data-junction-convert=\"cancel\"]')"), 'the form: the name, Convert and Cancel')
    default_name = js("document.querySelector('#topology-details .topology-junction-convert-name').value")
    check(default_name.startswith('Switch behind '), 'the default name is "Switch behind <anchors>"', default_name)
    js("document.querySelector('#topology-details [data-junction-convert=\"cancel\"]').click()")
    P.after_input(js)
    check(js("!!document.querySelector('#topology-details [data-junction-convert=\"open\"]')") and made() == 0, 'Cancel gives the button back and makes nothing')

    print('=== a manual Device with the name exists: the form asks ===')
    js("(async () => { await view.request('topology.devices.create', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({name: %s, device_class: 'switch'})}); return 1; })()" % json.dumps(NAME))
    check(made() == 1, 'a manual Device with the name is made for the question', made())
    js("document.querySelector('#topology-details [data-junction-convert=\"open\"]').click()")
    P.after_input(js)
    js("(() => { const i = document.querySelector('#topology-details .topology-junction-convert-name'); i.value = %s; return 1; })()" % json.dumps(NAME))
    js("document.querySelector('#topology-details [data-junction-convert=\"go\"]').click()")
    P.until(js, "!!document.querySelector('#topology-details .topology-same-name')", 'the form asks about the name')
    check(js("document.querySelector('#topology-details .topology-same-name').textContent").startswith('A device named ' + NAME), 'the question names the Device', js("document.querySelector('#topology-details .topology-same-name').textContent"))
    js("document.querySelector('#topology-details .topology-same-name-cancel').click()")
    P.after_input(js)
    check(made() == 1 and js("view.junctions.length") == len(junctions), 'Cancel: nothing is made, the Junction stays', made())

    print('=== Convert ===')
    js("document.querySelector('#topology-details [data-junction-convert=\"go\"]').click()")
    P.until(js, "!!document.querySelector('#topology-details .topology-same-name')", 'the form asks again')
    js("document.querySelector('#topology-details .topology-same-name-continue').click()")
    P.until(js, "view.junctions.every(j => String(j.port_id) !== '%s')" % junction['port_id'], 'the Junction is gone', timeout=60)
    P.after_input(js)
    check(made() == 2, 'one more manual Device with the name', made())
    drawn = js("(() => { const d = Array.from(view.drawn_nodes).filter(n => n.type === 'device' && n.label === %s); return d.map(n => n.id); })()" % json.dumps(NAME))
    check(len(drawn) >= 1, 'the new Device is drawn', drawn)
    P.until(js, "!!view.selection && view.selection.kind === 'node' && view.current_panel && view.current_panel.title === %s" % json.dumps(NAME), 'the panel of the new Device', timeout=15)
    selected = js("view.selection.id")
    check(str(selected) in [str(d) for d in drawn] and 'Not a Zabbix host' in js("document.getElementById('topology-panel').innerText"), 'and selected: its panel is open (a manual Device, not a Zabbix host)', selected)
    gone = js("view.drawn_nodes.filter(n => n.id === '%s').length" % node_id)
    check(gone == 0, 'the Junction node is not drawn any more', gone)

    print('=== Delete Device: the confirmation names the manual links (D162) ===')
    links = len(junction['devices'])      # at least one link for each anchor Port
    count = int(sql("SELECT COUNT(*) FROM topo_edges e, topo_nodes p WHERE p.device_id = %s AND (e.src_id = p.id OR e.dst_id = p.id)" % selected))
    js("(() => { view.guard(() => view.duplicateAction('delete', {device: '%s'})); return 1; })()" % selected)
    P.until(js, "!!document.querySelector('.topology-confirm .topology-confirm-text')", 'the confirmation', timeout=15)
    text = js("document.querySelector('.topology-confirm .topology-confirm-text').textContent")
    check(count >= 1 and links >= 1 and ('Manual links deleted with it: %d.' % count) in text, 'the confirmation says how many manual links go', [count, text])
    js("document.querySelector('.topology-confirm .dialogue-widget-save').click()")
    P.until(js, "!view.nodes.has('%s')" % selected, 'the Device is gone from the page', timeout=30)
    check(made() == 1 and int(sql("SELECT COUNT(*) FROM topo_nodes WHERE id = %s OR device_id = %s" % (selected, selected))) == 0, 'the Device is deleted', made())
finally:
    remove_made()
    # the Junction comes back with the next run (the links of the new Device are gone): the page's own "Run" is started and given time to ask
    try:
        js("(() => { view.runIngest(); return 1; })()")
        time.sleep(5)
    except Exception:
        pass
    chrome.kill()
print('\n%s' % ('%d check(s) FAILED' % failed if failed else 'All Junction conversion checks passed.'))
sys.exit(1 if failed else 0)
