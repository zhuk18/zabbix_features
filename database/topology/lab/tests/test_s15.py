"""Task 201 part 2: the scenario S15 (lab spec 2.50 §9) and the step key `port_mac`. No Zabbix, no database."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from labsim import gen, model  # noqa: E402
from labsim.model import LabError  # noqa: E402

LOC_CHASSIS = (1, 0, 8802, 1, 1, 2, 1, 3, 2, 0)
CHASSIS = gen.LLDP_REM + (5,)


def s15():
    return model.load_scenario('S15', model.load_lab(os.path.join(model.HERE, 'lab.yaml')))


def chassis_seen(lab, reporter):
    return sorted(v[1] for k, v in gen.device_records(lab, reporter).items() if k[:len(CHASSIS)] == CHASSIS)


class S15(unittest.TestCase):
    def test_the_addresses_and_the_options(self):
        st = s15().states[0]
        self.assertEqual([st.devices[t]['ip'] for t in ('T1', 'T2', 'T3')], ['192.0.2.163', '192.0.2.164', '192.0.2.165'])
        for t in ('T1', 'T2'):
            self.assertIs(st.devices[t]['lldp_local_chassis'], False)
            self.assertEqual(st.devices[t]['lldp_chassis'], 'port_mac')
        self.assertTrue(all(st.devices[t]['zabbix']['monitored'] for t in ('T1', 'T2', 'T3')))

    def test_step_0_each_names_the_other_by_the_port_mac_and_has_no_own_chassis(self):
        sc = s15()
        st = sc.states[0]
        self.assertNotIn(LOC_CHASSIS, gen.device_records(st, 'T1'))
        self.assertNotIn(LOC_CHASSIS, gen.device_records(st, 'T2'))
        self.assertEqual(chassis_seen(st, 'T1'), ['020000190001'])      # T2:ether1
        self.assertEqual(chassis_seen(st, 'T2'), ['020000180002'])      # T1:ether2
        self.assertIn(LOC_CHASSIS, gen.device_records(st, 'T3'))

    def test_step_1_the_mac_of_t2_ether1_is_on_t3_ether4_and_step_2_takes_it_back(self):
        sc = s15()
        mac = lambda st, dev, port: gen.port_mac(st.devices[dev], next(p for p in st.devices[dev]['ports'] if p['name'] == port))
        self.assertEqual(mac(sc.states[1], 'T3', 'ether4'), mac(sc.states[1], 'T2', 'ether1'))
        self.assertEqual(mac(sc.states[1], 'T3', 'ether4'), '02:00:00:19:00:01')
        self.assertEqual(mac(sc.states[2], 'T3', 'ether4'), '02:00:00:1a:00:04')
        self.assertEqual(mac(sc.states[0], 'T3', 'ether4'), '02:00:00:1a:00:04')
        self.assertEqual(gen.device_records(sc.states[1], 'T3')[(1, 3, 6, 1, 2, 1, 2, 2, 1, 6, 4)], ('4x', '020000190001'))
        self.assertEqual(chassis_seen(sc.states[1], 'T1'), chassis_seen(sc.states[0], 'T1'), 'T1 still sees the sending port of T2')

    def test_step_2_the_loop_cable_makes_two_claims_with_a_port_mac_of_t1(self):
        st = s15().states[2]
        self.assertEqual(chassis_seen(st, 'T1'), ['020000180003', '020000180004', '020000190001'])      # T1:ether3 sees ether4 and the other way, T2 on ether2

    def test_only_t3_changes_at_step_1_and_t1_and_t2_data_do_not(self):
        sc = s15()
        for dev in ('T1', 'T2'):
            self.assertEqual(gen.device_records(sc.states[0], dev), gen.device_records(sc.states[1], dev))


class StepPortMac(unittest.TestCase):
    def apply(self, change):
        st = s15().states[0].copy()
        st.apply_step({'devices': {'T3': change}})
        return st

    def test_an_unknown_port_is_an_error(self):
        with self.assertRaises(LabError):
            self.apply({'port_mac': {'ether9': '02:00:00:00:00:01'}})

    def test_a_bad_mac_is_an_error(self):
        with self.assertRaises(LabError):
            self.apply({'port_mac': {'ether4': '02:00:00'}})

    def test_the_mac_is_stored_in_lower_case_and_null_puts_the_default_back(self):
        st = self.apply({'port_mac': {'ether4': '02:AA:00:00:00:01'}})
        self.assertEqual(next(p for p in st.devices['T3']['ports'] if p['name'] == 'ether4')['mac'], '02:aa:00:00:00:01')
        st.apply_step({'devices': {'T3': {'port_mac': {'ether4': None}}}})
        self.assertNotIn('mac', next(p for p in st.devices['T3']['ports'] if p['name'] == 'ether4'))

    def test_ports_still_can_not_change_in_a_step(self):
        with self.assertRaises(LabError):
            self.apply({'ports': []})


if __name__ == '__main__':
    unittest.main()
