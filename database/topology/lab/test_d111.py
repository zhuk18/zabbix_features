#!/usr/bin/env python3
"""Task 217 (D111): the order of the locks of `topologyobservationrow.update`.

    python3 test_d111.py          needs ZBX_TOKEN (a Super admin), the server, bin/zabbix_sender; makes its own host and removes it, puts the run row back

The automatic runs are stopped while it runs, so the requests that it causes wait.
"""
import json
import os
import sys
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import corpus_run_check as walk_check
import expected_check
from labsim import c1, db, model, zbx

HOST = 'd111-test'
# one LLDP row as the native step gives it
ROWS = json.dumps([{'{#LOC_PORT_ID}': 'e1', '{#LOC_PORT_NUM}': '1', '{#REM_CHASSIS_TYPE}': 'macAddress', '{#REM_CHASSIS}': 'aa:bb:cc:dd:11:01', '{#REM_PORT_TYPE}': 'macAddress',
                    '{#REM_PORT}': 'aa:bb:cc:dd:11:02', '{#SOURCE}': 'lldp'}])
RUN_FIELDS = ('requested_at', 'requested_by', 'requested_reason', 'automatic_runs_stopped')

settings = model.load_lab(c1.STAND_FILE).settings
api = zbx.Api(settings['zabbix']['url'])


def run_row(conn):
    conn.commit()
    return db.rows(conn, 'SELECT * FROM topo_run WHERE id = 1')[0]


def execute(conn, sql, params=()):
    cur = conn.cursor()
    cur.execute(sql, params)
    cur.close()


class HeaderLock(unittest.TestCase):
    """Part 1: the update locks the header first, as LLD does."""

    @classmethod
    def setUpClass(cls):
        cls.conn = db.connect(settings)
        cls.groupid = api.call('hostgroup.get', {'filter': {'name': [settings['zabbix']['group']]}})[0]['groupid']
        cls.hostid = walk_check.make_host(api, HOST, '198.51.100.211', cls.groupid)
        cls.addClassCleanup(api.call, 'host.delete', [str(cls.hostid)])
        cls.itemid = api.call('discoveryrule.get', {'hostids': cls.hostid, 'filter': {'key_': 'topology.lldp'}, 'output': ['itemid']})[0]['itemid']
        cls.send(cls)
        cls.rowid = db.rows(cls.conn, 'SELECT topo_lld_rowid FROM topo_lld_row WHERE itemid = %s', (cls.itemid,))[0]['topo_lld_rowid']

    def send(self):
        clock = int(time.time())
        walk_check.subprocess.run([walk_check.SERVER, '-c', walk_check.SERVER_CONF, '-R', 'config_cache_reload'], capture_output=True, timeout=60)
        walk_check.push(HOST, {'lldp': ROWS.encode()}, clock)
        walk_check.wait_snapshots(self.conn, self.hostid, HOST, {'lldp': ROWS.encode()}, clock)

    def setUp(self):
        self.saved = {k: run_row(self.conn)[k] for k in RUN_FIELDS}
        execute(self.conn, "UPDATE topo_run SET automatic_runs_stopped = 1, requested_at = 0, requested_by = '', requested_reason = '' WHERE id = 1")

    def tearDown(self):
        execute(self.conn, 'UPDATE topo_run SET %s WHERE id = 1' % ', '.join('%s = %%s' % k for k in RUN_FIELDS), tuple(self.saved[k] for k in RUN_FIELDS))

    def disable(self, value):
        return api.call('topologyobservationrow.update', [{'topo_lld_rowid': str(self.rowid), 'disabled': value}])

    def state(self):
        self.conn.commit()
        return db.rows(self.conn, 'SELECT r.disabled, s.rows_hash FROM topo_lld_row r JOIN topo_lld_snapshot s ON s.itemid = r.itemid WHERE r.topo_lld_rowid = %s', (self.rowid,))[0]

    def test_no_deadlock_with_a_writer_that_locks_the_header_first(self):
        self.disable(0)
        a = db.connect(settings)
        a.autocommit = False
        errors = []

        def b_update():
            try:
                self.disable(1)
            except Exception as exc:
                errors.append('B: %s' % exc)

        try:
            execute_a = a.cursor()
            execute_a.execute('SELECT itemid FROM topo_lld_snapshot WHERE itemid = %s FOR UPDATE', (self.itemid,))
            execute_a.fetchall()
            b = threading.Thread(target=b_update)
            b.start()
            time.sleep(3)
            self.assertTrue(b.is_alive(), 'B did not wait for the header: %s' % errors)
            try:
                execute_a.execute('UPDATE topo_lld_row SET disabled = disabled WHERE topo_lld_rowid = %s', (self.rowid,))
                a.commit()
            except Exception as exc:
                errors.append('A: %s' % exc)
                a.rollback()
            b.join(60)
        finally:
            a.close()
        self.assertEqual(errors, [])
        self.assertEqual(self.state()['disabled'], 1)
        self.assertEqual(self.state()['rows_hash'], '')
        self.assertEqual(run_row(self.conn)['requested_reason'], 'data')

    def test_the_same_data_after_the_update_is_new_data_and_the_row_stays_disabled(self):
        self.disable(0)
        self.send()
        self.disable(1)
        self.assertEqual(self.state()['rows_hash'], '')
        time.sleep(1)
        self.send()
        deadline = time.time() + 30
        while not self.state()['rows_hash'] and time.time() < deadline:
            time.sleep(0.2)
        self.assertNotEqual(self.state()['rows_hash'], '')
        self.assertEqual(self.state()['disabled'], 1)


if __name__ == '__main__':
    unittest.main()
