"""Task 237 part 6: the panel with a fake `labsim`. One job at a time, the log redirected, a job found again after a restart, exit 3 as a lock refusal, the token masked, no LAN bind without the password.

Run from database/topology/lab/:  python3 -m unittest tests.test_panel
"""
import http.client
import json
import os
import signal
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from panel import app, jobs, reports, scenarios   # noqa: E402

FAKE = os.path.join(HERE, 'tests', 'fake_labsim.py')
TOKEN = 'tok-SECRET-0123456789abcdef'


def wait_for(cond, seconds=10):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if cond():
            return True
        time.sleep(0.05)
    return False


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg_path = os.path.join(self.tmp.name, 'fake.json')
        self.set_fake({})
        patch = mock.patch.dict(os.environ, {'FAKE_CFG': self.cfg_path})
        patch.start()
        self.addCleanup(patch.stop)

    def set_fake(self, cfg):
        with open(self.cfg_path, 'w') as f:
            json.dump(cfg, f)

    def config(self, **kw):
        return app.Config(lab_dir=HERE, labsim=[sys.executable, FAKE], jobs_dir=os.path.join(self.tmp.name, 'jobs'), token=kw.pop('token', TOKEN), password=kw.pop('password', ''), **kw)


class Jobs(Base):
    def jobs(self, **kw):
        return jobs.Jobs(os.path.join(self.tmp.name, 'jobs'), secrets=[TOKEN], **kw)

    def start(self, j, *argv, owner='tester'):
        return j.start([sys.executable, FAKE] + list(argv), owner, HERE, dict(os.environ, ZBX_TOKEN=TOKEN))

    def test_one_job_at_a_time(self):
        self.set_fake({'sleep': 3})
        j = self.jobs()
        first = self.start(j, 'down')
        with self.assertRaises(jobs.Busy):
            self.start(j, 'step', '1')
        j.stop(first['id'])
        self.assertTrue(wait_for(lambda: not j.get(first['id'])['running']))
        self.start(j, 'step', '1')          # free again

    def test_log_redirected_and_exit_code(self):
        self.set_fake({'exit': 2})
        j = self.jobs()
        job = self.start(j, 'step', '4', owner='anna')
        self.assertTrue(wait_for(lambda: not j.get(job['id'])['running']))
        done = j.get(job['id'])
        self.assertEqual(done['exit'], 2)
        self.assertEqual(done['owner'], 'anna')
        log = j.log(job['id'])
        self.assertIn('args: step 4', log)
        self.assertIn('owner: anna', log)               # LABSIM_OWNER is the name given at login
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, 'jobs', job['id'] + '.log')))

    def test_job_found_again_after_a_restart(self):
        self.set_fake({'sleep': 2, 'exit': 5})
        first = self.jobs()
        job = self.start(first, 'run')
        again = self.jobs()                            # a new panel process: no memory, only the files
        self.assertTrue(again.get(job['id'])['running'])
        self.assertEqual(again.running()['id'], job['id'])
        with self.assertRaises(jobs.Busy):
            self.start(again, 'down')
        self.assertTrue(wait_for(lambda: not again.get(job['id'])['running']))
        self.assertEqual(again.get(job['id'])['exit'], 5)       # the real exit code, written by the wrapper

    def test_token_is_masked_in_the_log_and_not_stored(self):
        self.set_fake({'print_env': 'ZBX_TOKEN'})
        j = self.jobs()
        job = self.start(j, 'run')
        self.assertTrue(wait_for(lambda: not j.get(job['id'])['running']))
        wait_for(lambda: TOKEN not in open(os.path.join(self.tmp.name, 'jobs', job['id'] + '.log')).read())
        self.assertNotIn(TOKEN, j.log(job['id']))
        self.assertIn('ZBX_TOKEN=***', j.log(job['id']))
        for name in os.listdir(os.path.join(self.tmp.name, 'jobs')):
            with open(os.path.join(self.tmp.name, 'jobs', name)) as f:
                self.assertNotIn(TOKEN, f.read(), name)

    def test_stop_sends_sigint_first(self):
        self.set_fake({'sleep': 20, 'handle_int': True})
        j = self.jobs(stop_grace=30)
        job = self.start(j, 'run')
        time.sleep(0.5)
        self.assertTrue(j.stop(job['id']))
        self.assertTrue(wait_for(lambda: not j.get(job['id'])['running'], 8))
        self.assertIn('interrupted: restoring', j.log(job['id']))      # what labsim printed about the restore
        self.assertEqual(j.get(job['id'])['exit'], 130)

    def test_stop_escalates_to_sigterm(self):
        self.set_fake({'sleep': 30, 'handle_int': False})
        j = self.jobs(stop_grace=1)
        # a child that ignores SIGINT: only SIGTERM stops it
        job = j.start(['python3', '-c', 'import signal,time; signal.signal(signal.SIGINT, signal.SIG_IGN); time.sleep(30)'], 'tester', HERE, dict(os.environ))
        time.sleep(0.5)
        j.stop(job['id'])
        self.assertTrue(wait_for(lambda: not j.get(job['id'])['running'], 8))


class Http(Base):
    def serve(self, **kw):
        server, panel = app.make_server(self.config(**kw), '127.0.0.1', 0)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.port = server.server_address[1]
        self.panel = panel
        return panel

    def req(self, method, path, form=None, cookie=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        headers = {'Cookie': cookie} if cookie else {}
        body = None
        if form is not None:
            body = urllib.parse.urlencode(form)
            headers['Content-Type'] = 'application/x-www-form-urlencoded'
        conn.request(method, path, body=body, headers=headers)
        r = conn.getresponse()
        data = r.read().decode()
        return r.status, dict(r.getheaders()), data

    def login(self, name='tester', password=''):
        status, headers, _ = self.req('POST', '/login', {'name': name, 'password': password})
        self.assertEqual(status, 303, headers)
        cookie = headers['Set-Cookie'].split(';')[0]
        page = self.req('GET', '/', cookie=cookie)[2]
        return cookie, page

    def csrf(self, page):
        import re
        return re.search(r'name="csrf" value="([^"]+)"', page).group(1)

    def test_no_lan_bind_without_the_password(self):
        with self.assertRaises(SystemExit) as cm:
            app.make_server(self.config(password=''), '0.0.0.0', 0)
        self.assertIn('LABPANEL_PASSWORD', str(cm.exception))
        server, _ = app.make_server(self.config(password='pw'), '0.0.0.0', 0)      # with the password it may
        server.server_close()

    def test_login_needs_a_name_and_the_password(self):
        self.serve(password='s3cret')
        self.assertEqual(self.req('GET', '/')[0], 303)
        self.assertIn('wrong password', self.req('POST', '/login', {'name': 'anna', 'password': 'nope'})[2])
        self.assertIn('a name of letters', self.req('POST', '/login', {'name': '../x', 'password': 's3cret'})[2])
        cookie, page = self.login('anna', 's3cret')
        self.assertIn('Lab stands', page)
        self.assertNotIn('s3cret', page)
        self.assertEqual(self.req('GET', '/', cookie=cookie)[0], 200)

    def test_status_page_from_status_json(self):
        self.set_fake({'status': {'stand': 'lab-office-demo', 'scenario': 'D1', 'step': 2, 'mode': 'show', 'lab': '/x/lab-office-demo.yaml',
                                  'devices': [{'name': 'SW12', 'ip': '192.0.2.2', 'pid': 1, 'alive': True, 'fault': None}, {'name': 'SW13', 'ip': '192.0.2.3', 'pid': 2, 'alive': False, 'fault': 'slow'}],
                                  'freshness_macro': {'pending': True, 'value': '3600'}, 'restore_pending': ['freshness'], 'proxies': {'lab-proxy-a': {'running': True, 'pid': 77}, 'lab-proxy-b': {'running': False, 'pid': None}},
                                  'lock': {'owner': 'anna', 'note': 'D1 step 2', 'since': int(time.time()) - 125, 'pid': 1, 'implicit': False, 'age': 125}, 'reports': []}})
        self.serve()
        _, page = self.login()
        for text in ('lab-office-demo', 'D1', 'SW13', 'DEAD', 'slow', 'held by <b>anna</b>', 'D1 step 2', '2m 05s', 'lab-proxy-a running (pid 77)', 'waiting to be put back', 'Topology view', 'zabbix.php?action=topology.view'):
            self.assertIn(text, page)

    def test_action_runs_a_job_with_the_owner_and_exit_3_is_a_refusal(self):
        self.set_fake({'exit': 3})
        self.serve()
        cookie, page = self.login('tester')
        status, headers, _ = self.req('POST', '/action/lock_take', {'csrf': self.csrf(page), 'note': 'mine'}, cookie)
        self.assertEqual(status, 303)
        job_id = headers['Location'].split('/')[-1]
        self.assertTrue(wait_for(lambda: not self.panel.jobs.get(job_id)['running']))
        view = self.req('GET', '/job/' + job_id, cookie=cookie)[2]
        self.assertIn('refused: the lab is held (exit 3)', view)
        self.assertNotIn('finished, exit 3', view)
        self.assertIn('owner: tester', view)
        self.assertIn('lock take --note mine', view)

    def test_post_needs_the_csrf_token(self):
        self.serve()
        cookie, _ = self.login()
        self.assertEqual(self.req('POST', '/action/down', {'csrf': 'wrong'}, cookie)[0], 403)
        self.assertEqual(self.req('POST', '/action/down', {}, cookie)[0], 403)

    def test_reset_needs_the_confirmation_and_one_job_at_a_time(self):
        self.set_fake({'sleep': 3})
        self.serve()
        cookie, page = self.login()
        c = self.csrf(page)
        status, _, body = self.req('POST', '/action/run', {'csrf': c, 'scenario': 'S0', 'reset': 'yes'}, cookie)
        self.assertEqual(status, 400)
        self.assertIn('tick the confirmation', body)
        status, headers, _ = self.req('POST', '/action/run', {'csrf': c, 'scenario': 'S0', 'reset': 'yes', 'confirm': 'yes'}, cookie)
        self.assertEqual(status, 303)
        job_id = headers['Location'].split('/')[-1]
        self.assertEqual(self.req('POST', '/action/down', {'csrf': c}, cookie)[0], 409)
        self.panel.jobs.stop(job_id)
        self.assertTrue(wait_for(lambda: not self.panel.jobs.get(job_id)['running']))

    def test_unknown_scenario_and_device_are_refused(self):
        self.serve()
        cookie, page = self.login()
        c = self.csrf(page)
        self.assertEqual(self.req('POST', '/action/show', {'csrf': c, 'scenario': 'nope'}, cookie)[0], 400)
        self.assertEqual(self.req('POST', '/action/fault', {'csrf': c, 'device': 'x; rm', 'fault': 'none'}, cookie)[0], 400)
        self.assertEqual(self.req('POST', '/action/lock_break', {'csrf': c, 'reason': 'x'}, cookie)[0], 400)       # no confirmation

    def test_the_token_is_never_shown(self):
        self.set_fake({'print_env': 'ZBX_TOKEN'})
        self.serve()
        cookie, page = self.login()
        status, headers, _ = self.req('POST', '/action/restore', {'csrf': self.csrf(page)}, cookie)
        job_id = headers['Location'].split('/')[-1]
        self.assertTrue(wait_for(lambda: not self.panel.jobs.get(job_id)['running']))
        for path in ('/', '/jobs', '/job/' + job_id, '/job/%s/log' % job_id, '/fragment/status'):
            self.assertNotIn(TOKEN, self.req('GET', path, cookie=cookie)[2], path)
        self.assertIn('ZBX_TOKEN=***', self.req('GET', '/job/%s/log' % job_id, cookie=cookie)[2])


class Scenarios(unittest.TestCase):
    def test_the_real_lists(self):
        found = {s['id']: s for s in scenarios.discover(HERE)}
        for sid in ('S0', 'R1', 'D1', 'M1'):
            self.assertIn(sid, found)
        self.assertEqual(found['S0']['stand'], 'lab')
        self.assertIsNone(found['S0']['lab_file'])
        self.assertTrue(found['R1']['lab_file'].endswith('lab-office.yaml'))
        self.assertEqual(found['D1']['stand'], 'office-demo')

    def test_needs_shell_when_the_data_is_not_built(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, 'tools'))
            with open(os.path.join(d, 'README.md'), 'w') as f:
                f.write('python3 tools/add_rows.py   # builds data/')
            self.assertIn('python3 tools/add_rows.py', scenarios.needs_shell(d))
            os.makedirs(os.path.join(d, 'data'))
            open(os.path.join(d, 'data', 'manifest.json'), 'w').close()
            self.assertIsNone(scenarios.needs_shell(d))


class Reports(unittest.TestCase):
    def test_listing_verdict_and_detail(self):
        with tempfile.TemporaryDirectory() as d:
            good = {'scenario': 'X', 'title': 't', 'steps': [{'step': 0, 'note': 'n', 'errors': [], 'assertions': [{'assert': 'a', 'result': 'pass', 'message': ''}]}]}
            bad = {'scenario': 'Y', 'title': 't', 'steps': [{'step': 0, 'note': 'n', 'errors': [], 'assertions': [{'assert': 'a', 'result': 'fail', 'message': 'why'}]}]}
            for name, data in (('X.json', good), ('Y.json', bad), ('other.json', {'k': 1})):
                with open(os.path.join(d, name), 'w') as f:
                    json.dump(data, f)
            rows = {r['name']: r for r in reports.listing(d)}
            self.assertEqual((rows['X.json']['verdict'], rows['Y.json']['verdict'], rows['other.json']['verdict']), ('pass', 'fail', None))
            self.assertEqual(reports.detail(os.path.join(d, 'Y.json'))['steps'][0]['failed'][0]['message'], 'why')
            self.assertIsNone(reports.safe_name(d, '../x.json'))
            self.assertIsNotNone(reports.safe_name(d, 'X.json'))


if __name__ == '__main__':
    unittest.main()
