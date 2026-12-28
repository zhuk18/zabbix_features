#!/usr/bin/env python3
"""Task 245 part 1: `topologyneighbor.get` with groupids, outcomes, deviceids and portids (API 0.57 §5.8), the rights in the query, and countOutput.

Uses two lab switches that have rows (SW12 and SW13). Makes a host group with SW13, a user group that reads only that group, a user and a token; removes them at the end.
The last part (tasks 248 and 261) logs into the frontend as a Super admin and as that user and reads the list page: the columns, the neighbor, the filter.
Writes no topology data, except that it puts an address into one row for the search check and puts the row back. Needs ZBX_TOKEN (Super admin) in the environment, and php.

    python test_observation_rows_api.py
"""
import http.cookiejar
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from labsim import zbx  # noqa: E402

URL = 'http://localhost/zabbix/ui/api_jsonrpc.php'
PAGE = 'http://localhost/zabbix/ui/'
NAME = 'topo-t-245'
failures = []


def sql(query):
    out = subprocess.check_output(['mysql', '-uzabbix', 'zabbix', '-N', '-e', query]).decode()
    return [line.split('\t') for line in out.splitlines()]


def check(condition, text, detail=''):
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else '  ' + str(detail)))
    if not condition:
        failures.append(text)


def rows(api, **params):
    return api.call('topologyneighbor.get', dict({'output': ['topo_lld_rowid', 'hostid']}, **params))


def ids(answer):
    return sorted(int(r['topo_lld_rowid']) for r in answer)


def truth(where):
    return sorted(int(r[0]) for r in sql('SELECT r.topo_lld_rowid FROM topo_lld_row r JOIN items i ON i.itemid=r.itemid '
                                          'LEFT JOIN topo_link_state o ON o.row_id=r.topo_lld_rowid WHERE r.section=2 AND (' + where + ')'))


def login(username, password):
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    opener.open(PAGE + 'index.php', urllib.parse.urlencode({'name': username, 'password': password, 'enter': 'Sign in'}).encode()).read()
    return opener


def listed(browser, **filters):
    """The ids of the rows of the list Neighbors with this filter, as the page of the user shows them."""
    query = [('action', 'topologyneighbor.list'), ('filter_set', 1)] + [('filter_' + name, value) for name, value in filters.items()]
    html = browser.open(PAGE + 'zabbix.php?' + urllib.parse.urlencode(query)).read().decode()
    assert 'name="filter_neighbor"' in html, 'not the list page'
    return sorted(int(rowid) for rowid in re.findall(r'name="rowids\[(\d+)\]"', html))


def page(browser, **query):
    """The list page of the user: its HTML and, by row id, the cells of the row."""
    query = [('action', 'topologyneighbor.list')] + [(name.replace('__', '[]'), value) for name, value in query.items()]
    html = browser.open(PAGE + 'zabbix.php?' + urllib.parse.urlencode(query)).read().decode()
    assert 'name="filter_neighbor"' in html, 'not the list page'
    table = {}
    for tr in re.findall(r'<tr[^>]*>(.*?)</tr>', html, re.S):
        rowid = re.search(r'name="rowids\[(\d+)\]"', tr)
        if rowid:
            table[int(rowid.group(1))] = re.findall(r'<td[^>]*>(.*?)</td>', tr, re.S)
    return html, table


def check_columns(admin, user, hostid):
    """Task 261 items 6 and 7 (D233, D234): the columns, the sort with one host, and the neighbor of a host that the user can't read."""
    print('=== task 261: the columns and the neighbor ===')
    titles = lambda html: [re.sub(r'<[^>]+>', '', th).strip() for th in re.findall(r'<th[^>]*>(.*?)</th>', re.search(r'<thead>(.*?)</thead>', html, re.S).group(1), re.S)][1:]
    every = ['Host', 'Neighbor', 'Neighbor port', 'Local port', 'Protocol', 'Discovery rule', 'Last seen', 'State', 'Info']
    html, table = page(admin, filter_set=1, sort='host', sortorder='ASC')
    check(titles(html) == every, 'the columns without a host filter', titles(html))
    # "host" is now the kept sort
    html, table = page(admin, filter_set=1, filter_hostids__=hostid)
    check(titles(html) == every[1:], 'no column Host with exactly one host', titles(html))
    names = [re.sub(r'<[^>]+>', '', cells[1]) for cells in table.values()]
    natural = lambda text: [int(part) if part.isdigit() else part for part in re.split(r'(\d+)', text.lower())]
    check(len(names) > 1 and names == sorted(names, key=natural), 'with one host and a kept sort by Host: sorted by Neighbor', names)
    html, table = page(admin, sort='neighbor', sortorder='DESC')
    names = [re.sub(r'<[^>]+>', '', cells[1]) for cells in table.values()]
    check(names == sorted(names, key=natural, reverse=True), 'sort by Neighbor, descending', names)
    page(admin, sortorder='ASC')

    rowid, other = sql('SELECT w.topo_lld_rowid,h.host_ref FROM topo_link_state o JOIN topo_lld_row w ON w.topo_lld_rowid=o.row_id JOIN items i ON i.itemid=w.itemid '
                       'JOIN topo_nodes d ON d.id=o.device_id JOIN topo_nodes h ON h.id=d.represented_by_node_id '
                       'WHERE i.hostid=%s AND h.host_ref IS NOT NULL AND h.host_ref<>%s ORDER BY w.topo_lld_rowid LIMIT 1' % (hostid, hostid))[0]
    rowid = int(rowid)
    html, table = page(admin, filter_set=1, filter_hostids__=hostid)
    cell = table[rowid][1]
    check('data-menu-popup' in cell and '&quot;%s&quot;' % other in cell and 'filter_neighbor=' not in cell, 'a neighbor with a host: the host menu, no filter link', cell)
    html, table = page(user, filter_set=1, filter_hostids__=hostid)
    cell = table[rowid][1]
    check(cell != '' and '<' not in cell, 'a user who can\'t read that host: plain text', cell)
    check(not re.search(r'(?<![0-9])%s(?![0-9])' % other, html), 'and no id of that host in the page')

    old = sql('SELECT HEX(row_json) FROM topo_lld_row WHERE topo_lld_rowid=%s' % rowid)[0][0]
    try:
        sql("""UPDATE topo_lld_row SET row_json=JSON_SET(row_json,'$.rem_port','<b>p&1</b>') WHERE topo_lld_rowid=%s""" % rowid)
        html, table = page(admin, filter_set=1, filter_hostids__=hostid)
        check(table[rowid][2] == '&lt;b&gt;p&amp;1&lt;/b&gt;', 'Neighbor port is rem_port, escaped', table[rowid][2])
        sql("""UPDATE topo_lld_row SET row_json=JSON_SET(JSON_REMOVE(row_json,'$.rem_port'),'$.rem_port_desc','desc 7') WHERE topo_lld_rowid=%s""" % rowid)
        html, table = page(admin, filter_set=1, filter_hostids__=hostid)
        check(table[rowid][2] == 'desc 7', 'without rem_port: rem_port_desc', table[rowid][2])
    finally:
        sql("UPDATE topo_lld_row SET row_json=UNHEX('%s') WHERE topo_lld_rowid=%s" % (old, rowid))
    page(admin, filter_rst=1)


def check_filter(api, made, username, password):
    """Task 248 part 1 (D204): "Neighbor" finds by the Device too, "Local port" by the exact name; through the page, as a Super admin and as the user who reads one host."""
    admin_password = 'Aa1!' + os.urandom(12).hex()
    admin_role = sql("SELECT roleid FROM role WHERE type=3 ORDER BY roleid LIMIT 1")[0][0]
    made['admin'] = api.call('user.create', {'username': NAME + '-admin', 'passwd': admin_password, 'roleid': admin_role, 'rows_per_page': 5000,
                                              'usrgrps': [{'usrgrpid': made['usrgrp']}]})['userids'][0]
    admin, user = login(NAME + '-admin', admin_password), login(username, password)
    devices = dict((d['deviceid'], d) for d in api.call('topologydevice.get', {'output': ['deviceid', 'name', 'chassis_id']}))
    check_columns(admin, user, made['hostid'])

    print('=== task 248 part 1: the filter of the page ===')
    # a Device that LLDP and CDP report, where the CDP row has a MAC and no name
    pairs = sql("SELECT o.device_id,c.topo_lld_rowid,l.topo_lld_rowid,c.name,c.raw_key,c.row_json FROM topo_link_state o JOIN topo_lld_row c ON c.topo_lld_rowid=o.row_id "
                "JOIN topo_link_state o2 ON o2.device_id=o.device_id JOIN topo_lld_row l ON l.topo_lld_rowid=o2.row_id AND l.itemid<>c.itemid "
                "WHERE INSTR(c.row_json,CONCAT('source',CHAR(34),':',CHAR(34),'cdp'))>0 AND INSTR(l.row_json,CONCAT('source',CHAR(34),':',CHAR(34),'lldp'))>0")
    pairs = [p for p in pairs if p[0] in devices and ':' not in devices[p[0]]['name']
             and not any(devices[p[0]]['name'].lower() in text.lower() for text in p[3:])]
    if pairs:
        device, cdp, lldp = pairs[0][:3]
        got = listed(admin, neighbor=devices[device]['name'])
        check(int(cdp) in got and int(lldp) in got, 'the name "%s" finds the LLDP row and the CDP row with only a MAC' % devices[device]['name'], (cdp, lldp, got))
    else:
        check(False, 'no Device with an LLDP row and a CDP row without a name was found')

    # one of several Devices with one name, by its hardware ID
    by_name = {}
    for d in devices.values():
        if d['chassis_id']:
            by_name.setdefault(d['name'], []).append(d)
    name, same = max(by_name.items(), key=lambda item: len(item[1]))
    of = lambda d: truth('o.device_id=%s' % d['deviceid'])
    one = next(d for d in same if of(d))
    got = listed(admin, neighbor=one['chassis_id'])
    others = set(row for d in same if d is not one for row in of(d))
    check(len(same) > 1 and set(of(one)) <= set(got) and not others & set(got), 'the hardware ID of one of the %d Devices "%s" finds only its rows' % (len(same), name), got)
    check(set(listed(admin, neighbor=name)) >= set(row for d in same for row in of(d)), 'the name finds the rows of all of them')

    port = "JSON_UNQUOTE(JSON_EXTRACT(p.attrs,'$.name'))"
    of_port = lambda where: sorted(int(r[0]) for r in sql('SELECT o.row_id FROM topo_link_state o JOIN topo_nodes p ON p.id=o.local_port_id WHERE ' + where))
    got = listed(admin, port='3')
    check(got and got == of_port("%s='3'" % port) and not set(got) & set(of_port("%s='13'" % port)) and of_port("%s='13'" % port),
          '"3" in Local port finds the port "3" and not "13" (%d)' % len(got), got)

    # a Device that the user can't see (no evidence of a readable host)
    seen = set(d['deviceid'] for d in zbx.Api(URL, made['session']).call('topologydevice.get', {'output': ['deviceid']}))
    hidden = [d for d in devices.values() if d['deviceid'] not in seen and of(d) and d['name'] and len(by_name.get(d['name'], [])) == 1]
    if hidden:
        check(listed(user, neighbor=hidden[0]['name']) == [] and listed(admin, neighbor=hidden[0]['name']) != [],
              'a user who does not see the Device finds no row by its name')
    else:
        check(False, 'no Device that the user can\'t see was found for the check')


def main():
    api = zbx.Api(URL)
    hosts = dict((name, hostid) for hostid, name in sql(
        "SELECT hostid,host FROM hosts WHERE host LIKE 'SW12-%' OR host LIKE 'SW13-%'"))
    a, b = [hosts[name] for name in sorted(hosts)]
    both = 'i.hostid IN (%s,%s)' % (a, b)
    made = {}
    try:
        made['group'] = api.call('hostgroup.create', {'name': NAME})['groupids'][0]
        api.call('hostgroup.massadd', {'groups': [{'groupid': made['group']}], 'hosts': [{'hostid': b}]})
        made['usrgrp'] = api.call('usergroup.create', {'name': NAME, 'hostgroup_rights': [{'id': made['group'], 'permission': 2}]})['usrgrpids'][0]
        role = sql("SELECT roleid FROM role WHERE type=1 ORDER BY roleid LIMIT 1")[0][0]
        password = 'Aa1!' + os.urandom(12).hex()
        made['user'] = api.call('user.create', {'username': NAME, 'passwd': password, 'roleid': role, 'rows_per_page': 5000,
                                                 'usrgrps': [{'usrgrpid': made['usrgrp']}]})['userids'][0]
        made['token'] = api.call('token.create', {'name': NAME, 'userid': made['user']})['tokenids'][0]
        made['session'] = api.call('token.generate', [made['token']])[0]['token']
        user = zbx.Api(URL, made['session'])

        print('=== the new parameters (Super admin) ===')
        check(ids(rows(api, groupids=[made['group']])) == truth('i.hostid=%s' % b), 'groupids: the rows of the hosts of the group')
        for outcome, name in [(0, 'applied'), (4, 'ambiguous')]:
            got = ids(rows(api, hostids=[a, b], outcomes=[outcome]))
            check(got == truth(both + " AND o.outcome='%s'" % name), 'outcomes [%d]: the rows with the result %s (%d)' % (outcome, name, len(got)))
        got = ids(rows(api, hostids=[a, b], outcomes=['none']))
        check(got == truth(both + ' AND r.section=2 AND o.row_id IS NULL'), 'outcomes ["none"]: the Neighbor rows without a result (%d)' % len(got))
        got = ids(rows(api, hostids=[a, b], outcomes=[0, 'none']))
        check(got == truth(both + " AND (o.outcome='applied' OR o.row_id IS NULL AND r.section=2)"), 'outcomes [0, "none"]: either')

        device, port, rowid = sql('SELECT o.device_id,o.local_port_id,o.row_id FROM topo_link_state o JOIN topo_lld_row w ON w.topo_lld_rowid=o.row_id JOIN items i ON i.itemid=w.itemid '
                                  'WHERE i.hostid=%s AND o.device_id IS NOT NULL AND o.local_port_id IS NOT NULL LIMIT 1' % b)[0]
        got = ids(rows(api, deviceids=[device]))
        check(int(rowid) in got and got == truth('o.device_id=%s' % device), 'deviceids: the rows whose result is the Device (%d)' % len(got))
        got = ids(rows(api, portids=[port]))
        check(int(rowid) in got and got == truth('o.local_port_id=%s' % port), 'portids: the rows of the local port (%d)' % len(got))

        print('=== countOutput, sort and limit ===')
        for params in [{'hostids': [a, b]}, {'hostids': [a, b], 'outcomes': [0]}, {'deviceids': [device]}, {'groupids': [made['group']]}]:
            count = int(rows(api, countOutput=True, **params))
            check(count == len(rows(api, **params)), 'countOutput = the number of rows (%d) for %s' % (count, ', '.join(sorted(params))))
        full = api.call('topologyneighbor.get', {'hostids': [a, b], 'output': ['topo_lld_rowid', 'name', 'last_seen'], 'sortfield': ['name']})
        cut = api.call('topologyneighbor.get', {'hostids': [a, b], 'output': ['topo_lld_rowid'], 'sortfield': ['name'], 'limit': 5})
        check(ids(cut) == ids(full[:5]), 'limit: the first rows of the sorted list')
        seen = api.call('topologyneighbor.get', {'hostids': [a], 'output': ['last_seen'], 'sortfield': ['last_seen'], 'sortorder': 'DESC'})
        values = [int(r['last_seen']) for r in seen]
        check(values == sorted(values, reverse=True), 'sortfield last_seen DESC')

        print('=== a user who reads one of the two hosts ===')
        got = rows(user, hostids=[a, b])
        check(ids(got) == truth('i.hostid=%s' % b), 'only the rows of the readable host (%d)' % len(got))
        check(int(rows(user, hostids=[a, b], countOutput=True)) == len(got), 'the count equals the number of rows')
        check(rows(user, hostids=[a]) == [] and rows(user, hostids=[a], countOutput=True) == '0', 'the other host gives nothing')
        hidden = sql('SELECT d.id FROM topo_nodes d JOIN topo_nodes h ON h.id=d.represented_by_node_id WHERE d.type="device" AND h.host_ref NOT IN (%s) '
                     'AND d.id NOT IN (SELECT o.device_id FROM topo_link_state o JOIN topo_lld_row w ON w.topo_lld_rowid=o.row_id JOIN items i ON i.itemid=w.itemid WHERE i.hostid=%s AND o.device_id IS NOT NULL) '
                     'AND EXISTS (SELECT 1 FROM topo_link_state x WHERE x.device_id=d.id) LIMIT 1' % (b, b))
        if hidden:
            check(rows(user, deviceids=[hidden[0][0]]) == [] and rows(user, deviceids=[hidden[0][0]], countOutput=True) == '0',
                  'deviceids: a Device that the user can\'t see gives nothing, no error')
        else:
            check(False, 'no Device that the user can\'t see was found for the check')
        check(len(rows(user, portids=[port])) > 0, 'portids of the readable host')

        print('=== task 246 part 0: the names that the user may see ===')
        userid = made['user']
        ugsetid = sql('SELECT ugsetid FROM user_ugset WHERE userid=%s' % userid)[0][0]
        here = os.path.dirname(os.path.abspath(__file__))
        check(subprocess.call(['php', os.path.join(here, 'php', 'observation_visibility_check.php'), userid, ugsetid, b]) == 0, 'CTopologyNeighborText for this user')

        print('=== task 246 part 0: the search looks in the name, the key and the address ===')
        def found(text):
            return api.call('topologyneighbor.get', {'hostids': [a, b], 'search': text, 'output': ['topo_lld_rowid', 'name', 'raw_key']})
        for text in ['mac', 'chassis', 'lldp', 'rem_port']:
            got = found(text)
            check(all(text in (r['name'] + ' ' + r['raw_key']).lower() for r in got), '"%s": no row without it in the name or the key (%d)' % (text, len(got)))
        rowid, name, key = sql("SELECT r.topo_lld_rowid,r.name,r.raw_key FROM topo_lld_row r JOIN items i ON i.itemid=r.itemid WHERE r.section=2 AND i.hostid=%s "
                               "AND r.raw_key LIKE '%%macAddress%%' LIMIT 1" % b)[0]
        for what, text in [('the neighbor name', name.split(' sees ')[-1].split(' ')[0]), ('a MAC', key.split('/')[2]), ('a key with "/"', key)]:
            check(rowid in [r['topo_lld_rowid'] for r in found(text)], '%s finds its row (%s)' % (what, text))
        old = sql('SELECT HEX(row_json) FROM topo_lld_row WHERE topo_lld_rowid=%s' % rowid)[0][0]
        try:
            sql("""UPDATE topo_lld_row SET row_json=CONCAT('{"rem_mgmt_ip":"10.77.1.2",',SUBSTRING(row_json,2)) WHERE topo_lld_rowid=%s""" % rowid)
            check([r['topo_lld_rowid'] for r in found('10.77.')] == [rowid], 'the start of an address finds its row')
            check(found('77.1.2') == [], 'the middle of an address does not')
        finally:
            sql("UPDATE topo_lld_row SET row_json=UNHEX('%s') WHERE topo_lld_rowid=%s" % (old, rowid))
        made['hostid'] = b
        check_filter(api, made, NAME, password)
    finally:
        for method, key in [('token.delete', 'token'), ('user.delete', 'admin'), ('user.delete', 'user'), ('usergroup.delete', 'usrgrp'), ('hostgroup.delete', 'group')]:
            if key in made:
                api.call(method, [made[key]])

    print('All checks passed.' if not failures else '%d checks FAILED' % len(failures))
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
