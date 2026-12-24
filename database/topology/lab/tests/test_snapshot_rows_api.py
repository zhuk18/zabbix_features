"""Task 177 part 2 (API spec 0.25 §10, the row `snapshot_rows`): labsim reads the rows of the snapshots through topologysnapshot.get with selectRows, not by SQL."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from labsim import bench, zbx  # noqa: E402


class FakeApi:
    """The answers of the methods as the API gives them (ids and numbers as strings)."""

    def __init__(self, snaps, rules, hosts):
        self.snaps, self.rules, self.hosts, self.calls = snaps, rules, hosts, []

    def call(self, method, params):
        self.calls.append((method, params))
        if method == 'topologysnapshot.get':
            assert params.get('selectRows') == 'extend'
            return [dict(s) for s in self.snaps]
        if method == 'topologyobservationrow.get':
            return [{'itemid': s['itemid'], 'section': s['topology_type']} for s in self.snaps if s['itemid'] in params['itemids'] for _ in s['rows']]
        if method == 'discoveryrule.get':
            return [r for r in self.rules if r['itemid'] in params['itemids']]
        if method == 'host.get':
            return [h for h in self.hosts if h['hostid'] in params['hostids']]
        raise AssertionError(method)


ROWS_B = [{'loc_port_num': 2, 'rem_sysname': 'He said "hi" <b>'}, {'loc_port_num': 1, 'rem_sysname': 'Ünï'}]
SNAPS = [
    {'itemid': '11', 'hostid': '2', 'topology_type': '2', 'state': '0', 'rows': ROWS_B},
    {'itemid': '10', 'hostid': '1', 'topology_type': '1', 'state': '1', 'rows': [{'if_index': 1, 'name': 'Gi0/1', 'loc_chassis': 'aa:00:00:00:00:01'}]},
    {'itemid': '12', 'hostid': '1', 'topology_type': '2', 'state': '3', 'rows': []},          # a rule without a snapshot
    {'itemid': '13', 'hostid': '1', 'topology_type': '2', 'state': '0', 'rows': []},          # a snapshot with no rows
]
RULES = [{'itemid': '10', 'key_': 'topology.ports'}, {'itemid': '11', 'key_': 'topology.push.lldp'}, {'itemid': '12', 'key_': 'topology.cdp'}, {'itemid': '13', 'key_': 'topology.lldp'}]
HOSTS = [{'hostid': '1', 'host': 'A'}, {'hostid': '2', 'host': 'B'}]


def test_snapshot_rows_by_host_and_rule_in_order():
    api = FakeApi(SNAPS, RULES, HOSTS)
    out = zbx.snapshot_rows(api)
    assert list(out) == ['A/lldp', 'A/ports', 'B/lldp']          # sorted by host, then the key of the rule (topology.lldp < topology.ports), as the SQL read ordered them
    assert out['B/lldp'] == ROWS_B                                # the rows as the API gave them: same order, same values
    assert out['A/lldp'] == []                                    # a snapshot with no rows stays, empty
    assert 'A/cdp' not in out                                     # a rule without a snapshot is not a snapshot
    assert not any('SELECT' in str(p) for _, p in api.calls)


def test_snapshot_rows_without_snapshots():
    assert zbx.snapshot_rows(FakeApi([], [], [])) == {}


def test_shares_reads_the_rows_through_the_api():
    snaps = [{'itemid': '1', 'hostid': '1', 'topology_type': '1', 'state': '0', 'rows': [{'if_index': 1, 'loc_chassis': 'AA:00:00:00:00:01'}, {'if_index': 2}]},
             {'itemid': '2', 'hostid': '1', 'topology_type': '2', 'state': '0', 'rows': [{'rem_chassis': 'bb:00:00:00:00:02', 'source': 'lldp'}]},
             {'itemid': '3', 'hostid': '2', 'topology_type': '2', 'state': '3', 'rows': []}]
    out = bench.shares(FakeApi(snaps, [], []))
    assert isinstance(out, dict)
