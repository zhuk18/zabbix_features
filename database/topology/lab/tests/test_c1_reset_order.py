"""Task 190 (D97 item 4): the C1 runner resets the topology before it provisions the walk, and waits for a run in progress first. A fake database, a fake run and fake Zabbix calls; no Zabbix, no database.

Run from database/topology/lab/:  python3 -m unittest discover -s tests
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from labsim import c1, corpus, db  # noqa: E402
from labsim.model import LabError  # noqa: E402


class Stop(Exception):
    pass


class FakeState:
    devices = {'h1': {'snmprec': 'x', 'zabbix': {'transport': 'lld'}}}

    def monitored(self):
        return ['h1']


class FakeScenario:
    states = [FakeState()]


class ResetOrder(unittest.TestCase):
    def run_walk(self, running_polls):
        """Run run_batch with a run that is `running` for `running_polls` reads of the run row; returns the list of the calls in order (the walk stops at the provision)."""
        calls = []
        polls = {'n': running_polls}

        def in_progress():
            calls.append('poll')
            polls['n'] -= 1
            return polls['n'] >= 0

        real_wait = db.wait_no_run

        def wait(conn, timeout=db.RUN_WAIT_SECONDS, **kw):
            real_wait(conn, timeout=timeout, poll=0, sleep=lambda s: calls.append('sleep'), in_progress=in_progress)
            calls.append('waited')

        with mock.patch.object(corpus, 'read_records', return_value=[]), mock.patch.object(corpus, 'log_size', return_value=0), \
                mock.patch.object(corpus, 'Load') as load, mock.patch.object(corpus.db, 'wait_no_run', wait), \
                mock.patch.object(corpus.db, 'reset_topo', lambda conn: calls.append('reset')), \
                mock.patch.object(corpus.zbx, 'provision', lambda *a, **k: (calls.append('provision'), (_ for _ in ()).throw(Stop()))[1]), \
                mock.patch.object(corpus.ctl, 'down', lambda log: calls.append('down')), mock.patch.object(corpus.zbx, 'restore_schedule', lambda *a: None), \
                mock.patch.object(corpus, 'delete_hosts', lambda *a: None):
            load.return_value.load_max = 0
            load.return_value.mem_min = None
            try:
                corpus.run_batch(FakeScenario(), {}, object(), object(), 10, lambda s: None)
            except Stop:
                pass
        return calls

    def test_reset_comes_before_the_provision(self):
        calls = self.run_walk(0)
        self.assertLess(calls.index('reset'), calls.index('provision'))

    def test_a_run_in_progress_is_waited_for_before_the_reset(self):
        calls = self.run_walk(3)
        self.assertEqual(calls.count('sleep'), 3)
        self.assertLess(calls.index('waited'), calls.index('reset'))
        self.assertLess(calls.index('reset'), calls.index('provision'))

    def test_the_timeout_fails_the_walk_with_its_reason(self):
        clock = {'t': 0}
        with self.assertRaises(LabError) as ctx:
            db.wait_no_run(None, timeout=5, sleep=lambda s: clock.__setitem__('t', clock['t'] + 2), now=lambda: clock['t'], in_progress=lambda: True)
        self.assertIn('still in progress after 5s', str(ctx.exception))
        # as the C1 runner has it: a failed walk record with the reason
        with mock.patch.object(c1.corpus, 'run_batch', side_effect=LabError(str(ctx.exception))), mock.patch.object(c1.corpus, 'delete_hosts'), \
                mock.patch.object(c1.model, 'load_lab'), mock.patch.object(c1.corpus, 'batch_scenario'), mock.patch.object(c1.corpus, 'host_name', return_value='aos'):
            rec = c1.one('aos.snmprec', {}, None, None, 10, lambda s: None)
        self.assertEqual(rec['status'], 'failed')
        self.assertIn('still in progress', rec['error'])

    def test_a_row_without_an_owner_is_no_run(self):
        class Conn:
            pass
        with mock.patch.object(db, 'rows', return_value=[{'status': 'running', 'owner': ''}]):
            self.assertFalse(db.run_in_progress(Conn()))
        with mock.patch.object(db, 'rows', return_value=[{'status': 'running', 'owner': 'p1'}]):
            self.assertTrue(db.run_in_progress(Conn()))
        with mock.patch.object(db, 'rows', return_value=[{'status': 'done', 'owner': 'p1'}]):
            self.assertFalse(db.run_in_progress(Conn()))


if __name__ == '__main__':
    unittest.main()
