"""The clean-up of access_probe/setup.py deletes only the objects with its own prefix (task 185, D92): `lab143-x` goes; `lab-core`, `lab-m1-a` (scenario M1), `lab165-x` and `lab166-x` (the scripts of tasks 165, 166) and a name
that only contains the prefix stay. A fake API: no Zabbix, no database.

Run from database/topology/lab/:  python3 -m unittest discover -s tests
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
os.environ.setdefault('ZBX_TOKEN', 'fake')

import setup as S  # noqa: E402

NAMES = {'hostgroup': ['lab143-tenant-a', 'lab143-core', 'lab-core', 'lab-tenant-a', 'lab-m1-core', 'lab165-x', 'lab166-x', 'my-lab143-x'],
         'usergroup': ['lab143-ug-a', 'lab143-ug-s', 'lab-ug-a', 'lab-m1-ug-a', 'lab165-ug-a', 'my-lab143-ug'],
         'user': ['lab143-a', 'lab143-s', 'lab-a', 'lab-m1-a', 'lab-m1-b', 'lab165-a', 'my-lab143-a'],
         'token': ['lab143-token-a', 'lab-token-a', 'lab-m1-token-a', 'lab165-token-a', 'my-lab143-token']}
KINDS = {'hostgroup': ('groupid', 'name'), 'usergroup': ('usrgrpid', 'name'), 'user': ('userid', 'username'), 'token': ('tokenid', 'name')}


class FakeApi:
    """Every kind holds its names of NAMES; `get` with `search` and `startSearch` is a prefix match, as Zabbix does it (case-insensitive)."""
    def __init__(self):
        self.rows = {k: {str(i): n for i, n in enumerate(NAMES[k])} for k in KINDS}

    def call(self, method, params=None):
        kind, action = method.split('.')
        idf, namef = KINDS[kind]
        if action == 'get':
            (field, text), = params['search'].items()
            assert params.get('startSearch') and field == namef
            return [{idf: i, namef: n} for i, n in self.rows[kind].items() if n.lower().startswith(text.lower())]
        if action == 'delete':
            for i in params:
                del self.rows[kind][i]
            return {}
        raise AssertionError(method)


class TestCleanup(unittest.TestCase):
    def setUp(self):
        self.api, S.api = FakeApi(), FakeApi()
        self.fake = S.api

    def test_only_the_own_prefix_is_deleted(self):
        self.assertEqual(S.cleanup_by_name(), [])
        for kind in KINDS:
            left = sorted(self.fake.rows[kind].values())
            self.assertEqual(left, sorted(n for n in NAMES[kind] if not n.startswith('lab143-')), kind)

    def test_leftovers_lists_only_the_own_prefix(self):
        self.assertTrue(all(n.startswith('lab143-') for n in S.leftovers()))
        self.assertEqual(len(S.leftovers()), 2 + 2 + 2 + 1)

    def test_every_name_that_setup_makes_has_the_prefix(self):
        self.assertTrue(S.PREFIX.startswith('lab143'))
        calls = []

        class Recorder(FakeApi):
            def call(self, method, params=None):
                if method.endswith('.get'):
                    return [{'hostid': '1', 'host': 'x', 'hostgroups': []}]
                calls.append((method, params))
                n = len(calls)
                return {'groupids': [str(n)], 'usrgrpids': [str(n)], 'userids': [str(n)], 'tokenids': [str(n)]} if not method.endswith('generate') else [{'token': 't'}]
        S.api = Recorder()
        S.A, S.B, S.CORE = [], [], []
        S.setup()
        names = [p.get('name') or p.get('username') for m, p in calls if isinstance(p, dict) and (p.get('name') or p.get('username'))]
        self.assertGreaterEqual(len(names), 10)
        self.assertTrue(all(n.startswith('lab143-') for n in names), names)


if __name__ == '__main__':
    unittest.main()
