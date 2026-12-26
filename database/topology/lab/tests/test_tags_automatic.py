"""Server task 019 part 1 (report server/018 part 3): Zabbix 8.2 returns `automatic` on every tag of `host.get` (selectTags: extend) and refuses it in a tag object of
`host.update` / `host.create` ("unexpected parameter automatic"). The API of this test does the same, and two provisions in a row follow each other as UX1 and UX2 did in 018:
the first one puts `lab.adopted=1` on the adopted hosts, the second one has to keep it and send it back as tag and value only."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from labsim import gen, model, zbx          # noqa: E402
from test_show import FakeApi, existing       # noqa: E402


class StrictApi(FakeApi):
    def call(self, method, params):
        if method in ('host.update', 'host.create'):
            for t in (params.get('tags') or []):
                if set(t) != {'tag', 'value'}:
                    raise zbx.LabError('API %s: Invalid params. Invalid parameter "/1/tags/1": unexpected parameter "%s".' % (method, sorted(set(t) - {'tag', 'value'})[0]))
        out = super().call(method, params)
        if method == 'host.get':
            out = [dict(h, tags=[dict(t, automatic='0') for t in h['tags']]) for h in out]
        return out


class TagsGoBackWithoutAutomatic(unittest.TestCase):
    def setUp(self):
        zbx.CONFIG_SYNC_WAIT = 0
        self.lab = model.load_lab(os.path.join(model.HERE, 'lab.yaml'))
        self.adopt = self.lab.settings['adopt']

    def provision(self, api, sid):
        zbx.provision(api, model.load_scenario(sid, self.lab), log=lambda *a: None)

    def test_the_second_provision_keeps_the_adopted_tag_and_a_persons_tag(self):
        first, second = 'S12', 'S1'
        common = [n for n in self.adopt if n in {h['host'] for h in gen.hosts_json(model.load_scenario(first, self.lab))}
                  and n in {h['host'] for h in gen.hosts_json(model.load_scenario(second, self.lab))}]
        self.assertTrue(common, 'the two scenarios share an adopted host')
        name = common[0]
        api = StrictApi({name: existing('7', [{'tag': 'lab.managed', 'value': '1'}, {'tag': 'lab.stand', 'value': 'lab'}, {'tag': 'lab.scenario', 'value': 'S14'},
                                              {'tag': 'owner', 'value': 'dima'}])})
        self.provision(api, first)             # lab.adopted=1 is added (the base hosts of 018 went through this)
        self.assertIn({'tag': 'lab.adopted', 'value': '1'}, api.hosts[name]['tags'])
        self.provision(api, second)            # the host now carries lab.adopted=1 and has to send it back (the run of 018 that failed)
        self.provision(api, first)
        t = api.hosts[name]['tags']
        self.assertIn({'tag': 'lab.adopted', 'value': '1'}, t)
        self.assertIn({'tag': 'owner', 'value': 'dima'}, t)
        self.assertIn({'tag': 'lab.scenario', 'value': first}, t)
        for h in api.hosts.values():
            for tag in h['tags']:
                self.assertEqual(set(tag), {'tag', 'value'})

    def test_the_old_with_stand_fails_here(self):
        # the check of the check: with_stand as it was in 3ac3a261c9a keeps the keys of the tags it got, so the strict API refuses the second provision
        def old(tags, stand, scenario=None):
            out = [t for t in tags if t['tag'] not in (zbx.TAG, zbx.STAND_TAG, zbx.SCENARIO_TAG)]
            return out + [{'tag': zbx.TAG, 'value': '1'}, {'tag': zbx.STAND_TAG, 'value': stand}] + ([{'tag': zbx.SCENARIO_TAG, 'value': scenario}] if scenario else [])
        name = next(n for n in self.adopt if n in {h['host'] for h in gen.hosts_json(model.load_scenario('S12', self.lab))})
        api = StrictApi({name: existing('7', [{'tag': 'lab.managed', 'value': '1'}, {'tag': 'lab.stand', 'value': 'lab'}, {'tag': 'lab.scenario', 'value': 'S14'}])})
        real = zbx.with_stand
        zbx.with_stand = old
        try:
            self.provision(api, 'S12')
            with self.assertRaises(zbx.LabError) as cm:
                self.provision(api, 'S1')
        finally:
            zbx.with_stand = real
        self.assertIn('unexpected parameter "automatic"', str(cm.exception))


if __name__ == '__main__':
    unittest.main()
