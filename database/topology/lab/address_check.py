#!/usr/bin/env python3
"""Task 264 part I (D253; model §5.1 "Address rows", API §5.1, §5.2, UI "Find a device"): the IP addresses of ports, from trapper rules to the API and the page.

Two hosts, each with one trapper rule with a topology prototype. The first host gives its device, three ports (one a VLAN interface) and their addresses; the second gives its device, one port with an
address that the first host has too, and a neighbor row that sees the first host. Checked: the rows are stored and do not reach the run; topologyport.get selectAddresses; topologydevice.get filter
and search on address; Find a device names the port and lists both Devices; a value that changes only addresses requests no run; an address that is gone is not found; the Info line of a bad row;
a user who can read only the second host sees the first host's Device but none of its port addresses.

Needs ZBX_TOKEN (Super admin), ZBX_UI_USER, ZBX_UI_PASSWORD, bin/zabbix_sender, the running server and `mysql -uzabbix zabbix`. Removes its hosts, group and user; the Devices that the run made of
its hosts stay (restore the database of the lab or use a copy). Exit code 1 when a check fails."""
import json, os, secrets, subprocess, sys, time, urllib.request
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
from zapi import *   # noqa: E402
sys.path.insert(0, os.path.join(HERE, '..'))
import topo_prototype   # noqa: E402

api = Api(os.environ['ZBX_TOKEN'])
SENDER = os.path.join(HERE, '..', '..', '..', 'bin', 'zabbix_sender')
NAMES = ('ADDR-CHECK-1', 'ADDR-CHECK-2')
CHASSIS = ('02:ad:d0:00:00:01', '02:ad:d0:00:00:02')
SHARED = '192.0.2.77'
V6 = '2001:db8:77::1'
failed = 0


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)[:400]), flush=True)
    failed += 0 if condition else 1


def db(statement):
    return subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', statement], capture_output=True, text=True, check=True).stdout.strip()


def run_row():
    return db('select status, run_id, requested_at, requested_reason from topo_run where id=1').split('\t')


def until(condition, seconds=180, step=3):
    end = time.time() + seconds
    while True:
        value = condition()
        if value or time.time() > end:
            return value
        time.sleep(step)


def send(host, rows):
    path = '/tmp/address_check_%d.txt' % os.getpid()

    def once():
        with open(path, 'w') as f:
            f.write('%s\taddr.check\t%d\t%s\n' % (host, int(time.time()), json.dumps(rows, separators=(',', ':'))))
        return 'failed: 0' in subprocess.run([SENDER, '-z', '127.0.0.1', '-p', '10051', '-T', '-i', path], capture_output=True, text=True).stdout

    try:
        return until(once, 120)
    finally:
        if os.path.exists(path):
            os.unlink(path)


def row(type_, **macros):
    return dict({'{#TOPOLOGY.TYPE}': type_}, **{'{#%s}' % k: str(v) for k, v in macros.items()})


def device_rows(n):
    return [row('device', LOC_CHASSIS=CHASSIS[n], LOC_CHASSIS_TYPE='macAddress', LOC_SYSNAME=NAMES[n])]


def first_value(extra=(), addresses=None):
    if addresses is None:
        addresses = [row('address', IFINDEX=1, IP_ADDRESS='192.0.2.10', IP_PREFIX=24), row('address', IFINDEX=1, IP_ADDRESS=SHARED, IP_PREFIX=24),
                     row('address', IFINDEX=10, IP_ADDRESS='198.51.100.1', IP_PREFIX=32), row('address', IFINDEX=2, IP_ADDRESS='2001:DB8:77:0::1', IP_PREFIX=64),
                     row('address', IFINDEX=2, IP_ADDRESS='192.0.2.130')]
    return device_rows(0) + [row('port', IFINDEX=1, IFNAME='eth1'), row('port', IFINDEX=2, IFNAME='eth2'), row('port', IFINDEX=10, IFNAME='vlan10', IFTYPE=136),
        # a row of an own rule with {#IFINDEX} and without {#TOPOLOGY.TYPE} is a port
        {'{#IFINDEX}': '11', '{#IFNAME}': 'own11', '{#IP_ADDRESS}': '192.0.2.11'}] + list(addresses) + list(extra)


def ports_of(call, hostid):
    return {p['name']: p for p in call('topologyport.get', {'hostids': [hostid], 'output': ['portid', 'name', 'deviceid'], 'selectAddresses': 'extend'})}


def found_by_filter(call, address):
    return {d['deviceid'] for d in call('topologydevice.get', {'output': ['deviceid'], 'filter': {'address': [address]}})}


def find(session, text):
    answer = session.json('topology.devices.find', q=text)
    return [(r.get('name'), json.dumps(r)) for r in answer.get('results', [])], answer


groupid = userid = None
hostids = []
try:
    groupid = api.call('hostgroup.create', {'name': 'ADDR-CHECK-GROUP'})['groupids'][0]
    group2 = api.call('hostgroup.create', {'name': 'ADDR-CHECK-GROUP-2'})['groupids'][0]
    rules = []
    for n, name in enumerate(NAMES):
        hostids.append(api.call('host.create', {'host': name, 'groups': [{'groupid': groupid if n == 0 else group2}]})['hostids'][0])
        rules.append(api.call('discoveryrule.create', {'hostid': hostids[n], 'name': 'Address check', 'key_': 'addr.check', 'type': 2})['itemids'][0])
        topo_prototype.set_topology(api.call, rules[n])

    print('=== the values ===')
    second = device_rows(1) + [row('port', IFINDEX=1, IFNAME='uplink'), row('address', IFINDEX=1, IP_ADDRESS=SHARED, IP_PREFIX=24),
        row('neighbor', SOURCE='lldp', IFINDEX=1, REM_CHASSIS=CHASSIS[0], REM_CHASSIS_TYPE='macAddress', REM_SYSNAME=NAMES[0], REM_PORT='eth1', REM_PORT_TYPE='interfaceName')]
    check(send(NAMES[0], first_value(extra=[row('address', IFINDEX=1, IP_ADDRESS='192.0.2.999')])) and send(NAMES[1], second), 'the two values are sent')

    def associated():
        got = api.call('topologydevice.get', {'output': ['deviceid', 'hostid'], 'hostids': hostids})
        return got if len(got) == 2 else None

    devices = until(associated, 300)
    check(bool(devices), 'the run made a Device of each host', devices)
    device_of = {d['hostid']: d['deviceid'] for d in devices or []}
    info = api.call('discoveryrule.get', {'itemids': [rules[0]], 'output': ['error', 'state']})[0]
    check('Topology (Address): 1 of 6 rows skipped: invalid {#IP_ADDRESS} (1)' in info['error'] and info['state'] == '0', 'the Info line of the bad address row', info)
    stored = db('select raw_key from topo_lld_row where itemid=%s and section=6 and status=0 order by raw_key' % rules[0]).split('\n')
    check(stored == ['192.0.2.10', '192.0.2.130', '192.0.2.77', '198.51.100.1', '2001:db8:77::1'], 'the address rows are stored, the address in its normal form is the key', stored)
    check(db("select count(*) from topo_lld_row where itemid=%s and section=1" % rules[0]) == '4', 'a row without {#TOPOLOGY.TYPE} and with {#IFINDEX} is a port')

    print('=== the API ===')
    ports = ports_of(api.call, hostids[0])
    got = {name: [(a['address'], a['prefix_len']) for a in p['addresses']] for name, p in ports.items()}
    check(got.get('eth1') == [('192.0.2.10', '24'), (SHARED, '24')] and got.get('vlan10') == [('198.51.100.1', '32')] and got.get('own11') == [],
          'two addresses on one port in the order of the address; an address on a VLAN interface', got)
    check(got.get('eth2') == [('192.0.2.130', '-1'), (V6, '64')], 'IPv4 before IPv6; no prefix length is -1', got.get('eth2'))
    both = set(device_of.values())
    check(found_by_filter(api.call, SHARED) == both, 'one address on two hosts: the filter finds both', found_by_filter(api.call, SHARED))
    check(found_by_filter(api.call, '198.51.100.1') == {device_of.get(hostids[0])}, 'the filter finds the address of a port')
    searched = {d['deviceid'] for d in api.call('topologydevice.get', {'output': ['deviceid'], 'search': {'address': '198.51.100'}})}
    check(device_of.get(hostids[0]) in searched, 'search on a part of the address', searched)

    print('=== Find a device ===')
    session = Session(os.environ['ZBX_UI_USER'], os.environ['ZBX_UI_PASSWORD'])
    results, answer = find(session, SHARED)
    check(len(results) == 2 and all('port ' in text and ' address' in text for name, text in results), 'one address on two hosts: both found, each result names the port', answer)
    for text in (V6, '2001:0DB8:0077:0000:0000:0000:0000:0001', '2001:DB8:77::1'):
        results, answer = find(session, text)
        check(len(results) == 1 and 'port eth2 address' in results[0][1], 'IPv6 is found as typed: %s' % text, answer)

    print('=== a user who can read only the second host ===')
    roleid = api.call('role.get', {'output': ['roleid'], 'filter': {'name': 'User role'}})[0]['roleid']
    usrgrpid = api.call('usergroup.create', {'name': 'ADDR-CHECK-USERS', 'hostgroup_rights': [{'id': group2, 'permission': 2}]})['usrgrpids'][0]
    password = 'Zq9-' + secrets.token_urlsafe(18)
    userid = api.call('user.create', {'username': 'lab-addr-check', 'passwd': password, 'roleid': roleid, 'usrgrps': [{'usrgrpid': usrgrpid}]})['userids'][0]
    request = urllib.request.Request(URL, json.dumps({'jsonrpc': '2.0', 'method': 'user.login', 'params': {'username': 'lab-addr-check', 'password': password}, 'id': 1}).encode(),
                                     {'Content-Type': 'application/json-rpc'})
    user = Api(json.load(urllib.request.urlopen(request))['result'])
    seen = {d['deviceid'] for d in user.call('topologydevice.get', {'output': ['deviceid']})}
    first = device_of.get(hostids[0])
    check(first in seen, 'the user sees the Device of the first host (the second host sees it)', sorted(seen))
    check(found_by_filter(user.call, '198.51.100.1') == set(), 'its port address is not found by the filter')
    check(found_by_filter(user.call, SHARED) == {device_of.get(hostids[1])}, 'the shared address finds only the Device of the readable host')
    got = user.call('topologyport.get', {'deviceids': [first], 'output': ['name'], 'selectAddresses': 'extend'})
    check(all(p['addresses'] == [] for p in got), 'no address in selectAddresses of the other Device', got)

    print('=== a value that changes only addresses ===')
    until(lambda: run_row()[0] != 'running' and run_row()[2] == '0', 180)
    before = run_row()
    changed = [row('address', IFINDEX=1, IP_ADDRESS='192.0.2.10', IP_PREFIX=25), row('address', IFINDEX=1, IP_ADDRESS=SHARED, IP_PREFIX=24)]
    check(send(NAMES[0], first_value(addresses=changed)), 'the value is sent')
    got = until(lambda: ports_of(api.call, hostids[0]).get('eth1', {}).get('addresses') == [{'address': '192.0.2.10', 'prefix_len': '25'}, {'address': SHARED, 'prefix_len': '24'}], 60)
    check(got, 'the port shows the new addresses without a run', ports_of(api.call, hostids[0]))
    time.sleep(15)
    after = run_row()
    check(after[1] == before[1] and after[2] == '0', 'no run was requested', [before, after])
    check(found_by_filter(api.call, '198.51.100.1') == set(), 'an address that is gone is not found any more')
    results, answer = find(session, V6)
    check(results == [], 'nor on the page', answer)
finally:
    if userid:
        api.try_call('user.delete', [userid])
    for name in ('ADDR-CHECK-USERS',):
        for g in api.call('usergroup.get', {'output': ['usrgrpid'], 'filter': {'name': name}}):
            api.try_call('usergroup.delete', [g['usrgrpid']])
    if hostids:
        api.try_call('host.delete', hostids)
    for name in ('ADDR-CHECK-GROUP', 'ADDR-CHECK-GROUP-2'):
        for g in api.call('hostgroup.get', {'output': ['groupid'], 'filter': {'name': name}}):
            api.try_call('hostgroup.delete', [g['groupid']])
print('\n%s' % ('%d check(s) FAILED' % failed if failed else 'ALL OK'))
sys.exit(1 if failed else 0)
