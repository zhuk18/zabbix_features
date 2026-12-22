"""Task 209 part 3: the classes of a link difference (lab/prototype_exp/lifecycle.py) on fake inputs: no Zabbix, no database, no lab report.

1. retention: a neighbor is not reported any more, nothing else is on the port: the run keeps the link stale; the engine with lifetime 0 has `retention_lost`, with lifetime 1 `match_active`
   at the first step without a report and `retention_lost` again at the second.
2. replacement by the rule that reported the old link: a cable moved to another neighbor on the same port: the run superseded the old link; lifetime 0 `superseded_both`, lifetime 1 `double_on_port`.
3. replacement by another rule: the old link was reported by A and B, the new one only by C (the other end): `double_on_port` with other owners; lifetime 0 `superseded_both`.
4. the relaxed rate (b): a stale link older than the lifetime counts as deleted.

Run from database/topology/lab/:  python3 -m unittest discover -s tests
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_prototype_overtime as F  # noqa: E402  (the fake hosts and steps of the task 207 tests)

import lifecycle as L  # noqa: E402

AB = ('A:g1', 'B:g1')
AC = ('A:g1', 'C:g1')


def lineage(steps, runs, lifetime):
    return L.lineage(('FAKE', '+obs', lifetime, 'full', 'reporter order'), steps, runs)


def rules(steps):
    return F.rules_of(steps)


class Classes(unittest.TestCase):
    def setUp(self):
        # lifecycle.lineage reads the orders by name from orders(rules)
        pass

    def test_retention(self):
        steps = [F.step(0, F.network()), F.step(1, F.network(with_link=False)), F.step(2, F.network(with_link=False))]
        runs = [({AB}, {AB}, {}, set()), ({AB}, set(), {AB: 1}, set()), ({AB}, set(), {AB: 2}, set())]
        r0, r1 = lineage(steps, runs, 0), lineage(steps, runs, 1)
        self.assertEqual(r0[0]['classes'], {'match_active': 1})
        self.assertEqual(r0[1]['classes'], {'retention_lost': 1})
        self.assertEqual(r1[1]['classes'], {'match_active': 1})
        self.assertEqual(r1[2]['classes'], {'retention_lost': 1})
        # the relaxed run (b): age 1 <= lifetime 1 stays, age 2 is deleted
        self.assertEqual([x['equal_a'] for x in r1], [True, True, False])
        self.assertEqual([x['equal_b'] for x in r1], [True, True, True])
        self.assertEqual([x['equal_b'] for x in r0], [True, True, True])

    def moved(self):
        a1 = F.host('A', F.CH_A, '192.0.2.1', ['g1', 'g2'], [F.lldp(F.CH_A, 1, 'g1', F.CH_C, 'C', 'g1')])
        c1 = F.host('C', F.CH_C, '192.0.2.3', ['g1'], [F.lldp(F.CH_C, 1, 'g1', F.CH_A, 'A', 'g1')])
        b1 = F.host('B', F.CH_B, '192.0.2.2', ['g1', 'g2'], [])
        return F.step(1, [a1, b1, c1])

    def test_replacement_by_the_same_rule(self):
        steps = [F.step(0, F.network()), self.moved()]
        runs = [({AB}, {AB}, {}, set()), ({AC}, {AC}, {}, {AB})]
        r0, r1 = lineage(steps, runs, 0), lineage(steps, runs, 1)
        self.assertEqual(r0[1]['classes'], {'match_active': 1, 'superseded_both': 1})
        self.assertEqual(r1[1]['classes'], {'match_active': 1, 'double_on_port': 1})
        self.assertTrue(r0[1]['equal_a'])
        self.assertFalse(r1[1]['equal_a'])

    def test_replacement_by_another_rule(self):
        # A and B stop reporting; only C reports A:g1 (the other end of the new cable): the old link was owned by A.lldp and B.lldp, the new one by C.lldp
        a1 = F.host('A', F.CH_A, '192.0.2.1', ['g1', 'g2'], [])
        b1 = F.host('B', F.CH_B, '192.0.2.2', ['g1', 'g2'], [])
        c1 = F.host('C', F.CH_C, '192.0.2.3', ['g1'], [F.lldp(F.CH_C, 1, 'g1', F.CH_A, 'A', 'g1')])
        steps = [F.step(0, F.network()), F.step(1, [a1, b1, c1])]
        runs = [({AB}, {AB}, {}, set()), ({AC}, {AC}, {}, {AB})]
        r1 = L.lineage(('FAKE', '+obs', 1, 'full', 'reporter order'), steps, runs, cases_out=True)
        self.assertEqual(r1[1]['classes'].get('double_on_port'), 1)
        case = r1[1]['cases'][0]
        self.assertNotEqual(case['old_owners'], case['new_owners'][0])
        self.assertIn("'C', 'lldp'", case['new_owners'][0][0])
        self.assertEqual(lineage(steps, runs, 0)[1]['classes'], {'match_active': 1, 'superseded_both': 1})

    def test_retention_extra_when_no_other_link_on_the_port(self):
        # the run dropped the link (not superseded, nothing replaces it); the engine with lifetime 1 keeps it
        steps = [F.step(0, F.network()), F.step(1, F.network(with_link=False))]
        runs = [({AB}, {AB}, {}, set()), (set(), set(), {}, set())]
        self.assertEqual(lineage(steps, runs, 1)[1]['classes'], {'retention_extra': 1})
        self.assertEqual(lineage(steps, runs, 0)[1]['classes'], {})


if __name__ == '__main__':
    unittest.main()
