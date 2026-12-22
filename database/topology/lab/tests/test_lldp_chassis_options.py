"""Task 201 part 1 (lab spec 2.50 §4.1): the device options `lldp_local_chassis: false` and `lldp_chassis: port_mac`; the defaults change nothing.

Run from database/topology/lab/:  python3 -m unittest discover -s tests
"""
import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from labsim import gen, model  # noqa: E402
from labsim.model import LabError  # noqa: E402

LOC_CHASSIS = (1, 0, 8802, 1, 1, 2, 1, 3, 2, 0)
LOC_CHASSIS_SUBTYPE = (1, 0, 8802, 1, 1, 2, 1, 3, 1, 0)
SUBTYPE, CHASSIS = gen.LLDP_REM + (4,), gen.LLDP_REM + (5,)

BASE = {
    'settings': {'community': 'lab', 'snmp_port': 1611, 'database': 'zabbix'},
    'devices': {
        'T1': {'ip': '127.0.0.2', 'chassis': {'subtype': 'mac', 'value': '00:11:22:33:44:01'}, 'port_mac_prefix': '02:00:00:21',
               'ports': [{'ifindex': 1, 'name': 'ether1'}, {'ifindex': 2, 'name': 'ether2'}], 'zabbix': {'monitored': True}},
        'T2': {'ip': '127.0.0.3', 'chassis': {'subtype': 'mac', 'value': '00:11:22:33:44:02'}, 'port_mac_prefix': '02:00:00:22',
               'ports': [{'ifindex': 1, 'name': 'ether1'}, {'ifindex': 2, 'name': 'ether2'}], 'zabbix': {'monitored': True}},
    },
    'cables': [['T1:ether2', 'T2:ether1']],
}


def lab(t1=None, t2=None):
    d = copy.deepcopy(BASE)
    d['devices']['T1'].update(t1 or {})
    d['devices']['T2'].update(t2 or {})
    return model.Lab(d)


def rows(l, name):
    return gen.device_records(l, name)


def under(records, root):
    return {k: v for k, v in records.items() if k[:len(root)] == root}


class LocalChassis(unittest.TestCase):
    def test_default_writes_the_own_chassis(self):
        r = rows(lab(), 'T1')
        self.assertEqual(r[LOC_CHASSIS], ('4x', '001122334401'))

    def test_false_writes_neither_the_chassis_nor_its_subtype(self):
        for settings in ({}, {'emit_subtypes': True}):
            l = lab(t1={'lldp_local_chassis': False})
            l.settings.update(settings)
            r = rows(l, 'T1')
            self.assertNotIn(LOC_CHASSIS, r)
            self.assertNotIn(LOC_CHASSIS_SUBTYPE, r)
            self.assertIn((1, 0, 8802, 1, 1, 2, 1, 3, 3, 0), r, 'the system name stays')

    def test_the_option_of_one_device_does_not_change_another(self):
        self.assertEqual(rows(lab(t1={'lldp_local_chassis': False}), 'T2'), rows(lab(), 'T2'))

    def test_not_a_boolean_is_an_error(self):
        with self.assertRaises(LabError):
            lab(t1={'lldp_local_chassis': 'no'})


class RemoteChassis(unittest.TestCase):
    def test_default_names_the_device_by_its_chassis(self):
        r = rows(lab(), 'T1')
        self.assertEqual(list(under(r, CHASSIS).values()), [('4x', '001122334402')])
        self.assertEqual(under(r, SUBTYPE), {})

    def test_port_mac_names_the_device_by_the_mac_of_the_sending_port_with_subtype_4(self):
        l = lab(t2={'lldp_chassis': 'port_mac'})
        r = rows(l, 'T1')        # T1 sees T2 on T1:ether2; the sending port is T2:ether1
        t2 = l.devices['T2']
        mac = gen.port_mac(t2, t2['ports'][0])
        self.assertEqual(list(under(r, CHASSIS).values()), [('4x', mac.replace(':', ''))])
        self.assertEqual(list(under(r, SUBTYPE).values()), [('2', '4')])
        self.assertNotEqual(mac.replace(':', ''), '001122334402')

    def test_the_mac_is_the_ifphysaddress_of_that_port(self):
        l = lab(t2={'lldp_chassis': 'port_mac'})
        t2 = l.devices['T2']
        phys = rows(l, 'T2')[(1, 3, 6, 1, 2, 1, 2, 2, 1, 6, 1)]
        self.assertEqual(phys, ('4x', gen.port_mac(t2, t2['ports'][0]).replace(':', '')))
        self.assertEqual(list(under(rows(l, 'T1'), CHASSIS).values())[0], phys)

    def test_a_port_mac_set_by_the_scenario_is_the_one_written(self):
        l = lab(t2={'lldp_chassis': 'port_mac', 'ports': [{'ifindex': 1, 'name': 'ether1', 'mac': '02:aa:bb:cc:dd:01'}, {'ifindex': 2, 'name': 'ether2'}]})
        self.assertEqual(list(under(rows(l, 'T1'), CHASSIS).values()), [('4x', '02aabbccdd01')])

    def test_each_neighbor_sees_another_chassis_on_another_port(self):
        d = copy.deepcopy(BASE)
        d['devices']['T3'] = {'ip': '127.0.0.4', 'chassis': {'subtype': 'mac', 'value': '00:11:22:33:44:03'}, 'ports': [{'ifindex': 1, 'name': 'ether1'}], 'zabbix': {'monitored': True}}
        d['devices']['T2']['lldp_chassis'] = 'port_mac'
        d['cables'].append(['T2:ether2', 'T3:ether1'])
        l = model.Lab(d)
        seen3 = list(under(rows(l, 'T3'), CHASSIS).values())
        seen1 = list(under(rows(l, 'T1'), CHASSIS).values())
        self.assertEqual(len(seen3), 1)
        self.assertNotEqual(seen1, seen3)

    def test_cdp_is_not_changed(self):
        a = lab(t1={'cdp': True}, t2={'cdp': True})
        b = lab(t1={'cdp': True}, t2={'cdp': True, 'lldp_chassis': 'port_mac'})
        root = (1, 3, 6, 1, 4, 1, 9, 9, 23)
        self.assertEqual(under(rows(a, 'T1'), root), under(rows(b, 'T1'), root))

    def test_a_value_other_than_chassis_or_port_mac_is_an_error(self):
        with self.assertRaises(LabError):
            lab(t2={'lldp_chassis': 'mac'})

    def test_defaults_change_nothing_in_the_records(self):
        plain = lab()
        explicit = lab(t1={'lldp_local_chassis': True, 'lldp_chassis': 'chassis'}, t2={'lldp_local_chassis': True, 'lldp_chassis': 'chassis'})
        for name in ('T1', 'T2'):
            self.assertEqual(rows(plain, name), rows(explicit, name))


if __name__ == '__main__':
    unittest.main()
