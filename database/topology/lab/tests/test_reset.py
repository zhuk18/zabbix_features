"""--reset keeps the snapshots of the rules that have the step "Discard unchanged with heartbeat", found by the step and not by the key (lab spec 8.2).
Runs on a scratch MySQL database `topo_t_lab_reset` made and dropped by the test (the same kind of database as run_php_tests.sh); skipped without MySQL.
Run from database/topology/lab/:  python3 -m unittest discover -s tests"""
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from labsim import db, model  # noqa: E402

try:
    import mysql.connector
except ImportError:                                                  # pragma: no cover
    mysql = None

SCRATCH = 'topo_t_lab_reset'
TABLES = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'discovery', 'topology_tables.inc.php')


def table_from_schema(name):
    """The CREATE TABLE statement of a topology table as the product schema (create/src/schema.tmpl) has it (task 182: the fixture of the table that reset_topo deletes from, not a copy that
    drifts). It has no foreign keys: the fixture has a small `hosts` and no `proxy`, so a constraint could not be made."""
    code = 'require $argv[1]; echo topology_table_statements()[$argv[2]]["create"];'
    return subprocess.run(['php', '-r', code, '--', TABLES, name], capture_output=True, text=True, check=True).stdout.rstrip(';')


def connect():
    """The login of the lab (lab.yaml): its socket when it names one (MariaDB of the dev VM binds only to the LAN address, not to localhost: the TCP connection of before skipped this test there
    and it ran only on the machine whose MySQL listens on localhost), else localhost. A scratch database of its own is made, never the `zabbix` one."""
    settings = model.load_lab(None).settings
    where = {'unix_socket': settings['db_socket']} if settings.get('db_socket') else {'host': 'localhost'}
    return mysql.connector.connect(user=settings.get('db_user', 'zabbix'), password=settings.get('db_password', ''), autocommit=True, **where)


@unittest.skipIf(mysql is None, 'mysql.connector is not installed')
class ResetBySteps(unittest.TestCase):
    def setUp(self):
        try:
            self.conn = connect()
        except mysql.connector.Error as e:
            self.skipTest('no MySQL: %s' % e)
        self.addCleanup(self.drop)
        cur = self.conn.cursor()
        cur.execute('DROP DATABASE IF EXISTS %s' % SCRATCH)
        cur.execute('CREATE DATABASE %s' % SCRATCH)
        cur.execute('USE %s' % SCRATCH)
        for sql in ('CREATE TABLE hosts (hostid BIGINT PRIMARY KEY, host VARCHAR(64))',
                    'CREATE TABLE items (itemid BIGINT PRIMARY KEY, hostid BIGINT, key_ VARCHAR(255))',
                    'CREATE TABLE item_preproc (item_preprocid BIGINT PRIMARY KEY, itemid BIGINT, type INT)',
                    'CREATE TABLE topo_lld_snapshot (itemid BIGINT PRIMARY KEY, clock INT)',
                    'CREATE TABLE topo_lld_row (topo_lld_rowid BIGINT PRIMARY KEY AUTO_INCREMENT, itemid BIGINT NOT NULL)',
                    'CREATE TABLE topo_lld_source (itemid BIGINT NOT NULL, source VARCHAR(16))', 'CREATE TABLE topo_crawl_target (deviceid BIGINT)',
                    'CREATE TABLE topo_identity_keys (id INT)', 'CREATE TABLE topo_observations (id INT)', 'CREATE TABLE topo_edges (id INT)', 'CREATE TABLE topo_nodes (id INT)',
                    table_from_schema('topo_decision')):      # reset_topo deletes from it (task 129; task 182: the fixture lacked it)
            cur.execute(sql)
        cur.execute("INSERT INTO hosts VALUES (1, 'A'), (2, 'B')")
        # 10: A/net.if.discovery WITH the step; 11: A/net.if.discovery WITHOUT it; 12: A/custom.ports WITH the step (another key); 13: A/topology.lldp (no step);
        # 20: B/custom.ports WITH the step, but B is not a host of the scenario
        cur.execute("INSERT INTO items VALUES (10, 1, 'net.if.discovery'), (11, 1, 'net.if.discovery'), (12, 1, 'custom.ports'), (13, 1, 'topology.lldp'), (20, 2, 'custom.ports')")
        cur.execute("INSERT INTO item_preproc VALUES (1, 10, %d), (2, 12, %d), (3, 20, %d), (4, 13, 12)" % ((db.DISCARD_UNCHANGED_HEARTBEAT,) * 3))
        cur.execute("INSERT INTO topo_lld_snapshot VALUES (10, 1), (11, 1), (12, 1), (13, 1), (20, 1)")
        cur.execute("INSERT INTO topo_nodes VALUES (1), (2)")

    def drop(self):
        self.conn.cursor().execute('DROP DATABASE IF EXISTS %s' % SCRATCH)
        self.conn.close()

    def test_no_crawl_target_and_no_orphan_source_stays(self):
        """Task 242 part 10: the foreign keys are off during a reset, so nothing cascades."""
        cur = self.conn.cursor()
        cur.execute("INSERT INTO topo_lld_source VALUES (10, 'lldp'), (11, 'lldp')")
        cur.execute("INSERT INTO topo_crawl_target VALUES (1)")
        db.reset_topo(self.conn, ['A'])
        cur.execute('SELECT itemid FROM topo_lld_source')
        self.assertEqual([r[0] for r in cur.fetchall()], [10])
        cur.execute('SELECT COUNT(*) FROM topo_crawl_target')
        self.assertEqual(cur.fetchall()[0][0], 0)

    def kept(self):
        cur = self.conn.cursor()
        cur.execute('SELECT itemid FROM topo_lld_snapshot ORDER BY itemid')
        return [r[0] for r in cur.fetchall()]

    def test_a_rule_with_the_step_is_kept_whatever_its_key(self):
        db.reset_topo(self.conn, ['A'])
        self.assertIn(12, self.kept())                                # another key, with the step: kept

    def test_net_if_discovery_without_the_step_is_deleted(self):
        db.reset_topo(self.conn, ['A'])
        self.assertNotIn(11, self.kept())

    def test_only_the_rules_with_the_step_of_the_hosts_of_the_scenario(self):
        db.reset_topo(self.conn, ['A'])
        self.assertEqual(self.kept(), [10, 12])                       # 13 has no step, 20 is a host that the scenario does not use
        cur = self.conn.cursor()
        cur.execute('SELECT COUNT(*) FROM topo_nodes')
        self.assertEqual(cur.fetchone()[0], 0)

    def test_the_decisions_of_the_operator_are_cleared_too(self):
        """A reset of the lab model also clears topo_decision (task 129): the table that the fixture lacked until task 182."""
        cur = self.conn.cursor()
        cur.execute("INSERT INTO topo_decision (kind, key_a, created_at) VALUES ('not_same', 'chassis:mac:aa:bb:cc:00:00:01', 1)")
        cur.execute('SELECT COUNT(*) FROM topo_decision')
        self.assertEqual(cur.fetchone()[0], 1)
        db.reset_topo(self.conn, ['A'])
        cur.execute('SELECT COUNT(*) FROM topo_decision')
        self.assertEqual(cur.fetchone()[0], 0)

    def test_without_hosts_nothing_stays(self):
        db.reset_topo(self.conn)
        self.assertEqual(self.kept(), [])

    def test_a_report_with_reset_has_the_row_counts_after_it(self):
        from labsim import runner
        report = {}
        runner.reset_report(self.conn, ['A'], report, True, log=lambda *_: None)
        self.assertEqual(report['topo_rows_after_reset'], {'topo_nodes': 0, 'topo_edges': 0, 'topo_identity_keys': 0, 'topo_observations': 0, 'topo_lld_snapshot': 2, 'topo_decision': 0})

    def test_a_report_without_reset_has_no_counts_and_the_tables_stay(self):
        from labsim import runner
        report = {}
        runner.reset_report(self.conn, ['A'], report, False, log=lambda *_: None)
        self.assertNotIn('topo_rows_after_reset', report)
        self.assertEqual(self.kept(), [10, 11, 12, 13, 20])


if __name__ == '__main__':
    unittest.main()
