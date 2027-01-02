#!/usr/bin/env python3
"""Task 264 part E (D242; model §10.3, FR-C O-17 and V-30, access spec §3): the hosts that may be a Device ("Associate with <host>") and the inventory of a host in its side panel, through the page's
endpoints and in the page.
Fixture (removed at the end): a proxy, a host group that an Admin can write and one that it can't, hosts with one address in two networks and hosts with the name of a Device, manual Devices, an Admin.
Needs ZBX_TOKEN (a Super admin), ZBX_UI_USER and ZBX_UI_PASSWORD (a Super admin). Exit code 1 when a check fails."""
import json, os, re, secrets, subprocess, sys, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..', 'lab', 'access_probe'))
import page_shot as P            # noqa: E402
from zapi import Api, Session, BASE    # noqa: E402

api = Api(os.environ['ZBX_TOKEN'])
PREFIX = 'lab264e'
NAME = 'CH264E-core'
IP = '192.0.2.64'
HTML = '<img src=x onerror="window.__xss=1">Riga'
failed = 0


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)[:400]))
    failed += 0 if condition else 1


def db(statement):
    return subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', statement], capture_output=True, text=True, check=True).stdout.strip()


def cleanup():
    # json-ok: a fixture found by its marker text
    for r in db("SELECT id FROM topo_nodes WHERE type='device' AND JSON_UNQUOTE(JSON_EXTRACT(attrs, '$.sysname')) LIKE 'CH264E%'").split():
        db("DELETE FROM topo_nodes WHERE type='port' AND device_id=%s" % r)
        db("DELETE FROM topo_identity_keys WHERE device_id=%s" % r)
        db("DELETE FROM topo_nodes WHERE id=%s" % r)
    for h in api.call('host.get', {'output': ['hostid'], 'search': {'host': [PREFIX, 'ch264e-core']}, 'searchByAny': True, 'startSearch': True}):
        api.try_call('host.delete', [h['hostid']])
    db("DELETE FROM topo_nodes WHERE type='host' AND host_ref NOT IN (SELECT hostid FROM hosts)")
    for kind, field, key in (('user', 'username', 'userid'), ('usergroup', 'name', 'usrgrpid'), ('hostgroup', 'name', 'groupid'), ('proxy', 'name', 'proxyid'), ('token', 'name', 'tokenid')):
        for o in api.call(kind + '.get', {'output': [key], 'search': {field: PREFIX}, 'startSearch': True}):
            api.try_call(kind + '.delete', [o[key]])


def interface(ip):
    return [{'type': 2, 'main': 1, 'useip': 1, 'ip': ip, 'dns': '', 'port': '161', 'details': {'version': 2, 'bulk': 1, 'community': 'x'}}]


def host(technical, group, **more):
    return api.call('host.create', {'host': technical, 'groups': [{'groupid': group}], **more})['hostids'][0]


def offers(session, deviceid):
    return session.post('topology.hostform', {'id': deviceid})


def names(answer):
    return [(h['name'], h['reason']) for h in answer.get('existing', [])]


def admin_post(session, action, body):
    """An Admin has no topology page: the token of the page's requests is in the "Discover network" dialog."""
    page = session.opener.open(BASE + 'zabbix.php?action=topology.crawl.options', timeout=60).read().decode()
    token = re.search(r'_?[Cc][Ss][Rr][Ff]_[A-Za-z_]*[^0-9a-f]{1,16}([0-9a-f]{32,})', page).group(1)
    request = urllib.request.Request(BASE + 'zabbix.php?action=' + action, json.dumps(dict(body, _csrf_token=token)).encode(), {'Content-Type': 'application/json'})
    return json.loads(session.opener.open(request, timeout=60).read().decode())


cleanup()
try:
    group_w = api.call('hostgroup.create', {'name': PREFIX + '-write'})['groupids'][0]
    group_x = api.call('hostgroup.create', {'name': PREFIX + '-other'})['groupids'][0]
    proxy = api.call('proxy.create', {'name': PREFIX + '-proxy', 'operating_mode': 0})['proxyids'][0]
    dev = api.call('topologydevice.create', [{'sysname': NAME + '.lab.example', 'device_class': 2, 'mgmt_ip': IP}])['deviceids'][0]
    taken_dev = api.call('topologydevice.create', [{'sysname': 'CH264E-other', 'device_class': 2}])['deviceids'][0]
    host(PREFIX + '-near', group_w, interfaces=interface(IP))
    host(PREFIX + '-far', group_x, interfaces=interface(IP), monitored_by=1, proxyid=proxy)
    taken = host(PREFIX + '-taken', group_w, interfaces=interface(IP))
    api.call('topologydevice.update', [{'deviceid': taken_dev, 'hostid': taken}])
    session = Session(os.environ['ZBX_UI_USER'], os.environ['ZBX_UI_PASSWORD'])

    print('=== one address in two networks, a host that has a Device ===')
    answer = offers(session, dev)
    check(names(answer) == [(PREFIX + '-far', 'address'), (PREFIX + '-near', 'address')], 'both hosts with the address are offered, not the one that has a Device', answer)

    print('=== the name: host name, visible name, inventory "Name" ===')
    host('ch264e-core', group_w)
    host(PREFIX + '-visible', group_w, name='CH264E-CORE (rack 2)')
    host(PREFIX + '-inv', group_w, inventory_mode=0, inventory={'name': 'ch264e-core.other.example'})
    host(PREFIX + '-not', group_w, name=PREFIX + ' ch264e-core-2')
    answer = offers(session, dev)
    got = names(answer)
    check(got[:2] == [(PREFIX + '-far', 'address'), (PREFIX + '-near', 'address')], 'the same address first', got)
    check(sorted(got[2:]) == [('CH264E-CORE (rack 2)', 'name'), ('ch264e-core', 'name'), (PREFIX + '-inv', 'name')], 'then the same name by its name key', got)
    check(len(got) == 5, 'at most 5', got)
    host(PREFIX + '-near2', group_w, interfaces=interface(IP))
    check(len(offers(session, dev)['existing']) == 5, 'at most 5 with six hosts', offers(session, dev))

    print('=== a user that can\'t read a host, a Device that it can\'t see ===')
    role = '2'
    ug = api.call('usergroup.create', {'name': PREFIX + '-ug', 'hostgroup_rights': [{'id': group_w, 'permission': 3}]})['usrgrpids'][0]
    password = secrets.token_urlsafe(18) + 'aA1!'
    uid = api.call('user.create', {'username': PREFIX + '-a', 'passwd': password, 'roleid': role, 'usrgrps': [{'usrgrpid': ug}]})['userids'][0]
    token = api.call('token.generate', [api.call('token.create', {'name': PREFIX + '-t', 'userid': uid})['tokenids'][0]])[0]['token']
    ok, made = api.try_call('topologydevice.create', [{'sysname': NAME, 'device_class': 2, 'mgmt_ip': IP}], token=token)
    check(ok, 'the Admin makes a Device of its own', made)
    admin = Session(PREFIX + '-a', password)
    got = names(admin_post(admin, 'topology.hostform', {'id': made['deviceids'][0]}))
    check((PREFIX + '-far', 'address') not in got and (PREFIX + '-near', 'address') in got, 'the host that the Admin can\'t read is not offered', got)
    hidden = admin_post(admin, 'topology.hostform', {'id': dev})
    missing = admin_post(admin, 'topology.hostform', {'id': '999999999999'})
    check(hidden == missing == {'name': '', 'existing': []}, 'a Device that the Admin can\'t see: the answer of one that does not exist', [hidden, missing])

    print('=== the inventory of a host ===')
    values = {'location': HTML, 'site_rack': 'R1 U12', 'model': 'J9775A', 'serialno_a': 'SN-264'}
    ids = {'off': host(PREFIX + '-inv-off', group_w, inventory_mode=-1), 'manual': host(PREFIX + '-inv-manual', group_w, inventory_mode=0, inventory=values),
           'auto': host(PREFIX + '-inv-auto', group_w, inventory_mode=1, inventory={'location': 'Auto room'})}
    check(session.json('topology.host.inventory', id=ids['off']) == {'inventory': {}}, 'inventory off: nothing', session.json('topology.host.inventory', id=ids['off']))
    check(session.json('topology.host.inventory', id=ids['manual']) == {'inventory': values}, 'manual inventory: the four fields', session.json('topology.host.inventory', id=ids['manual']))
    check(session.json('topology.host.inventory', id=ids['auto']) == {'inventory': {'location': 'Auto room'}}, 'automatic inventory: only the filled field', session.json('topology.host.inventory', id=ids['auto']))
    chrome, ws, js = P.open_page(P.login(), 'ch264e', 9701)
    try:
        shown = js("(() => { const d = document.createElement('div'); d.innerHTML = view.buildInventoryFragment(%s); return {img: d.querySelectorAll('img').length, text: d.textContent, labels: Array.from(d.querySelectorAll('label')).map(l => l.textContent)}; })()" % json.dumps(values))
        check(shown['img'] == 0 and HTML in shown['text'], 'a value with HTML is shown as text', shown)
        check(shown['labels'] == ['Location', 'Rack', 'Model', 'Serial number'], 'the labels of the inventory', shown)
        # a Host of the graph with an inventory: the panel shows it when it opens
        node = js("(() => { const n = view.drawn_nodes.find(n => n.type === 'host' && n.hostid); return n ? {id: String(n.id), hostid: String(n.hostid)} : null; })()")
        check(node is not None, 'the graph has a host', node)
        before = api.call('host.get', {'output': ['inventory_mode'], 'selectInventory': ['location'], 'hostids': [node['hostid']]})[0]
        api.call('host.update', {'hostid': node['hostid'], 'inventory_mode': 0, 'inventory': {'location': HTML}})
        try:
            js("(async () => { await view.selectNode(view.nodes.get(%s)); return 1; })()" % json.dumps(node['id']))
            P.idle(js)
            panel = js("(() => { const b = Array.from(document.querySelectorAll('#topology-details .topology-inventory')); return {text: b.length ? b.map(e => e.textContent).join(' ') : null, img: document.querySelectorAll('#topology-details img').length, xss: !!window.__xss}; })()")
            check(panel['text'] is not None and HTML in panel['text'] and not panel['img'] and not panel['xss'], 'the panel of the host shows the location as text', panel)
        finally:
            api.call('host.update', {'hostid': node['hostid'], 'inventory': {'location': (before['inventory'] or {}).get('location', '')}})
            api.call('host.update', {'hostid': node['hostid'], 'inventory_mode': int(before['inventory_mode'])})
    finally:
        chrome.close()
finally:
    cleanup()

print('%d check(s) FAILED' % failed if failed else 'All checks passed.')
sys.exit(1 if failed else 0)
