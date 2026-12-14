"""Task 211 part 3: the variant "+supersede" (lab/prototype_exp/supersede.py) on fake inputs: no Zabbix, no database, no lab report.

1. replacement by the same rule: a cable moved on the port of A from B to C: with lifetime 1 "+obs" keeps the old link as a double on the port, "+supersede" deletes it at once (class `superseded_both`).
2. replacement by the rule of the other end: A and B report nothing, C reports the new link on A:g1: the old link is owned by A.lldp and B.lldp, the deletion is a cross-owner write.
3. replacement by CDP after LLDP on one port: A reported B by LLDP, now reports C by CDP only.
4. a neighbor that disappears with nothing new on the port is kept for the lifetime (and deleted at lifetime 0): "+supersede" does not shorten it.

Run from database/topology/lab/:  python3 -m unittest discover -s tests
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_prototype_overtime as F  # noqa: E402  (the fake hosts and steps of the task 207 tests)

import supersede as S  # noqa: E402
import adapter  # noqa: E402

AB = ('A:g1', 'B:g1')
AC = ('A:g1', 'C:g1')


def lineage(variant, steps, runs, lifetime):
    return S.lineage(('FAKE', variant, lifetime, 'full', 'reporter order'), steps, runs)


def moved_same_rule():
    a1 = F.host('A', F.CH_A, '192.0.2.1', ['g1', 'g2'], [F.lldp(F.CH_A, 1, 'g1', F.CH_C, 'C', 'g1')])
    c1 = F.host('C', F.CH_C, '192.0.2.3', ['g1'], [F.lldp(F.CH_C, 1, 'g1', F.CH_A, 'A', 'g1')])
    b1 = F.host('B', F.CH_B, '192.0.2.2', ['g1', 'g2'], [])
    return F.step(1, [a1, b1, c1])


class Supersede(unittest.TestCase):
    runs_moved = [({AB}, {AB}, {}, set()), ({AC}, {AC}, {}, {AB})]

    def test_replacement_by_the_same_rule(self):
        steps = [F.step(0, F.network()), moved_same_rule()]
        obs, sup = lineage('+obs', steps, self.runs_moved, 1), lineage('+supersede', steps, self.runs_moved, 1)
        self.assertEqual(obs[1]['classes'], {'match_active': 1, 'double_on_port': 1})
        self.assertEqual(sup[1]['classes'], {'match_active': 1, 'superseded_both': 1})
        self.assertTrue(sup[1]['equal_a'])
        self.assertFalse(obs[1]['equal_a'])
        # lifetime 0 has nothing to supersede: the same for both
        self.assertEqual(lineage('+supersede', steps, self.runs_moved, 0)[1]['classes'], lineage('+obs', steps, self.runs_moved, 0)[1]['classes'])

    def test_replacement_by_the_rule_of_the_other_end(self):
        a1 = F.host('A', F.CH_A, '192.0.2.1', ['g1', 'g2'], [])
        b1 = F.host('B', F.CH_B, '192.0.2.2', ['g1', 'g2'], [])
        c1 = F.host('C', F.CH_C, '192.0.2.3', ['g1'], [F.lldp(F.CH_C, 1, 'g1', F.CH_A, 'A', 'g1')])
        steps = [F.step(0, F.network()), F.step(1, [a1, b1, c1])]
        sup = lineage('+supersede', steps, self.runs_moved, 1)
        self.assertEqual(lineage('+obs', steps, self.runs_moved, 1)[1]['classes'], {'match_active': 1, 'double_on_port': 1})
        self.assertEqual(sup[1]['classes'], {'match_active': 1, 'superseded_both': 1})
        # the link was owned by A.lldp and B.lldp, C.lldp deletes it: one cross-owner write
        self.assertEqual(sup[1]['writes'], 1)

    def test_replacement_by_cdp_after_lldp(self):
        cdp_row = dict(F.lldp(F.CH_A, 1, 'g1', F.CH_C, 'C', 'g1'), source='cdp')
        rules = {'device': [{'loc_chassis': F.CH_A, 'loc_chassis_type': 'macAddress', 'loc_sysname': 'A'}], 'ports': F.ports(F.CH_A, ['g1', 'g2']), 'lldp': [], 'cdp': [cdp_row]}
        a1 = adapter.host_dict('A', rules, '192.0.2.1')
        b1 = F.host('B', F.CH_B, '192.0.2.2', ['g1', 'g2'], [])
        c1 = F.host('C', F.CH_C, '192.0.2.3', ['g1'], [])
        steps = [F.step(0, F.network()), F.step(1, [a1, b1, c1])]
        obs, sup = lineage('+obs', steps, self.runs_moved, 1), lineage('+supersede', steps, self.runs_moved, 1)
        self.assertGreaterEqual(obs[1]['classes'].get('double_on_port', 0), 1)
        self.assertNotIn('double_on_port', sup[1]['classes'])

    def test_a_neighbor_that_disappears_is_kept_for_the_lifetime(self):
        steps = [F.step(0, F.network()), F.step(1, F.network(with_link=False)), F.step(2, F.network(with_link=False))]
        runs = [({AB}, {AB}, {}, set()), ({AB}, set(), {AB: 1}, set()), ({AB}, set(), {AB: 2}, set())]
        for variant in ('+obs', '+supersede'):
            r1, r0 = lineage(variant, steps, runs, 1), lineage(variant, steps, runs, 0)
            self.assertEqual(r1[1]['classes'], {'match_active': 1})       # kept as lost, nothing new on the port
            self.assertEqual(r1[2]['classes'], {'retention_lost': 1})     # the lifetime is over
            self.assertEqual(r0[1]['classes'], {'retention_lost': 1})
            self.assertEqual(r1[1]['writes'], 0)


if __name__ == '__main__':
    unittest.main()
