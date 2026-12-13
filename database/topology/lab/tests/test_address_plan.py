"""Task 199 part 3 (lab spec 2.48 §6.1, the address plan): the addresses of the devices in the files of the lab follow the plan. Reads `lab.yaml`, every scenario and every stand file; no Zabbix, no database.

  - every device address is in one of the three nets (192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24);
  - no file gives an address of 198.51.100.0/24 (the corpus takes it at run time, `corpus.batch_addresses`), and no address of a file is one that the corpus batches use;
  - the stands that stay in Zabbix (UX1 to UX3 and CAP1) are in 203.0.113.0/24, one block each, the blocks do not overlap; nothing else is in that net.

Run from database/topology/lab/:  python3 -m unittest discover -s tests
"""
import glob
import ipaddress
import os
import re
import sys
import unittest

import yaml

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from labsim import corpus  # noqa: E402

NETS = {name: ipaddress.ip_network(name) for name in ('192.0.2.0/24', '198.51.100.0/24', '203.0.113.0/24')}
STANDS_NET = NETS['203.0.113.0/24']
CORPUS_NET = NETS['198.51.100.0/24']
# the blocks of the stands net (lab spec 2.48 §6.1): the last octet of the stand, as before the plan
BLOCKS = {'UX1': range(180, 188), 'UX2': range(190, 202), 'UX3': range(210, 238), 'cap': range(240, 242)}


def lab_files():
    """(stand, path) of every YAML file of the lab: `lab.yaml`, scenarios/*.yaml, stands/<s>/*.yaml, stands/<s>/scenarios/*.yaml. The stand of a UX scenario is its name, of a file of a stands/ folder
    the folder, of the others `lab`."""
    out = [('lab', os.path.join(HERE, 'lab.yaml'))]
    for path in sorted(glob.glob(os.path.join(HERE, 'scenarios', '*.yaml'))):
        name = os.path.basename(path)[:-len('.yaml')]
        out.append((name if name.startswith('UX') else 'lab', path))
    for path in sorted(glob.glob(os.path.join(HERE, 'stands', '*', '*.yaml')) + glob.glob(os.path.join(HERE, 'stands', '*', 'scenarios', '*.yaml'))):
        out.append((os.path.relpath(path, os.path.join(HERE, 'stands')).split(os.sep)[0], path))
    return out


def device_addresses(node, found=None, path=''):
    """The `ip` of every device of a file: the entries of a `devices:` or `corpus_devices:` mapping, in the file or in its `patch`. (`cdp_address` is an advertised address, not a device's.)"""
    found = [] if found is None else found
    if isinstance(node, dict):
        for key, value in node.items():
            if key in ('devices', 'corpus_devices') and isinstance(value, dict):
                for name, device in value.items():
                    if isinstance(device, dict) and isinstance(device.get('ip'), str) and re.fullmatch(r'\d+\.\d+\.\d+\.\d+', device['ip']):
                        found.append((path + '/' + str(key) + '/' + str(name), device['ip']))
            device_addresses(value, found, path + '/' + str(key))
    elif isinstance(node, list):
        for item in node:
            device_addresses(item, found, path)
    return found


def all_addresses():
    """[(stand, file, where, address)]"""
    rows = []
    for stand, path in lab_files():
        with open(path) as f:
            for doc in yaml.safe_load_all(f):
                for where, ip in device_addresses(doc):
                    rows.append((stand, os.path.relpath(path, HERE), where, ip))
    return rows


class AddressPlan(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = all_addresses()

    def test_the_files_have_addresses(self):
        self.assertGreater(len(self.rows), 100)

    def test_every_device_address_is_in_one_of_the_three_nets(self):
        bad = ['%s %s: %s' % (f, where, ip) for _, f, where, ip in self.rows if not any(ipaddress.ip_address(ip) in net for net in NETS.values())]
        self.assertEqual(bad, [])

    def test_no_file_gives_an_address_of_the_corpus_net(self):
        bad = ['%s %s: %s' % (f, where, ip) for _, f, where, ip in self.rows if ipaddress.ip_address(ip) in CORPUS_NET]
        self.assertEqual(bad, [], 'only the corpus takes an address of 198.51.100.0/24, at run time')

    def test_the_corpus_takes_its_addresses_from_the_corpus_net_and_no_file_uses_them(self):
        batch = corpus.batch_addresses(['/c/w%d.snmprec' % i for i in range(corpus.BATCH)])
        self.assertEqual(len(batch), corpus.BATCH)
        self.assertTrue(all(ipaddress.ip_address(ip) in CORPUS_NET for ip in batch.values()), batch)
        self.assertEqual(batch['w0'], '198.51.100.201')
        taken = {ip for _, _, _, ip in self.rows}
        self.assertEqual(sorted(set(batch.values()) & taken), [], 'a file uses an address of a corpus batch')

    def test_the_stands_that_stay_are_in_the_stands_net_one_block_each(self):
        for stand, block in BLOCKS.items():
            mine = sorted({ip for s, _, _, ip in self.rows if s == stand})
            self.assertTrue(mine, 'no address for the stand %s' % stand)
            outside = [ip for ip in mine if ipaddress.ip_address(ip) not in STANDS_NET]
            self.assertEqual(outside, [], 'the stand %s has addresses outside 203.0.113.0/24' % stand)
            octets = {int(ip.split('.')[3]) for ip in mine}
            self.assertTrue(octets <= set(block), 'the stand %s has %s outside its block %d to %d' % (stand, sorted(octets - set(block)), block[0], block[-1]))

    def test_nothing_else_is_in_the_stands_net(self):
        bad = ['%s %s: %s' % (f, where, ip) for s, f, where, ip in self.rows if s not in BLOCKS and ipaddress.ip_address(ip) in STANDS_NET]
        self.assertEqual(bad, [])

    def test_two_stands_of_the_stands_net_share_no_address(self):
        owners = {}
        clash = []
        for stand, _, _, ip in self.rows:
            if ipaddress.ip_address(ip) in STANDS_NET:
                if owners.setdefault(ip, stand) != stand:
                    clash.append('%s: %s and %s' % (ip, owners[ip], stand))
        self.assertEqual(clash, [])
        for a in BLOCKS:
            for b in BLOCKS:
                if a < b:
                    self.assertFalse(set(BLOCKS[a]) & set(BLOCKS[b]), 'the blocks of %s and %s overlap' % (a, b))

    def test_the_routes_of_the_message_are_the_three_nets(self):
        from labsim import ctl
        self.assertEqual(set(ctl.LAB_NETS), set(NETS))


if __name__ == '__main__':
    unittest.main()
