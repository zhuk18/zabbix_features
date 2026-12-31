"""server/028 part 3 (D114): the fingerprint of a topology does not depend on the direction in which a physical link is stored."""
import json

import topo_equal

# Device 1 with Port 11, Device 2 with Ports 21 and 22
NODES = [(1, 'device', None, None, None, None, None, None, '{"sysname": "a"}'),
         (2, 'device', None, None, None, None, None, None, '{"sysname": "b"}'),
         (11, 'port', 1, None, None, None, None, None, '{"if_index": 1, "name": "Gi0/1"}'),
         (21, 'port', 2, None, None, None, None, None, '{"if_index": 1, "name": "Gi0/1"}'),
         (22, 'port', 2, None, None, None, None, None, '{"if_index": 2, "name": "Gi0/2"}')]
KEYS = [(1, 'chassis:mac:a', 'mac', 0), (2, 'chassis:mac:b', 'mac', 0)]


class Cursor:
    def __init__(self, tables):
        self.tables = tables

    def execute(self, query, args=None):
        self.rows = self.tables[query.split(' FROM ')[1].split()[0]]

    def fetchall(self):
        return self.rows


class Conn:
    def __init__(self, src, dst):
        """One link stored as src > dst, and an observation that names it."""
        link = (7, src, 2, dst, 'lldp', 100, 0, 0, '', '', '', '', '', 0, None, 0, None)
        self.tables = {'topo_identity_keys': KEYS, 'topo_nodes': NODES, 'topo_link': [link], 'topo_link_ack': [],
                       'topo_link_state': [(5, 'num:1', 11, 'key', None, 'applied', 7, 2, 'port', None)]}

    def cursor(self):
        return Cursor(self.tables)


def test_reversed_link_is_equal():
    a = topo_equal.fingerprint(Conn(11, 21))
    b = topo_equal.fingerprint(Conn(21, 11))
    assert topo_equal.compare(a, b) == {}


def test_other_far_port_differs():
    a = topo_equal.fingerprint(Conn(11, 21))
    b = topo_equal.fingerprint(Conn(11, 22))
    assert {'edges', 'observations'} <= set(topo_equal.compare(a, b))

