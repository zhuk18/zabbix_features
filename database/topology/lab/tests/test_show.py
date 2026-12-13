"""Show mode and stands (lab spec 2, 6.4a, 7; task 104): the stand name, the lab file of a scenario, the refusal while a stand is up, the `lab.stand` tag and the stand limit of `provision --prune`,
`--step` (steps 0 to n, no assertion), the summary. Run from database/topology/lab/:  python3 -m unittest discover -s tests"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from labsim import ctl, model, runner, show, zbx  # noqa: E402
from labsim.model import LabError  # noqa: E402


class StandNames(unittest.TestCase):
    def test_the_stand_is_the_lab_file_name_without_yaml(self):
        self.assertEqual(model.stand_name('stands/office/lab-office.yaml'), 'lab-office')
        self.assertEqual(model.stand_name('lab.yaml'), 'lab')
        self.assertEqual(model.stand_name('/x/stands/office-demo/lab-office-demo.yaml'), 'lab-office-demo')

    def test_load_lab_sets_the_stand(self):
        self.assertEqual(model.load_lab().stand, 'lab')
        lab = model.load_lab(os.path.join(model.HERE, 'stands', 'office-demo', 'lab-office-demo.yaml')) if os.path.exists(os.path.join(model.HERE, 'stands', 'office-demo', 'data')) else None
        if lab:
            self.assertEqual(lab.stand, 'lab-office-demo')

    def test_a_lab_file_is_a_path_or_a_name_in_a_stand(self):
        self.assertTrue(model.find_lab_file('lab-office.yaml').endswith(os.path.join('stands', 'office', 'lab-office.yaml')))
        self.assertTrue(model.find_lab_file('lab-office-demo').endswith(os.path.join('stands', 'office-demo', 'lab-office-demo.yaml')))
        self.assertEqual(model.find_lab_file(os.path.join(model.HERE, 'lab.yaml')), os.path.join(model.HERE, 'lab.yaml'))
        with self.assertRaisesRegex(LabError, 'no lab file'):
            model.find_lab_file('lab-nothing.yaml')

    def test_the_lab_file_of_a_scenario(self):
        self.assertTrue(model.lab_file_of_scenario('S0').endswith('lab.yaml'))
        self.assertTrue(model.lab_file_of_scenario('R1').endswith(os.path.join('stands', 'office', 'lab-office.yaml')))
        self.assertTrue(model.lab_file_of_scenario('D1').endswith(os.path.join('stands', 'office-demo', 'lab-office-demo.yaml')))
        with self.assertRaisesRegex(LabError, 'no scenario'):
            model.lab_file_of_scenario('NOPE')


class Refusal(unittest.TestCase):
    STATE = {'scenario': 'D1', 'step': 3, 'stand': 'lab-office-demo', 'mode': 'show', 'devices': {'A': {'pid': os.getpid()}}}

    def test_show_while_a_stand_is_up_names_the_stand_and_the_command(self):
        with mock.patch.object(ctl, 'load_state', return_value=self.STATE):
            with self.assertRaises(LabError) as raised:
                show.refuse_if_up()
        text = str(raised.exception)
        self.assertIn('lab-office-demo', text)
        self.assertIn('labsim down', text)
        self.assertIn('step 3', text)

    def test_nothing_up_no_refusal(self):
        with mock.patch.object(ctl, 'load_state', return_value=None):
            show.refuse_if_up()
        dead = dict(self.STATE, devices={'A': {'pid': 2 ** 22 + 12345}})
        with mock.patch.object(ctl, 'load_state', return_value=dead):
            show.refuse_if_up()

    def test_status_names_the_stand_and_the_mark(self):
        st = dict(self.STATE, devices={'A': {'pid': os.getpid(), 'ip': '192.0.2.2', 'port': 1611, 'community': 'c', 'fault': None, 'mux': {}}})
        with mock.patch.object(ctl, 'load_state', return_value=st):
            got = ctl.status()
        self.assertEqual((got['stand'], got['mode'], got['scenario'], got['step']), ('lab-office-demo', 'show', 'D1', 3))


class FakeApi:
    """The calls of provision(): enough of the Zabbix API for one lab with two hosts."""
    def __init__(self, hosts):
        self.hosts = hosts           # name -> {'hostid', 'tags', ...}
        self.calls = []

    def call(self, method, params):
        self.calls.append((method, params))
        if method == 'hostgroup.get':
            return [{'groupid': '1'}]
        if method == 'template.get':
            return [{'templateid': {'Topology by SNMP': '10', 'Topology by push': '11', 'Network Generic Device by SNMP': '12'}.get(params['filter']['host'][0], '13'), 'host': params['filter']['host'][0]}]
        if method == 'discoveryrule.get':
            return [{'itemid': '1', 'key_': 'net.if.discovery', 'topology_type': '0', 'status': '0'}]
        if method == 'proxy.get':
            return []
        if method == 'host.get':
            if 'tags' in params:
                return [dict(h, host=n) for n, h in self.hosts.items() if any(t['tag'] == 'lab.managed' for t in h['tags'])]
            return [dict(h, host=n) for n, h in self.hosts.items() if n in params['filter']['host']]
        if method == 'host.create':
            self.hosts[params['host']] = dict(existing(str(100 + len(self.hosts)), params['tags']), host=params['host'])
            return {'hostids': [self.hosts[params['host']]['hostid']]}
        if method == 'host.update':
            for h in self.hosts.values():
                if h['hostid'] == params['hostid'] and 'tags' in params:
                    h['tags'] = params['tags']
            return {}
        if method == 'host.delete':
            for n in [n for n, h in self.hosts.items() if h['hostid'] in params]:
                del self.hosts[n]
            return {}
        return {}


def existing(hostid, tags, ip='192.0.2.2'):
    return {'hostid': hostid, 'monitored_by': '0', 'proxyid': '0', 'tags': tags, 'parentTemplates': [{'templateid': '10'}, {'templateid': '12'}],
            'interfaces': [{'interfaceid': '1', 'type': '2', 'main': '1', 'ip': ip, 'port': '1611', 'useip': '1', 'details': {'community': 'zbxlab', 'version': '2', 'bulk': '1'}}]}


class ProvisionStand(unittest.TestCase):
    def setUp(self):
        zbx.CONFIG_SYNC_WAIT = 0
        self.lab = model.load_lab(os.path.join(model.HERE, 'lab.yaml'))
        self.sc = model.load_scenario('S0', self.lab)
        self.names = sorted(h['host'] for h in __import__('labsim.gen', fromlist=['x']).hosts_json(self.sc))

    def tags(self, stand):
        return [{'tag': 'lab.managed', 'value': '1'}] + ([{'tag': 'lab.stand', 'value': stand}] if stand else [])

    def test_a_created_host_has_both_tags(self):
        api = FakeApi({})
        zbx.provision(api, self.sc, log=lambda *a: None)
        self.assertTrue(api.hosts)
        for h in api.hosts.values():
            self.assertIn({'tag': 'lab.managed', 'value': '1'}, h['tags'])
            self.assertIn({'tag': 'lab.stand', 'value': 'lab'}, h['tags'])

    def test_the_stand_that_starts_takes_the_host_and_keeps_its_other_tags(self):
        name = self.names[0]
        h = existing('7', self.tags('lab-office') + [{'tag': 'owner', 'value': 'dima'}])
        api = FakeApi({name: h})
        zbx.provision(api, self.sc, log=lambda *a: None)
        self.assertIn({'tag': 'lab.stand', 'value': 'lab'}, api.hosts[name]['tags'])
        self.assertNotIn({'tag': 'lab.stand', 'value': 'lab-office'}, api.hosts[name]['tags'])
        self.assertIn({'tag': 'owner', 'value': 'dima'}, api.hosts[name]['tags'])

    def test_a_tagged_host_without_the_stand_tag_belongs_to_lab(self):
        self.assertEqual(zbx.stand_of({'tags': self.tags(None)}), 'lab')
        self.assertEqual(zbx.stand_of({'tags': self.tags('lab-office')}), 'lab-office')

    def test_prune_deletes_only_hosts_of_this_stand(self):
        api = FakeApi({'zz-other-stand': existing('50', self.tags('lab-office')), 'zz-lab-stale': existing('51', self.tags('lab')), 'zz-no-stand-tag': existing('52', self.tags(None)),
                       'zz-untagged': existing('53', [])})
        zbx.provision(api, self.sc, prune=True, log=lambda *a: None)
        self.assertIn('zz-other-stand', api.hosts, 'a host of another stand is never pruned')
        self.assertIn('zz-untagged', api.hosts, 'a host without the tag is never touched')
        self.assertNotIn('zz-lab-stale', api.hosts)
        self.assertNotIn('zz-no-stand-tag', api.hosts, 'no lab.stand = the stand lab')


class ProvisionClean(unittest.TestCase):
    """Lab 2.33, 2.34 §7 (tasks 112, 113): `provision` of a scenario with `settings.clean_provision: true` (S12) deletes the hosts that an earlier provision of the same scenario made, with their items, and makes them again."""

    def setUp(self):
        zbx.CONFIG_SYNC_WAIT = 0
        self.lab = model.load_lab(os.path.join(model.HERE, 'lab.yaml'))
        self.sc = model.load_scenario('S12', self.lab)
        self.assertTrue(self.sc.clean_provision, 'S12 asks for the clean-up')
        self.names = sorted(h['host'] for h in __import__('labsim.gen', fromlist=['x']).hosts_json(self.sc))

    def tags(self, scenario, stand='lab'):
        return [{'tag': 'lab.managed', 'value': '1'}, {'tag': 'lab.stand', 'value': stand}] + ([{'tag': 'lab.scenario', 'value': scenario}] if scenario else [])

    def test_a_created_host_has_the_scenario_tag(self):
        api = FakeApi({})
        zbx.provision(api, self.sc, log=lambda *a: None)
        for h in api.hosts.values():
            self.assertIn({'tag': 'lab.scenario', 'value': 'S12'}, h['tags'])

    def test_a_second_provision_deletes_and_makes_the_hosts_again(self):
        api = FakeApi({})
        zbx.provision(api, self.sc, log=lambda *a: None)
        first = {n: h['hostid'] for n, h in api.hosts.items()}
        adopted = set(self.lab.settings['adopt'])
        self.assertTrue(adopted & set(first), 'S12 uses hosts of settings.adopt (the test is about them too)')
        api.calls.clear()
        zbx.provision(api, self.sc, log=lambda *a: None)
        self.assertEqual(sorted(api.hosts), sorted(first), 'the same hosts exist again')
        deleted = [params for method, params in api.calls if method == 'host.delete']
        self.assertEqual(sorted(h for params in deleted for h in params), sorted(v for n, v in first.items() if n not in adopted),
                         'every host of the first provision was deleted before it was made again, except the adopted ones (task 200)')
        self.assertEqual({n: api.hosts[n]['hostid'] for n in adopted & set(first)}, {n: first[n] for n in adopted & set(first)}, 'an adopted host keeps its hostid')
        order = [method for method, params in api.calls if method in ('host.delete', 'host.create')]
        self.assertLess(order.index('host.create'), len(order))
        self.assertEqual(order[:len(deleted)], ['host.delete'] * len(deleted), 'the deletes come before the creates')

    def test_other_hosts_are_not_deleted(self):
        name = self.names[0]
        for tags, why in ((self.tags('S1'), 'another scenario'), (self.tags(None), 'no scenario tag'), (self.tags('S12', 'lab-office'), 'another stand')):
            api = FakeApi({name: existing('7', tags)})
            zbx.provision(api, self.sc, log=lambda *a: None)
            self.assertFalse([1 for method, params in api.calls if method == 'host.delete'], 'a host of %s is not deleted' % why)

    def test_stale_hosts_lists_only_this_stand_and_scenario(self):
        got = zbx.stale_hosts({'a': existing('1', self.tags('S12')), 'b': existing('2', self.tags('S1')), 'c': existing('3', self.tags('S12', 'lab-office')), 'd': existing('4', [])}, 'lab', 'S12')
        self.assertEqual(got, ['a'])
        self.assertEqual(zbx.stale_hosts({'a': existing('1', self.tags('S12'))}, 'lab', None), [])


    def test_without_the_setting_nothing_is_deleted(self):
        """Lab 2.34 §7 (113 Q2): a scenario without `clean_provision` (every scenario but S12; R1 of the office stand) deletes nothing, also when its hosts exist with its own tag."""
        sc = model.load_scenario('S0', self.lab)
        self.assertFalse(sc.clean_provision)
        names = sorted(h['host'] for h in __import__('labsim.gen', fromlist=['x']).hosts_json(sc))
        api = FakeApi({n: existing(str(100 + i), self.tags('S0')) for i, n in enumerate(names)})
        before = {n: h['hostid'] for n, h in api.hosts.items()}
        zbx.provision(api, sc, log=lambda *a: None)
        self.assertFalse([1 for method, params in api.calls if method == 'host.delete'], 'no host is deleted')
        self.assertEqual({n: h['hostid'] for n, h in api.hosts.items() if n in before}, before, 'the host ids are the same before and after')

    def test_the_setting_is_a_boolean(self):
        import yaml, tempfile
        data = yaml.safe_load(open(os.path.join(model.HERE, 'scenarios', 'S12.yaml')))
        data['settings'] = {'clean_provision': 'yes'}
        with self.assertRaises(LabError):
            model.Scenario(data, self.lab)


class InterfaceRule(unittest.TestCase):
    """Lab 2.31 §7 (task 110): the interface discovery rule has no topology type; the lab never sets one and refuses a template that has one."""

    def test_provision_sets_no_topology_type(self):
        lab = model.load_lab(os.path.join(model.HERE, 'lab.yaml'))
        api = FakeApi({})
        zbx.provision(api, model.load_scenario('S0', lab), log=lambda *a: None)
        for method, params in api.calls:
            if not method.endswith('.get'):
                self.assertNotIn('topology_type', str(params), '%s sets a topology type' % method)
            self.assertFalse(method.startswith('discoveryrule.') and method.endswith(('create', 'update')), '%s: the lab changes no discovery rule' % method)

    def test_a_template_with_a_type_on_the_interface_rule_is_refused(self):
        class Api:
            def call(self, method, params):
                return [{'itemid': '1', 'key_': 'net.if.discovery', 'topology_type': '1'}]
        with self.assertRaises(LabError) as caught:
            zbx._check_interface_rule(Api(), '12', 'Network Generic Device by SNMP')
        self.assertIn('has a topology type', str(caught.exception))

    def test_a_template_without_the_interface_rule_is_refused(self):
        class Api:
            def call(self, method, params):
                return []
        with self.assertRaises(LabError):
            zbx._check_interface_rule(Api(), '12', 'T')

    def test_the_masters_find_the_interface_rule_by_its_key(self):
        class Api:
            def call(self, method, params):
                if method == 'host.get':
                    return [{'hostid': '5', 'host': 'R'}]
                if method == 'item.get':
                    return []
                return [{'itemid': '77', 'key_': 'net.if.discovery', 'master_itemid': '0', 'status': '0', 'topology_type': '0'}]
        self.assertEqual(zbx.masters(Api(), ['R'])['R']['ifdisc'], {'itemid': '77'})

    def test_a_run_of_the_rule_is_the_lastcheck_of_its_items(self):
        from labsim import db

        class Conn:
            def cursor(self, dictionary=False):
                return self

            def execute(self, sql, args=()):
                self.sql = sql

            def fetchall(self):
                return [{'lldruleid': 7, 'last': 100}]
        self.assertEqual(db.rule_lastchecks(Conn(), ['7', 8]), {7: 100, 8: 0}, 'a rule that made no item has 0')
        self.assertEqual(db.rule_lastchecks(Conn(), []), {})


class ShowSteps(unittest.TestCase):
    def test_a_show_stops_after_the_step_and_evaluates_nothing(self):
        # run() with show_step: the loop ends after step n; the assertions of the steps are not evaluated (no report entries), the stand is left up
        import inspect
        src = inspect.getsource(runner.run)
        self.assertIn('if show and i > show_step', src)
        self.assertIn("[] if show else step.get('assert')", src)
        self.assertIn('if not show:\n            ctl.down(log)', src)

    def test_the_summary_lines(self):
        class Conn:
            pass
        state = {'links': [{'type': 'physical_link', 'state': 'active'}] * 3 + [{'type': 'physical_link', 'state': 'superseded'}], 'observations': [{'outcome': 'applied'}, {'outcome': 'ambiguous'}, {'outcome': 'ambiguous'}],
                 'devices': ['A', 'B'], 'ports': {'A': ['1', '2'], 'B': ['1']}}
        with mock.patch.object(show.db, 'natural_state', return_value=state):
            lines = show.summary(Conn(), {'status': 'done', 'summary': {'devices_created': 2, 'links_created': 3}}, {'zabbix': {'url': 'http://h/zabbix/ui/api_jsonrpc.php'}})
        self.assertEqual(lines[0], 'Devices: 2, Ports: 3')
        self.assertIn('physical_link active 3', lines[1])
        self.assertIn('ambiguous 2', lines[2])
        self.assertIn('devices_created 2', lines[3])
        self.assertEqual(lines[4], 'topology view: http://h/zabbix/ui/zabbix.php?action=topology.view')

    def test_ingest_only_needs_a_show_that_is_up(self):
        with mock.patch.object(ctl, 'load_state', return_value=None):
            with self.assertRaisesRegex(LabError, 'no show is up'):
                show.ingest_only({}, None)
        with mock.patch.object(ctl, 'load_state', return_value={'mode': 'run', 'devices': {'A': {'pid': os.getpid()}}}):
            with self.assertRaisesRegex(LabError, 'no show is up'):
                show.ingest_only({}, None)


if __name__ == '__main__':
    unittest.main()


class JunctionAssertion(unittest.TestCase):
    DERIVED = {'junctions': [{'device': 'SW17', 'port': '16', 'devices': ['DEMO-PC2', 'DEMO-PC1', 'DEMO-PRN1']}]}

    def check(self, a):
        return runner.evaluate(a, {}, {}, {}, {}, 1, lambda: self.DERIVED)

    def test_the_projection_on_a_port_with_its_devices(self):
        a = {'junction': {'port': 'SW17:16', 'devices': ['DEMO-PC1', 'DEMO-PC2', 'DEMO-PRN1']}}
        self.assertEqual(self.check(a).status, 'pass')
        self.assertEqual(self.check({'junction': {'port': 'SW17:16', 'devices': ['DEMO-PC1', 'DEMO-PC2']}}).status, 'fail')
        self.assertEqual(self.check({'junction': {'port': 'SW17:17', 'devices': ['DEMO-PC1']}}).status, 'fail')

    def test_present_false_means_none_on_that_port(self):
        self.assertEqual(self.check({'junction': {'port': 'SW17:17', 'present': False}}).status, 'pass')
        self.assertEqual(self.check({'junction': {'port': 'SW17:16', 'present': False}}).status, 'fail')

    def test_the_form_is_validated(self):
        model.validate_assertion('S', 0, {'junction': {'port': 'A:1', 'devices': ['B']}})
        with self.assertRaises(LabError):
            model.validate_assertion('S', 0, {'junction': {'port': 'A:1', 'colour': 'red'}})
