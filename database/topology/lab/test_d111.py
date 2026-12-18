#!/usr/bin/env python3
"""Task 217 (D111): the order of the locks of `topologyobservationrow.update`; who requests a run after a crash, and who sees its reporter.

    python3 test_d111.py          needs ZBX_TOKEN (a Super admin), the server, bin/zabbix_sender and, for part 2, R1 loaded; makes its own host, users and tokens and removes them, puts the run row back.
The page checks log in over HTTP: ZBX_UI_USER and ZBX_UI_PASSWORD (a Super admin; skipped without them) and temporary users with random passwords that are kept in memory only.
Part 2 leaves one accepted manual link that its cleanup runs away; restore R1 (`labsim run R1 --reset`) after it.

The automatic runs are stopped while it runs, so the requests that it causes wait.
"""
import http.cookiejar
import json
import os
import secrets
import sys
import threading
import time
import unittest
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import corpus_run_check as walk_check
import expected_check
from labsim import c1, db, model, runner, zbx

HOST = 'd111-test'
ADMIN = 'R_admin'      # a user of the type Admin of the lab
CANDIDATES = ('O_admin', 'OR_admin', 'support', 'L1 support')
# one LLDP row as the native step gives it
BUTTON = 'id="topology-ingest-run"'
LINE = 'id="topology-runs-stopped"'
REFUSED = 'You have no permissions to access this page'
ROWS = json.dumps([{'{#LOC_PORT_ID}': 'e1', '{#LOC_PORT_NUM}': '1', '{#REM_CHASSIS_TYPE}': 'macAddress', '{#REM_CHASSIS}': 'aa:bb:cc:dd:11:01', '{#REM_PORT_TYPE}': 'macAddress',
                    '{#REM_PORT}': 'aa:bb:cc:dd:11:02', '{#SOURCE}': 'lldp'}])
RUN_FIELDS = ('requested_at', 'requested_by', 'requested_reason', 'automatic_runs_stopped')

settings = model.load_lab(c1.STAND_FILE).settings
api = zbx.Api(settings['zabbix']['url'])


class Page:
    """A logged-in session of the frontend: the pages as the server renders them."""

    def __init__(self, name, password):
        self.base = os.environ.get('ZBX_UI_URL', settings['zabbix']['url'].rsplit('/', 1)[0]).rstrip('/') + '/'
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.opener.open(self.base + 'index.php', urllib.parse.urlencode({'name': name, 'password': password, 'enter': 'Sign in'}).encode(), timeout=60).read()

    def get(self, view=''):
        html = self.opener.open(self.base + 'zabbix.php?action=topology.view' + ('&view=' + view if view else ''), timeout=120).read().decode('utf-8', 'replace')
        return html


def temp_page(case, like_username):
    """A session of a user that the test makes with the role and the user groups of a user of the lab, and removes."""
    like = api.call('user.get', {'filter': {'username': [like_username]}, 'output': ['roleid'], 'selectUsrgrps': ['usrgrpid']})[0]
    name, password = 'd111-' + secrets.token_hex(3), secrets.token_urlsafe(24) + 'aA1!'
    userid = api.call('user.create', {'username': name, 'passwd': password, 'roleid': like['roleid'],
                                      'usrgrps': [{'usrgrpid': g['usrgrpid']} for g in like['usrgrps']]})['userids'][0]
    case.addClassCleanup(api.call, 'user.delete', [userid])
    return Page(name, password)


def super_page():
    if not os.environ.get('ZBX_UI_USER') or not os.environ.get('ZBX_UI_PASSWORD'):
        raise unittest.SkipTest('ZBX_UI_USER and ZBX_UI_PASSWORD are not set')
    return Page(os.environ['ZBX_UI_USER'], os.environ['ZBX_UI_PASSWORD'])


def run_row(conn):
    conn.commit()
    return db.rows(conn, 'SELECT * FROM topo_run WHERE id = 1')[0]


def execute(conn, sql, params=()):
    cur = conn.cursor()
    cur.execute(sql, params)
    cur.close()


def admin_api(case, username=ADMIN):
    """An API client of a user of the type Admin with a token that the test makes and removes."""
    userid = api.call('user.get', {'filter': {'username': [username]}, 'output': ['userid']})[0]['userid']
    tokenid = api.call('token.create', [{'name': 'd111-test', 'userid': userid}])['tokenids'][0]
    case.addClassCleanup(api.call, 'token.delete', [tokenid])
    return zbx.Api(settings['zabbix']['url'], api.call('token.generate', [tokenid])[0]['token'])


def actions(ops, user_type=3):
    """Operator actions through CTopologyPrototype under the run lock, as the controllers of the page call it (c_decision_actions.php)."""
    with walk_check.tempfile.NamedTemporaryFile('w', suffix='.json') as f:
        json.dump(ops, f)
        f.flush()
        p = walk_check.subprocess.run(['php', os.path.join(HERE, 'c_decision_actions.php'), 'mysql:unix_socket=%s;dbname=zabbix' % settings['db_socket'], settings.get('db_user', 'zabbix'), f.name],
                                      capture_output=True, text=True, timeout=600, env=dict(os.environ, TOPOLOGY_ACTIONS_USER_TYPE=str(user_type), TOPOLOGY_ACTIONS_KEEP_REQUEST='1'))
    out = [json.loads(l) for l in p.stdout.splitlines() if l.startswith('{')]
    if p.returncode != 0 or not out or not all(r['ok'] for r in out):
        raise RuntimeError('actions failed: %s %s' % (out, p.stderr[-500:]))
    return out


class RunRow(unittest.TestCase):
    """The run row as the test found it, put back after each test."""

    def setUp(self):
        self.saved = {k: run_row(self.conn)[k] for k in RUN_FIELDS}
        self.stop(1)

    def tearDown(self):
        execute(self.conn, 'UPDATE topo_run SET %s WHERE id = 1' % ', '.join('%s = %%s' % k for k in RUN_FIELDS), tuple(self.saved[k] for k in RUN_FIELDS))

    def stop(self, value):
        execute(self.conn, "UPDATE topo_run SET automatic_runs_stopped = %s, requested_at = 0, requested_by = '', requested_reason = '' WHERE id = 1", (value,))


class RequestAfterCrash(RunRow):
    """Part 2: while the automatic runs are stopped after a crash, only a Super admin requests the next run."""

    @classmethod
    def setUpClass(cls):
        cls.conn = db.connect(settings)
        cls.addClassCleanup(cls.conn.close)
        cls.admin = admin_api(cls)
        cls.admin_page = temp_page(cls, ADMIN)

    def test_the_page_is_refused_to_an_admin(self):
        """Release 1: the topology page is for the Super admin only, so the line and the missing button of §7.1 item 6 are not reachable by another user."""
        for view in ('', 'lastrun'):
            html = self.admin_page.get(view)
            self.assertIn(REFUSED, html, view)
            self.assertNotIn(BUTTON, html, view)

    def test_the_page_of_a_super_admin_keeps_the_button(self):
        page = super_page()
        html = page.get()
        self.assertIn(BUTTON, html)
        self.assertIn('data-runs-stopped="1"', html)
        self.assertNotIn(LINE, html)

    def audits(self):
        self.conn.commit()
        return db.rows(self.conn, "SELECT COUNT(*) AS n FROM auditlog WHERE resourcename = 'Run request'")[0]['n']

    def test_an_admin_is_refused_and_nothing_is_written(self):
        before, audits = run_row(self.conn), self.audits()
        with self.assertRaises(model.LabError) as caught:
            self.admin.call('topologyrun.request', {})
        self.assertIn('Only a Super admin can request the next run.', str(caught.exception))
        after = run_row(self.conn)
        self.assertEqual({k: after[k] for k in RUN_FIELDS}, {k: before[k] for k in RUN_FIELDS})
        self.assertEqual(self.audits(), audits)

    def test_a_super_admin_requests_as_user(self):
        api.call('topologyrun.request', {})
        self.assertEqual(run_row(self.conn)['requested_reason'], 'user')

    def test_without_the_stop_an_admin_requests_as_user(self):
        self.stop(0)
        self.admin.call('topologyrun.request', {})
        row = run_row(self.conn)
        self.assertIn('user', (row['requested_reason'], row['started_reason']))      # the manager may have taken it already

    def test_accept_discovery_of_an_admin_writes_data(self):
        busy = db.rows(self.conn, "SELECT e.src_id FROM topo_edges e JOIN topo_nodes s ON s.id = e.src_id JOIN topo_nodes d ON d.id = s.device_id"
                                  " WHERE e.type = 'physical_link' AND d.represented_by_node_id IS NOT NULL ORDER BY e.id LIMIT 1")[0]['src_id']
        free = db.rows(self.conn, "SELECT MIN(p.id) AS id FROM topo_nodes p WHERE p.type = 'port' AND COALESCE(JSON_EXTRACT(p.attrs, '$.pseudo'), 'false') <> 'true'"
                                  ' AND NOT EXISTS (SELECT 1 FROM topo_edges e WHERE e.src_id = p.id OR e.dst_id = p.id) GROUP BY p.device_id ORDER BY p.device_id LIMIT 5')[4]['id']
        link = str(actions([{'op': 'linkports', 'src': busy, 'dst': free}])[0]['result'])
        try:
            runner.run_ingest(settings)
            self.stop(1)      # a user's run that ends lifts the stop
            actions([{'op': 'acceptdiscovery', 'edges': [link]}], user_type=2)
            self.assertEqual(run_row(self.conn)['requested_reason'], 'data')
        finally:
            runner.run_ingest(settings)      # a Super admin's run deletes the accepted link (or the link stays, when the accept failed: it is removed)
            self.conn.commit()
            if db.rows(self.conn, 'SELECT id FROM topo_edges WHERE id = %s', (link,)):
                actions([{'op': 'removelink', 'edge': link}])


class CrashReporter(RunRow):
    """Part 3: the reporter host of a crash is shown to a user who can read it."""

    CRASH_FIELDS = ('status', 'error', 'crash_mark')

    @classmethod
    def setUpClass(cls):
        cls.conn = db.connect(settings)
        cls.addClassCleanup(cls.conn.close)
        everything = api.call('host.get', {'output': ['hostid', 'host']})
        for username in CANDIDATES:      # the first Admin of the lab that reads some hosts and not all
            cls.admin = admin_api(cls, username)
            seen = {h['hostid'] for h in cls.admin.call('host.get', {'output': ['hostid']})}
            if 0 < len(seen) < len(everything):
                break
        else:
            raise unittest.SkipTest('no user of %s reads some hosts and not all' % ', '.join(CANDIDATES))
        cls.hidden = [h for h in everything if h['hostid'] not in seen][0]
        cls.readable = [h for h in everything if h['hostid'] in seen][0]

    def setUp(self):
        super().setUp()
        self.crash_saved = {k: run_row(self.conn)[k] for k in self.CRASH_FIELDS}

    def tearDown(self):
        execute(self.conn, 'UPDATE topo_run SET %s WHERE id = 1' % ', '.join('%s = %%s' % k for k in self.CRASH_FIELDS), tuple(self.crash_saved[k] for k in self.CRASH_FIELDS))
        super().tearDown()

    def crash(self, host):
        mark = {'mark': {'stage': 'observe', 'hostid': int(host['hostid']), 'host': host['host'], 'snapshots': [{'itemid': 999999, 'name': 'd111 rule', 'rows_hash': 'x'}]},
                'snapshot_states': [{'itemid': 999999, 'state': 'unavailable'}]}
        execute(self.conn, "UPDATE topo_run SET status = 'error', error = %s, crash_mark = %s WHERE id = 1",
                ('The run stopped in or after reporter %s, observe' % host['host'], json.dumps(mark)))

    def test_a_user_who_cannot_read_the_host_gets_no_trace_of_it(self):
        self.crash(self.hidden)
        run = self.admin.call('topologyrun.get', {'output': 'extend'})
        self.assertEqual(run['error'], 'The run stopped in or after a reporter step, observe')
        self.assertEqual(run['crash'], {'mark': {'stage': 'observe'}})
        text = json.dumps(run)
        for secret in (self.hidden['host'], self.hidden['hostid'], '999999', 'd111 rule'):
            self.assertNotIn(secret, text)

    def test_a_user_who_reads_the_host_sees_it(self):
        self.crash(self.readable)
        run = self.admin.call('topologyrun.get', {'output': 'extend'})
        self.assertIn(self.readable['host'], run['error'])
        self.assertEqual(str(run['crash']['mark']['hostid']), self.readable['hostid'])

    def test_the_last_run_page_shows_a_super_admin_the_host(self):
        self.crash(self.hidden)
        self.assertIn(self.hidden['host'], super_page().get('lastrun'))

    def test_a_super_admin_sees_all(self):
        self.crash(self.hidden)
        run = api.call('topologyrun.get', {'output': 'extend'})
        self.assertIn(self.hidden['host'], run['error'])
        self.assertEqual(str(run['crash']['mark']['hostid']), self.hidden['hostid'])

    def test_a_crash_in_a_global_step_does_not_change(self):
        execute(self.conn, "UPDATE topo_run SET status = 'error', error = 'The run stopped in or after step close', crash_mark = %s WHERE id = 1",
                (json.dumps({'mark': {'step': 'close'}, 'snapshot_states': []}),))
        run = self.admin.call('topologyrun.get', {'output': 'extend'})
        self.assertEqual(run['error'], 'The run stopped in or after step close')
        self.assertEqual(run['crash']['mark'], {'step': 'close'})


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

    def test_z_no_deadlock_with_a_change_of_the_prototype(self):
        """task 221 part 5 (D118 item 8): a change of the mapping drops the header and the rows of the rule; it locks the header first too."""
        self.disable(0)
        prototype = api.call('topologyprototype.get', {'discoveryids': self.itemid, 'output': ['topology_prototypeid']})[0]['topology_prototypeid']
        a = db.connect(settings)
        a.autocommit = False
        errors = []

        def b_change():
            try:
                api.call('topologyprototype.update', [{'topology_prototypeid': prototype, 'sections': [{'section': 2, 'fields': [{'name': '{#REM_PORT}', 'value': '{#REM_PORT}'}]}]}])
            except Exception as exc:
                errors.append('B: %s' % exc)

        try:
            execute_a = a.cursor()
            execute_a.execute('SELECT itemid FROM topo_lld_snapshot WHERE itemid = %s FOR UPDATE', (self.itemid,))
            execute_a.fetchall()
            b = threading.Thread(target=b_change)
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
        self.conn.commit()
        self.assertEqual(db.rows(self.conn, 'SELECT itemid FROM topo_lld_row WHERE itemid = %s UNION ALL SELECT itemid FROM topo_lld_snapshot WHERE itemid = %s', (self.itemid, self.itemid)), [])


if __name__ == '__main__':
    unittest.main()
