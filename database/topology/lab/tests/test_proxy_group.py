"""Proxy and proxy group in lab.yaml and in provision (lab spec 2.45 §4.1, §7; task 183 part 2): the field `proxy_group`, a device with both fields is refused when the lab is loaded, the host fields of how a host is
monitored, and the proxy or the proxy group that is created when Zabbix has none. No Zabbix and no database: a fake API.

Run from database/topology/lab/:  python3 -m unittest discover -s tests
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from labsim import gen, model, zbx  # noqa: E402

LabError = model.LabError


def lab_data(**zabbix):
    return {'settings': {'community': 'lab', 'snmp_port': 1611, 'database': 'zabbix'},
            'devices': {'SA': {'chassis': '00:11:22:33:44:55', 'ip': '192.0.2.181', 'zabbix': dict({'monitored': True}, **zabbix)}}}


class FakeApi:
    def __init__(self, proxies=(), groups=()):
        self.proxies = {n: str(100 + i) for i, n in enumerate(proxies)}
        self.groups = {n: str(200 + i) for i, n in enumerate(groups)}
        self.created = []

    def call(self, method, params):
        if method == 'proxy.get':
            return [{'proxyid': i, 'name': n} for n, i in self.proxies.items()]
        if method == 'proxygroup.get':
            return [{'proxy_groupid': i, 'name': n} for n, i in self.groups.items()]
        if method == 'proxy.create':
            self.proxies[params['name']] = str(100 + len(self.proxies))
            self.created.append((method, params))
            return {'proxyids': [self.proxies[params['name']]]}
        if method == 'proxygroup.create':
            self.groups[params['name']] = str(200 + len(self.groups))
            self.created.append((method, params))
            return {'proxy_groupids': [self.groups[params['name']]]}
        raise AssertionError(method)


class TestLoad(unittest.TestCase):
    def test_proxy_group_is_read_and_defaults_to_none(self):
        lab = model.Lab(lab_data(proxy_group='lab-pg-b'))
        lab.validate()
        self.assertEqual(lab.devices['SA']['zabbix']['proxy_group'], 'lab-pg-b')
        self.assertIsNone(model.Lab(lab_data()).devices['SA']['zabbix']['proxy_group'])

    def test_both_fields_are_refused_when_the_lab_is_loaded(self):
        with self.assertRaises(LabError) as e:
            model.Lab(lab_data(proxy='lab-proxy-a', proxy_group='lab-pg-b'))
        self.assertIn('proxy_group', str(e.exception))

    def test_hosts_json_carries_both_fields(self):
        class S:
            states = [model.Lab(lab_data(proxy_group='lab-pg-b'))]
        row = gen.hosts_json(S())[0]
        self.assertEqual((row['proxy'], row['proxy_group']), (None, 'lab-pg-b'))


class TestMonitorParams(unittest.TestCase):
    proxies, groups = {'lab-proxy-a': '11'}, {'lab-pg-b': '22'}

    def params(self, **w):
        return zbx.monitor_params(dict({'host': 'SA', 'proxy': None, 'proxy_group': None}, **w), self.proxies, self.groups)

    def test_server_proxy_and_group(self):
        self.assertEqual(self.params(), {'monitored_by': '0'})
        self.assertEqual(self.params(proxy='lab-proxy-a'), {'monitored_by': '1', 'proxyid': '11'})
        self.assertEqual(self.params(proxy_group='lab-pg-b'), {'monitored_by': '2', 'proxy_groupid': '22'})

    def test_missing_names_and_both_fields_are_errors(self):
        for w in ({'proxy': 'nope'}, {'proxy_group': 'nope'}, {'proxy': 'lab-proxy-a', 'proxy_group': 'lab-pg-b'}):
            with self.assertRaises(LabError):
                self.params(**w)


class TestEnsureProxies(unittest.TestCase):
    wanted = {'SA': {'proxy': 'lab-proxy-a', 'proxy_group': None}, 'SB': {'proxy': None, 'proxy_group': 'lab-pg-b'}, 'K': {'proxy': None, 'proxy_group': None}}

    def test_missing_ones_are_created_with_the_stand_in_the_description(self):
        api = FakeApi()
        proxies, groups = zbx.ensure_proxies(api, self.wanted, 'lab-m1', log=lambda *a: None)
        self.assertEqual(sorted(p for _, p in [(m, x['name']) for m, x in api.created]), ['lab-pg-b', 'lab-proxy-a'])
        self.assertEqual(api.created[0][1], {'name': 'lab-proxy-a', 'operating_mode': 0, 'description': 'lab.managed=1 lab.stand=lab-m1'})
        self.assertEqual(api.created[1][1]['description'], 'lab.managed=1 lab.stand=lab-m1')
        self.assertEqual((set(proxies), set(groups)), ({'lab-proxy-a'}, {'lab-pg-b'}))

    def test_existing_ones_are_not_created_again(self):
        api = FakeApi(proxies=['lab-proxy-a'], groups=['lab-pg-b'])
        proxies, groups = zbx.ensure_proxies(api, self.wanted, 'lab-m1', log=lambda *a: None)
        self.assertEqual(api.created, [])
        self.assertEqual((proxies['lab-proxy-a'], groups['lab-pg-b']), ('100', '200'))


if __name__ == '__main__':
    unittest.main()
