"""Task 242 part 10: `labsim.db.reset_topo` leaves no row of topo_crawl_target and no topo_lld_source without its snapshot. It runs in a transaction on the lab database that is rolled back."""
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from labsim import db   # noqa: E402


def test_reset_leaves_no_crawl_target_and_no_orphan_source():
    mysql = pytest.importorskip('mysql.connector')
    try:
        conn = mysql.connect(user='zabbix', database='zabbix', unix_socket='/run/mysqld/mysqld.sock', autocommit=False)
    except mysql.Error as e:
        pytest.skip('no database: %s' % e)
    try:
        cur = conn.cursor()
        cur.execute('SELECT id FROM topo_nodes LIMIT 1')
        node = cur.fetchall()
        cur.execute('SELECT druleid FROM drules LIMIT 1')
        rule = cur.fetchall()
        if not node or not rule:
            pytest.skip('no Device or no discovery rule in the database')
        cur.execute("REPLACE INTO topo_crawl_target (druleid, deviceid, reason, clock) VALUES (%s, %s, 'target', 0)", (rule[0][0], node[0][0]))
        db.reset_topo(conn)
        cur.execute('SELECT COUNT(*) FROM topo_crawl_target')
        assert cur.fetchall()[0][0] == 0
        cur.execute('SELECT COUNT(*) FROM topo_lld_source WHERE itemid NOT IN (SELECT itemid FROM topo_lld_snapshot)')
        assert cur.fetchall()[0][0] == 0
    finally:
        conn.rollback()
        conn.close()
