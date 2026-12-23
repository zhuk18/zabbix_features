#!/usr/bin/env python3
"""Task 245 part 1: `topologyobservationrow.get` with groupids, outcomes, deviceids and portids (API 0.57 §5.8), the rights in the query, and countOutput.

Uses two lab switches that have rows (SW12 and SW13). Makes a host group with SW13, a user group that reads only that group, a user and a token; removes them at the end.
Writes no topology data, except that it puts an address into one row for the search check and puts the row back. Needs ZBX_TOKEN (Super admin) in the environment, and php.

    python test_observation_rows_api.py
"""
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from labsim import zbx  # noqa: E402

URL = 'http://localhost/zabbix/ui/api_jsonrpc.php'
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
    return api.call('topologyobservationrow.get', dict({'output': ['topo_lld_rowid', 'hostid']}, **params))


def ids(answer):
    return sorted(int(r['topo_lld_rowid']) for r in answer)


def truth(where):
    return sorted(int(r[0]) for r in sql('SELECT r.topo_lld_rowid FROM topo_lld_row r JOIN items i ON i.itemid=r.itemid '
                                          'LEFT JOIN topo_observations o ON o.row_id=r.topo_lld_rowid WHERE ' + where))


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
        made['user'] = api.call('user.create', {'username': NAME, 'passwd': 'Aa1!' + os.urandom(12).hex(), 'roleid': role,
                                                 'usrgrps': [{'usrgrpid': made['usrgrp']}]})['userids'][0]
        made['token'] = api.call('token.create', {'name': NAME, 'userid': made['user']})['tokenids'][0]
        user = zbx.Api(URL, api.call('token.generate', [made['token']])[0]['token'])

        print('=== the new parameters (Super admin) ===')
        check(ids(rows(api, groupids=[made['group']])) == truth('i.hostid=%s' % b), 'groupids: the rows of the hosts of the group')
        for outcome, name in [(0, 'applied'), (4, 'ambiguous')]:
            got = ids(rows(api, hostids=[a, b], outcomes=[outcome]))
            check(got == truth(both + " AND o.outcome='%s'" % name), 'outcomes [%d]: the rows with the result %s (%d)' % (outcome, name, len(got)))
        got = ids(rows(api, hostids=[a, b], outcomes=['none']))
        check(got == truth(both + ' AND r.section=2 AND o.id IS NULL'), 'outcomes ["none"]: the Neighbor rows without a result (%d)' % len(got))
        got = ids(rows(api, hostids=[a, b], outcomes=[0, 'none']))
        check(got == truth(both + " AND (o.outcome='applied' OR o.id IS NULL AND r.section=2)"), 'outcomes [0, "none"]: either')

        device, port, rowid = sql('SELECT o.device_id,o.local_port_id,o.row_id FROM topo_observations o JOIN items i ON i.itemid=o.itemid '
                                  'WHERE i.hostid=%s AND o.device_id IS NOT NULL AND o.local_port_id IS NOT NULL LIMIT 1' % b)[0]
        got = ids(rows(api, deviceids=[device]))
        check(int(rowid) in got and got == truth('o.device_id=%s' % device), 'deviceids: the rows whose result is the Device (%d)' % len(got))
        got = ids(rows(api, portids=[port]))
        check(int(rowid) in got and got == truth('o.local_port_id=%s' % port), 'portids: the rows of the local port (%d)' % len(got))

        print('=== countOutput, sort and limit ===')
        for params in [{'hostids': [a, b]}, {'hostids': [a, b], 'outcomes': [0]}, {'deviceids': [device]}, {'groupids': [made['group']], 'sections': [2]}]:
            count = int(rows(api, countOutput=True, **params))
            check(count == len(rows(api, **params)), 'countOutput = the number of rows (%d) for %s' % (count, ', '.join(sorted(params))))
        full = api.call('topologyobservationrow.get', {'hostids': [a, b], 'output': ['topo_lld_rowid', 'name', 'last_seen'], 'sortfield': ['name']})
        cut = api.call('topologyobservationrow.get', {'hostids': [a, b], 'output': ['topo_lld_rowid'], 'sortfield': ['name'], 'limit': 5})
        check(ids(cut) == ids(full[:5]), 'limit: the first rows of the sorted list')
        seen = api.call('topologyobservationrow.get', {'hostids': [a], 'output': ['last_seen'], 'sortfield': ['last_seen'], 'sortorder': 'DESC'})
        values = [int(r['last_seen']) for r in seen]
        check(values == sorted(values, reverse=True), 'sortfield last_seen DESC')

        print('=== a user who reads one of the two hosts ===')
        got = rows(user, hostids=[a, b])
        check(ids(got) == truth('i.hostid=%s' % b), 'only the rows of the readable host (%d)' % len(got))
        check(int(rows(user, hostids=[a, b], countOutput=True)) == len(got), 'the count equals the number of rows')
        check(rows(user, hostids=[a]) == [] and rows(user, hostids=[a], countOutput=True) == '0', 'the other host gives nothing')
        hidden = sql('SELECT d.id FROM topo_nodes d JOIN topo_nodes h ON h.id=d.represented_by_node_id WHERE d.type="device" AND h.host_ref NOT IN (%s) '
                     'AND d.id NOT IN (SELECT o.device_id FROM topo_observations o JOIN items i ON i.itemid=o.itemid WHERE i.hostid=%s AND o.device_id IS NOT NULL) '
                     'AND EXISTS (SELECT 1 FROM topo_observations x WHERE x.device_id=d.id) LIMIT 1' % (b, b))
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
        check(subprocess.call(['php', os.path.join(here, 'php', 'observation_visibility_check.php'), userid, ugsetid, b]) == 0, 'CTopologyObservationText for this user')

        print('=== task 246 part 0: the search looks in the name, the key and the address ===')
        def found(text):
            return api.call('topologyobservationrow.get', {'hostids': [a, b], 'sections': [2], 'search': text, 'output': ['topo_lld_rowid', 'name', 'raw_key']})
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
    finally:
        for method, key in [('token.delete', 'token'), ('user.delete', 'user'), ('usergroup.delete', 'usrgrp'), ('hostgroup.delete', 'group')]:
            if key in made:
                api.call(method, [made[key]])

    print('All checks passed.' if not failures else '%d checks FAILED' % len(failures))
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
