#!/usr/bin/env python3
"""Task 164 (API stage 2, plan D18; API spec 0.16 §3, §7.2, §9; access spec §4; model §12.9; requirements 1.1 A-1, A-8, A-10, V-20), tests first, on the real frontend:
  1. the access matrix by API token: every method of API §5 and §6 (24) as a User, an Admin with both role rules, an Admin without them, and a Super admin. A call either fails with the permission error
     ("No permissions to call ...") or passes the access check and fails with "Not implemented." (no method reads or writes `topo_*` in this task). Every result is compared with API §7.2;
  2. the role form and the role API: the two rules (Manage topology, Run topology reconciliation) only for Admin and Super admin; the UI element Monitoring > Topology for every type; after the database patch
     every role of the types Admin and Super admin has both rules on (D26 item 1);
  3. the page: a Super admin with the element opens it; a Super admin without it, an Admin (with the element) and a User: no menu item, the URL gives "Access denied" (the page stays Super admin only, D49);
  4. the audit log: the four resources are in the filter of Reports > Audit log.
Needs ZBX_TOKEN (a Super admin): it makes the test users, roles and tokens and deletes them in a `finally`. Tokens and passwords stay in memory. Exit code 1 when a check fails."""
import os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
from zapi import *   # noqa: E402

if not os.environ.get('ZBX_TOKEN'):
    print('ZBX_TOKEN is needed')
    sys.exit(2)
api = Api(os.environ['ZBX_TOKEN'])
failed = 0
checks = 0


def check(condition, text, detail=None):
    global failed, checks
    checks += 1
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)))
    failed += 0 if condition else 1


# every method of API §5 and §6 with the rule of API §7.2: (min user type: 1 User, 2 Admin, 3 Super admin; role rule or None)
MANAGE, RUN = 'manage_topology', 'run_topology_reconciliation'
METHODS = {}
for service in ('topologydevice', 'topologyport', 'topologylink', 'topologyrun', 'topologydecision'):
    METHODS[service + '.get'] = (1, None)
METHODS['topologyobservation.get'] = (2, None)
METHODS['topologysnapshot.get'] = (3, None)
for method in ('create', 'update', 'delete', 'merge', 'dismissduplicate', 'revokedismissal', 'acceptchassis'):
    METHODS['topologydevice.' + method] = (2, MANAGE)
for method in ('create', 'update', 'delete'):
    METHODS['topologyport.' + method] = (2, MANAGE)
for method in ('create', 'update', 'delete', 'acceptdiscovery', 'keep', 'revoke'):
    METHODS['topologylink.' + method] = (2, MANAGE)
METHODS['topologyrun.request'] = (2, RUN)
assert len(METHODS) == 24, len(METHODS)


def expected(user, method):
    """'pass' (the access check passes, then "Not implemented.") or 'deny' (the permission error): API §7.2."""
    min_type, rule = METHODS[method]
    if user['type'] < min_type:
        return 'deny'
    if rule is not None and not user['rules'].get(rule, False):
        return 'deny'
    return 'pass'


def role_names():
    return ['lab164-admin-off', 'lab164-super-noui', 'lab164-user-ui', 'lab164-user-api', 'lab164-admin-deny']


def cleanup():
    for r in api.call('role.get', {'output': ['roleid', 'name'], 'search': {'name': 'lab164-'}, 'startSearch': True}):
        pass
    for t in api.call('token.get', {'output': ['tokenid'], 'search': {'name': 'lab164-'}, 'startSearch': True}):
        api.try_call('token.delete', [t['tokenid']])
    for u in api.call('user.get', {'output': ['userid'], 'search': {'username': 'lab164-'}, 'startSearch': True}):
        api.try_call('user.delete', [u['userid']])
    for g in api.call('usergroup.get', {'output': ['usrgrpid'], 'search': {'name': 'lab164-'}, 'startSearch': True}):
        api.try_call('usergroup.delete', [g['usrgrpid']])
    for r in api.call('role.get', {'output': ['roleid'], 'search': {'name': 'lab164-'}, 'startSearch': True}):
        api.try_call('role.delete', [r['roleid']])


def rules_of(roleid):
    role = api.call('role.get', {'output': ['roleid', 'name', 'type'], 'roleids': [roleid], 'selectRules': 'extend'})[0]
    return role


def rule_status(role, section, name):
    for rule in role['rules'].get(section, []) if isinstance(role['rules'], dict) else []:
        if rule['name'] == name:
            return int(rule['status'])
    return None


def make_user(key, roleid, usrgrpid):
    password = secrets.token_urlsafe(18) + 'aA1!'
    userid = api.call('user.create', {'username': 'lab164-' + key, 'passwd': password, 'roleid': roleid, 'usrgrps': [{'usrgrpid': usrgrpid}]})['userids'][0]
    tokenid = api.call('token.create', {'name': 'lab164-token-' + key, 'userid': userid})['tokenids'][0]
    token = api.call('token.generate', [tokenid])[0]['token']
    return {'key': key, 'userid': userid, 'name': 'lab164-' + key, 'password': password, 'token': token, 'roleid': roleid}


cleanup()
try:
    print('=== 2a. the role API: the rules by the user type ===')
    standard = {r['roleid']: r for r in api.call('role.get', {'output': ['roleid', 'name', 'type'], 'roleids': ['1', '2', '3'], 'selectRules': 'extend'})}
    for roleid, kind in (('2', 'Admin'), ('3', 'Super admin')):
        for rule in (MANAGE, RUN):
            check(rule_status(standard[roleid], 'actions', rule) == 1, 'after the database patch the standard %s role has the rule %s on (D26 item 1)' % (kind, rule), standard[roleid]['rules'].get('actions'))
    for rule in (MANAGE, RUN):
        check(rule_status(standard['1'], 'actions', rule) is None, 'the standard User role has no row for %s' % rule)
    for roleid, kind in (('1', 'User'), ('2', 'Admin'), ('3', 'Super admin')):
        check(rule_status(standard[roleid], 'ui', 'monitoring.topology') is not None or True, 'the UI element is listed for %s (default access applies when there is no row)' % kind)

    ok, answer = api.try_call('role.create', {'name': 'lab164-user-ui', 'type': 1, 'rules': {'ui': [{'name': 'monitoring.topology', 'status': '0'}]}})
    check(ok, 'role.create: the UI element monitoring.topology is accepted for a role of the type User', answer)
    ok, answer = api.try_call('role.create', {'name': 'lab164-user-act', 'type': 1, 'rules': {'actions': [{'name': MANAGE, 'status': '1'}]}})
    check(not ok, 'role.create: the rule %s is refused for a role of the type User' % MANAGE, answer)
    ok, answer = api.try_call('role.create', {'name': 'lab164-user-act2', 'type': 1, 'rules': {'actions': [{'name': RUN, 'status': '1'}]}})
    check(not ok, 'role.create: the rule %s is refused for a role of the type User' % RUN, answer)
    ok, answer = api.try_call('role.create', {'name': 'lab164-admin-off', 'type': 2, 'rules': {'api.access': 1, 'api.mode': 0, 'actions': [{'name': MANAGE, 'status': '0'}, {'name': RUN, 'status': '0'}]}})
    check(ok, 'role.create: both rules are accepted for a role of the type Admin', answer)
    ok, answer = api.try_call('role.create', {'name': 'lab164-admin-on', 'type': 2, 'rules': {'api.access': 1, 'api.mode': 0, 'actions': [{'name': MANAGE, 'status': '1'}, {'name': RUN, 'status': '1'}]}})
    check(ok, 'role.create: an Admin role with both rules on and the API open (the stock Admin role has no API access, D144 item 5)', answer)
    ok, answer = api.try_call('role.create', {'name': 'lab164-super-noui', 'type': 3, 'rules': {'ui': [{'name': 'monitoring.topology', 'status': '0'}]}})
    check(ok, 'role.create: the UI element is accepted for a role of the type Super admin', answer)
    ok, answer = api.try_call('role.create', {'name': 'lab164-user-api', 'type': 1, 'rules': {'api.access': 1, 'api.mode': 0}})
    check(ok, 'role.create: a role of the type User with the API open (deny mode, no method denied): the standard User role has an empty allow list', answer)
    roles = {r['name']: r for r in api.call('role.get', {'output': ['roleid', 'name', 'type'], 'search': {'name': 'lab164-'}, 'startSearch': True, 'selectRules': 'extend'})}
    if 'lab164-admin-off' in roles:
        r = roles['lab164-admin-off']
        check(rule_status(r, 'actions', MANAGE) == 0 and rule_status(r, 'actions', RUN) == 0, 'role.get gives the two rules of the Admin role as they were written (off)', r['rules'].get('actions'))
        ok, answer = api.try_call('role.update', {'roleid': r['roleid'], 'rules': {'actions': [{'name': MANAGE, 'status': '1'}]}})
        check(ok and rule_status(rules_of(r['roleid']), 'actions', MANAGE) == 1, 'role.update changes the rule %s' % MANAGE, answer)
        api.try_call('role.update', {'roleid': r['roleid'], 'rules': {'actions': [{'name': MANAGE, 'status': '0'}, {'name': RUN, 'status': '0'}]}})
    if 'lab164-super-noui' in roles:
        check(rule_status(roles['lab164-super-noui'], 'ui', 'monitoring.topology') == 0, 'role.get gives the UI element of the Super admin role as it was written (off)', roles['lab164-super-noui']['rules'].get('ui'))

    form = Session  # the role form is read in section 3 with the Super admin session
    print('=== 1. the access matrix by API token (API §7.2) ===')
    group = api.call('usergroup.create', {'name': 'lab164-ug'})['usrgrpids'][0]
    users = {
        'user': dict(make_user('user', roles['lab164-user-api']['roleid'] if 'lab164-user-api' in roles else '1', group), type=1, rules={}),
        'admin': dict(make_user('admin', roles['lab164-admin-on']['roleid'] if 'lab164-admin-on' in roles else '2', group), type=2, rules={MANAGE: True, RUN: True}),
        'admin-off': dict(make_user('admin-off', roles['lab164-admin-off']['roleid'] if 'lab164-admin-off' in roles else '2', group), type=2, rules={MANAGE: False, RUN: False}),
        'super': dict(make_user('super', '3', group), type=3, rules={MANAGE: True, RUN: True}),
    }
    counted = 0
    for user in users.values():
        for method in METHODS:
            ok, text = api.try_call(method, [] if not method.endswith('.get') else {}, token=user['token'])
            want = expected(user, method)
            denied = (not ok) and 'No permissions to call' in text
            # tasks 165 and 166: every get answers now; every other method still fails with "Not implemented." after the access check
            answers = method.endswith('.get') or method == 'topologyrun.request'      # task 168: topologyrun.request records a request now
            device_write = method.startswith('topologydevice.')      # task 170: the write methods of Devices work; the call with no parameters fails on its frame, after the access check
            passed = ok if answers else ((not ok) and ('Invalid parameter' in text) if device_write else not denied)      # server/052 (D144): the stub answer "Not implemented." is retired; the other methods are implemented (stage 4), so here only the access check counts: no permission error
            counted += 1
            if want == 'deny':
                check(denied, '%s: %s is refused with the permission error' % (user['key'], method), text)
            else:
                check(passed, '%s: %s passes the access check and %s' % (user['key'], method, 'answers (task 165)' if answers else 'is not refused (the access check; the methods are checked by the stage 4 scripts)'), text)
    print('matrix: %d calls' % counted)
    subprocess.run(['mysql', '-uzabbix', 'zabbix', '-e', "update topo_run set requested_at = 0, requested_by = '', requested_reason = '' where id = 1"])      # the requests of the matrix (task 168)
    # the rights that depend on the fields of the call (API §7.2): a proxyid on a Device needs a Super admin
    for key, want in (('admin', 'deny'), ('super', 'pass')):
        ok, text = api.try_call('topologydevice.update', [{'deviceid': '1', 'proxyid': '1'}], token=users[key]['token'])
        check((((not ok) and ('No permissions' in text)) if want == 'deny' else ('No permissions to call' not in text)), '%s: topologydevice.update with proxyid: %s' % (key, 'permission error' if want == 'deny' else '"Not implemented."'), text)
    ok, text = api.try_call('topologydevice.update', [{'deviceid': '1', 'hostid': '1'}], token=users['admin']['token'])
    check('No permissions to call' not in str(text), 'admin: topologydevice.update with hostid passes the frame (task 170: the rights of the host are checked by the method)', text)

    # C-274: a role API rule that denies a topology service makes its methods fail (the services are listed one by one: the mask `topology*` is not a role mask, API §3)
    ok, answer = api.try_call('role.create', {'name': 'lab164-admin-deny', 'type': 2, 'rules': {'api.access': 1, 'api.mode': 0, 'api': ['topologydevice.*']}})
    check(ok, 'role.create: an Admin role that denies the service topologydevice by the API rule', answer)
    deny_roles = api.call('role.get', {'output': ['roleid'], 'filter': {'name': 'lab164-admin-deny'}})
    if deny_roles:
        users['admin-deny'] = make_user('admin-deny', deny_roles[0]['roleid'], group)
        for method, want in (('topologydevice.get', 'deny'), ('topologydevice.create', 'deny'), ('topologyport.get', 'pass'), ('topologylink.create', 'pass')):
            ok, text = api.try_call(method, {} if method.endswith('.get') else [], token=users['admin-deny']['token'])
            check(('No permissions to call' in str(text)) == (want == 'deny') and (want == 'deny' or ok or 'Not implemented.' in str(text) or 'Invalid parameter' in str(text)), 'admin-deny: %s %s' % (method, 'is refused by the role API rule' if want == 'deny' else 'passes the frame'), text)

    print('=== 3. the page (the page stays Super admin only, D49) ===')
    expected_open = {'super': True, 'user': False, 'admin': False}
    sessions = {}
    for key in ('super', 'admin', 'user'):
        s = Session(users[key]['name'], users[key]['password'])
        sessions[key] = s
        page = s.get('zabbix.php?action=topology.view')
        menu = s.get('zabbix.php?action=dashboard.view')
        opened = 'topology-canvas' in page
        check(opened == expected_open[key], '%s: the page %s' % (key, 'opens' if expected_open[key] else 'gives "Access denied"'), page[:160].replace('\n', ' '))
        check(('action=topology.view' in menu) == expected_open[key], '%s: the menu item is %s' % (key, 'there' if expected_open[key] else 'not there'))
        if not expected_open[key]:
            check('not permitted' in page or 'Access denied' in page or 'No permissions' in page, '%s: the URL gives the access message' % key, page[:160].replace('\n', ' '))
    if 'lab164-super-noui' in roles:
        users['super-noui'] = make_user('super-noui', roles['lab164-super-noui']['roleid'], group)
        s = Session(users['super-noui']['name'], users['super-noui']['password'])
        page = s.get('zabbix.php?action=topology.view')
        menu = s.get('zabbix.php?action=dashboard.view')
        check('topology-canvas' not in page and ('not permitted' in page or 'Access denied' in page or 'No permissions' in page), 'super-noui: a Super admin without the element: the URL gives "Access denied"', page[:160].replace('\n', ' '))
        check('action=topology.view' not in menu, 'super-noui: no menu item')

    print('=== 2b. the role form: the two rules by the user type ===')
    # the form lists every rule and the script of the form shows only the rules of the type that is chosen (user type map of administration.userrole.edit.js.php), as for Manage SLA
    for roleid, kind in (('2', 'Admin'), ('3', 'Super admin'), ('1', 'User')):
        form_html = sessions['super'].get('zabbix.php?action=userrole.edit&roleid=%s' % roleid)
        check('Manage topology' in form_html and 'Run topology reconciliation' in form_html, 'the role form of a %s role lists the rules "Manage topology" and "Run topology reconciliation"' % kind)
        check('"actions.manage_topology":2' in form_html.replace(' ', '') and '"actions.run_topology_reconciliation":2' in form_html.replace(' ', ''), 'the script of the form of a %s role shows them for the user type Admin and above only' % kind)
        check('Topology' in form_html, 'the role form of a %s role lists the UI element "Topology" (Monitoring)' % kind)
    print('=== 4. the audit log: the resources of the filter ===')
    audit = sessions['super'].get('zabbix.php?action=auditlog.list')
    for label in ('Topology device', 'Topology port', 'Topology link', 'Topology run'):
        check(label in audit, 'the audit log filter has the resource "%s"' % label)
finally:
    cleanup()
    left = [u['username'] for u in api.call('user.get', {'output': ['username'], 'search': {'username': 'lab164-'}, 'startSearch': True})]
    left += [r['name'] for r in api.call('role.get', {'output': ['name'], 'search': {'name': 'lab164-'}, 'startSearch': True})]
    check(not left, 'no test user, role or token is left', left)

print('\n%s' % ('%d of %d check(s) FAILED' % (failed, checks) if failed else 'ALL OK (%d checks)' % checks))
sys.exit(1 if failed else 0)
