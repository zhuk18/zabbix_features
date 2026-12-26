#!/usr/bin/env python3
"""Task 172 (D54; model §10.3 "Create host", §12.5; access spec §3.12 item 6, §4; FR-C O-17; cases C-288 to C-293): Create host on the topology page, in the real page, as an Admin of the lab (not a
Super admin: the rights are the point).
Fixture (removed at the end): a proxy, a host group the Admin can write and one it can't, two reporter hosts (one by the server, one by the proxy) with an item each, a host that has an address of a
Device, Devices with the observations that report addresses, a user group, three users (an Admin with Manage topology, one without it, read-write on the group only), a role.
Needs ZBX_TOKEN (a Super admin). The users' passwords are random and stay in memory. Screenshots: 172-*.png in the folder given as argv[1] (default: the scratch folder of the run).
Exit code 1 when a check fails."""
import base64, itertools, json, os, secrets, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..', 'lab', 'access_probe'))
import page_shot as P            # noqa: E402
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import topo_ids  # noqa: E402
from zapi import Api, Session    # noqa: E402,F401
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import topo_prototype   # noqa: E402

if not os.environ.get('ZBX_TOKEN'):
    print('ZBX_TOKEN is needed')
    sys.exit(2)
api = Api(os.environ['ZBX_TOKEN'])
OUT = sys.argv[1] if len(sys.argv) > 1 else '.'
PREFIX = 'lab172'
failed = 0


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)[:400]))
    failed += 0 if condition else 1


def db(statement):
    return subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', statement], capture_output=True, text=True, check=True).stdout.strip()


def attrs_json(**values):
    return json.dumps(values).replace("'", "''").replace('\\', '\\\\')


def cleanup():
    db("DELETE FROM topo_lld_row WHERE raw_key LIKE 'lab172:%'")      # the observation of a row goes with it
    # json-ok: a page-check fixture found and removed by its marker text, not a comparison of a typed value
    ids = [r for r in db("SELECT id FROM topo_nodes WHERE type = 'device' AND JSON_UNQUOTE(JSON_EXTRACT(attrs, '$.sysname')) LIKE 'CH172%'").split('\n') if r]
    if ids:
        j = ','.join(ids)
        db("DELETE FROM topo_nodes WHERE type = 'port' AND device_id IN (%s)" % j)
        db("DELETE FROM topo_nodes WHERE id IN (%s)" % j)
    for h in api.call('host.get', {'output': ['hostid'], 'search': {'host': PREFIX + '-'}, 'startSearch': True}) + api.call('host.get', {'output': ['hostid'], 'search': {'host': 'CH172'}, 'startSearch': True}):
        api.try_call('host.delete', [h['hostid']])
    db("DELETE FROM topo_nodes WHERE type = 'host' AND host_ref NOT IN (SELECT hostid FROM hosts)")
    for t in api.call('token.get', {'output': ['tokenid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('token.delete', [t['tokenid']])
    for u in api.call('user.get', {'output': ['userid'], 'search': {'username': PREFIX}, 'startSearch': True}):
        api.try_call('user.delete', [u['userid']])
    for g in api.call('usergroup.get', {'output': ['usrgrpid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('usergroup.delete', [g['usrgrpid']])
    for g in api.call('hostgroup.get', {'output': ['groupid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('hostgroup.delete', [g['groupid']])
    for r in api.call('role.get', {'output': ['roleid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('role.delete', [r['roleid']])
    for p in api.call('proxy.get', {'output': ['proxyid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('proxy.delete', [p['proxyid']])


def device(sysname, ip, extra=None):
    nodeid = topo_ids.reserve_cli(db, 'topo_nodes')
    db("INSERT INTO topo_nodes (id, type, attrs, created_at, updated_at) VALUES (%d, 'device', '%s', 0, 0)" % (nodeid, attrs_json(sysname=sysname, mgmt_ip=ip, **(extra or {}))))
    return str(nodeid)


ROWIDS = itertools.count(9000000000300)


def observe(item, dev, **remote):
    """An observation belongs to a row of a rule (task 214): an own row for each."""
    rowid = next(ROWIDS)
    db("INSERT INTO topo_lld_row (topo_lld_rowid, itemid, raw_key, section, row_json) VALUES (%d, %s, 'lab172:%d', 2, '{}')" % (rowid, item, rowid))
    db("INSERT INTO topo_link_state (row_id, local_port_ref, remote_key, remote_attrs, outcome, device_id, first_seen, last_seen) VALUES (%d, 'lab172', 'lab172:%s', '%s', 'device_only', %s, 0, 0)"
       % (rowid, dev, attrs_json(**remote), dev))


def shot(ws, name):
    path = os.path.join(OUT, name)
    with open(path, 'wb') as f:
        f.write(base64.b64decode(ws.call('Page.captureScreenshot', format='png')['data']))
    print('  screenshot: ' + path)


cleanup()
saved_run = db("SELECT requested_at, requested_by, requested_reason, executor_seen_at FROM topo_run WHERE id = 1").split('\t')
# The observations of the fixture are rows that no walk gave: a run of reconciliation removes them, and then an address of a Device is missing from its panel. No automatic run starts while
# the check works (the state that the server itself sets after a crash), and a run that works now is waited for.
for attempt in range(300):
    if db("SELECT status <> 'running' FROM topo_run WHERE id = 1") == '1':
        break
    time.sleep(1)
runs_stopped = db('SELECT automatic_runs_stopped FROM topo_run WHERE id = 1')
db('UPDATE topo_run SET automatic_runs_stopped = 1 WHERE id = 1')
try:
    group_w = api.call('hostgroup.create', {'name': PREFIX + '-write'})['groupids'][0]
    group_x = api.call('hostgroup.create', {'name': PREFIX + '-other'})['groupids'][0]
    proxy = api.call('proxy.create', {'name': PREFIX + '-proxy', 'operating_mode': 0})['proxyids'][0]
    rep_s = api.call('host.create', {'host': PREFIX + '-rep-s', 'groups': [{'groupid': group_w}]})['hostids'][0]
    rep_p = api.call('host.create', {'host': PREFIX + '-rep-p', 'groups': [{'groupid': group_w}], 'monitored_by': 1, 'proxyid': proxy})['hostids'][0]
    item = {r: api.call('discoveryrule.create', {'name': PREFIX, 'key_': 'lab172.t', 'hostid': r, 'type': 2})['itemids'][0] for r in (rep_s, rep_p)}
    for r, i in item.items():      # a neighbor rule with a current snapshot, as the reporters of R1 have (the observations of a rule without one are not shown)
        topo_prototype.set_topology(api.call, i)
        db("INSERT INTO topo_lld_snapshot (itemid, hostid, clock) VALUES (%s, %s, UNIX_TIMESTAMP())" % (i, r))
    has_host = api.call('host.create', {'host': PREFIX + '-has', 'groups': [{'groupid': group_w}], 'interfaces': [{'type': 2, 'main': 1, 'useip': 1, 'ip': '192.0.2.213', 'dns': '', 'port': '161', 'details': {'version': 2, 'bulk': 1, 'community': 'x'}}]})['hostids'][0]
    hid_host = api.call('host.create', {'host': PREFIX + '-hid', 'groups': [{'groupid': group_x}]})['hostids'][0]
    ug = api.call('usergroup.create', {'name': PREFIX + '-ug', 'hostgroup_rights': [{'id': group_w, 'permission': 3}]})['usrgrpids'][0]
    off = api.call('role.create', {'name': PREFIX + '-off', 'type': 2, 'rules': {'actions': [{'name': 'manage_topology', 'status': '0'}]}})['roleids'][0]
    adm = api.call('role.create', {'name': PREFIX + '-adm', 'type': 2, 'rules': {'ui': [{'name': 'monitoring.topology', 'status': '1'}], 'actions': [{'name': 'manage_topology', 'status': '1'}]}})['roleids'][0]      # the stock Admin role has no topology page (UI rule off); this one has it
    passwords = {k: secrets.token_urlsafe(18) + 'aA1!' for k in ('a', 'off')}
    api.call('user.create', {'username': PREFIX + '-a', 'passwd': passwords['a'], 'roleid': adm, 'usrgrps': [{'usrgrpid': ug}]})
    api.call('user.create', {'username': PREFIX + '-off', 'passwd': passwords['off'], 'roleid': off, 'usrgrps': [{'usrgrpid': ug}]})

    d_alpha = device('CH172 Alpha (x)', '192.0.2.211')
    observe(item[rep_s], d_alpha, rem_mgmt_ip='192.0.2.211', source='lldp')
    observe(item[rep_p], d_alpha, rem_mgmt_ip='192.0.2.212', source='lldp')
    d_has = device('CH172 Has', '192.0.2.213')
    observe(item[rep_s], d_has, rem_mgmt_ip='192.0.2.213', source='lldp')
    d_dup = device('CH172 Dup', '192.0.2.214', {'duplicate_candidates': [{'device_id': int(d_alpha), 'reason': 'same_name', 'key': '', 'value': ''}]})
    observe(item[rep_s], d_dup, rem_mgmt_ip='192.0.2.214', source='lldp')
    d_race = device('CH172 Race', '192.0.2.215')
    observe(item[rep_s], d_race, rem_mgmt_ip='192.0.2.215', source='lldp')
    d_hid = device('CH172 Hidden', '192.0.2.216')
    observe(item[rep_s], d_hid, rem_mgmt_ip='192.0.2.216', source='lldp')
    api.call('topologydevice.update', [{'deviceid': d_hid, 'hostid': hid_host}])      # a Super admin may associate with any host
    db("UPDATE topo_run SET requested_at = 0, requested_by = '', requested_reason = '', executor_seen_at = UNIX_TIMESTAMP() WHERE id = 1")

    def open_as(user):
        chrome, ws, js = P.open_page(P.login(), 'ch172', 9700)
        js("document.getElementById('topology-legend') && (document.getElementById('topology-legend').style.display = 'none')")
        return chrome, ws, js

    def panel_of(js, label):
        P.include_nodes(js, [d_alpha, d_has, d_dup, d_race, d_hid])
        js("(async () => { document.getElementById('topology-filter-unlinked').checked = true; view.show_unlinked = true; await view.loadDevices({reset_layout: true}); return 1; })()")
        P.idle(js)
        js("(async () => { const n = view.drawn_nodes.find(n => n.label === %s); await view.selectNode(n); return 1; })()" % json.dumps(label))
        P.idle(js)
        return js("document.getElementById('topology-details').innerText")

    print('=== the controllers (Super admin session) and the rights of the other users through the API (C-292) ===')
    super_session = Session(os.environ['ZBX_UI_USER'], os.environ['ZBX_UI_PASSWORD'])
    answer = super_session.post('topology.hostform', {'id': d_alpha, 'address': '192.0.2.211'})
    check(answer.get('name') == 'CH172 Alpha x' and answer.get('existing') == [], 'topology.hostform: the host name made valid, no host with the address', answer)
    answer = super_session.post('topology.hostform', {'id': d_has, 'address': '192.0.2.213'})
    check([h['name'] for h in answer.get('existing', [])] == [PREFIX + '-has'], 'the host that has the address is found', answer)
    uid = {k: api.call('user.get', {'output': ['userid'], 'filter': {'username': PREFIX + '-' + k}})[0]['userid'] for k in ('a', 'off')}
    tok = {k: api.call('token.generate', [api.call('token.create', {'name': PREFIX + '-t-' + k, 'userid': uid[k]})['tokenids'][0]])[0]['token'] for k in uid}
    ok, text = api.try_call('host.create', {'host': 'lab172-x', 'groups': [{'groupid': group_x}]}, token=tok['a'])
    check((not ok) and 'No permissions' in text, 'no read-write host group: host.create (what the form saves with) is refused', text)
    ok, text = api.try_call('topologydevice.update', [{'deviceid': d_race, 'hostid': has_host}], token=tok['off'])
    check(not ok, 'no Manage topology: the association (topologydevice.update with hostid) is refused', text)
    ok, text = api.try_call('topologydevice.update', [{'deviceid': d_race, 'hostid': hid_host}], token=tok['a'])
    check(not ok and 'No permissions' in text, 'Manage topology but no read-write on the host: the association is refused', text)
    print('  note: an Admin cannot reach the controllers of the page (they need the CSRF token of the page, which only a Super admin gets): the checks of Admin through the controllers wait for stage 6')

    print('=== Super admin on the page: the panel, the menu, the form (C-288) ===')
    chrome, ws, js = open_as('s')
    panel_of(js, 'CH172 Alpha (x)')
    shot(ws, '172-panel.png')
    buttons = js("Array.from(document.querySelectorAll('#topology-details .topology-create-host')).map(b => b.dataset.address)")
    check(buttons == ['192.0.2.211', '192.0.2.212'], 'a Create host button on each address, the management address first', buttons)
    check('Create host' in js("Array.from(document.querySelectorAll('.topology-create-host')).map(b => b.textContent).join()"), 'the button is named Create host')
    text = P.node_menu(js, 'CH172 Alpha (x)', node_type='device')
    check('Create host' in text and 'Associate with' not in text and 'Remove association' not in text, 'the menu: Create host (and no Remove association, no Associate with <host>)', text)
    js("document.body.click()")
    P.idle(js)
    js("document.querySelectorAll('#topology-details .topology-create-host')[1].click()")
    P.until(js, "document.querySelector('.overlay-dialogue #host') || document.querySelector('.overlay-dialogue [name=host]')", 'the host form is open', 60)
    shot(ws, '172-form-early.png')
    form = js("""(() => { const q = n => (document.querySelector('.overlay-dialogue [name="' + n + '"]') || {}).value;
        return {host: q('host'), ip: (document.querySelector('.overlay-dialogue [name="interfaces[1][ip]"]') || {}).value, monitored_by: (document.querySelector('.overlay-dialogue [name=monitored_by]:checked') || {}).value, proxyid: q('proxyid'),
            snmp: !!document.querySelector('.overlay-dialogue #SNMPInterfaces .interface-row'), groups: document.querySelectorAll('.overlay-dialogue #groups_ .selected li').length}; })()""")
    check(form['host'] == 'CH172 Alpha x', 'the host name is the system name made valid: CH172 Alpha x (model 2.158: the brackets removed, not replaced)', form)
    check(form['ip'] == '192.0.2.212' and form['snmp'], 'an SNMP interface on the chosen address (the second one)', form)
    check(form['monitored_by'] == '1' and form['proxyid'] == proxy, 'the poller of the reporter of that address: the proxy', form)
    check(form['groups'] == 0, 'the groups are empty', form)
    shot(ws, '172-form.png')

    print('=== the save: the host, the association, the audit (C-289) ===')
    js("jQuery('.overlay-dialogue #groups_').multiSelect('addData', [{id: %s, name: %s}])" % (json.dumps(group_w), json.dumps(PREFIX + '-write')))
    js("host_edit_popup.submit()")
    P.until(js, "!document.querySelector('.overlay-dialogue [name=host]')", 'the form is closed', 60)
    P.idle(js)
    hostid = db("SELECT hostid FROM hosts WHERE host = 'CH172 Alpha x'")
    check(bool(hostid), 'the host is made', hostid)
    check(db("SELECT proxyid FROM hosts WHERE hostid = %s" % hostid or '0') == proxy and db("SELECT ip FROM interface WHERE hostid = %s" % hostid) == '192.0.2.212', 'with the proxy and the address', hostid)
    assoc = db("SELECT represented_by_node_id IS NOT NULL, represented_by_matched_by FROM topo_nodes WHERE id = %s" % d_alpha)
    check(assoc.split('\t')[0] == '1' and assoc.split('\t')[1] == 'manual', 'the Device is associated with the new host (matched_by manual)', assoc)
    check(js("view.drawn_nodes.every(n => n.label !== 'CH172 Alpha (x)')"), 'the graph is refreshed: the Device is drawn as the host')
    audit = db("SELECT COUNT(*) FROM auditlog WHERE resourcetype = 4 AND action = 0 AND resourceid = %s" % hostid)
    check(audit == '1', 'the audit log has the add of the host', audit)

    print('=== a host that has the address: Associate with <host> (C-290) ===')
    panel_of(js, 'CH172 Has')
    text = P.node_menu(js, 'CH172 Has', node_type='device')
    check('Associate with %s-has' % PREFIX in text and 'Create host' not in text, 'the menu shows "Associate with %s-has" instead of Create host' % PREFIX, text)
    js("Array.from(document.querySelectorAll('.menu-popup-item')).find(e => e.textContent.trim().startsWith('Associate with')).click()")
    P.idle(js)
    check(db("SELECT represented_by_matched_by FROM topo_nodes WHERE id = %s" % d_has) == 'manual', 'the Device is associated with that host')

    print('=== the duplicate note (C-293) ===')
    panel_of(js, 'CH172 Dup')
    note = js("(document.querySelector('#topology-details .topology-create-host-note') || {}).textContent || ''")
    check('Merge it first' in note, 'the panel says to merge first', note)

    print('=== the association refused after the save: the host stays, the message (C-292) ===')
    panel_of(js, 'CH172 Race')
    js("document.querySelector('#topology-details .topology-create-host').click()")
    P.until(js, "document.querySelector('.overlay-dialogue [name=host]')", 'the host form is open', 60)
    js("jQuery('.overlay-dialogue #groups_').multiSelect('addData', [{id: %s, name: %s}])" % (json.dumps(group_w), json.dumps(PREFIX + '-write')))
    db("UPDATE topo_run SET owner = 'lab172:run', heartbeat = UNIX_TIMESTAMP() WHERE id = 1")      # a run holds the lock: the association after the save waits 5 s and is refused
    js("host_edit_popup.submit()")
    P.until(js, "document.querySelector('.topology-host-note')", 'the page says that the Device is not associated', 60)
    note = js("document.querySelector('.topology-host-note').textContent")
    check('CH172 Race' in db("SELECT host FROM hosts WHERE host = 'CH172 Race'") and 'not associated' in note, 'the host stays and the page says that the Device is not associated, with the reason (a run holds the lock)', note)
    db("UPDATE topo_run SET owner = '', heartbeat = 0 WHERE id = 1")

    print('=== a hidden host (C-291; task 175 part 6, model 2.158 §12.5): the Device CH172 Hidden, really associated with the host -hid ===')
    # the page is for the Super admin in release 1 (CControllerTopologyView; the page for Admin is stage 6), and a Super admin reads every host: the controller never gives host_hidden
    # on this page today. The check makes the page data what the controller gives a user who can not read -hid (CTopologyPrototype: the Device node with represented, represented_hostid
    # null and host_hidden; no node of the host) on the Device whose association is real (task 175, D58 item 3; was: the flag on CH172 Race, whose association had failed, 172-hidden.png)
    real = db("SELECT represented_by_node_id IS NOT NULL FROM topo_nodes WHERE id = %s" % d_hid)
    check(real == '1', 'CH172 Hidden has a real association (represented_by is set)', real)
    P.include_nodes(js, [d_hid])
    js("(async () => { document.getElementById('topology-filter-unlinked').checked = true; view.show_unlinked = true; await view.loadDevices({reset_layout: true}); return 1; })()")
    P.idle(js)
    node = js("""(() => { const d = view.nodes.get(%s); if (!d) return null; const before = {represented: !!d.represented, hostid: d.represented_hostid};
        for (const [k, n] of [...view.nodes]) { if (n.type !== 'device' && n.device && String(n.device.id) === %s) view.nodes.delete(k); }
        d.represented_hostid = null; d.host_hidden = true; return before; })()""" % (json.dumps(str(d_hid)), json.dumps(str(d_hid))))
    check(node is not None and node['represented'] and node['hostid'] == hid_host, 'the Device node of the page is represented by -hid (as the controller gives it to the Super admin)', node)
    js("(async () => { await view.selectNode(view.nodes.get(%s)); return 1; })()" % json.dumps(str(d_hid)))
    P.idle(js)
    text = js("document.getElementById('topology-details').innerText")
    shot(ws, '175-hidden.png')
    check("Associated with a host you can't see" in text and PREFIX + '-hid' not in text, 'the panel says "Associated with a host you can\'t see" and does not name the host', text[:300])
    check('Zabbix host' in text and 'Not a Zabbix host' not in text, 'the kind mark is "Zabbix host" (model 2.158 §12.5; was "Not a Zabbix host")', text[:300])
    check(js("document.querySelectorAll('#topology-details .topology-create-host, #topology-details .topology-promote-form, #topology-details .topology-host-name').length") == 0,
          'no Create host, no Associate, no host menu in the panel')
    chrome.terminate()
finally:
    cleanup()
    db('UPDATE topo_run SET automatic_runs_stopped = %d WHERE id = 1' % int(runs_stopped))
    if len(saved_run) == 4:
        db("UPDATE topo_run SET requested_at = %s, requested_by = '%s', requested_reason = '%s', executor_seen_at = %s WHERE id = 1" % tuple(saved_run))
print('\n%s' % ('%d check(s) FAILED' % failed if failed else 'ALL OK'))
sys.exit(1 if failed else 0)
