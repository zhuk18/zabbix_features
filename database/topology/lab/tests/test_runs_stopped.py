"""Task 205 (lab spec 8.2 "No other run in a scenario run", D108): `labsim run` and `show` keep the automatic runs of the server stopped, write the stop again around each run of their own, put the read
value back, and fail a step in which a run ran that they did not request. A fake database (the run row, with the manager's rule that the end of a `user` run ends the stop), a fake Zabbix and a fake
stand: no Zabbix, no database, no simulator.

Run from database/topology/lab/:  python3 -m unittest discover -s tests
"""
import contextlib
import json
import os
import signal
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from labsim import runner, show  # noqa: E402


class FakeDb:
    """The run row `topo_run` (id 1): the statements that the runner sends, and the runs of the server and of users."""

    def __init__(self, stopped=0, crash_mark=None):
        self.row = {'status': 'done', 'started_at': 100, 'finished_at': 101, 'started_by': 'Zabbix server', 'started_reason': 'timer', 'run_id': 'old', 'requested_at': 0,
                    'requested_reason': '', 'executor_seen_at': 0, 'owner': '', 'heartbeat': 0, 'now': 1000, 'automatic_runs_stopped': stopped, 'crash_mark': crash_mark}
        self.clock = 200

    def cursor(self, **kw):
        fake = self

        class Cursor:
            def execute(self, sql, params=()):
                assert 'topo_run' in sql, sql
                if sql.startswith('UPDATE topo_run SET automatic_runs_stopped = %s'):
                    fake.row['automatic_runs_stopped'] = params[0]
                    self.result = []
                else:
                    self.result = [dict(fake.row)]

        return Cursor()

    @property
    def stopped(self):
        return self.row['automatic_runs_stopped']

    def run(self, reason):
        """A run of the manager: its take writes started_at and run_id, the end of a `user` run ends the stop (topology_manager_finish)."""
        self.clock += 100
        self.row.update(status='done', started_at=self.clock, finished_at=self.clock + 1, started_reason=reason, run_id='%s-%d' % (reason, self.clock))
        if reason == 'user':
            self.row['automatic_runs_stopped'] = 0
        return {'status': 'done', 'started_at': self.clock, 'finished_at': self.clock + 1, 'run_id': self.row['run_id'], 'summary': {}, 'error': ''}


def fake_rows(conn, sql, params=()):
    cur = conn.cursor()
    cur.execute(sql, params)
    return cur.result


class FakeState:
    devices = {}
    faults = {}
    active = set()

    def monitored(self):
        return []


class FakeScenario:
    id, title, sources, transport, freshness_seconds = 'F', 'fake', None, None, None
    states = [FakeState(), FakeState()]
    steps = [{'note': 'first'}, {'note': 'second'}]


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.stop_file = os.path.join(self.tmp.name, 'runs_stopped.json')
        self.patch(runner, 'STOP_FILE', self.stop_file)
        self.patch(runner.db, 'rows', fake_rows)
        self.log = []

    def patch(self, target, name, value):
        p = mock.patch.object(target, name, value, create=True)
        p.start()
        self.addCleanup(p.stop)

    def scenario(self, conn, own=None, during=None, **kw):
        """runner.run of the fake scenario. `own(step)`: the run of the runner (default: a user run); `during(step)`: called in the step before the run of the runner."""
        data = os.path.join(self.tmp.name, 'F')
        os.makedirs(data, exist_ok=True)
        with open(os.path.join(data, 'manifest.json'), 'w') as f:
            json.dump({'devices': {}}, f)
        steps = []
        self.seen = []          # the stop as the step and the run of the runner find it

        def operator(scenario, i, state, log, conn=None):
            steps.append(i)
            self.seen.append(conn.stopped)
            if during:
                during(i)

        def run_ingest(settings, timeout=3600, keep_stopped=False):
            self.seen.append(conn.stopped)
            self.assertTrue(keep_stopped)
            record = own(steps[-1]) if own else conn.run('user')
            conn.row['automatic_runs_stopped'] = 1          # what keep_stopped does (tested in RunIngest)
            return record

        state = {'links': [], 'observations': [], 'port_nodes': []}
        patches = [(runner, 'server_running', lambda: True), (runner, 'run_operator', operator), (runner, 'run_ingest', run_ingest),
                   (runner, 'create_manual_links', lambda *a: None), (runner, 'snapshot_ids', lambda conn: {})]
        patches += [(runner.ctl, 'DATA_DIR', self.tmp.name), (runner.ctl, 'up', lambda *a, **k: None), (runner.ctl, 'down', lambda log: None), (runner.ctl, 'step', lambda i, log: None)]
        patches += [(runner.zbx, n, lambda *a, **k: None) for n in ('restore_fresh_setting', 'suspend_schedule', 'restore_schedule', 'restore_sources')]
        patches += [(runner.zbx, 'masters', lambda *a: {}), (runner.zbx, 'snapshot_rows', lambda api: []), (runner.db, 'snapshot_clocks', lambda conn: {}),
                    (runner.db, 'natural_state', lambda conn: state), (runner.db, 'comparable', lambda state: {}), (runner.db, 'id_names', lambda conn: {})]
        with contextlib.ExitStack() as stack:
            for target, name, value in patches:
                stack.enter_context(mock.patch.object(target, name, value))
            return runner.run(FakeScenario(), {}, object(), conn, log=self.log.append, **kw)


class TheStop(Case):
    def test_the_stop_is_set_around_every_run_and_put_back(self):
        for before in (0, 1):
            conn = FakeDb(stopped=before)
            report = self.scenario(conn)
            self.assertEqual(self.seen, [1, 1, 1, 1])
            self.assertEqual([s['errors'] for s in report['steps']], [[], []])
            self.assertEqual(conn.stopped, before)
            self.assertFalse(os.path.exists(self.stop_file))

    def test_the_value_is_put_back_after_an_exception_and_after_sigterm(self):
        def fail(step):
            raise RuntimeError('boom')

        def terminate(step):
            os.kill(os.getpid(), signal.SIGTERM)

        for during, raised in ((fail, RuntimeError), (terminate, KeyboardInterrupt)):
            conn = FakeDb(stopped=0)
            handler = signal.getsignal(signal.SIGTERM)
            with self.assertRaises(raised):
                self.scenario(conn, during=during)
            self.assertEqual(self.seen, [1])
            self.assertEqual(conn.stopped, 0)
            self.assertEqual(signal.getsignal(signal.SIGTERM), handler)

    def test_the_stop_of_a_crash_of_the_server_stays(self):
        conn = FakeDb(stopped=0)

        def crash(step):
            conn.row.update(automatic_runs_stopped=1, crash_mark='{}')
            raise RuntimeError('the server is gone')

        with self.assertRaises(RuntimeError):
            self.scenario(conn, during=crash)
        self.assertEqual(conn.stopped, 1)
        self.assertIn('crashed run', ' '.join(self.log))


class OtherRuns(Case):
    def test_the_runs_of_the_runner_do_not_fail_a_step(self):
        report = self.scenario(FakeDb())
        self.assertEqual([s['errors'] for s in report['steps']], [[], []])
        self.assertEqual([r['run_id'] for r in report['steps'][1]['run_reads']], ['user-300', 'user-300', 'user-400'])

    def test_a_run_of_another_owner_in_the_window_fails_the_step(self):
        conn = FakeDb()
        report = self.scenario(conn, during=lambda i: i == 1 and conn.run('timer'))
        self.assertEqual(report['steps'][0]['errors'], [])
        errors = report['steps'][1]['errors']
        self.assertEqual(len(errors), 1)
        self.assertIn('a run not requested by the runner ran in the step', errors[0])
        self.assertIn('started_reason=timer', errors[0])
        self.assertEqual(runner.exit_code(report), 1)

    def test_a_run_after_the_run_of_the_runner_fails_the_step(self):
        conn = FakeDb()

        def own(step):
            record = conn.run('user')
            conn.run('data')
            return record

        report = self.scenario(conn, own=own)
        self.assertIn('after the run of the runner', report['steps'][0]['errors'][0])


class Down(Case):
    def down(self, conn):
        self.patch(show.ctl, 'load_state', lambda: None)
        self.patch(show.ctl, 'down', lambda log: None)
        self.patch(show.db, 'connect', lambda settings: conn)
        self.patch(runner, 'FRESH_FILE', os.path.join(self.tmp.name, 'freshness.json'))
        conn.close = lambda: None
        show.stop({}, lambda: self.fail('no API is needed'), self.log.append)

    def test_down_puts_back_a_stop_that_a_killed_run_left(self):
        conn = FakeDb(stopped=1)
        with open(self.stop_file, 'w') as f:
            json.dump({'automatic_runs_stopped': 0}, f)
        self.down(conn)
        self.assertEqual(conn.stopped, 0)
        self.assertFalse(os.path.exists(self.stop_file))

    def test_down_leaves_a_stop_that_no_run_of_the_lab_set(self):
        conn = FakeDb(stopped=1)
        self.down(conn)
        self.assertEqual(conn.stopped, 1)

    def test_the_next_run_puts_back_what_a_killed_run_left(self):
        conn = FakeDb(stopped=1)
        with open(self.stop_file, 'w') as f:
            json.dump({'automatic_runs_stopped': 0}, f)
        self.scenario(conn)
        self.assertEqual(conn.stopped, 0)

    def test_a_stop_that_a_living_process_holds_is_left_to_it(self):
        conn = FakeDb(stopped=1)
        with open(self.stop_file, 'w') as f:
            json.dump({'automatic_runs_stopped': 0, 'pid': os.getppid()}, f)      # a process that is alive: the holder outside
        self.down(conn)
        with runner.automatic_runs_stopped(conn, self.log.append):
            conn.run('user')
        self.assertTrue(os.path.exists(self.stop_file))
        self.assertIsNone(runner.restore_runs_stopped(conn, self.log.append))

    def test_a_block_inside_a_block_leaves_the_value_to_the_outer_one(self):
        conn = FakeDb(stopped=0)
        with runner.automatic_runs_stopped(conn, self.log.append):
            with runner.automatic_runs_stopped(conn, self.log.append):
                pass
            self.assertEqual(conn.stopped, 1)
        self.assertEqual(conn.stopped, 0)
        self.assertFalse(os.path.exists(self.stop_file))


class RunIngest(Case):
    def test_the_stop_is_written_again_while_the_run_is_waited_for_and_at_its_end(self):
        conn = FakeDb(stopped=1)
        conn.close = lambda: None
        polls = []
        got = []

        class Api:
            def __init__(self, url):
                pass

            def call(self, method, params=None):
                if method == 'topologyrun.request':
                    polls.append(0)
                    return {}
                if not polls:
                    return {'status': '3', 'started_at': '100', 'finished_at': '101'}
                polls.append(conn.stopped)
                if len(polls) < 3:
                    return {'status': '2', 'finished_at': '0'}
                record = conn.run('user')          # the run ends: the manager clears the stop
                return {'status': '3', 'started_at': str(record['started_at']), 'finished_at': str(2 ** 40), 'started_reason': 'user'}

        self.patch(runner.zbx, 'Api', Api)
        self.patch(runner.db, 'connect', lambda settings: conn)
        self.patch(runner, 'STOP_POLL', 0.01)
        got.append(runner.run_ingest({'zabbix': {'url': 'x'}}, keep_stopped=True))
        self.assertEqual(polls[1:], [1, 1])
        self.assertEqual(conn.stopped, 1)
        self.assertEqual(got[0]['status'], 'done')


if __name__ == '__main__':
    unittest.main()
