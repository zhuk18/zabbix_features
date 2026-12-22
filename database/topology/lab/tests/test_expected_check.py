"""Task 240_fix: `expected_check.py corpus --run` fails when a walk fails or nothing was compared (C1 itself goes on after a failed walk and exits 0). No Zabbix and no database: `labsim c1 run` is
replaced by a function that writes the result and the fingerprints it would write.

Run from database/topology/lab/:  python3 -m unittest discover -s tests
"""
import contextlib
import io
import json
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import expected_check as ec  # noqa: E402

FP = {'counts': {'devices': 1}, 'devices': [], 'ports': [], 'edges': [], 'observations': []}


class CorpusRun(unittest.TestCase):
    def run_check(self, walks, fingerprints, asked):
        def labsim(lab, *args, env=None, check=True):
            with open(args[args.index('--result') + 1], 'w') as f:
                json.dump({'walks': walks}, f)
            for name in fingerprints:
                with open(os.path.join(env['C1_FP_DIR'], name + '.fp.json'), 'w') as f:
                    json.dump(FP, f)

        out = io.StringIO()
        with mock.patch.object(ec, 'labsim', labsim), mock.patch.object(ec, 'runs_stopped', contextlib.nullcontext), mock.patch.object(ec, 'mask', lambda fp: fp), \
                mock.patch.object(ec, 'load', lambda path: FP), mock.patch.object(ec, 'path_of', lambda *a: __file__), mock.patch.object(ec, 'differences', lambda a, b: []), \
                mock.patch.dict(os.environ, {'ZBX_TOKEN': 'x'}), mock.patch.dict(sys.modules, {'lab_guard': types.SimpleNamespace(main=lambda a: 0)}), contextlib.redirect_stdout(out):
            code = ec.main(['corpus', '--run'] + (['--files', ','.join(asked)] if asked else []))
        return code, out.getvalue()

    def test_equal(self):
        code, out = self.run_check([{'file': 'a', 'status': 'ok'}], ['a'], ['a'])
        self.assertEqual(code, 0, out)
        self.assertIn('1 of 1 equal', out)

    def test_failed_walk(self):
        code, out = self.run_check([{'file': 'a', 'status': 'ok'}, {'file': 'b', 'status': 'failed', 'error': 'no route'}], ['a'], ['a', 'b'])
        self.assertEqual(code, 1, out)
        self.assertIn('corpus b: FAILED (failed: no route)', out)
        self.assertIn('1 of 2 equal', out)

    def test_walk_with_errors_is_not_compared(self):
        code, out = self.run_check([{'file': 'a', 'status': 'errors', 'errors': ['timeout']}], ['a'], ['a'])
        self.assertEqual(code, 1, out)
        self.assertIn('0 of 1 equal', out)

    def test_asked_walk_without_record(self):
        code, out = self.run_check([], [], ['nothing'])
        self.assertEqual(code, 1, out)

    def test_nothing_compared(self):
        code, out = self.run_check([], [], None)
        self.assertEqual(code, 1, out)
        self.assertIn('nothing was compared', out)


if __name__ == '__main__':
    unittest.main()
