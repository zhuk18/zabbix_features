"""Task 207 part 4: the engines over time (lab/prototype_exp/overtime.py) on fake inputs: no Zabbix, no database, no lab report.

1. `changed only` stops after cycle 1; `full` goes on until the state is the same after two cycles.
2. A dependency replay runs a rule again whose far Port another rule claimed (and the changed-only replay does not).
3. Lifetime 1 keeps a link one step after its last report; lifetime 0 does not.
4. P1 gives every reporter its own copy of a neighbor; P2 one Device.
5. The same inputs and the same order give the same result; the 24 orders are 24.

Run from database/topology/lab/:  python3 -m unittest discover -s tests
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXP = os.path.join(HERE, 'prototype_exp')
sys.path.insert(0, EXP)
os.environ.setdefault('TOPOLOGY_SPECS', '/media/sf_topology-specs')

import adapter  # noqa: E402
import orders as O  # noqa: E402
import overtime as T  # noqa: E402

CH_A, CH_B, CH_C = 'aa:00:00:00:00:01', 'bb:00:00:00:00:02', 'cc:00:00:00:00:03'


def ports(chassis, names):
    return [{'if_index': i, 'name': n, 'descr': n, 'if_type': '6', 'mac': chassis[:-2] + '%02x' % i, 'admin_status': '1', 'oper_status': '1', 'speed': '1000',
             'loc_chassis': chassis, 'loc_chassis_type': 'macAddress'} for i, n in enumerate(names, 1)]


def lldp(chassis, loc_num, loc_name, rem_chassis, rem_name, rem_port):
    return {'loc_port_num': loc_num, 'loc_port_id': loc_name, 'loc_port_id_type': 'interfaceName', 'loc_port_desc': loc_name, 'rem_chassis': rem_chassis,
            'rem_chassis_type': 'macAddress', 'rem_sysname': rem_name, 'rem_port': rem_port, 'rem_port_type': 'interfaceName', 'loc_chassis': chassis,
            'loc_chassis_type': 'macAddress', 'source': 'lldp'}


def host(name, chassis, ip, port_names, neighbors):
    rules = {'device': [{'loc_chassis': chassis, 'loc_chassis_type': 'macAddress', 'loc_sysname': name}], 'ports': ports(chassis, port_names), 'lldp': neighbors, 'cdp': []}
    return adapter.host_dict(name, rules, ip)


def network(with_link=True):
    """A and B, cabled A:g1 - B:g1; both report it. A third host C is not cabled."""
    a = host('A', CH_A, '192.0.2.1', ['g1', 'g2'], [lldp(CH_A, 1, 'g1', CH_B, 'B', 'g1')] if with_link else [])
    b = host('B', CH_B, '192.0.2.2', ['g1', 'g2'], [lldp(CH_B, 1, 'g1', CH_A, 'A', 'g1')] if with_link else [])
    c = host('C', CH_C, '192.0.2.3', ['g1'], [])
    return [a, b, c]


def step(n, hosts):
    return {'step': n, 'note': '', 'hosts': hosts, 'run': {'devices': [], 'ports': {}, 'links': [], 'represented_by': {}}, 'observations': [], 'links': [], 'ids': {}}


def rules_of(steps):
    return sorted({(h['sysName'], k) for s in steps for h in s['hosts'] for k in h['_rules']})


class Modes(unittest.TestCase):
    def setUp(self):
        self.steps = [step(0, network())]
        self.order = O.orders(rules_of(self.steps))['neighbors first']      # the neighbors are processed before the Ports that they name: pseudo Ports to repair

    def lineage(self, mode, flags=None, steps=None, order=None, lifetime=0, trace=None):
        flags = dict(T.LADDER)['+obs'] if flags is None else flags
        steps = steps or self.steps
        return T.run_lineage(steps, flags, lifetime, mode, order or self.order, trace)

    def test_changed_only_stops_after_cycle_one_and_full_replay_goes_on(self):
        changed = self.lineage('changed')[0]
        self.assertEqual((changed['cycles'], changed['status'], changed['rules_run']), (1, 'one cycle', 12))
        full = self.lineage('full')[0]
        self.assertEqual(full['status'], 'fixed')
        self.assertGreaterEqual(full['cycles'], 1)
        self.assertGreater(full['rules_run'], 12)       # a second cycle at least, to see that nothing changes

    def test_changed_only_runs_nothing_when_no_rows_changed(self):
        steps = [step(0, network()), step(1, network())]
        rec = self.lineage('changed', steps=steps)
        self.assertEqual((rec[0]['rules_run'], rec[1]['rules_run']), (12, 0))
        self.assertEqual(rec[0]['sig'], rec[1]['sig'])

    def test_changed_only_runs_the_rules_whose_rows_changed(self):
        steps = [step(0, network()), step(1, network(with_link=False))]
        trace = []
        self.lineage('changed', steps=steps, trace=trace)
        self.assertEqual(sorted(r for s, c, r in trace if s == 1), [('A', 'lldp'), ('B', 'lldp')])

    def test_dependency_replay_runs_a_rule_again_whose_far_port_was_claimed(self):
        # A.lldp comes first: it makes B's Device and a pseudo Port `g1` on it; B.ports then claims that Port (the same Port object takes the if_index and loses `pseudo`)
        order = [('A', 'device'), ('A', 'lldp'), ('A', 'ports'), ('B', 'ports'), ('B', 'device'), ('B', 'lldp'), ('C', 'device'), ('C', 'ports'), ('C', 'lldp'), ('A', 'cdp'), ('B', 'cdp'),
                 ('C', 'cdp')]
        trace = []
        rec = self.lineage('dependency', order=order, trace=trace)[0]
        second_cycle = [r for s, c, r in trace if c == 2]
        self.assertGreaterEqual(rec['cycles'], 2)
        self.assertIn(('A', 'lldp'), second_cycle)                  # it references the Port that B.ports changed
        self.assertNotIn(('C', 'ports'), second_cycle)             # nothing it references changed
        self.assertEqual(rec['status'], 'fixed')
        single = self.lineage('changed', order=order)[0]
        self.assertEqual(single['cycles'], 1)

    def test_the_same_inputs_and_order_give_the_same_result(self):
        a = self.lineage('full')
        b = self.lineage('full')
        self.assertEqual([r['sig'] for r in a], [r['sig'] for r in b])


class Lifetime(unittest.TestCase):
    """A link that its rules stop reporting: lifetime 0 deletes it in that step, lifetime 1 one step later."""

    def run_steps(self, lifetime):
        steps = [step(0, network()), step(1, network(with_link=False)), step(2, network(with_link=False))]
        order = O.orders(rules_of(steps))['reporter order']
        return [r['links'] for r in T.run_lineage(steps, dict(T.LADDER)['+obs'], lifetime, 'full', order)]

    def test_lifetime_zero_deletes_the_link_in_the_step_it_is_not_reported(self):
        self.assertEqual(self.run_steps(0), [1, 0, 0])

    def test_lifetime_one_keeps_the_link_one_step_after_its_last_report(self):
        self.assertEqual(self.run_steps(1), [1, 1, 0])

    def test_a_link_that_is_reported_again_is_not_lost(self):
        steps = [step(0, network()), step(1, network(with_link=False)), step(2, network())]
        order = O.orders(rules_of(steps))['reporter order']
        links = [r['links'] for r in T.run_lineage(steps, dict(T.LADDER)['+obs'], 1, 'full', order)]
        self.assertEqual(links, [1, 1, 1])


class Ownership(unittest.TestCase):
    def devices(self, variant):
        steps = [step(0, network())]
        order = O.orders(rules_of(steps))['reporter order']
        return T.run_lineage(steps, dict(T.LADDER)[variant], 0, 'full', order)[0]['devices']

    def test_p1_gives_every_rule_its_own_copy_of_a_neighbor_p2_one_device(self):
        # A and B see each other: P2 has 3 Devices (A, B, C); P1 has A, B, C and a copy of B made by A's rule and a copy of A made by B's rule
        self.assertEqual(self.devices('P2'), 3)
        self.assertEqual(self.devices('P1'), 5)

    def test_the_24_orders(self):
        o = O.orders(rules_of([step(0, network())]))
        self.assertEqual(len(o), 24)
        self.assertEqual(len({tuple(v) for v in o.values()}), 24)
        self.assertEqual(sorted(o['reverse']), sorted(o['reporter order']))


if __name__ == '__main__':
    unittest.main()
