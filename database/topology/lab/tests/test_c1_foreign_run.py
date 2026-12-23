"""Task 196 (D103 items 1 and 2): the C1 runner fails a walk in which a run ran that the runner did not request, and `run_in_progress` follows the server (owner and a heartbeat not older than 120 s).
A fake database (the run row as a list of reads), a fake Zabbix and a fake run: no Zabbix, no database, no simulator.

Run from database/topology/lab/:  python3 -m unittest discover -s tests
"""
import contextlib
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from labsim import c1, corpus, db  # noqa: E402
from labsim.model import LabError  # noqa: E402


class FakeState:
    devices = {'h1': {'snmprec': 'x', 'zabbix': {'transport': 'lld'}}}

    def monitored(self):
        return ['h1']


class FakeScenario:
    states = [FakeState()]


class FakeApi:
    def call(self, method, params=None):
        return []


def row(run_id='', started_at=0, **kw):
    r = {'status': 'done', 'started_at': started_at, 'finished_at': started_at + 1 if started_at else 0, 'started_by': 'Zabbix server', 'started_reason': '', 'run_id': run_id,
         'requested_at': 0, 'requested_reason': '', 'executor_seen_at': 0, 'owner': '', 'heartbeat': 0, 'now': 1000}
    r.update(kw)
    return r


OWN = {'run_id': 'own-run', 'started_at': 500, 'status': 'done', 'error': None, 'summary': {}}


class ForeignRunInTheWalk(unittest.TestCase):
    def walk(self, reads, ingest=OWN):
        """Runs run_batch to its end with the run row read as `reads` (three reads) and the run of the runner `ingest`; returns the result or the exception."""
        reads = list(reads)
        state = {'devices': [], 'links': [], 'represented_by': {}, 'ports': {}}
        patches = [
            mock.patch.object(corpus, 'read_records', return_value=[]), mock.patch.object(corpus, 'log_size', return_value=0), mock.patch.object(corpus, 'log_problems', return_value=[]),
            mock.patch.object(corpus.db, 'wait_no_run', lambda *a, **k: None), mock.patch.object(corpus.db, 'reset_topo', lambda conn: None),
            mock.patch.object(corpus.db, 'run_row', lambda conn: reads.pop(0)), mock.patch.object(corpus.db, 'snapshot_clocks', return_value={}),
            mock.patch.object(corpus.db, 'natural_state', return_value=state), mock.patch.object(corpus.db, 'rows', return_value=[]),
            mock.patch.object(corpus.zbx, 'provision', lambda *a, **k: None), mock.patch.object(corpus.ctl, 'up', lambda *a, **k: None),
            mock.patch.object(corpus.ctl, 'down', lambda log: None),
            mock.patch.object(corpus.zbx, 'masters', return_value={'h1': {'hostid': '1', 'core': {'itemid': '5'}, 'rules': {'core': []}}}),
            mock.patch.object(corpus.zbx, 'restore_fresh_setting', lambda *a: None), mock.patch.object(corpus.zbx, 'suspend_schedule', lambda *a: None),
            mock.patch.object(corpus.zbx, 'restore_schedule', lambda *a: None), mock.patch.object(corpus.zbx, 'check_now', lambda *a: None),
            mock.patch.object(corpus.runner, 'run_ingest', return_value=ingest), mock.patch.object(corpus.runner, 'server_running', return_value=True),
            mock.patch.object(corpus, 'delete_hosts', lambda *a: None)]
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            load = stack.enter_context(mock.patch.object(corpus, 'Load'))
            load.return_value.load_max = 0
            load.return_value.mem_min = None
            try:
                return corpus.run_batch(FakeScenario(), {}, FakeApi(), object(), 10, lambda s: None)
            except corpus.ForeignRun as exc:
                return exc

    def test_no_other_run_gives_an_ok_walk(self):
        result = self.walk([row('old', 100), row('old', 100), row('own-run', 500)])
        self.assertNotIsInstance(result, Exception)
        self.assertEqual(result['errors'], [])
        self.assertEqual([r['run_id'] for r in result['run_reads']], ['old', 'old', 'own-run'])      # the three reads are kept

    def test_a_request_between_the_reads_is_no_run(self):
        # a `data` request that waits (requested_at) is not a run: only started_at and run_id count
        result = self.walk([row('old', 100), row('old', 100, requested_at=450, requested_reason='data'), row('own-run', 500)])
        self.assertNotIsInstance(result, Exception)

    def test_a_run_between_the_reset_and_the_run_of_the_runner_fails_the_walk(self):
        result = self.walk([row('old', 100), row('timer-run', 300, started_reason='timer'), row('own-run', 500)])
        self.assertIsInstance(result, corpus.ForeignRun)
        self.assertIn('a run not requested by the runner ran in the walk', str(result))
        self.assertIn('between the reset and the run of the runner', str(result))
        self.assertIn('run_id=timer-run', str(result))
        self.assertIn('started_reason=timer', str(result))
        self.assertEqual(len(result.reads), 3)

    def test_a_run_after_the_run_of_the_runner_fails_the_walk(self):
        result = self.walk([row('old', 100), row('old', 100), row('data-run', 520, started_reason='data')])
        self.assertIsInstance(result, corpus.ForeignRun)
        self.assertIn('a run not requested by the runner ran in the walk', str(result))
        self.assertIn('after the run of the runner', str(result))
        self.assertIn('run_id=data-run', str(result))

    def test_the_walk_record_is_failed_with_the_reason_and_keeps_the_reads(self):
        reads = [row('old', 100), row('timer-run', 300), row('own-run', 500)]
        exc = self.walk(reads)
        with mock.patch.object(c1.corpus, 'run_batch', side_effect=exc), mock.patch.object(c1.corpus, 'delete_hosts'), mock.patch.object(c1.model, 'load_lab'), \
                mock.patch.object(c1.corpus, 'batch_scenario'), mock.patch.object(c1.corpus, 'host_name', return_value='aos'):
            rec = c1.one('aos.snmprec', {}, None, None, 10, lambda s: None)
        self.assertEqual(rec['status'], 'failed')
        self.assertIn('a run not requested by the runner ran in the walk', rec['error'])
        self.assertEqual([r['run_id'] for r in rec['run_reads']], ['old', 'timer-run', 'own-run'])

    def test_an_ok_walk_record_keeps_the_three_reads(self):
        res = self.walk([row('old', 100), row('old', 100), row('own-run', 500)])
        res.update({'devices': {}, 'run_summary': {}, 'own_keys': []})
        with mock.patch.object(c1.corpus, 'run_batch', return_value=res), mock.patch.object(c1.model, 'load_lab'), mock.patch.object(c1.corpus, 'batch_scenario'), \
                mock.patch.object(c1.corpus, 'host_name', return_value='aos'):
            rec = c1.one('aos.snmprec', {}, None, None, 10, lambda s: None)
        self.assertEqual(len(rec['run_reads']), 3)


class RunInProgress(unittest.TestCase):
    def in_progress(self, **kw):
        base = {'owner': 'p1', 'heartbeat': 1000, 'now': 1000}
        base.update(kw)
        with mock.patch.object(db, 'rows', return_value=[base]):
            return db.run_in_progress(object())

    def test_an_owner_with_a_fresh_heartbeat_is_a_run(self):
        self.assertTrue(self.in_progress())
        self.assertTrue(self.in_progress(heartbeat=880))      # exactly the lock timeout: still held

    def test_an_owner_with_an_old_heartbeat_is_no_run(self):
        self.assertFalse(self.in_progress(heartbeat=879))      # 121 s: the lease is free (the executor takes it over)
        self.assertFalse(self.in_progress(heartbeat=0))

    def test_no_owner_is_no_run(self):
        self.assertFalse(self.in_progress(owner=''))


if __name__ == '__main__':
    unittest.main()
