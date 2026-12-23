"""Task 198 (report server/016 part 3): `labsim c1` and the corpus runs stop on an enabled host that the runner did not make and that has an interface on a walk address, before the first
walk (exit code 2) and in each walk. A fake database (a table of hosts), a fake Zabbix and a fake run: no Zabbix, no database, no simulator.

Run from database/topology/lab/:  python3 -m unittest discover -s tests
"""
import contextlib
import io
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from labsim import __main__ as cli, c1, corpus, db  # noqa: E402
from labsim.model import LabError  # noqa: E402


class FakeHosts:
    """The hosts and interfaces of the fake database. `rows` answers the query of db.hosts_on_addresses as the SQL does: status 0, useip 1, ip among the arguments."""
    def __init__(self, hosts=()):
        self.hosts = list(hosts)
        self.sql = []

    def rows(self, conn, sql, args=()):
        if 'FROM hosts h' not in sql:
            return []
        self.sql.append(sql)
        return [{'hostid': h['hostid'], 'host': h['host'], 'ip': h['ip']} for h in self.hosts if h.get('status', 0) == 0 and h.get('flags', 0) in (0, 4) and h.get('useip', 1) == 1 and h['ip'] in args]


def host(name, ip='198.51.100.201', hostid='10849', **kw):
    return dict({'hostid': hostid, 'host': name, 'ip': ip}, **kw)


FILES = ['/c/aos.snmprec', '/c/ios.snmprec']


def row(run_id='', started_at=0):
    return {'status': 'done', 'started_at': started_at, 'finished_at': started_at + 1 if started_at else 0, 'started_by': 'Zabbix server', 'started_reason': '', 'run_id': run_id,
            'requested_at': 0, 'requested_reason': '', 'executor_seen_at': 0, 'owner': '', 'heartbeat': 0, 'now': 1000}


class FakeState:
    devices = {'aos': {'snmprec': 'x', 'ip': '198.51.100.201', 'zabbix': {'transport': 'lld'}}}

    def monitored(self):
        return ['aos']


class FakeScenario:
    states = [FakeState()]


class FakeApi:
    def call(self, method, params=None):
        return []


@contextlib.contextmanager
def fake_lab(table):
    """A lab with no Zabbix: `corpus.run_batch` goes through to its end with the hosts table `table`."""
    with contextlib.ExitStack() as stack:
        for patch in [
                mock.patch.object(corpus, 'read_records', return_value=[]), mock.patch.object(corpus, 'log_size', return_value=0), mock.patch.object(corpus, 'log_problems', return_value=[]),
                mock.patch.object(corpus.db, 'wait_no_run', lambda *a, **k: None), mock.patch.object(corpus.db, 'reset_topo', lambda conn: None),
                mock.patch.object(corpus.db, 'run_row', side_effect=lambda conn: row('old', 100)), mock.patch.object(corpus.db, 'snapshot_clocks', return_value={}),
                mock.patch.object(corpus.db, 'natural_state', return_value={'devices': [], 'links': [], 'represented_by': {}, 'ports': {}}),
                mock.patch.object(corpus.db, 'rows', table.rows),
                mock.patch.object(corpus.zbx, 'provision', lambda *a, **k: None), mock.patch.object(corpus.ctl, 'up', lambda *a, **k: None),
                mock.patch.object(corpus.ctl, 'down', lambda log: None),
                mock.patch.object(corpus.zbx, 'masters', return_value={'aos': {'hostid': '1', 'core': {'itemid': '5'}, 'rules': {'core': []}}}),
                mock.patch.object(corpus.zbx, 'restore_fresh_setting', lambda *a: None), mock.patch.object(corpus.zbx, 'suspend_schedule', lambda *a: None),
                mock.patch.object(corpus.zbx, 'restore_schedule', lambda *a: None), mock.patch.object(corpus.zbx, 'check_now', lambda *a: None),
                mock.patch.object(corpus.runner, 'run_ingest', return_value={'run_id': 'old', 'started_at': 100, 'status': 'done', 'summary': {}}),
                mock.patch.object(corpus.runner, 'server_running', return_value=True), mock.patch.object(corpus, 'delete_hosts', lambda *a: None)]:
            stack.enter_context(patch)
        load = stack.enter_context(mock.patch.object(corpus, 'Load'))
        load.return_value.load_max = 0
        load.return_value.mem_min = None
        yield


def one_walk(table):
    return corpus.run_batch(FakeScenario(), {}, FakeApi(), object(), 10, lambda s: None)


class BeforeTheFirstWalk(unittest.TestCase):
    def run_c1(self, table, files=None):
        walks = []
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(corpus.db, 'rows', table.rows), mock.patch.object(corpus, 'corpus_files', return_value=FILES), \
                mock.patch.object(c1, 'one', side_effect=lambda path, *a: walks.append(path) or {'status': 'ok', 'file': path}):
            report = c1.run({}, None, object(), files, 10, os.path.join(tmp, 'r.json'), lambda s: None)
        return report, walks

    def test_no_foreign_host_gives_a_run(self):
        report, walks = self.run_c1(FakeHosts([host('somebody-else', '192.0.2.50')]))
        self.assertEqual(len(walks), 2)
        self.assertTrue(report['complete'])

    def test_an_enabled_foreign_host_on_a_walk_address_stops_the_run_before_the_first_walk(self):
        table = FakeHosts([host('UX-Isle2', '198.51.100.201', '10849')])
        with self.assertRaises(corpus.ForeignHost) as ctx:
            self.run_c1(table)
        message = str(ctx.exception)
        self.assertIn('UX-Isle2', message)
        self.assertIn('10849', message)
        self.assertIn('198.51.100.201', message)
        self.assertIn('disable the host or move its interface for the time of the run', message)
        self.assertIsInstance(ctx.exception, LabError)          # the command line turns a LabError into exit code 2
        walks = []
        with self.assertRaises(corpus.ForeignHost), mock.patch.object(corpus.db, 'rows', table.rows), mock.patch.object(corpus, 'corpus_files', return_value=FILES), \
                mock.patch.object(c1, 'one', side_effect=lambda path, *a: walks.append(path)), tempfile.TemporaryDirectory() as tmp:
            c1.run({}, None, object(), None, 10, os.path.join(tmp, 'r.json'), lambda s: None)
        self.assertEqual(walks, [], 'a walk ran')

    def test_the_command_exits_with_code_2_and_prints_the_message(self):
        table = FakeHosts([host('UX-Isle2')])
        err = io.StringIO()
        lab = mock.Mock(settings={'zabbix': {'url': 'http://x'}})
        with mock.patch.object(cli.model, 'load_lab', return_value=lab), mock.patch.object(cli.db, 'connect', return_value=mock.Mock(close=lambda: None)), \
                mock.patch.object(cli.zbx, 'Api'), mock.patch.object(corpus.db, 'rows', table.rows), mock.patch.object(corpus, 'corpus_files', return_value=FILES), \
                mock.patch.object(c1, 'one', side_effect=AssertionError('a walk ran')), contextlib.redirect_stderr(err):
            code = cli.main(['c1', 'run'])
        self.assertEqual(code, 2)
        self.assertIn('UX-Isle2', err.getvalue())
        self.assertIn('disable the host or move its interface for the time of the run', err.getvalue())

    def test_a_disabled_host_does_not_stop_the_run(self):
        report, walks = self.run_c1(FakeHosts([host('UX-Isle2', status=1)]))
        self.assertEqual(len(walks), 2)

    def test_a_host_prototype_does_not_stop_the_run_a_discovered_host_does(self):
        # task 199 part 4: a host prototype (flags 2) is not polled; a plain host (0) and a discovered one (4) are
        report, walks = self.run_c1(FakeHosts([host('UX-proto', flags=2)]))
        self.assertEqual(len(walks), 2)
        with self.assertRaises(corpus.ForeignHost):
            self.run_c1(FakeHosts([host('UX-found', flags=4)]))
        with self.assertRaises(corpus.ForeignHost):
            self.run_c1(FakeHosts([host('UX-plain', flags=0)]))

    def test_the_runners_own_host_does_not_stop_the_run(self):
        # a host of an earlier run of the runner is named as the walk is: it is the runner's, `provision` makes it again
        report, walks = self.run_c1(FakeHosts([host('aos'), host('ios', '198.51.100.201', '2')]))
        self.assertEqual(len(walks), 2)

    def test_the_query_reads_enabled_hosts_with_a_polled_address_and_the_addresses_of_the_walks(self):
        table = FakeHosts()
        self.run_c1(table)
        sql = ' '.join(table.sql[0].split())
        self.assertIn('h.status = 0', sql)
        self.assertIn('i.useip = 1', sql)
        self.assertIn('h.flags IN (0, 4)', sql)
        self.assertEqual(corpus.batch_addresses(FILES), {'aos': '198.51.100.201', 'ios': '198.51.100.202'})


class InTheWalk(unittest.TestCase):
    def test_no_foreign_host_gives_an_ok_walk(self):
        table = FakeHosts([host('somebody-else', '192.0.2.50')])
        with fake_lab(table):
            result = one_walk(table)
        self.assertEqual(result['errors'], [])

    def test_a_host_enabled_between_two_walks_fails_the_second_walk(self):
        table = FakeHosts()
        with fake_lab(table):
            first = one_walk(table)
            table.hosts.append(host('UX-Isle2'))          # enabled after the first walk
            with self.assertRaises(corpus.ForeignHost) as ctx:
                one_walk(table)
        self.assertEqual(first['errors'], [])
        self.assertIn('UX-Isle2 (hostid 10849)', str(ctx.exception))
        self.assertIn('198.51.100.201', str(ctx.exception))

    def test_a_host_enabled_during_the_walk_fails_the_walk(self):
        table = FakeHosts()
        calls = {'n': 0}
        real = table.rows

        def rows(conn, sql, args=()):
            if 'FROM hosts h' in sql:
                calls['n'] += 1
                if calls['n'] == 2:          # the check before the run of the runner
                    table.hosts.append(host('UX-Isle2'))
            return real(conn, sql, args)
        table.rows = rows
        with fake_lab(table):
            with self.assertRaises(corpus.ForeignHost):
                one_walk(table)

    def test_the_walk_record_is_failed_with_the_reason(self):
        table = FakeHosts([host('UX-Isle2')])
        with fake_lab(table), mock.patch.object(c1.model, 'load_lab'), mock.patch.object(c1.corpus, 'batch_scenario', return_value=FakeScenario()), \
                mock.patch.object(c1.corpus, 'delete_hosts'):
            rec = c1.one('/c/aos.snmprec', {}, FakeApi(), object(), 10, lambda s: None)
        self.assertEqual(rec['status'], 'failed')
        self.assertIn('UX-Isle2', rec['error'])
        self.assertIn('disable the host or move its interface for the time of the run', rec['error'])


if __name__ == '__main__':
    unittest.main()
