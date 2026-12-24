"""Task 255 (D218; before: task 177 part 2): labsim reads the rows of the snapshots from the tables, by SQL, read only. The API has no method for a snapshot."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from labsim import bench, db, zbx  # noqa: E402


class Conn:
    """A connection that answers the two SELECTs of db.snapshots()."""

    def __init__(self, rules, rows):
        self.rules, self.stored, self.sql = rules, rows, []

    def cursor(self, dictionary=False):
        return self

    def execute(self, sql, args=()):
        assert sql.lstrip().upper().startswith('SELECT'), sql
        self.sql.append(sql)

    def fetchall(self):
        return [dict(r) for r in (self.rules if 'FROM topo_lld_snapshot' in self.sql[-1] else self.stored)]


def rule(itemid, hostid, host, key):
    return {'itemid': itemid, 'hostid': hostid, 'host': host, 'key_': key}


def row(itemid, section, if_index, obj, status=0):
    return {'itemid': itemid, 'section': section, 'status': status, 'if_index': if_index, 'row_json': json.dumps(obj, ensure_ascii=False)}


def test_snapshot_rows_by_host_and_rule_in_order():
    conn = Conn([rule(11, 2, 'B', 'topology.push.lldp'), rule(10, 1, 'A', 'topology.ports'), rule(13, 1, 'A', 'topology.lldp')],
                [row(11, 2, 2, {'loc_port_num': 2, 'rem_sysname': 'He said "hi" <b>'}), row(11, 2, 1, {'loc_port_num': 1, 'rem_sysname': 'Ünï'}),
                 row(10, 1, 1, {'if_index': 1}), row(10, 1, 2, {'if_index': 2}, status=1), row(99, 1, 1, {'if_index': 9})])
    out = zbx.snapshot_rows(conn)
    assert list(out) == ['A/lldp', 'A/ports', 'B/lldp']          # sorted by host, then the key of the rule
    assert out['B/lldp'] == [{'loc_port_num': 1, 'rem_sysname': 'Ünï'}, {'loc_port_num': 2, 'rem_sysname': 'He said "hi" <b>'}]      # if_index order
    assert out['A/ports'] == [{'if_index': 1}]                    # a lost row is not a row of the snapshot
    assert out['A/lldp'] == []                                    # a snapshot with no rows stays, empty


def test_snapshot_rows_one_rule_is_split_by_what_a_row_is():
    conn = Conn([rule(1, 1, 'A', 'topology.discovery')],
                [row(1, 2, 1, {'if_index': 1, 'source': 'lldp'}), row(1, 2, 2, {'if_index': 2, 'source': 'cdp'}), row(1, 1, 3, {'if_index': 3}),
                 row(1, 5, 0, {'loc_chassis': 'aa'})])
    assert sorted(zbx.snapshot_rows(conn)) == ['A/cdp', 'A/device', 'A/lldp', 'A/ports']


def test_snapshot_rows_without_snapshots():
    assert zbx.snapshot_rows(Conn([], [])) == {}


def test_shares_reads_the_rows_of_the_snapshots():
    conn = Conn([rule(1, 1, 'bench-1', 'topology.ports'), rule(2, 1, 'bench-1', 'topology.lldp')],
                [row(1, 1, 1, {'if_index': 1, 'loc_chassis': 'AA:00:00:00:00:01'}), row(1, 1, 2, {'if_index': 2}),
                 row(2, 2, 1, {'rem_chassis': 'bb:00:00:00:00:02', 'source': 'lldp'})])
    out = bench.shares(conn)
    assert out['reporters'] == 1 and out['lldp_rows'] == 1 and out['ports_per_reporter'] == 2
