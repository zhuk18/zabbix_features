"""How `freshness_seconds` makes the stored data old (server/060), the `wait` forms
(topology-4-lab-simulator.md "Scenario format") and the assertions that read derived state (stale, contradiction, badge).
No Zabbix, no database: a fake cursor and a fake helper.

Run from database/topology/lab/:  python3 -m unittest discover -s tests
"""
import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import fixture_run  # noqa: E402
from labsim import db, model, runner  # noqa: E402
from labsim.model import LabError  # noqa: E402
from test_gen import BASE  # noqa: E402


class FakeCursor:
    def __init__(self, log):
        self.log, self.rowcount = log, 2

    def execute(self, sql, args=()):
        self.log.append((sql, args))

    def fetchall(self):
        return [(7,), (8,)]


class AgeData(unittest.TestCase):
    """server/060: `freshness_seconds` makes what is stored older by 7 days minus the value."""

    def test_the_stored_times_move_back_by_seven_days_minus_the_value(self):
        sql = []

        class Conn:
            def cursor(self):
                return FakeCursor(sql)

        aged = db.age_topo(Conn(), 60)
        self.assertEqual(aged, {'seconds': 604740, 'rows': {'snapshots': 2, 'observations': 2, 'links': 2, 'devices': 2}})
        changes = [(q, a) for q, a in sql if q.startswith('UPDATE')]
        self.assertTrue(all(set(a) == {604740} for _, a in changes))
        self.assertEqual(len(changes), 2 + 2 * len(db.SEEN_KEYS), 'snapshots, observations, and every time of a link and of a Device')
        self.assertFalse([q for q, _ in changes if 'topo_lld_row' in q], 'the rows of the snapshots stay: a lost row lives on from them')

    def test_a_fixture_ages_only_a_load_that_is_old(self):
        self.assertEqual(fixture_run.aged(1000, 1000, 60), 1000)
        self.assertEqual(fixture_run.aged(940, 1000, 60), 940)
        self.assertEqual(fixture_run.aged(1000 - 3600, 1000, 60), 1000 - 3600 - 604740)
        self.assertEqual(fixture_run.aged(1000 - 3600, 1000, None), 1000 - 3600)


def scenario(**extra):
    data = {'id': 'T', 'steps': [{'id': 0, 'assert': []}]}
    data.update(extra)
    return model.Scenario(data, model.Lab(copy.deepcopy(BASE)))


class ScenarioFormat(unittest.TestCase):
    def test_freshness_seconds(self):
        self.assertIsNone(scenario().freshness_seconds)
        self.assertEqual(scenario(settings={'freshness_seconds': 60}).freshness_seconds, 60)
        for bad in (59, 0, '60', 60.5, True):
            with self.assertRaisesRegex(LabError, 'freshness_seconds'):
                scenario(settings={'freshness_seconds': bad})

    def test_freshness_seconds_of_a_step(self):
        # lab spec 8.5 (2.28, task 105): a step key, a whole number of at least 60
        scenario(steps=[{'id': 0}, {'id': 1, 'freshness_seconds': 180}])
        for bad in (59, 0, '180', 60.5, True):
            with self.assertRaisesRegex(LabError, 'step 1: freshness_seconds'):
                scenario(steps=[{'id': 0}, {'id': 1, 'freshness_seconds': bad}])

    def test_d1_sets_the_threshold_at_steps_5_and_9_only(self):
        s = model.load_scenario('D1', model.load_lab(model.lab_file_of_scenario('D1')))
        self.assertIsNone(s.freshness_seconds, 'no scenario setting: steps 0-4 do not fade')
        # server/060: the stored data is made older once per step with the key; step 9 waits for SW17 to become old again
        self.assertEqual({i: step['freshness_seconds'] for i, step in enumerate(s.steps) if 'freshness_seconds' in step}, {5: 180, 9: 180})

    def test_the_runner_ages_the_data_when_the_step_runs(self):
        import inspect
        from labsim import runner
        src = inspect.getsource(runner.run)
        self.assertIn("step.get('freshness_seconds')", src)
        self.assertLess(src.index('db.age_topo('), src.index("step.get('delay')"), 'before the delay of the step')
        self.assertIn('if stale_after is None and i == 1:', src, 'the key of the scenario ages once, at step 1')
        self.assertIn("if show and i > show_step", src, 'show --step n runs the steps 0..n, so the key applies when step <= n')

    def test_wait_forms(self):
        for ok in ({'seconds': 90}, {'unsupported': ['A'], 'timeout': 120}, {'unsupported': ['A'], 'seconds': 5}):
            scenario(steps=[{'id': 0, 'wait': ok}])
        for bad in ({'seconds': -1}, {'seconds': 'x'}, {'sec': 5}, {'seconds': True}, 90):
            with self.assertRaisesRegex(LabError, 'wait'):
                scenario(steps=[{'id': 0, 'wait': bad}])

    def test_assertion_keys(self):
        import yaml
        ok = [{'badge': {'node': 'UPS1', 'present': False}}, {'link': ['A:p', 'B'], 'state': 'stale'}, {'pending': 'x'},
              {'observation': {'reporter': 'A', 'port': 'p'}, 'outcome': 'applied', 'precision_lower': True}]
        scenario(steps=[{'id': 0, 'assert': ok}])
        # the YAML 1.1 surprise: an unquoted `on` key is the boolean True
        surprise = yaml.safe_load('badge: {on: UPS1, present: false}')
        self.assertIn(True, surprise['badge'])
        for bad, msg in ((surprise, 'not a string'), ({'badge': {'node': 'U', 'on': 'U'}}, "unknown key 'on'"),
                         ({'badge': {'on': 'U'}}, "unknown key 'on'"), ({'link': ['A', 'B'], 'sate': 'active'}, "unknown key 'sate'"),
                         ({'nothing': 1}, 'exactly one'), ({'badge': {}, 'pending': 'x'}, 'exactly one'), ('badge', 'mapping')):
            with self.assertRaisesRegex(LabError, msg):
                scenario(steps=[{'id': 0, 'assert': [bad]}])

    def test_shipped_scenarios_load(self):
        for sid in ('S0', 'S1', 'S2', 'S3', 'S4'):
            model.load_scenario(sid)

    def test_s4_loads(self):
        s = model.load_scenario('S4')
        self.assertEqual(s.freshness_seconds, 60)
        self.assertEqual(s.steps[1]['wait'], {'seconds': 90})


def link(id_, ends, state='active', type_='physical_link'):
    # the structured ends of db.natural_state(): the Device (here its name is its node id) and the port of each end
    return {'id': id_, 'type': type_, 'ends': ends, 'discovered_via': 'lldp', 'state': state, 'far_port_reason': None, 'attrs': {},
            'end_devices': [e.split(':', 1)[0] for e in ends], 'end_ports': [e.split(':', 1)[1] if ':' in e else None for e in ends]}


def devices_of(links):
    names = sorted({d for l in links for d in l['end_devices']})
    return [{'id': n, 'sysname': n, 'chassis_id': None, 'mac': None} for n in names]


STATE = {'links': [link(1, ['Switch1:Gi0/4', 'Printer1:Gi0/1']), link(2, ['Router1:Gi0/1', 'UPS1:eth0']),
                   link(3, ['Switch1:Gi0/5', 'Printer1:Gi0/1'], 'superseded')], 'observations': []}
STATE['device_nodes'] = devices_of(STATE['links'])
DERIVED = {'links': [{'edge_id': '1', 'stale': True, 'superseded_at': None}, {'edge_id': '2', 'stale': False, 'superseded_at': None},
                     {'edge_id': '3', 'stale': True, 'superseded_at': 5}],
           'contradictions': [{'edge_id': '2', 'contradicted': True, 'hidden_neighbors': ['Printer1', 'Switch2'],
                               'acknowledged_neighbors': []}],
           'badges': {'Printer1': ['2'], 'Switch2': ['2']}}


def ev(a, derived=DERIVED):
    return runner.evaluate(a, STATE, {}, {}, {}, 0, lambda: derived)


class DerivedAssertions(unittest.TestCase):
    def test_stale(self):
        self.assertEqual(ev({'link': ['Switch1:Gi0/4', 'Printer1'], 'state': 'stale'}).status, 'pass')
        self.assertEqual(ev({'link': ['Router1:Gi0/1', 'UPS1'], 'state': 'stale'}).status, 'fail')
        self.assertEqual(ev({'link': ['Switch1:Gi0/5', 'Printer1'], 'state': 'stale'}).status, 'fail', 'a superseded link is not "stale"')

    def test_stale_flag_with_a_state(self):
        self.assertEqual(ev({'link': ['Router1:Gi0/1', 'UPS1'], 'state': 'active', 'stale': False}).status, 'pass')
        self.assertEqual(ev({'link': ['Switch1:Gi0/4', 'Printer1'], 'state': 'active', 'stale': False}).status, 'fail')
        self.assertEqual(ev({'link': ['Switch1:Gi0/4', 'Printer1'], 'state': 'active', 'stale': True}).status, 'pass')

    def test_the_helper_is_not_called_without_need(self):
        def boom():
            raise AssertionError('the helper must not be called')
        r = runner.evaluate({'link': ['Router1:Gi0/1', 'UPS1'], 'state': 'active'}, STATE, {}, {}, {}, 0, boom)
        self.assertEqual(r.status, 'pass')

    def test_contradiction(self):
        a = {'contradiction': {'link': ['Router1:Gi0/1', 'UPS1:eth0'], 'hidden_neighbors': ['Switch2', 'Printer1']}}
        self.assertEqual(ev(a).status, 'pass')
        a['contradiction']['hidden_neighbors'] = ['Printer1']
        self.assertEqual(ev(a).status, 'fail')
        self.assertEqual(ev({'contradiction': {'link': ['Switch1:Gi0/4', 'Printer1'], 'hidden_neighbors': []}}).status, 'pass')
        self.assertEqual(ev({'contradiction': {'link': ['Router1:Gi0/1', 'UPS1'], 'hidden_neighbors': []}}).status, 'fail')
        self.assertEqual(ev({'contradiction': {'link': ['A:x', 'B:y'], 'hidden_neighbors': []}}).status, 'fail', 'no such link')

    def test_badge(self):
        self.assertEqual(ev({'badge': {'node': 'Printer1', 'present': True}}).status, 'pass')
        self.assertEqual(ev({'badge': {'node': 'UPS1', 'present': False}}).status, 'pass')
        self.assertEqual(ev({'badge': {'node': 'UPS1', 'present': True}}).status, 'fail')
        self.assertEqual(ev({'badge': {'node': 'Printer1', 'present': False}}).status, 'fail')

    def test_no_assertion_is_pending_any_more(self):
        for a in ({'link': ['Switch1:Gi0/4', 'Printer1'], 'state': 'stale'}, {'badge': {'node': 'UPS1', 'present': False}},
                  {'contradiction': {'link': ['Router1:Gi0/1', 'UPS1'], 'hidden_neighbors': ['Printer1', 'Switch2']}}):
            self.assertNotEqual(ev(a).status, 'pending')


if __name__ == '__main__':
    unittest.main()
