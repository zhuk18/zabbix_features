#!/usr/bin/env python3
"""Task server/059 part 3: the server copies the topology prototype of a discovery rule on every path by which it copies the rule (LLD spec 2.4, model 5.5 rule 6, D216).

    python3 test_topology_copy.py      needs ZBX_TOKEN (a Super admin), the server with StartTopologyProcessor=1 and a built zabbix_sender.

The paths: a host made by an autoregistration action (a discovery action uses the same function), a host made from a host prototype, rules made from a rule prototype and one level
deeper, and the topology prototype deleted on a rule prototype and on a template. It makes and removes its own template, groups, hosts, action and the Devices of its hosts.
"""
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from labsim import c1, db, model, zbx   # noqa: E402
sys.path.insert(0, os.path.join(HERE, '..'))
import topo_prototype   # noqa: E402

SENDER = os.path.abspath(os.path.join(HERE, '..', '..', '..', 'src', 'zabbix_sender', 'zabbix_sender'))
PREFIX = 'tc-'
TEMPLATE, PARENT, CHILD = PREFIX + 'template', PREFIX + 'parent', PREFIX + 'child-a'
REGISTERED = PREFIX + 'autoreg-%d' % time.time()      # the server ignores a repeated registration of a name, also after its host is deleted
TOPO, PLAIN, INNER, DEEP = 'tc.topo', 'tc.plain', 'tc.inner[{#X}]', 'tc.deep[{#X},{#Y}]'


def rows_of(host, **more):
    """The host itself (a `device` row: without it the run gives a reporter no Device) and one neighbor."""
    own = 'aa:bb:cc:e9:%02x:%02x' % divmod(zlib.crc32(host.encode()) % 65536, 256)
    device = {'{#TOPOLOGY.TYPE}': 'device', '{#LOC_CHASSIS_TYPE}': 'macAddress', '{#LOC_CHASSIS}': own, '{#LOC_SYSNAME}': host}
    neighbor = {'{#TOPOLOGY.TYPE}': 'neighbor', '{#SOURCE}': 'lldp', '{#LOC_PORT_ID}': 'e1', '{#LOC_PORT_NUM}': '1', '{#REM_CHASSIS_TYPE}': 'macAddress', '{#REM_CHASSIS}': 'aa:bb:cc:dd:e9:01',
                '{#REM_PORT_TYPE}': 'macAddress', '{#REM_PORT}': 'aa:bb:cc:dd:e9:02', '{#REM_SYSNAME}': PREFIX + 'peer'}
    return json.dumps([dict(device, **more), dict(neighbor, **more)])


settings = model.load_lab(c1.STAND_FILE).settings
api = zbx.Api(settings['zabbix']['url'])


def query(sql, params=()):
    CONN.commit()      # a new read view
    return db.rows(CONN, sql, params)


def wait(what, probe, timeout=120):
    deadline = time.time() + timeout
    while True:
        got = probe()
        if got:
            return got
        if time.time() > deadline:
            raise AssertionError('not seen in %d s: %s' % (timeout, what))
        time.sleep(1)


def send(host, key, value):
    """A trapper value; sent again while the server does not know the rule yet."""
    def once():
        with tempfile.NamedTemporaryFile('w', suffix='.txt') as f:
            f.write('%s\t"%s"\t%d\t%s\n' % (host, key, int(time.time()), value))
            f.flush()
            out = subprocess.run([SENDER, '-z', '127.0.0.1', '-p', '10051', '-T', '-i', f.name], capture_output=True, text=True, timeout=60).stdout
        return 'failed: 0' in out
    wait('the server takes a value of %s %s' % (host, key), once)


def rules(host):
    """key_ => (topology prototypes, stored rows) of the discovery rules and rule prototypes of the host."""
    return {r['key_']: (r['t'], r['n']) for r in query(
        'SELECT i.key_, (SELECT COUNT(*) FROM topology_prototype p WHERE p.itemid = i.itemid) AS t,'
        ' (SELECT COUNT(*) FROM topo_lld_row w WHERE w.itemid = i.itemid) AS n FROM items i JOIN hosts h ON h.hostid = i.hostid'
        ' WHERE h.host = %s AND i.flags IN (1, 3, 5, 7)', (host,))}


def hosts():
    return api.call('host.get', {'output': ['hostid', 'host'], 'search': {'host': PREFIX}, 'startSearch': True})


def device_of(host):
    return query("SELECT d.id FROM topo_nodes d JOIN topo_nodes n ON n.id = d.represented_by_node_id JOIN hosts h ON h.hostid = n.host_ref"
                 " WHERE h.host = %s AND d.type = 'device'", (host,))


def topology_run():
    before = query('SELECT run_id FROM topo_run WHERE id = 1')[0]['run_id']
    api.call('topologyrun.request', [])
    wait('a topology run', lambda: query("SELECT 1 FROM topo_run WHERE id = 1 AND run_id <> %s AND status <> 'running' AND requested_at = 0", (before or '',)))


class Copy(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        global CONN
        CONN = db.connect(settings)
        cls.addClassCleanup(CONN.close)
        cls.devices_before = {r['id'] for r in query("SELECT id FROM topo_nodes WHERE type = 'device'")}
        cls.addClassCleanup(cls.remove_devices)
        cls.remove_leftovers()
        groupid = api.call('hostgroup.create', {'name': PREFIX + 'hosts'})['groupids'][0]
        cls.addClassCleanup(api.call, 'hostgroup.delete', [groupid])
        tgroupid = api.call('templategroup.create', {'name': PREFIX + 'templates'})['groupids'][0]
        cls.addClassCleanup(api.call, 'templategroup.delete', [tgroupid])

        cls.templateid = api.call('template.create', {'host': TEMPLATE, 'groups': [{'groupid': tgroupid}]})['templateids'][0]
        cls.addClassCleanup(api.call, 'template.delete', [cls.templateid])
        common = {'hostid': cls.templateid, 'type': 2}
        cls.topo = api.call('discoveryrule.create', dict(common, name=TOPO, key_=TOPO))['itemids'][0]
        topo_prototype.set_topology(api.call, cls.topo)
        plain = api.call('discoveryrule.create', dict(common, name=PLAIN, key_=PLAIN))['itemids'][0]
        cls.inner = api.call('discoveryruleprototype.create', dict(common, ruleid=plain, name='inner {#X}', key_=INNER))['itemids'][0]
        topo_prototype.set_topology(api.call, cls.inner)
        deep = api.call('discoveryruleprototype.create', dict(common, ruleid=cls.inner, name='deep {#Y}', key_=DEEP))['itemids'][0]
        topo_prototype.set_topology(api.call, deep)

        parent = api.call('host.create', {'host': PARENT, 'groups': [{'groupid': groupid}]})['hostids'][0]
        cls.addClassCleanup(cls.delete_hosts)
        ruleid = api.call('discoveryrule.create', {'hostid': parent, 'name': 'tc hosts', 'key_': 'tc.hosts', 'type': 2})['itemids'][0]
        api.call('hostprototype.create', {'host': PREFIX + 'child-{#H}', 'ruleid': ruleid, 'groupLinks': [{'groupid': groupid}], 'templates': [{'templateid': cls.templateid}]})

        actionid = api.call('action.create', {'name': PREFIX + 'autoreg', 'eventsource': 2,
                                              'filter': {'evaltype': 0, 'conditions': [{'conditiontype': 22, 'operator': 2, 'value': REGISTERED}]},
                                              'operations': [{'operationtype': 2}, {'operationtype': 4, 'opgroup': [{'groupid': groupid}]},
                                                             {'operationtype': 6, 'optemplate': [{'templateid': cls.templateid}]}]})['actionids'][0]
        cls.addClassCleanup(api.call, 'action.delete', [actionid])

    @classmethod
    def delete_hosts(cls):
        ids = [h['hostid'] for h in hosts()]
        if ids:
            api.call('host.delete', ids)

    @classmethod
    def remove_leftovers(cls):
        cls.delete_hosts()
        for a in api.call('action.get', {'output': ['actionid'], 'filter': {'name': [PREFIX + 'autoreg']}}):
            api.call('action.delete', [a['actionid']])
        for t in api.call('template.get', {'output': ['templateid'], 'filter': {'host': [TEMPLATE]}}):
            api.call('template.delete', [t['templateid']])
        for method, name in (('hostgroup', PREFIX + 'hosts'), ('templategroup', PREFIX + 'templates')):
            got = api.call(method + '.get', {'filter': {'name': [name]}, 'output': ['groupid']})
            if got:
                api.call(method + '.delete', [g['groupid'] for g in got])

    @classmethod
    def remove_devices(cls):
        new = [str(r['id']) for r in query("SELECT id FROM topo_nodes WHERE type = 'device' AND JSON_UNQUOTE(JSON_EXTRACT(attrs, '$.sysname')) LIKE %s", (PREFIX + '%',))
               if r['id'] not in cls.devices_before]
        if new:
            api.call('topologydevice.delete', new)

    def assert_host(self, host):
        """The linked rules of the host, then the rules made from the rule prototype at both levels."""
        got = wait('the rules of %s' % host, lambda: len(rules(host)) == 4 and rules(host))
        self.assertEqual({k: v[0] for k, v in got.items()}, {TOPO: 1, PLAIN: 0, INNER: 1, DEEP: 1}, host)
        send(host, TOPO, rows_of(host))
        send(host, PLAIN, '[{"{#X}":"a"}]')
        wait('the rows of the topology rule', lambda: rules(host)[TOPO][1] > 0)
        wait('the rule of the first level', lambda: rules(host).get('tc.inner[a]', (0, 0))[0] == 1)
        self.assertEqual(rules(host)[PLAIN], (0, 0), host)
        send(host, 'tc.inner[a]', rows_of(host, **{'{#Y}': 'b'}))
        wait('the rule of the second level', lambda: rules(host).get('tc.deep[a,b]', (0, 0))[0] == 1)
        wait('the rows of the discovered rule', lambda: rules(host)['tc.inner[a]'][1] > 0)
        send(host, 'tc.deep[a,b]', rows_of(host))
        wait('the rows of the rule of the second level', lambda: rules(host)['tc.deep[a,b]'][1] > 0)

    def test_1_autoregistration(self):
        body = json.dumps({'request': 'active checks', 'host': REGISTERED, 'host_metadata': 'tc', 'ip': '192.0.2.239', 'port': 10050}).encode()

        def registered():
            with socket.create_connection(('127.0.0.1', 10051), timeout=30) as s:
                s.sendall(b'ZBXD\x01' + struct.pack('<Q', len(body)) + body)
                s.recv(65536)
            return len(rules(REGISTERED)) == 4
        time.sleep(15)      # the action is in the configuration cache
        wait('the registered host with the template', registered)
        self.assert_host(REGISTERED)

    def test_2_host_prototype(self):
        send(PARENT, 'tc.hosts', '[{"{#H}":"a"}]')
        self.assert_host(CHILD)

    def test_3_off_on_the_rule_prototype(self):
        topo_prototype.set_topology(api.call, self.inner, False)
        for host in (REGISTERED, CHILD):
            self.assertEqual(rules(host)[INNER][0], 0, host)      # the linked rule prototype, at once
            send(host, PLAIN, '[{"{#X}":"a"}]')                   # the discovered rule, with the next value of its parent rule
            wait('the discovered rule of %s without a topology prototype' % host, lambda: rules(host)['tc.inner[a]'][0] == 0)
            self.assertEqual(rules(host)[TOPO][0], 1, host)

    def test_4_off_on_the_template(self):
        topology_run()
        devices = {host: device_of(host) for host in (REGISTERED, CHILD)}
        for host, found in devices.items():
            self.assertEqual(len(found), 1, 'the Device of %s' % host)
        topo_prototype.set_topology(api.call, self.topo, False)
        for host in devices:
            self.assertEqual(rules(host)[TOPO][0], 0, host)      # the rows stay until the next value of the rule (D216)
        topology_run()
        for host, found in devices.items():
            self.assertEqual(device_of(host), found, 'the Device of %s stays' % host)


if __name__ == '__main__':
    unittest.main(failfast=True)
