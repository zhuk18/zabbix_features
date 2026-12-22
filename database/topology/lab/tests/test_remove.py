"""Task 200 (lab spec 2.49 §2): no path of the lab deletes an adopted host, and `labsim remove <scenario>` selects hosts by the device names of the scenario, never by a tag alone."""
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from labsim import bench, corpus, gen, model, zbx          # noqa: E402
from test_show import FakeApi, existing                      # noqa: E402

ADOPTED_NAME = 'Router1'       # in settings.adopt of lab.yaml and a host of S12


def tags(scenario='S12', stand='lab', adopted=False):
    return ([{'tag': 'lab.managed', 'value': '1'}, {'tag': 'lab.stand', 'value': stand}] + ([{'tag': 'lab.scenario', 'value': scenario}] if scenario else [])
            + ([{'tag': 'lab.adopted', 'value': '1'}] if adopted else []))


class Base(unittest.TestCase):
    def setUp(self):
        zbx.CONFIG_SYNC_WAIT = 0
        self.lab = model.load_lab(os.path.join(model.HERE, 'lab.yaml'))
        self.sc = model.load_scenario('S12', self.lab)
        self.names = sorted(h['host'] for h in gen.hosts_json(self.sc))
        self.own = next(n for n in self.names if n not in self.lab.settings['adopt'])
        self.assertIn(ADOPTED_NAME, self.names)
        self.assertIn(ADOPTED_NAME, self.lab.settings['adopt'])

    def deleted(self, api):
        return sorted(h for method, params in api.calls if method == 'host.delete' for h in params)


class AdoptedIsNeverDeleted(Base):
    def test_clean_provision_leaves_an_adopted_host_with_the_scenario_tag(self):
        for what, host in (('the tag lab.adopted=1', existing('7', tags(adopted=True))), ('the name in settings.adopt', existing('7', tags()))):
            api = FakeApi({ADOPTED_NAME: host})
            zbx.provision(api, self.sc, log=lambda *a: None)
            self.assertNotIn('7', self.deleted(api), 'adopted by %s: clean_provision does not delete it' % what)
            self.assertEqual(api.hosts[ADOPTED_NAME]['hostid'], '7')

    def test_clean_provision_still_deletes_a_host_of_the_scenario_that_is_not_adopted(self):
        api = FakeApi({self.own: existing('8', tags())})
        zbx.provision(api, self.sc, log=lambda *a: None)
        self.assertIn('8', self.deleted(api))

    def test_the_tag_alone_protects_a_host_that_is_not_in_the_adopt_list(self):
        api = FakeApi({self.own: existing('9', tags(adopted=True))})
        zbx.provision(api, self.sc, log=lambda *a: None)
        self.assertNotIn('9', self.deleted(api))

    def test_prune_leaves_an_adopted_host(self):
        api = FakeApi({'zz-adopted-by-tag': existing('50', tags(adopted=True)), 'Switch2': existing('51', tags()), 'zz-stale': existing('52', tags())})
        zbx.provision(api, self.sc, prune=True, log=lambda *a: None)
        self.assertEqual(self.deleted(api), ['52'], 'only the stale host that is not adopted is pruned')

    def test_the_corpus_and_the_bench_leave_an_adopted_host(self):
        api = FakeApi({'zz-a': existing('60', tags(adopted=True)), 'zz-b': existing('61', tags()), 'Switch1': existing('62', tags())})
        corpus.delete_hosts(api, ['zz-a', 'zz-b', 'Switch1'], lambda *a: None, ('Switch1',))
        self.assertEqual(self.deleted(api), ['61'])

        class BenchApi(FakeApi):
            def call(self, method, params):
                if method == 'host.get':
                    self.calls.append((method, params))
                    return [dict(h, host=n) for n, h in self.hosts.items()]
                if method in ('hostgroup.get',):
                    return []
                return super().call(method, params)
        api = BenchApi({'zz-a': existing('70', tags('B1', 'bench', adopted=True)), 'zz-b': existing('71', tags('B1', 'bench')), 'UPS1': existing('72', tags('B1', 'bench'))})
        bench.remove(api, lambda *a: None, ('UPS1',))
        self.assertEqual(self.deleted(api), ['71'])


class ExportApi(FakeApi):
    def call(self, method, params):
        if method == 'configuration.export':
            return '{}'
        return super().call(method, params)


class AdoptedTag(Base):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sc.states[0].settings['export_dir'] = self.tmp.name          # the export of an adopted host goes to a temporary directory, never to ~/work/lab-backup

    def test_a_host_that_provision_adopts_gets_the_tag(self):
        api = ExportApi({ADOPTED_NAME: existing('7', [])})
        zbx.provision(api, self.sc, log=lambda *a: None)
        self.assertIn({'tag': 'lab.adopted', 'value': '1'}, api.hosts[ADOPTED_NAME]['tags'])

    def test_a_host_adopted_before_the_tag_gets_it_at_the_next_provision_and_keeps_it(self):
        api = FakeApi({ADOPTED_NAME: existing('7', tags())})
        zbx.provision(api, self.sc, log=lambda *a: None)
        self.assertIn({'tag': 'lab.adopted', 'value': '1'}, api.hosts[ADOPTED_NAME]['tags'])
        other = model.load_scenario('S1', self.lab)
        if ADOPTED_NAME in {h['host'] for h in gen.hosts_json(other)}:
            zbx.provision(api, other, log=lambda *a: None)
            t = api.hosts[ADOPTED_NAME]['tags']
            self.assertIn({'tag': 'lab.adopted', 'value': '1'}, t)
            self.assertIn({'tag': 'lab.scenario', 'value': 'S1'}, t)

    def test_the_tags_that_stay_go_back_without_automatic(self):
        # tag.get gives `automatic` on every tag; host.update refuses it (a run of S15 failed on it: "unexpected parameter automatic")
        t = [dict(x, automatic='0') for x in tags('UX3', adopted=True)] + [{'tag': 'owner', 'value': 'dima', 'automatic': '0'}]
        api = FakeApi({ADOPTED_NAME: existing('7', t)})
        zbx.provision(api, self.sc, log=lambda *a: None)
        sent = [p['tags'] for m, p in api.calls if m == 'host.update' and 'tags' in p]
        self.assertTrue(sent)
        for tl in sent:
            self.assertTrue(all(set(x) == {'tag', 'value'} for x in tl), tl)
        self.assertIn({'tag': 'lab.adopted', 'value': '1'}, api.hosts[ADOPTED_NAME]['tags'])
        self.assertIn({'tag': 'owner', 'value': 'dima'}, api.hosts[ADOPTED_NAME]['tags'])

    def test_a_host_that_is_not_adopted_gets_no_tag(self):
        api = FakeApi({})
        zbx.provision(api, self.sc, log=lambda *a: None)
        for h in api.hosts.values():
            self.assertNotIn({'tag': 'lab.adopted', 'value': '1'}, h['tags'])


class Remove(Base):
    def run_remove(self, hosts, yes):
        api = FakeApi(hosts)
        out = io.StringIO()
        zbx.remove(api, self.sc, yes=yes, log=lambda m: out.write(m + '\n'))
        return api, out.getvalue()

    def test_an_adopted_host_with_the_scenario_tag_is_not_deleted(self):
        api, text = self.run_remove({ADOPTED_NAME: existing('7', tags()), 'Switch1': existing('8', tags(adopted=True)), self.own: existing('9', tags())}, yes=True)
        self.assertEqual(self.deleted(api), ['9'])
        self.assertNotIn(ADOPTED_NAME, text)
        self.assertNotIn('Switch1', text)

    def test_a_host_of_the_scenario_without_adoption_is_deleted_with_yes(self):
        api, text = self.run_remove({self.own: existing('9', tags())}, yes=True)
        self.assertEqual(self.deleted(api), ['9'])
        self.assertIn(self.own, text)
        self.assertIn('192.0.2.2', text)

    def test_a_host_of_another_stand_with_the_same_name_is_not_deleted(self):
        api, text = self.run_remove({self.own: existing('9', tags(stand='lab-office'))}, yes=True)
        self.assertEqual(self.deleted(api), [])

    def test_a_host_without_the_lab_tag_is_not_deleted(self):
        api, text = self.run_remove({self.own: existing('9', [])}, yes=True)
        self.assertEqual(self.deleted(api), [])

    def test_a_tagged_host_that_the_scenario_does_not_make_is_not_deleted(self):
        api, text = self.run_remove({'zz-other': existing('9', tags())}, yes=True)
        self.assertEqual(self.deleted(api), [])
        self.assertEqual([c for c in api.calls if c[0] == 'host.get'][0][1]['filter']['host'], self.names, 'the selector is the device names of the scenario')

    def test_without_yes_nothing_is_deleted_and_the_list_is_printed(self):
        api, text = self.run_remove({self.own: existing('9', tags())}, yes=False)
        self.assertEqual(self.deleted(api), [])
        self.assertIn(self.own, text)
        self.assertIn('hostid 9', text)
        self.assertIn('--yes', text)


class Command(unittest.TestCase):
    def test_the_command_lists_without_yes_and_never_deletes(self):
        from labsim import __main__ as cli
        calls = []

        class Api:
            def __init__(self, url, token=None):
                pass

            def call(self, method, params):
                calls.append(method)
                return []
        with mock.patch.object(zbx, 'Api', Api), redirect_stdout(io.StringIO()):
            cli.main(['remove', 'S12'])
        self.assertNotIn('host.delete', calls)
        self.assertIn('host.get', calls)


if __name__ == '__main__':
    unittest.main()
