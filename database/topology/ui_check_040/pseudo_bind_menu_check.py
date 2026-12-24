#!/usr/bin/env python3
"""task 231 part 4 (model 2.180 §9.7 "Pseudo port", UI 0.11 §11, §12.5, D128, D131 item 3): the menu of a row of the Ports table of a pseudo port, and the text of `no_binding` in the link panel, on the real page, 1500 x 900.
The check makes its own data (names PB-MENU-*) and removes it in a `finally`:
  PB-MENU-A  a Device that host PB-MENU-H1 represents (not a reporter), pseudo ports pp1 (unbound) and pp2 (bound to ether3);
  PB-MENU-B  a Device that host PB-MENU-H2 represents and reports (a rule with a snapshot), pseudo port rp1;
  PB-MENU-C  a Device with a port c1, linked to pp1 (the link panel).
Checked: the row menu of pp1 has "Bind to interface" and no Unbind, Rename or Delete; the row menu of pp2 has "Unbind" and no Bind, Rename or Delete; the row of rp1 (a reporter's pseudo port) has no Bind; the link panel of
pp1-c1 says the text of `no_binding`. Screenshots when SHOTS_DIR is set: 231-pseudo-menu.png. Needs ZBX_UI_USER, ZBX_UI_PASSWORD, ZBX_TOKEN, google-chrome and the database login of the harness (`mysql -uzabbix zabbix`).
Exit code 1 when a check fails."""
import atexit, json, os, subprocess, sys, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import page_shot as P
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import topo_ids  # noqa: E402
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import topo_prototype   # noqa: E402

for var in ('ZBX_UI_USER', 'ZBX_UI_PASSWORD', 'ZBX_TOKEN'):
    if not os.environ.get(var):
        print('%s is needed' % var)
        sys.exit(2)
cookie = P.login()
failed = 0
PREFIX = 'PB-MENU'
NO_BINDING = 'no data: the port is not bound to an interface; a binding gives the load'


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail)))
    failed += 0 if condition else 1


def db(statement):
    return subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', statement], capture_output=True, text=True).stdout.strip()


def sql_json(**values):
    return json.dumps(values).replace('\\', '\\\\').replace("'", "''")


def api(method, params):
    request = urllib.request.Request(P.BASE + 'api_jsonrpc.php', json.dumps({'jsonrpc': '2.0', 'method': method, 'params': params, 'id': 1}).encode(),
                                     {'Content-Type': 'application/json-rpc', 'Authorization': 'Bearer ' + os.environ['ZBX_TOKEN']})
    answer = json.load(urllib.request.urlopen(request))
    if 'error' in answer:
        raise RuntimeError('%s: %s' % (method, answer['error']))
    return answer['result']


def node(kind, attrs, **columns):
    names = ', '.join(['type'] + list(columns) + ['attrs', 'created_at', 'updated_at'])
    values = ', '.join(["'%s'" % kind] + [str(v) for v in columns.values()] + ["'%s'" % attrs, '0', '0'])
    nodeid = topo_ids.reserve_cli(db, 'topo_nodes')
    db('INSERT INTO topo_nodes (id, %s) VALUES (%d, %s)' % (names, nodeid, values))
    return str(nodeid)


def cleanup():
    for h in api('host.get', {'search': {'host': PREFIX}, 'output': ['hostid']}):
        api('host.delete', [h['hostid']])
    for g in api('hostgroup.get', {'filter': {'name': [PREFIX]}, 'output': ['groupid']}):
        api('hostgroup.delete', [g['groupid']])
    # json-ok: the sysname of the check's own Devices, a text that this check made
    ids = db("SELECT id FROM topo_nodes WHERE type = 'device' AND JSON_UNQUOTE(JSON_EXTRACT(attrs, '$.sysname')) LIKE '%s%%'" % PREFIX).split('\n')
    ids = [i for i in ids if i]
    if ids:
        listed = ','.join(ids)
        db('DELETE FROM topo_edges WHERE src_id IN (SELECT id FROM (SELECT id FROM topo_nodes WHERE device_id IN (%s)) x) OR dst_id IN (SELECT id FROM (SELECT id FROM topo_nodes WHERE device_id IN (%s)) y)' % (listed, listed))
        db('DELETE FROM topo_nodes WHERE device_id IN (%s)' % listed)
        db('DELETE FROM topo_nodes WHERE id IN (%s)' % listed)
    db("DELETE FROM topo_nodes WHERE type = 'host' AND host_ref NOT IN (SELECT hostid FROM hosts)")


def shot(name):
    folder = os.environ.get('SHOTS_DIR')
    if folder:
        import base64
        with open(os.path.join(folder, name), 'wb') as f:
            f.write(base64.b64decode(ws.call('Page.captureScreenshot', format='png')['data']))


cleanup()
atexit.register(cleanup)
group = api('hostgroup.create', {'name': PREFIX})['groupids'][0]
h1 = api('host.create', {'host': PREFIX + '-H1', 'groups': [{'groupid': group}]})['hostids'][0]
h2 = api('host.create', {'host': PREFIX + '-H2', 'groups': [{'groupid': group}]})['hostids'][0]
rule = api('discoveryrule.create', {'name': PREFIX, 'key_': 'pbmenu.t', 'hostid': h2, 'type': 2})['itemids'][0]
topo_prototype.set_topology(api, rule)
db("INSERT INTO topo_lld_snapshot (itemid, hostid, clock) VALUES (%s, %s, UNIX_TIMESTAMP())" % (rule, h2))
now = int(time.time())


def device(name, host=None):
    represented = {}
    if host:
        host_node = node('host', '{}', host_ref=host)
        represented = {'represented_by_node_id': host_node, 'represented_by_matched_by': "'manual'", 'represented_by_at': now}
    return node('device', sql_json(sysname=name, name=name), **represented)


def port(device_id, **attrs):
    return node('port', sql_json(**attrs), device_id=device_id)


da, db_, dc = device(PREFIX + '-A', h1), device(PREFIX + '-B', h2), device(PREFIX + '-C')
pp1 = port(da, if_index=-1, name='pp1', pseudo=True)
pp3 = port(da, if_index=-3, name='pp3', pseudo=True)
pp2 = port(da, if_index=-2, name='pp2', pseudo=True, bind_if_index=3, interface_name='ether3')
rp1 = port(db_, if_index=-1, name='rp1', pseudo=True)
rep = port(db_, if_index=5, name='rep5', pseudo=False, if_type='physical', admin_status='up', oper_status='up')     # a Port that a PORTS row reported: the Device is a reporter
c1 = port(dc, if_index=1, name='c1', pseudo=False, if_type='physical', admin_status='up', oper_status='up')
edge = str(topo_ids.reserve_cli(db, 'topo_edges'))
db("INSERT INTO topo_edges (id, type, src_id, dst_id, attrs, created_at) VALUES (%s, 'physical_link', %s, %s, '%s', %d)" % (edge, pp1, c1, sql_json(discovered_via='lldp', last_seen=now), now))

chrome, ws, js = P.open_page(cookie, 'pbmenu', 9860)
P.include_nodes(js, [da, db_, dc], 'the Devices of the check are in the view')


def select(device_id):
    js("(async () => { const n = Array.from(view.nodes.values()).find(n => String(n.id) === %s); await view.selectNode(n); return 1; })()" % json.dumps(str(device_id)))
    P.idle(js)
    js("Array.from(document.querySelectorAll('#topology-details details.topology-port-group')).forEach(d => { d.open = true; })")


def row_items(name):
    """The items of the row menu of a port in the Ports table, or None when the row has no menu."""
    return js("""(() => { const r = Array.from(document.querySelectorAll('#topology-details tr')).find(r => r.querySelector('.topology-port-name') && r.querySelector('.topology-port-name').textContent.trim().startsWith(%s));
        if (!r) { return 'no row'; } if (!r.querySelector('.topology-menu-button')) { return null; }
        return Array.from(r.querySelectorAll('.topology-menu-item')).map(e => e.textContent.trim()); })()""" % json.dumps(name))


try:
    select(da)
    got = row_items('pp3')
    check(isinstance(got, list) and 'Bind to interface' in got and 'Unbind' not in got, 'the row menu of a pseudo port of an associated Device that is not a reporter: "Bind to interface", no Unbind', got)
    check(isinstance(got, list) and not any(w in ' '.join(got) for w in ('Rename', 'Delete')), 'the row menu of that pseudo port has no Rename and no Delete', got)
    got = row_items('pp2')
    check(isinstance(got, list) and 'Unbind' in got, 'the row menu of a bound pseudo port (its interface has no items here: a stale binding, so Bind stays too): "Unbind"', got)
    check(isinstance(got, list) and not any(w in ' '.join(got) for w in ('Rename', 'Delete')), 'the row menu of a bound pseudo port has no Rename and no Delete', got)
    shot('231-pseudo-menu.png')
    select(db_)
    got = row_items('rp1')
    check(got is None or (isinstance(got, list) and 'Bind to interface' not in got and 'Unbind' not in got), 'the pseudo port of a reporter has no Bind and no Unbind', got)
    js("(async () => { const e = view.line_entries.find(e => e.link && String(e.link.edge_id) === '%s'); e.open(); return 1; })()" % edge)
    P.idle(js)
    text = js("document.getElementById('topology-details').innerText")
    check(NO_BINDING in text, 'the link panel of pp1 - c1 says the text of no_binding', text[:400])
finally:
    chrome.close()
print('\n%s' % ('%d check(s) FAILED' % failed if failed else 'All pseudo port menu page checks passed.'))
sys.exit(1 if failed else 0)
