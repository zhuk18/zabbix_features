#!/usr/bin/env python3
"""Task 214 parts 4, 5, 7: who sees the observations (topologydiscoveredlink, the page Topology observations of a host, the count in the host navigation) and the audit of disable / enable.
Against the live lab (R1 is up with a run done: the rows and the results of SW18 and SW12 are there). Needs ZBX_TOKEN (Super admin) and the MySQL login of the lab (`mysql -uzabbix zabbix`,
read of topo_observations, one update of a result that is put back).

Makes three users with random passwords (kept in memory only, never printed or written) and a host group OBSACC-G that holds SW18 only; removes all of it at the end:
  obsacc-super  Super admin              sees everything
  obsacc-admin  Admin,  read on OBSACC-G first, then read-write
  obsacc-user   User,   read on OBSACC-G
Checks:
  4  topologydiscoveredlink.get: the rows of SW18 for the readers of SW18 (any type), none of SW12; Device and link ids of a result only where the topology shows the object (empty otherwise);
     update (disable / enable): Admin with write access only (read only Admin and User are refused, SW12 is refused)
  5  the two changes are two audit records of the resource Topology observation with the old and the new `disabled`; the Audit log page with the filter shows them
  7  zabbix.php?action=topologydiscoveredlink.list for SW18 and SW12 as each user: the HTTP status and the number of rows in the page; the number in the host navigation (hosts page of the host)
Usage: ZBX_TOKEN=... test_observation_access.py       Exit code 1 when a check fails.
"""
import http.cookiejar, json, os, re, secrets, subprocess, sys, urllib.parse, urllib.request

BASE = os.environ.get('ZBX_BASE', 'http://localhost/zabbix/ui/')
URL = BASE + 'api_jsonrpc.php'
TOKEN = os.environ.get('ZBX_TOKEN')
if not TOKEN:
    sys.exit('ZBX_TOKEN is not set')
failed = []


def check(ok, text):
    print('  %s: %s' % ('ok' if ok else 'FAIL', text))
    if not ok:
        failed.append(text)


def call(auth, method, params):
    req = urllib.request.Request(URL, json.dumps({'jsonrpc': '2.0', 'method': method, 'params': params, 'id': 1}).encode(),
                                 {'Content-Type': 'application/json-rpc', 'Authorization': 'Bearer ' + auth})
    return json.load(urllib.request.urlopen(req, timeout=120))


def api(method, params):
    """As Super admin (the token); an error is an exception."""
    answer = call(TOKEN, method, params)
    if 'error' in answer:
        raise RuntimeError('%s: %s' % (method, answer['error']))
    return answer['result']


def sql(query):
    return subprocess.run(['mysql', '-uzabbix', 'zabbix', '-N', '-B', '-e', query], capture_output=True, text=True, check=True).stdout.strip()


class Page:
    """A browser session of one test user: login with the password of the user, GET of the pages."""

    def __init__(self, name, password):
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        data = urllib.parse.urlencode({'name': name, 'password': password, 'enter': 'Sign in'}).encode()
        self.opener.open(BASE + 'index.php', data, timeout=60).read()

    def get(self, path):
        try:
            r = self.opener.open(BASE + path, timeout=120)
            return r.status, r.read().decode('utf-8', 'replace')
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode('utf-8', 'replace')


def host(name):
    return api('host.get', {'filter': {'host': [name]}, 'output': ['hostid', 'host'], 'selectHostGroups': ['groupid']})[0]


created = {'users': [], 'usrgrps': [], 'groups': [], 'roles': []}
sw18 = host('SW18-09-ACC-2530-48G')
sw12 = host('SW12-10-CORE-6000-48G')
sw18_groups = [{'groupid': g['groupid']} for g in sw18['hostgroups']]
saved_result = None
pw = {}

try:
    for old in api('user.get', {'filter': {'username': ['obsacc-super', 'obsacc-admin', 'obsacc-user']}, 'output': ['userid']}):
        api('user.delete', [old['userid']])
    for old in api('usergroup.get', {'filter': {'name': ['OBSACC-UG']}, 'output': ['usrgrpid']}):
        api('usergroup.delete', [old['usrgrpid']])
    for old in api('hostgroup.get', {'filter': {'name': ['OBSACC-G']}, 'output': ['groupid']}):
        api('hostgroup.delete', [old['groupid']])

    group = api('hostgroup.create', {'name': 'OBSACC-G'})['groupids'][0]
    created['groups'].append(group)
    api('host.update', {'hostid': sw18['hostid'], 'groups': sw18_groups + [{'groupid': group}]})
    ug = api('usergroup.create', {'name': 'OBSACC-UG', 'hostgroup_rights': [{'id': group, 'permission': 2}]})['usrgrpids'][0]
    created['usrgrps'].append(ug)

    # a User of the lab gets the API methods of its role only; the role of the test user is of the type User and calls any method (the rights of the data are the subject of the test)
    for old in api('role.get', {'filter': {'name': ['obsacc-user-role']}, 'output': ['roleid']}):
        api('role.delete', [old['roleid']])
    user_role = api('role.create', {'name': 'obsacc-user-role', 'type': 1, 'rules': {'api.access': 1, 'api.mode': 0, 'api': []}})['roleids'][0]
    created['roles'].append(user_role)
    users = {}
    for name, role in (('obsacc-super', '3'), ('obsacc-admin', '2'), ('obsacc-user', user_role)):
        pw[name] = secrets.token_urlsafe(24) + 'aA1!'
        uid = api('user.create', {'username': name, 'passwd': pw[name], 'roleid': role, 'usrgrps': [{'usrgrpid': ug}]})['userids'][0]
        created['users'].append(uid)
        users[name] = {'userid': uid, 'auth': None}
    # the sessions (the password goes only to the login of the API)
    for name in users:
        answer = json.load(urllib.request.urlopen(urllib.request.Request(URL, json.dumps({'jsonrpc': '2.0', 'method': 'user.login', 'params': {'username': name, 'password': pw[name]}, 'id': 1}).encode(),
                                                                         {'Content-Type': 'application/json-rpc'}), timeout=60))
        users[name]['auth'] = answer['result']

    def rows_of(who, hostid, **extra):
        answer = call(users[who]['auth'], 'topologydiscoveredlink.get', dict({'hostids': [hostid], 'selectResult': 'extend'}, **extra))
        return answer.get('result'), answer.get('error')

    print('=== part 4: topologydiscoveredlink.get ===')
    s18 = api('topologydiscoveredlink.get', {'hostids': [sw18['hostid']], 'selectResult': 'extend'})
    s12 = api('topologydiscoveredlink.get', {'hostids': [sw12['hostid']], 'selectResult': 'extend'})
    check(len(s18) > 0 and len(s12) > 0, 'Super admin reads the rows of SW18 (%d) and SW12 (%d)' % (len(s18), len(s12)))
    with_dev = [r for r in s18 if r['result'] and r['result'].get('device_id') not in ('', '0', None)]
    check(len(with_dev) > 0, 'Super admin gets the Device id in the results of SW18 (%d results with a Device)' % len(with_dev))

    for who in ('obsacc-admin', 'obsacc-user'):
        got, err = rows_of(who, sw18['hostid'])
        check(err is None and sorted(r['topo_lld_rowid'] for r in got) == sorted(r['topo_lld_rowid'] for r in s18), '%s: all %d rows of SW18 (the host is readable) %s' % (who, len(s18), err or ''))
        got = got or []
        got12, err12 = rows_of(who, sw12['hostid'])
        check(err12 is None and got12 == [], '%s: no row of SW12 (the host is not readable)' % who)
        cnt = call(users[who]['auth'], 'topologydiscoveredlink.get', {'hostids': [sw18['hostid']], 'countOutput': True}).get('result')
        check(cnt == str(len(s18)), '%s: countOutput of SW18 = %s' % (who, cnt))
        # the Device ids that the user gets are the Devices that the user sees (topologydevice.get of the same user)
        devs = call(users[who]['auth'], 'topologydevice.get', {'output': ['deviceid']})
        seen = {d['deviceid'] for d in devs.get('result') or []}
        shown = {r['result']['device_id'] for r in got if r['result'] and r['result'].get('device_id') not in ('', '0', None)}
        check(shown <= seen, '%s: every Device id of a result is a Device of topologydevice.get of that user (%d shown, %d seen)' % (who, len(shown), len(seen)))
        links = call(users[who]['auth'], 'topologylink.get', {'output': ['linkid']})
        seenl = {l['linkid'] for l in links.get('result') or []}
        shownl = {r['result']['edge_id'] for r in got if r['result'] and r['result'].get('edge_id') not in ('', '0', None)}
        check(shownl <= seenl, '%s: every link id of a result is a link of topologylink.get of that user (%d shown, %d seen)' % (who, len(shownl), len(seenl)))

    # a result that names a Device that the readers of SW18 do not see: the id is empty for them, the Super admin gets it
    # the Device of a result is a Device of its reporter (the evidence of the Device is the observation itself), so a result never names a Device that its reader does not see; the link of a result
    # is visible only when both ends are and a readable reporter confirmed it: a result that names a link of other Devices gets an empty edge_id for the reader, the Super admin gets it
    seen_links = {l['linkid'] for l in call(users['obsacc-admin']['auth'], 'topologylink.get', {'output': ['linkid']}).get('result') or []}
    all_links = [l['linkid'] for l in api('topologylink.get', {'output': ['linkid']})]
    foreign = [l for l in all_links if l not in seen_links]
    check(bool(foreign), 'the topology has links that obsacc-admin does not see (%d of %d)' % (len(foreign), len(all_links)))
    victim = s18[0]
    old_edge = sql('SELECT COALESCE(edge_id, 0) FROM topo_observations WHERE row_id=%s' % victim['topo_lld_rowid'])
    saved_result = (victim['topo_lld_rowid'], old_edge)
    sql('UPDATE topo_observations SET edge_id=%s WHERE row_id=%s' % (foreign[0], victim['topo_lld_rowid']))
    sup = api('topologydiscoveredlink.get', {'topo_lld_rowids': [victim['topo_lld_rowid']], 'selectResult': 'extend'})[0]['result']
    got, err = rows_of('obsacc-admin', sw18['hostid'], topo_lld_rowids=[victim['topo_lld_rowid']])
    check(sup.get('edge_id') == foreign[0], 'Super admin gets the link id %s of the changed result' % foreign[0])
    check(err is None and got[0]['result'].get('edge_id') == '', 'obsacc-admin does not see link %s: the id is empty (%r)' % (foreign[0], got[0]['result'].get('edge_id') if got else err))
    sql('UPDATE topo_observations SET edge_id=%s WHERE row_id=%s' % ('NULL' if old_edge in ('0', 'NULL', '') else old_edge, saved_result[0]))
    saved_result = None

    print('=== part 4: update (disable, enable) ===')
    target = next(r for r in s18 if r['status'] == '0')
    rid = target['topo_lld_rowid']
    answer = call(users['obsacc-admin']['auth'], 'topologydiscoveredlink.update', [{'topo_lld_rowid': rid, 'disabled': 1}])
    check('error' in answer, 'Admin with read access only is refused (%s)' % (answer.get('error') or {}).get('data'))
    answer = call(users['obsacc-user']['auth'], 'topologydiscoveredlink.update', [{'topo_lld_rowid': rid, 'disabled': 1}])
    check('error' in answer, 'a User is refused (%s)' % (answer.get('error') or {}).get('data'))
    api('usergroup.update', {'usrgrpid': ug, 'hostgroup_rights': [{'id': group, 'permission': 3}]})
    # the rights are read at the next request of the user
    row12 = s12[0]['topo_lld_rowid']
    answer = call(users['obsacc-admin']['auth'], 'topologydiscoveredlink.update', [{'topo_lld_rowid': row12, 'disabled': 1}])
    check('error' in answer, 'Admin with write access to SW18 is refused for a row of SW12 (%s)' % (answer.get('error') or {}).get('data'))
    check(sql('SELECT disabled FROM topo_lld_row WHERE topo_lld_rowid=%s' % row12) == '0', 'the row of SW12 is not changed')
    audit_before = int(sql('SELECT COUNT(*) FROM auditlog WHERE resourcetype=64'))
    t_changes = int(sql('SELECT UNIX_TIMESTAMP()'))
    answer = call(users['obsacc-admin']['auth'], 'topologydiscoveredlink.update', [{'topo_lld_rowid': rid, 'disabled': 1}])
    check('result' in answer and sql('SELECT disabled FROM topo_lld_row WHERE topo_lld_rowid=%s' % rid) == '1', 'Admin with write access disables a row of SW18 (%s)' % (answer.get('error') or 'ok'))
    answer = call(users['obsacc-admin']['auth'], 'topologydiscoveredlink.update', [{'topo_lld_rowid': rid, 'disabled': 0}])
    check('result' in answer and sql('SELECT disabled FROM topo_lld_row WHERE topo_lld_rowid=%s' % rid) == '0', 'and enables it again (%s)' % (answer.get('error') or 'ok'))
    answer = call(users['obsacc-admin']['auth'], 'topologydiscoveredlink.update', [{'topo_lld_rowid': rid, 'disabled': 0}])
    check(int(sql('SELECT COUNT(*) FROM auditlog WHERE resourcetype=64')) == audit_before + 2, 'an update that changes nothing writes no audit record')

    print('=== part 5: the audit ===')
    records = api('auditlog.get', {'output': 'extend', 'filter': {'resourcetype': 64, 'resourceid': rid}, 'time_from': t_changes - 1, 'sortfield': 'clock', 'sortorder': 'ASC'})
    check(len(records) == 2, 'two audit records of the resource Topology observation for the row %s (%d)' % (rid, len(records)))
    details = [json.loads(r['details']) for r in records]
    expected_name = target['name']
    ok_details = len(records) == 2 and all(r['action'] == '1' and r['resourcename'] == expected_name and r['resourceid'] == rid for r in records) \
        and details[0].get('topologydiscoveredlink.disabled') == ['update', '1', '0'] and details[1].get('topologydiscoveredlink.disabled') == ['update', '0', '1']
    check(ok_details, 'action update, the name of the row (%s), the id, and the new and the old value of disabled (the form of the audit log: [update, new, old]): %s' % (expected_name, details))
    check(all(r['username'] == 'obsacc-admin' for r in records), 'the user of the records is the user that changed the rows')

    print('=== part 7: the page of the host and the count in the navigation ===')
    pages = {name: Page(name, pw[name]) for name in users}
    for who, page in pages.items():
        for label, h in (('SW18', sw18), ('SW12', sw12)):
            status, html = page.get('zabbix.php?action=topologydiscoveredlink.list&hostid=%s' % h['hostid'])
            n = len(set(re.findall(r'name="rowids\[(\d+)\]"', html)))
            msg = re.search(r'(?i)(no permissions[^<\"]{0,80}|you do not have[^<\"]{0,80}|access denied[^<\"]{0,80})', html)
            print('  %s opens the page of %s: HTTP %s, %d rows in the page%s' % (who, label, status, n, ', message: "%s"' % msg.group(1) if msg else ''))
            if who == 'obsacc-super':
                check(status == 200 and n > 0, '%s: the page of %s lists rows' % (who, label))
            elif label == 'SW18':
                check(status == 200 and n > 0 and 'No permissions' not in html, '%s: the page of SW18 lists rows' % who)
            else:
                check(n == 0 and bool(msg or status in (403, 404)), '%s: the page of SW12 is refused (no rows, a message of the page)' % who)
    # the count in the host navigation: the page of a host where the navigation is drawn (the items of the host)
    for who, page in pages.items():
        status, html = page.get('zabbix.php?action=item.list&context=host&filter_hostids%5B%5D=' + sw18['hostid'] + '&filter_set=1')
        if who == 'obsacc-user':
            # the navigation of a host is drawn on the configuration pages, which a User (role without Data collection) does not open: the page is the "no permissions" page
            check(len(html) < 5000 and 'Topology observations' not in html, '%s: the configuration pages with the host navigation are not open to a User (HTTP %s, %d bytes); the page of the observations is (above)' % (who, status, len(html)))
            continue
        m = re.search(r'Topology observations</a>(?:&nbsp;)?<sup[^>]*>(\d+)</sup>', html)
        print('  %s: the host navigation of SW18 shows %s' % (who, m.group(1) if m else 'no Topology observations tab'))
        check(bool(m) and m.group(1) == str(len(s18)), '%s: the tab of SW18 shows the count of the API (%d)' % (who, len(s18)))
        status, html = page.get('zabbix.php?action=item.list&context=host&filter_hostids%5B%5D=' + sw12['hostid'] + '&filter_set=1')
        m = re.search(r'Topology observations</a>(?:&nbsp;)?<sup[^>]*>(\d+)</sup>', html)
        if who == 'obsacc-super':
            check(bool(m) and m.group(1) == str(len(s12)), '%s: the tab of SW12 shows %d' % (who, len(s12)))
        else:
            check(not m and 'Topology observations' not in html, '%s: no Topology observations tab on the page of SW12 (not readable: HTTP %s, %d bytes)' % (who, status, len(html)))

    print('=== part 5: Reports > Audit log with the filter ===')
    page = pages['obsacc-super']
    status, html = page.get('zabbix.php?action=auditlog.list&filter_set=1&filter_resourcetype=64&filter_resourceid=%s&filter_rst=1' % rid)
    check(status == 200 and html.count('Topology observation') >= 2 and expected_name in html, 'the Audit log page with the filter (resource Topology observation, id %s): HTTP %s, %d records, the name of the row is there' % (rid, status, html.count('Topology observation') - 1))
finally:
    if saved_result:
        sql('UPDATE topo_observations SET edge_id=%s WHERE row_id=%s' % ('NULL' if saved_result[1] in ('0', 'NULL', '') else saved_result[1], saved_result[0]))
    for uid in created['users']:
        api('user.delete', [uid])
    for ugid in created['usrgrps']:
        api('usergroup.delete', [ugid])
    for rid_ in created['roles']:
        api('role.delete', [rid_])
    try:
        api('host.update', {'hostid': sw18['hostid'], 'groups': sw18_groups})
    except RuntimeError as e:
        print('  (host group of SW18 not restored: %s)' % e)
    for gid in created['groups']:
        api('hostgroup.delete', [gid])

if failed:
    print('\n%d FAILED' % len(failed))
    sys.exit(1)
print('\nAll access and audit checks passed.')
