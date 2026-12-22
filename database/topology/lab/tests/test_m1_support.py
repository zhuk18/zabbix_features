"""What scenario M1 needs of labsim (lab spec 2.45 §4.1, §7; task 183 part 3): the chassis subtype networkAddress and `mgmt_ip` of a device that is no host, the host group of a device, the members of a proxy group, and the
expected key of a monitoring scope. No Zabbix and no database: a fake API.

Run from database/topology/lab/:  python3 -m unittest discover -s tests
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from labsim import gen, model, runner, zbx  # noqa: E402
from tests.test_proxy_group import FakeApi  # noqa: E402

LabError = model.LabError


def lab(**extra):
    data = {'settings': dict({'community': 'lab', 'snmp_port': 1611, 'database': 'zabbix', 'emit_subtypes': True, 'emit_mgmt_addr': True}, **extra),
            'devices': {'S': {'chassis': {'subtype': 'mac', 'value': '00:11:22:33:4a:81'}, 'ip': '192.0.2.181', 'ports': [{'ifindex': 1, 'name': 'Gi0/1'}], 'zabbix': {'monitored': True}},
                        'N': {'chassis': {'subtype': 'networkAddress', 'value': '10.0.0.1'}, 'mgmt_ip': '10.0.0.1', 'ports': [{'ifindex': 1, 'name': 'eth0'}], 'zabbix': {'monitored': False}}},
            'cables': [['S:Gi0/1', 'N:eth0']]}
    return model.Lab(data)


class TestChassis(unittest.TestCase):
    def test_network_address_is_family_and_octets(self):
        l = lab()
        self.assertEqual((gen.chassis_code(l.devices['N']), gen.chassis_bytes(l.devices['N'])), (5, b'\x01\x0a\x00\x00\x01'))
        self.assertEqual((gen.chassis_code(l.devices['S']), gen.chassis_bytes(l.devices['S'])), (4, bytes.fromhex('001122334a81')))

    def test_bad_subtype_and_bad_addresses_are_errors(self):
        for chassis, mgmt in (({'subtype': 'local', 'value': 'x'}, None), ({'subtype': 'networkAddress', 'value': 'nope'}, None), ({'subtype': 'mac', 'value': '00:11:22:33:44:55'}, '10.0.0')):
            with self.assertRaises(LabError):
                model.Lab({'devices': {'N': {'chassis': chassis, 'mgmt_ip': mgmt, 'zabbix': {'monitored': False}}}})

    def test_walk_of_the_neighbor_has_the_subtype_the_chassis_and_the_management_address(self):
        l = lab()
        l.validate()
        text = gen.lines(gen.device_records(l, 'S'))
        self.assertIn('1.0.8802.1.1.2.1.4.1.1.4.0.1.1|2|5', text)
        self.assertIn('1.0.8802.1.1.2.1.4.1.1.5.0.1.1|4x|010a000001', text)
        self.assertIn('1.0.8802.1.1.2.1.4.2.1.3.0.1.1.1.4.10.0.0.1|2|2', text)


class Api(FakeApi):
    def __init__(self, hostgroups=(), **kw):
        super().__init__(**kw)
        self.hostgroups = {n: str(300 + i) for i, n in enumerate(hostgroups)}
        self.calls = []

    def call(self, method, params):
        self.calls.append((method, params))
        if method == 'hostgroup.get':
            return [{'groupid': i, 'name': n} for n, i in self.hostgroups.items() if n in params['filter']['name']]
        if method == 'hostgroup.create':
            self.hostgroups[params['name']] = str(300 + len(self.hostgroups))
            return {'groupids': [self.hostgroups[params['name']]]}
        if method == 'proxy.get' and 'local_address' in params.get('output', []):
            return [{'proxyid': i, 'proxy_groupid': '0', 'local_address': '', 'local_port': '10051'} for i in self.proxies.values()]
        if method == 'proxy.update':
            return {'proxyids': [params['proxyid']]}
        return super().call(method, params)


class TestHostGroupsAndMembers(unittest.TestCase):
    wanted = {'K': {'group': 'lab-core'}, 'SA': {'group': 'lab-tenant-a'}, 'X': {'group': None}}

    def test_a_missing_group_of_a_device_is_created_and_the_default_must_exist(self):
        api = Api(hostgroups=['lab-core'])
        have = zbx.ensure_host_groups(api, self.wanted, 'lab-core', log=lambda *a: None)
        self.assertEqual(sorted(have), ['lab-core', 'lab-tenant-a'])
        with self.assertRaises(LabError):
            zbx.ensure_host_groups(Api(), {'X': {'group': None}}, 'lab-core', log=lambda *a: None)

    def test_the_proxy_of_a_group_gets_the_group_and_its_address(self):
        api = Api()
        members = {'lab-pg-b': [{'proxy': 'lab-proxy-b', 'local_address': '127.0.0.1', 'local_port': 10063}]}
        proxies, groups = zbx.ensure_proxies(api, {'SB': {'proxy': None, 'proxy_group': 'lab-pg-b'}}, 'lab-m1', log=lambda *a: None, members=members)
        update = [p for m, p in api.calls if m == 'proxy.update']
        self.assertEqual(update, [{'proxyid': proxies['lab-proxy-b'], 'proxy_groupid': groups['lab-pg-b'], 'local_address': '127.0.0.1', 'local_port': '10063'}])
        self.assertIn('lab-proxy-b', proxies)


class TestScopeKey(unittest.TestCase):
    def test_the_expected_key_names_the_scope_by_its_id(self):
        state = {'device_nodes': [{'id': 1, 'sysname': 'A1', 'chassis_id': None, 'mac': None, 'keys': ['chassis:networkAddress:proxy:7:10.0.0.1']}], 'scope_ids': {'proxy:lab-proxy-a': '7'}}
        ok = runner.evaluate({'device_keys': {'device': 'A1', 'equals': ['chassis:networkAddress:proxy:{proxy:lab-proxy-a}:10.0.0.1']}}, state, None, None, None, 0)
        bad = runner.evaluate({'device_keys': {'device': 'A1', 'equals': ['chassis:networkAddress:proxy:{proxy:lab-proxy-b}:10.0.0.1']}}, state, None, None, None, 0)
        self.assertEqual((ok.status, bad.status), ('pass', 'fail'))


if __name__ == '__main__':
    unittest.main()
