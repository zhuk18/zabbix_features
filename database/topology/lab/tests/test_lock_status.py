"""Task 236 part 4: `labsim status --json` and the owner lock (labsim/lock.py, labsim/statusjson.py). Files in a temporary directory; no stand, no database, no Zabbix.

Run from database/topology/lab/:  python3 -m unittest tests.test_lock_status   (or: python3 -m unittest discover -s tests)
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from labsim import __main__ as cli, ctl, lock, statusjson   # noqa: E402


def dead_pid():
    p = subprocess.Popen([sys.executable, '-c', 'pass'])
    p.wait()
    return p.pid


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.run_dir = os.path.join(self.tmp.name, 'run')
        os.makedirs(self.run_dir)
        self.reports = os.path.join(self.tmp.name, 'reports')
        os.makedirs(self.reports)
        patch = mock.patch.dict(os.environ, {'LABSIM_OWNER': 'tester'})
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.tmp.cleanup)

    def as_owner(self, name):
        return mock.patch.dict(os.environ, {'LABSIM_OWNER': name})


class StatusJson(Base):
    def test_nothing_up(self):
        out = statusjson.build(now=1000, run_dir=self.run_dir, reports_dir=self.reports)
        self.assertEqual(json.loads(json.dumps(out)), out)
        self.assertEqual({k: out[k] for k in ('stand', 'scenario', 'step', 'mode', 'lab', 'devices', 'lock', 'reports', 'restore_pending')},
                         {'stand': None, 'scenario': None, 'step': None, 'mode': None, 'lab': None, 'devices': [], 'lock': None, 'reports': [], 'restore_pending': []})
        self.assertEqual(out['freshness_macro'], {'pending': False, 'value': None})
        self.assertEqual(set(out['proxies']), {'lab-proxy-a', 'lab-proxy-b'})
        self.assertTrue(all(p == {'running': False, 'pid': None} for p in out['proxies'].values()))

    def test_fake_state(self):
        state = {'scenario': 'D1', 'step': 2, 'stand': 'lab-office-demo', 'mode': 'show', 'lab': '/x/lab-office.yaml',
                 'devices': {'B': {'pid': os.getpid(), 'ip': '192.0.2.2', 'port': 1611, 'fault': None, 'mux': {}},
                             'A': {'pid': dead_pid(), 'ip': '192.0.2.1', 'port': 1611, 'fault': 'slow', 'mux': {}}}}
        with open(os.path.join(self.run_dir, 'state.json'), 'w') as f:
            json.dump(state, f)
        with open(os.path.join(self.run_dir, 'freshness.json'), 'w') as f:
            json.dump({'was': '3600'}, f)
        open(os.path.join(self.run_dir, 'schedule.json'), 'w').close()
        os.makedirs(os.path.join(self.run_dir, 'proxies'))
        with open(os.path.join(self.run_dir, 'proxies', 'lab-proxy-a.pid'), 'w') as f:
            f.write(str(os.getpid()))
        with open(os.path.join(self.run_dir, 'proxies', 'lab-proxy-b.pid'), 'w') as f:
            f.write(str(dead_pid()))
        for i, name in enumerate(('old.json', 'new.json')):
            path = os.path.join(self.reports, name)
            with open(path, 'w') as f:
                f.write('x' * (i + 1))
            os.utime(path, (1000 + i, 1000 + i))
        out = statusjson.build(now=2000, run_dir=self.run_dir, reports_dir=self.reports)
        self.assertEqual((out['stand'], out['scenario'], out['step'], out['mode'], out['lab']), ('lab-office-demo', 'D1', 2, 'show', '/x/lab-office.yaml'))
        self.assertEqual([(d['name'], d['alive'], d['fault']) for d in out['devices']], [('A', False, 'slow'), ('B', True, None)])
        self.assertEqual(out['freshness_macro'], {'pending': True, 'value': '3600'})
        self.assertEqual(out['restore_pending'], ['schedule', 'freshness'])
        self.assertEqual(out['proxies']['lab-proxy-a'], {'running': True, 'pid': os.getpid()})
        self.assertEqual(out['proxies']['lab-proxy-b'], {'running': False, 'pid': None})
        self.assertEqual([(r['name'], r['size']) for r in out['reports']], [('new.json', 2), ('old.json', 1)])

    def test_reports_are_the_last_twenty(self):
        for i in range(25):
            path = os.path.join(self.reports, 'r%02d.json' % i)
            open(path, 'w').close()
            os.utime(path, (1000 + i, 1000 + i))
        out = statusjson.build(run_dir=self.run_dir, reports_dir=self.reports)
        self.assertEqual(len(out['reports']), 20)
        self.assertEqual(out['reports'][0]['name'], 'r24.json')

    def test_lock_with_age(self):
        lock.take('D1 step 2', run_dir=self.run_dir)
        held = lock.read(self.run_dir)
        out = statusjson.build(now=held['since'] + 90, run_dir=self.run_dir, reports_dir=self.reports)
        self.assertEqual((out['lock']['owner'], out['lock']['note'], out['lock']['age'], out['lock']['implicit']), ('tester', 'D1 step 2', 90, False))

    def test_status_json_command_needs_nothing(self):
        with mock.patch.object(ctl, 'RUN_DIR', self.run_dir), mock.patch.object(ctl, 'STATE', os.path.join(self.run_dir, 'state.json')), \
                mock.patch.object(statusjson, 'REPORTS_DIR', self.reports), mock.patch.object(statusjson, 'PROXIES_DIR', os.path.join(self.run_dir, 'proxies')), \
                mock.patch.dict(os.environ, {}, clear=False), mock.patch('builtins.print') as pr:
            os.environ.pop('ZBX_TOKEN', None)
            self.assertEqual(cli.main(['status', '--json']), 0)
        self.assertIsNone(json.loads(pr.call_args[0][0])['stand'])


class Lock(Base):
    def test_take_release(self):
        held = lock.take('note', run_dir=self.run_dir)
        self.assertEqual((held['owner'], held['note'], held['implicit']), ('tester', 'note', False))
        self.assertEqual(lock.read(self.run_dir)['note'], 'note')
        self.assertEqual(lock.release(self.run_dir)['owner'], 'tester')
        self.assertIsNone(lock.read(self.run_dir))
        self.assertIsNone(lock.release(self.run_dir))

    def test_owner_default(self):
        with mock.patch.dict(os.environ):
            os.environ.pop('LABSIM_OWNER')
            self.assertRegex(lock.owner(), r'^.+@.+$')

    def test_take_by_another_owner_is_refused(self):
        lock.take('mine', run_dir=self.run_dir)
        with self.as_owner('agent'):
            with self.assertRaises(lock.LockHeld) as cm:
                lock.take('', run_dir=self.run_dir)
            self.assertIn('the lab is held by tester since', str(cm.exception))
            self.assertIn(': mine', str(cm.exception))
            with self.assertRaises(lock.LockHeld):
                lock.release(self.run_dir)
        self.assertEqual(lock.read(self.run_dir)['owner'], 'tester')

    def test_take_if_needed_leaves_own_lock(self):
        lock.take('outer', run_dir=self.run_dir)
        self.assertIsNone(lock.take('inner', run_dir=self.run_dir, if_needed=True))
        self.assertEqual(lock.read(self.run_dir)['note'], 'outer')

    def test_break_writes_the_log(self):
        lock.take('D1 step 2', run_dir=self.run_dir)
        with self.as_owner('agent'):
            with self.assertRaises(lock.LabError):
                lock.break_lock('', run_dir=self.run_dir)
            self.assertEqual(lock.break_lock('stuck session', run_dir=self.run_dir)['owner'], 'tester')
        self.assertIsNone(lock.read(self.run_dir))
        line = open(os.path.join(self.run_dir, 'lock.log')).read().rstrip('\n').split('\t')
        self.assertEqual((line[1], line[3]), ('agent', 'stuck session'))
        self.assertIn('tester', line[2])
        self.assertIn('D1 step 2', line[2])

    def test_command_refused_with_exit_3_and_nothing_changed(self):
        state = os.path.join(self.run_dir, 'state.json')
        with open(state, 'w') as f:
            json.dump({'scenario': 'D1', 'step': 2, 'devices': {}}, f)
        before = open(state).read()
        lock.take('D1 step 2', run_dir=self.run_dir)
        with self.as_owner('agent'), mock.patch.object(ctl, 'RUN_DIR', self.run_dir), mock.patch.object(ctl, 'STATE', state), mock.patch('sys.stderr') as err:
            for argv in (['step', '3'], ['down'], ['run', 'R1', '--reset'], ['restore']):
                self.assertEqual(cli.main(argv), 3, argv)
        self.assertEqual(open(state).read(), before)
        self.assertEqual(lock.read(self.run_dir)['owner'], 'tester')
        self.assertIn('the lab is held by tester since', ''.join(c.args[0] for c in err.write.call_args_list))

    def test_read_only_commands_never_check(self):
        lock.take('x', run_dir=self.run_dir)
        for argv, mutating in ((['status'], False), (['status', '--json'], False), (['export-walks', 'S0', '0'], False), (['compare-reports', 'a', 'b'], False), (['gen', 'S0'], False),
                               (['bench', 'shares'], False), (['c1', 'compare'], False), (['c1', 'analyze'], False), (['c1', 'baseline'], False), (['corpus-smoke', '--dry-run'], False),
                               (['up'], True), (['down'], True), (['show', 'D1'], True), (['step', '1'], True), (['fault', 'a', 'b'], True), (['provision', 'S0'], True), (['run', 'S0'], True),
                               (['restore'], True), (['remove', 'S0'], True), (['bench', 'run'], True), (['c1', 'run'], True), (['corpus-smoke'], True)):
            ns = self.parse(argv)
            self.assertEqual(cli.changes_lab(ns), mutating, argv)

    def parse(self, argv):
        captured = {}
        with mock.patch.object(cli, '_dispatch', side_effect=lambda a: captured.setdefault('a', a) and 0), mock.patch.object(cli.lock, 'guard') as g:
            cli.main(argv)
        return captured['a']

    def test_implicit_lock_taken_and_released(self):
        with lock.guard(self.run_dir) as entry:
            held = lock.read(self.run_dir)
            self.assertTrue(held['implicit'])
            self.assertEqual(held['pid'], os.getpid())
            self.assertIsNotNone(entry)
        self.assertIsNone(lock.read(self.run_dir))

    def test_implicit_lock_released_after_an_exception(self):
        with self.assertRaises(RuntimeError):
            with lock.guard(self.run_dir):
                raise RuntimeError('boom')
        self.assertIsNone(lock.read(self.run_dir))

    def test_implicit_lock_released_on_sigterm(self):
        import signal
        with self.assertRaises(SystemExit):
            with lock.guard(self.run_dir):
                signal.raise_signal(signal.SIGTERM)
        self.assertIsNone(lock.read(self.run_dir))

    def test_guard_refuses_another_owner(self):
        lock.take('x', run_dir=self.run_dir)
        with self.as_owner('agent'):
            with self.assertRaises(lock.LockHeld):
                with lock.guard(self.run_dir):
                    self.fail('must not run')

    def test_guard_of_the_same_owner_keeps_the_lock(self):
        lock.take('x', run_dir=self.run_dir)
        with lock.guard(self.run_dir) as entry:
            self.assertIsNone(entry)
        self.assertEqual(lock.read(self.run_dir)['note'], 'x')

    def test_stale_implicit_lock_is_cleared(self):
        with open(lock.lock_path(self.run_dir), 'w') as f:
            json.dump({'owner': 'agent', 'note': '', 'since': int(time.time()) - 5, 'pid': dead_pid(), 'implicit': True}, f)
        with lock.guard(self.run_dir) as entry:           # another owner's, but its taker is dead
            self.assertIsNotNone(entry)
            self.assertEqual(lock.read(self.run_dir)['owner'], 'tester')
        self.assertIsNone(lock.read(self.run_dir))

    def test_implicit_lock_of_a_live_taker_is_respected(self):
        with open(lock.lock_path(self.run_dir), 'w') as f:
            json.dump({'owner': 'agent', 'note': '', 'since': int(time.time()), 'pid': os.getpid(), 'implicit': True}, f)
        with self.assertRaises(lock.LockHeld):
            with lock.guard(self.run_dir):
                pass

    def test_explicit_lock_is_kept_when_its_taker_is_dead(self):
        with open(lock.lock_path(self.run_dir), 'w') as f:
            json.dump({'owner': 'agent', 'note': 'looking at D1', 'since': int(time.time()) - 5000, 'pid': dead_pid(), 'implicit': False}, f)
        with self.assertRaises(lock.LockHeld) as cm:
            with lock.guard(self.run_dir):
                pass
        self.assertIn('looking at D1', str(cm.exception))
        self.assertEqual(lock.read(self.run_dir)['owner'], 'agent')

    def test_two_takers_one_winner(self):
        self.assertTrue(lock._write_new({'owner': 'a', 'since': 1, 'pid': 1}, self.run_dir))
        self.assertFalse(lock._write_new({'owner': 'b', 'since': 2, 'pid': 2}, self.run_dir))
        self.assertEqual(lock.read(self.run_dir)['owner'], 'a')


if __name__ == '__main__':
    unittest.main()
