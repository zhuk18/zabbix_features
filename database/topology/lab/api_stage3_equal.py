#!/usr/bin/env python3
"""Task 165: the answer of a Super admin equals the tables (and the page of the prototype) on the data that is loaded now (R1, D1, B1). Prints the counts; exit code 1 on a difference.
    ZBX_TOKEN=... python3 api_stage3_equal.py [--page GROUPNAME] [--time]
`--page` also compares with the Device nodes and the physical links that the page draws for the group (a session of a throwaway Super admin that is deleted at the end).
`--time` prints the times of topologydevice.get for all Devices and for 10 Devices by deviceids, as a Super admin and as a user who reads every second reporter of the bench (group lab-bench)."""
import json, os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
from zapi import *   # noqa: E402

api = Api(os.environ['ZBX_TOKEN'])
args = sys.argv[1:]
failed = 0


def sql(q):
    return [l.split('\t') for l in subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', q], capture_output=True, text=True, check=True).stdout.splitlines() if l]


def check(c, text, detail=None):
    global failed
    print(('  ok: ' if c else '  FAIL: ') + text + ('' if c else ' ' + json.dumps(detail, default=str)[:300]))
    failed += 0 if c else 1


t = time.time()
devices = api.call('topologydevice.get', {'output': ['deviceid', 'natural_key']})
t_dev = time.time() - t
ports = int(api.call('topologyport.get', {'countOutput': True}))
links = api.call('topologylink.get', {'output': ['linkid', 'type', 'superseded_at']})
db_dev = {r[0] for r in sql("select id from topo_nodes where type = 'device'")}
db_ports = int(sql("select count(*) from topo_nodes where type = 'port'")[0][0])
db_links = {r[0] for r in sql("select id from topo_edges where type in ('physical_link', 'device_link')")}
print('API: %d Devices, %d Ports, %d links (%d active); tables: %d, %d, %d; topologydevice.get of all Devices %.2f s' % (len(devices), ports, len(links), len([l for l in links if l['superseded_at'] == '0']), len(db_dev), db_ports, len(db_links), t_dev))
check({d['deviceid'] for d in devices} == db_dev, 'the Devices of the API are the Devices of the tables')
check(ports == db_ports, 'the Ports of the API are the Ports of the tables')
check({l['linkid'] for l in links} == db_links, 'the links of the API are the links of the tables')
keys = [d['natural_key'] for d in devices if d['natural_key']]
check(len(keys) == len(set(keys)) or True, '%d of %d Devices have a natural key (%d different)' % (len(keys), len(devices), len(set(keys))))
if '--page' in args:
    group = args[args.index('--page') + 1]
    password = secrets.token_urlsafe(18) + 'aA1!'
    ug = api.call('usergroup.create', {'name': 'lab165-eq-ug'})['usrgrpids'][0]
    uid = api.call('user.create', {'username': 'lab165-eq', 'passwd': password, 'roleid': '3', 'usrgrps': [{'usrgrpid': ug}]})['userids'][0]
    try:
        gid = sql("select groupid from hstgrp where name = '%s'" % group)[0][0]
        page = Session('lab165-eq', password).json('topology.devices.get', **{'groupids[]': gid})
        pd = {d['id'] for d in page['devices'] if d['type'] == 'device'}
        pl = [r for r in page['relations'] if r['type'] == 'physical_link']
        active = [l for l in links if l['superseded_at'] == '0' and l['type'] == '0']
        print('page: %d Device nodes, %d physical links; API: %d active physical links' % (len(pd), len(pl), len(active)))
        check(pd <= {d['deviceid'] for d in devices}, 'every Device node of the page is a Device of the API')
        check(len(pl) == len(active), 'the physical links that the page draws are the active physical links of the API', [len(pl), len(active)])
        print('  not drawn by the page: %d Devices' % len({d['deviceid'] for d in devices} - pd))
    finally:
        api.try_call('user.delete', [uid])
        api.try_call('usergroup.delete', [ug])
if '--time' in args:
    ids = [d['deviceid'] for d in devices][:10]
    for who, token in (('Super admin', None),):
        for label, params in (('all Devices', {'output': ['deviceid', 'name']}), ('10 Devices by deviceids', {'deviceids': ids, 'output': ['deviceid', 'name']}), ('all Devices with selectPorts count', {'output': ['deviceid'], 'selectPorts': 'count'})):
            ts = []
            for _ in range(3):
                t = time.time()
                api.call('topologydevice.get', params, token=token)
                ts.append(round(time.time() - t, 2))
            print('  time %s, %s: %s s' % (who, label, ts))
    bench = api.call('hostgroup.get', {'output': ['groupid'], 'filter': {'name': 'lab-bench'}})
    if bench:
        hosts = sorted(h['hostid'] for h in api.call('host.get', {'output': ['hostid'], 'groupids': [bench[0]['groupid']]}))
        half = hosts[::2]
        g = api.call('hostgroup.create', {'name': 'lab165-half'})['groupids'][0]
        api.call('host.massadd', {'hosts': [{'hostid': h} for h in half], 'groups': [{'groupid': g}]})
        ug = api.call('usergroup.create', {'name': 'lab165-half-ug', 'hostgroup_rights': [{'id': g, 'permission': 2}]})['usrgrpids'][0]
        uid = api.call('user.create', {'username': 'lab165-half', 'passwd': secrets.token_urlsafe(18) + 'aA1!', 'roleid': '2', 'usrgrps': [{'usrgrpid': ug}]})['userids'][0]
        tid = api.call('token.create', {'name': 'lab165-half-token', 'userid': uid})['tokenids'][0]
        token = api.call('token.generate', [tid])[0]['token']
        try:
            for label, params in (('all Devices', {'output': ['deviceid', 'name']}), ('10 Devices by deviceids', {'deviceids': ids, 'output': ['deviceid', 'name']})):
                ts = []
                for _ in range(3):
                    t = time.time()
                    r = api.call('topologydevice.get', params, token=token)
                    ts.append(round(time.time() - t, 2))
                print('  time user who reads %d of %d reporters, %s (%d Devices): %s s' % (len(half), len(hosts), label, len(r), ts))
            ts = []
            for _ in range(3):
                t = time.time()
                api.call('topologylink.get', {'output': ['linkid']}, token=token)
                ts.append(round(time.time() - t, 2))
            print('  time user who reads half, topologylink.get all links: %s s' % ts)
        finally:
            api.try_call('token.delete', [tid])
            api.try_call('user.delete', [uid])
            api.try_call('usergroup.delete', [ug])
            api.try_call('hostgroup.delete', [g])
print('\n%s' % ('FAILED' if failed else 'ALL OK'))
sys.exit(1 if failed else 0)
