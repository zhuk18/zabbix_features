"""Task 207 part 1: the experiment of LLD-owned topology objects (lab/prototype_exp) reads the rows the server stores, and reproduces the numbers of the offline experiment.

1. The adapter turns the rows of `topo_lld_snapshot` (lower-case fields, numbers) into the macro rows of the engines, and changes no value but int -> str.
2. On the 12 office rows (fixtures) P1 and P2 give the numbers of `prototype_exp/README-offline.md` and the reference gives 93 Devices and 94 links.

No Zabbix, no database. Run from database/topology/lab/:  python3 -m unittest discover -s tests
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXP = os.path.join(HERE, 'prototype_exp')
sys.path.insert(0, EXP)
os.environ.setdefault('TOPOLOGY_SPECS', '/media/sf_topology-specs')

import adapter  # noqa: E402

PORTS = [{'if_index': 7, 'name': '1/1/7', 'descr': 'd', 'alias': 'uplink', 'if_type': '6', 'mac': 'aa:bb:cc:dd:ee:07', 'admin_status': '1', 'oper_status': '2', 'speed': '1000',
          'loc_chassis': 'aa:bb:cc:dd:ee:00', 'loc_chassis_type': 'macAddress'}]
LLDP = [{'loc_port_num': 7, 'loc_port_id': '1/1/7', 'loc_port_id_type': 'interfaceName', 'loc_port_desc': 'd', 'rem_chassis': '11:22:33:44:55:66', 'rem_chassis_type': 'macAddress',
         'rem_port': '1/1/1', 'rem_port_type': 'interfaceName', 'rem_sysname': 'peer', 'rem_man_addrs': 'lldp:1.4.192.0.2.9', 'loc_chassis': 'aa:bb:cc:dd:ee:00',
         'loc_chassis_type': 'macAddress', 'source': 'lldp'}]
CDP = [{'if_index': 7, 'if_name': '1/1/7', 'rem_sysname': 'peer', 'rem_port': '1/1/1', 'rem_port_type': 'interfaceName', 'rem_man_addrs': 'cdp:1:c0:0:2:9',
        'loc_chassis': 'aa:bb:cc:dd:ee:00', 'loc_chassis_type': 'macAddress', 'source': 'cdp'}]
DEVICE = [{'loc_chassis': 'aa:bb:cc:dd:ee:00', 'loc_sysname': 'SW1', 'loc_chassis_type': 'macAddress', 'loc_sys_cap': 'bridge'}]


class Adapter(unittest.TestCase):
    def hosts(self, **drop):
        rows = {'SW1/device': DEVICE, 'SW1/ports': PORTS, 'SW1/lldp': LLDP, 'SW1/cdp': CDP, 'SW2/lldp': []}
        for k in drop:
            rows.pop(k.replace('_', '/'), None)
        return adapter.hosts_from_snapshot_rows(rows, {'SW1': '192.0.2.1'})

    def test_ports_rows_use_the_template_macros(self):
        h = self.hosts()[0]
        self.assertEqual(h['ports'][0], {'{#IFINDEX}': '7', '{#IFNAME}': '1/1/7', '{#IFDESCR}': 'd', '_ifalias': 'uplink', '{#IFTYPE}': '6', '{#IFMAC}': 'aa:bb:cc:dd:ee:07',
                                         '{#IFADMINSTATUS}': '1', '{#IFOPERSTATUS}': '2', '{#IFSPEED}': '1000', '{#LOC_CHASSIS}': 'aa:bb:cc:dd:ee:00', '{#LOC_CHASSIS_TYPE}': 'macAddress'})

    def test_neighbor_rows_are_the_field_names_upper_case_and_numbers_are_text(self):
        h = self.hosts()[0]
        self.assertEqual(h['neighbors_lldp'][0]['{#LOC_PORT_NUM}'], '7')
        self.assertEqual(h['neighbors_lldp'][0]['{#REM_MAN_ADDRS}'], 'lldp:1.4.192.0.2.9')
        self.assertEqual(h['neighbors_lldp'][0]['{#SOURCE}'], 'lldp')
        self.assertEqual(h['neighbors_cdp'][0]['{#IFINDEX}'], '7')          # the CDP rows name the local port by ifIndex and ifName
        self.assertEqual(h['neighbors_cdp'][0]['{#IFNAME}'], '1/1/7')
        self.assertNotIn('{#IF_INDEX}', h['neighbors_cdp'][0])

    def test_no_value_changes_but_the_type(self):
        for rule, rows in (('ports', PORTS), ('lldp', LLDP), ('cdp', CDP)):
            for row, macro in zip(rows, [adapter.to_macro_row(rule, r) for r in rows]):
                self.assertEqual(sorted(str(v) for v in row.values()), sorted(macro.values()))

    def test_host_identity_from_the_device_rule_and_the_given_address(self):
        h = self.hosts()[0]
        self.assertEqual((h['sysName'], h['snmp_ip'], h['loc_chassis']), ('SW1', '192.0.2.1', {'{#LOC_CHASSIS_TYPE}': 'macAddress', '{#LOC_CHASSIS}': 'aa:bb:cc:dd:ee:00'}))

    def test_host_without_a_device_rule_takes_the_chassis_of_its_rows_and_its_name(self):
        h = self.hosts(SW1_device=True)[0]
        self.assertEqual((h['sysName'], h['loc_chassis']['{#LOC_CHASSIS}']), ('SW1', 'aa:bb:cc:dd:ee:00'))

    def test_a_rule_without_a_snapshot_is_not_a_rule_and_an_empty_one_is(self):
        by = {h['device']: h for h in self.hosts(SW1_cdp=True)}
        self.assertEqual(by['SW1']['_rules'], ['device', 'ports', 'lldp'])
        self.assertEqual(by['SW2']['_rules'], ['lldp'])
        self.assertEqual(by['SW2']['neighbors_lldp'], [])
        self.assertIsNone(by['SW2']['snmp_ip'])

    def test_a_chassis_without_a_subtype_is_a_mac_when_it_is_one(self):
        # the rows of the lab scenarios S1 to S15 have no *_chassis_type; the ingest reads null and '' as macAddress
        row = {'loc_port_num': 1, 'rem_chassis': '00:11:22:33:44:02', 'loc_chassis': '00:11:22:33:44:01', 'source': 'lldp'}
        m = adapter.to_macro_row('lldp', row)
        self.assertEqual((m['{#LOC_CHASSIS_TYPE}'], m['{#REM_CHASSIS_TYPE}']), ('macAddress', 'macAddress'))
        named = adapter.to_macro_row('lldp', dict(row, rem_chassis='ZBX-5CG5364J67'))
        self.assertNotIn('{#REM_CHASSIS_TYPE}', named)
        typed = adapter.to_macro_row('lldp', dict(row, rem_chassis='ZBX-5CG5364J67', rem_chassis_type='local'))
        self.assertEqual(typed['{#REM_CHASSIS_TYPE}'], 'local')
        host = adapter.host_dict('R', {'device': [{'loc_chassis': '00:11:22:33:44:01', 'loc_sysname': 'R'}]}, '192.0.2.1')
        self.assertEqual(host['loc_chassis']['{#LOC_CHASSIS_TYPE}'], 'macAddress')

    def test_rows_hash_follows_the_rows_only(self):
        self.assertEqual(adapter.rows_hash(LLDP), adapter.rows_hash([dict(reversed(list(LLDP[0].items())))]))
        self.assertNotEqual(adapter.rows_hash(LLDP), adapter.rows_hash([]))


class OfflineNumbers(unittest.TestCase):
    """The offline experiment (README-offline.md): P1 and P2 on the 12 office switches, one static snapshot, 24 orders."""

    @classmethod
    def setUpClass(cls):
        import compare as C
        import engines as E
        cls.C, cls.E = C, E
        cls.hosts = E.load_hosts()
        cls.orders = C.orders(E.rules_of(cls.hosts))

    def test_the_reference_is_93_devices_and_94_links(self):
        self.assertEqual((len(self.C.ref_dev), len(self.C.ref_links)), (93, 94))

    def measure(self, shared, order='reporter order'):
        return self.C.measure(self.E.run(self.orders[order], shared, self.hosts))

    def test_p1_duplicates_every_neighbor_seen_by_several_reporters(self):
        m = self.measure(False)
        self.assertEqual((m['devices'], m['duplicate_objects'], m['wrong_merge'], m['links_matching_ref'], m['links_missing'], m['links_extra']), (153, 63, 3, 90, 4, 2))

    def test_p2_has_26_duplicates_and_two_wrong_merges(self):
        m = self.measure(True)
        self.assertEqual((m['devices'], m['duplicate_objects'], m['wrong_merge'], m['links_matching_ref'], m['links_missing'], m['links_extra']), (115, 26, 2, 90, 4, 2))

    def test_p2_final_graph_depends_on_the_order(self):
        self.assertEqual(len({self.measure(True, o)['_sig'] for o in self.orders}), 19)


if __name__ == '__main__':
    unittest.main()
