"""The web panel (task 237): `python -m panel [--listen HOST] [--port N]` from database/topology/lab/. Standard library only.

Rules: the lab changes only by `labsim` (and setup/lab-proxies.sh) run as a job; state is read only from `labsim status --json` and reports/. ZBX_TOKEN comes from the environment of this process, goes to the
children, and is never written to a file or shown (masked as *** in every log line). Without LABPANEL_PASSWORD the panel binds to 127.0.0.1 only; with it, a shared password is asked (never written to a file).
A person gives a name at login; every command runs with LABSIM_OWNER=<name>, so the lock of the lab applies to people in the panel as to the CLI and the agent.
"""
import hmac
import html
import http.server
import json
import os
import re
import secrets
import socketserver
import subprocess
import sys
import time
import urllib.parse

from . import jobs as jobs_mod, reports, scenarios

LAB_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME_RE = re.compile(r'^[A-Za-z0-9_.-]{1,32}$')
LOOPBACK = ('127.0.0.1', 'localhost', '::1')
FAULTS = ('unreachable', 'none')
EXIT_HELD = 3


class Config:
    def __init__(self, lab_dir=LAB_DIR, labsim=None, proxies_script=None, password=None, token=None, jobs_dir=None, stop_grace=jobs_mod.STOP_GRACE):
        self.lab_dir = lab_dir
        py = os.environ.get('LABPY') or os.path.expanduser('~/work/labenv/bin/python')
        self.labsim = labsim or [py, '-m', 'labsim']
        self.proxies_script = proxies_script or os.path.join(lab_dir, 'setup', 'lab-proxies.sh')
        self.password = password if password is not None else os.environ.get('LABPANEL_PASSWORD') or ''
        self.token = token if token is not None else os.environ.get('ZBX_TOKEN') or ''
        self.jobs_dir = jobs_dir or os.path.join(lab_dir, 'run', 'panel', 'jobs')
        self.reports_dir = os.path.join(lab_dir, 'reports')
        self.stop_grace = stop_grace


class Panel:
    """The state of the panel: jobs, sessions. The handlers are methods that return (status, headers, body)."""

    def __init__(self, config):
        self.c = config
        self.jobs = jobs_mod.Jobs(config.jobs_dir, secrets=[config.token, config.password], stop_grace=config.stop_grace)
        self.sessions = {}

    # ---- labsim, read only ----
    def status(self):
        try:
            r = subprocess.run(self.c.labsim + ['status', '--json'], cwd=self.c.lab_dir, capture_output=True, text=True, timeout=30)
            return json.loads(r.stdout)
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            return {'error': 'labsim status --json failed: %s' % e}

    def scenario_list(self):
        return scenarios.discover(self.c.lab_dir)

    # ---- actions: the argv of one job, validated ----
    def build(self, name, form, status):
        """(argv, title, owner_needs_confirm) for an action, or raises ValueError with the text for the person."""
        L = list(self.c.labsim)
        sc = {s['id']: s for s in self.scenario_list()}

        def scenario():
            sid = form.get('scenario', '')
            if sid not in sc:
                raise ValueError('unknown scenario')
            if sc[sid]['needs_shell']:
                raise ValueError('this stand needs a step that is not in the panel. Run in a shell first: ' + sc[sid]['needs_shell'])
            return sc[sid]

        def lab_args(s):
            return ['--lab', s['lab_file']] if s['lab_file'] else []

        def number(key, low=0, high=100000, required=True):
            raw = form.get(key, '').strip()
            if not raw and not required:
                return None
            if not raw.isdigit() or not low <= int(raw) <= high:
                raise ValueError('%s must be a number' % key)
            return int(raw)

        def reset_confirmed():
            if form.get('confirm') != 'yes':
                raise ValueError('--reset empties the topo_* tables: tick the confirmation')

        if name == 'lock_take':
            return L + ['lock', 'take', '--note', form.get('note', '').strip()], 'lock take'
        if name == 'lock_release':
            return L + ['lock', 'release'], 'lock release'
        if name == 'lock_break':
            if not form.get('reason', '').strip():
                raise ValueError('lock break needs a reason')
            if form.get('confirm') != 'yes':
                raise ValueError('lock break removes another owner\'s lock: tick the confirmation')
            return L + ['lock', 'break', '--reason', form['reason'].strip()], 'lock break'
        if name == 'show':
            s = scenario()
            argv = L + lab_args(s) + ['show', s['id']]
            step = number('step', required=False)
            if step is not None:
                argv += ['--step', str(step)]
            if form.get('reset') == 'yes':
                reset_confirmed()
                argv.append('--reset')
            timeout = number('timeout', 1, 3600, required=False)
            if timeout:
                argv += ['--timeout', str(timeout)]
            return argv, 'show %s%s' % (s['id'], '' if step is None else ' --step %d' % step)
        if name == 'show_ingest':
            return L + ['show', '--ingest-only'], 'show --ingest-only'
        if name == 'down':
            return L + ['down'], 'down'
        if name == 'step':
            n = number('n')
            return L + ['step', str(n)], 'step %d' % n
        if name == 'fault':
            device = form.get('device', '')
            fault = form.get('fault', '')
            if device not in [d['name'] for d in status.get('devices', [])]:
                raise ValueError('that device is not up')
            if fault not in FAULTS:
                raise ValueError('fault must be one of: ' + ', '.join(FAULTS))
            return L + ['fault', device, fault], 'fault %s %s' % (device, fault)
        if name == 'run':
            s = scenario()
            reset_confirmed() if form.get('reset') == 'yes' else None
            if form.get('reset') != 'yes':
                raise ValueError('run in the panel is always with --reset (it empties topo_*): tick the box and the confirmation')
            argv = L + lab_args(s) + ['run', s['id'], '--reset']
            timeout = number('timeout', 1, 3600, required=False)
            if timeout:
                argv += ['--timeout', str(timeout)]
            return argv, 'run %s --reset' % s['id']
        if name == 'restore':
            return L + ['restore'], 'restore'
        if name in ('proxy_start', 'proxy_stop'):
            which = form.get('which', '')
            if which not in ('a', 'b'):
                raise ValueError('proxy a or b')
            return [self.c.proxies_script, name.split('_')[1], which], '%s lab-proxy-%s' % (name.split('_')[1], which)
        raise ValueError('unknown action')

    def act(self, name, form, owner):
        status = self.status()
        argv, title = self.build(name, form, status)
        env = dict(os.environ)
        if self.c.token:
            env['ZBX_TOKEN'] = self.c.token
        return self.jobs.start(argv, owner, self.c.lab_dir, env, title=title)

    # ---- sessions ----
    def login(self, name, password):
        if not NAME_RE.match(name or ''):
            raise ValueError('a name of letters, digits, . _ - (at most 32)')
        if self.c.password and not hmac.compare_digest(password.encode(), self.c.password.encode()):
            raise ValueError('wrong password')
        sid = secrets.token_urlsafe(24)
        self.sessions[sid] = {'name': name, 'csrf': secrets.token_urlsafe(16)}
        return sid


def refused(job):
    """A job that ended with exit 3: the lock of the lab, not an error."""
    return job and not job['running'] and job['exit'] == EXIT_HELD


def fmt_time(t):
    return time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(t)) if t else ''


def fmt_age(seconds):
    seconds = int(seconds or 0)
    return '%dh %02dm' % (seconds // 3600, seconds % 3600 // 60) if seconds >= 3600 else '%dm %02ds' % (seconds // 60, seconds % 60)


def e(x):
    return html.escape('' if x is None else str(x), quote=True)


CSS = '''body{font-family:sans-serif;margin:1.2em;max-width:1100px}h1,h2{margin:.4em 0}table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:2px 8px;text-align:left}
.warn{background:#fff3cd;border:1px solid #e0c060;padding:6px 10px;margin:6px 0}.bad{color:#b00}.ok{color:#070}pre{background:#f4f4f4;padding:6px;overflow:auto;max-height:340px}
form{margin:4px 0}fieldset{margin:8px 0;border:1px solid #ccc}label{margin-right:8px}nav a{margin-right:12px}input[type=text]{width:16em}.muted{color:#666}'''

POLL = '''<script>
setInterval(async()=>{try{const r=await fetch('/fragment/status',{credentials:'same-origin'});if(r.ok){document.getElementById('live').innerHTML=await r.text();}}catch(x){}},3000);
document.addEventListener('submit',ev=>{const f=ev.target;const c=f.querySelector('[data-confirm]');if(c&&(!f.querySelector('input[name=reset]')||f.querySelector('input[name=reset]').checked)){if(!confirm(c.dataset.confirm)){ev.preventDefault();}}});
</script>'''


def page(title, body, user=None, poll=False):
    nav = '<nav><a href="/">Status</a><a href="/reports">Reports</a><a href="/jobs">Jobs</a>%s</nav>' % ('<a href="/logout">Log out (%s)</a>' % e(user) if user else '')
    return '<!doctype html><html><head><meta charset="utf-8"><title>%s</title><style>%s</style></head><body>%s<h1>%s</h1>%s%s</body></html>' % (e(title), CSS, nav, e(title), body, POLL if poll else '')


def lock_text(lock):
    if not lock:
        return '<span class="ok">nobody holds the lab</span>'
    return 'held by <b>%s</b> since %s (%s ago)%s%s' % (e(lock['owner']), fmt_time(lock.get('since')), fmt_age(lock.get('age')), (': ' + e(lock['note'])) if lock.get('note') else '',
                                                        '' if not lock.get('implicit') else ' <span class="muted">(a running command)</span>')


def status_fragment(panel, st, topology_url):
    if 'error' in st:
        return '<div class="warn bad">%s</div>' % e(st['error'])
    out = []
    if st.get('stand'):
        out.append('<p>Stand <b>%s</b>%s, scenario <b>%s</b>, step <b>%s</b>. <a href="%s" target="_blank">Topology view</a></p>' % (e(st['stand']), ' [show]' if st['mode'] == 'show' else ' [run]', e(st['scenario']), e(st['step']), e(topology_url)))
        out.append('<table><tr><th>device</th><th>ip</th><th>pid</th><th>state</th><th>fault</th></tr>%s</table>' % ''.join(
            '<tr><td>%s</td><td>%s</td><td>%s</td><td class="%s">%s</td><td>%s</td></tr>' % (e(d['name']), e(d['ip']), e(d['pid']), 'ok' if d['alive'] else 'bad', 'alive' if d['alive'] else 'DEAD', e(d['fault'] or '')) for d in st['devices']))
    else:
        out.append('<p>No stand is up. <a href="%s" target="_blank">Topology view</a></p>' % e(topology_url))
    out.append('<p>Lock: %s</p>' % lock_text(st.get('lock')))
    out.append('<p>Proxies: %s</p>' % ', '.join('%s %s' % (e(k), ('running (pid %s)' % v['pid']) if v['running'] else 'not running') for k, v in sorted(st.get('proxies', {}).items())))
    fm = st.get('freshness_macro') or {}
    if fm.get('pending') or st.get('restore_pending'):
        out.append('<div class="warn">A change of an interrupted or kept run is waiting to be put back: %s%s. (A <i>show</i> that is up keeps the freshness macro until <i>down</i>.) Use <b>restore</b> below.</div>' % (
            e(', '.join(st.get('restore_pending') or [])), ' (freshness macro: saved value %s)' % e(fm.get('value')) if fm.get('pending') else ''))
    job = panel.jobs.running() or (panel.jobs.list(1) or [None])[0]
    if job:
        out.append(job_block(panel, job, tail=25))
    return ''.join(out)


def job_block(panel, job, tail=None):
    if job['running']:
        state = '<b>running</b> <form method="post" action="/job/%s/stop" style="display:inline"><input type="hidden" name="csrf" value="%%CSRF%%"><button>stop</button></form>' % e(job['id'])
    elif refused(job):
        state = '<span class="warn">refused: the lab is held (exit 3)</span>'
    else:
        state = '<span class="%s">finished, exit %s</span>' % ('ok' if job['exit'] == 0 else 'bad', e(job['exit']))
    return '<h2>Job %s</h2><p>%s &mdash; %s, started %s by %s %s</p><pre>%s</pre>' % (e(job['id']), e(job['title']), '', fmt_time(job['start']), e(job['owner']), state, e(panel.jobs.log(job['id'], tail=tail)))


def topology_url(config, st):
    """The URL of the topology view, as `labsim show` prints it (labsim/show.py topology_url): the Zabbix url of the lab file of the stand that is up (else lab.yaml) up to api_jsonrpc.php."""
    override = os.environ.get('LABPANEL_TOPOLOGY_URL')
    if override:
        return override
    import yaml
    path = (st or {}).get('lab') or os.path.join(config.lab_dir, 'lab.yaml')
    try:
        with open(path) as f:
            data = yaml.safe_load(f) or {}
        url = ((data.get('settings') or data).get('zabbix') or {}).get('url') or ''
    except (OSError, yaml.YAMLError):
        url = ''
    return (url.split('api_jsonrpc.php')[0] if url else 'http://localhost/zabbix/ui/') + 'zabbix.php?action=topology.view'


def actions_form(panel, st, csrf):
    """The forms of part 3."""
    sc = panel.scenario_list()
    options = ''.join('<option value="%s">%s (%s)%s%s</option>' % (e(s['id']), e(s['id']), e(s['stand']), (' - ' + e(s['title'][:70])) if s['title'] else '', ' [needs a shell step]' if s['needs_shell'] else '') for s in sc)
    devices = ''.join('<option>%s</option>' % e(d['name']) for d in st.get('devices', []))
    hidden = '<input type="hidden" name="csrf" value="%s">' % e(csrf)

    def form(action, inner, button, extra=''):
        return '<form method="post" action="/action/%s">%s%s<button %s>%s</button></form>' % (action, hidden, inner, extra, button)
    shell = [s for s in sc if s['needs_shell']]
    out = ['<fieldset><legend>Lock</legend>',
           form('lock_take', '<label>note <input type="text" name="note"></label> ', 'take'), form('lock_release', '', 'release'),
           form('lock_break', '<label>reason <input type="text" name="reason"></label> <label><input type="checkbox" name="confirm" value="yes" data-confirm="Break the lock of another owner?"> I am sure</label> ', 'break'), '</fieldset>',
           '<fieldset><legend>Stand</legend>',
           form('show', '<label>scenario <select name="scenario">%s</select></label> <label>step <input type="text" name="step" size="3"></label> <label>timeout <input type="text" name="timeout" size="4"></label> '
                '<label><input type="checkbox" name="reset" value="yes" data-confirm="--reset empties the topo_* tables. Continue?"> --reset</label> <label><input type="checkbox" name="confirm" value="yes"> confirm</label> ' % options, 'show'),
           form('show_ingest', '', 'show --ingest-only'), form('down', '', 'down'),
           form('step', '<label>step <input type="text" name="n" size="3"></label> ', 'step'),
           form('fault', '<label>device <select name="device">%s</select></label> <label>fault <select name="fault"><option>unreachable</option><option>none</option></select></label> ' % devices, 'fault'), '</fieldset>',
           '<fieldset><legend>Run a scenario</legend>',
           form('run', '<label>scenario <select name="scenario">%s</select></label> <label>timeout <input type="text" name="timeout" size="4"></label> '
                '<label><input type="checkbox" name="reset" value="yes" data-confirm="--reset empties the topo_* tables. Continue?"> --reset (always)</label> <label><input type="checkbox" name="confirm" value="yes"> confirm</label> ' % options, 'run'), '</fieldset>',
           '<fieldset><legend>Restore and proxies</legend>', form('restore', '', 'restore')]
    for which in ('a', 'b'):
        out.append(form('proxy_start', '<input type="hidden" name="which" value="%s">' % which, 'start proxy %s' % which))
        out.append(form('proxy_stop', '<input type="hidden" name="which" value="%s">' % which, 'stop proxy %s' % which))
    out.append('</fieldset>')
    if shell:
        out.append('<div class="warn">Needs a shell first (not in the panel): %s</div>' % '; '.join('%s: <code>%s</code>' % (e(s['id']), e(s['needs_shell'])) for s in shell))
    return ''.join(out)


class Handler(http.server.BaseHTTPRequestHandler):
    panel = None
    server_version = 'labpanel'

    def log_message(self, fmt, *args):       # no access log with query strings or cookies
        pass

    # ---- plumbing ----
    def send(self, code, body, ctype='text/html; charset=utf-8', headers=()):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Cache-Control', 'no-store')
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def redirect(self, where, headers=()):
        self.send(303, '', headers=[('Location', where)] + list(headers))

    def session(self):
        cookie = self.headers.get('Cookie', '')
        for part in cookie.split(';'):
            k, _, v = part.strip().partition('=')
            if k == 'labpanel' and v in self.panel.sessions:
                return v, self.panel.sessions[v]
        return None, None

    def form(self):
        length = int(self.headers.get('Content-Length') or 0)
        raw = self.rfile.read(min(length, 65536)).decode('utf-8', 'replace')
        return {k: v[0] for k, v in urllib.parse.parse_qs(raw, keep_blank_values=True).items()}

    # ---- routes ----
    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        path = url.path
        if path == '/login':
            return self.login_page()
        sid, sess = self.session()
        if not sess:
            return self.redirect('/login')
        p = self.panel
        if path == '/':
            st = p.status()
            body = '<div id="live">%s</div>%s' % (status_fragment(p, st, topology_url(p.c, st)).replace('%CSRF%', e(sess['csrf'])), actions_form(p, st, sess['csrf']))
            return self.send(200, page('Lab stands', body, sess['name'], poll=True))
        if path == '/fragment/status':
            st = p.status()
            return self.send(200, status_fragment(p, st, topology_url(p.c, st)).replace('%CSRF%', e(sess['csrf'])))
        if path == '/logout':
            p.sessions.pop(sid, None)
            return self.redirect('/login', [('Set-Cookie', 'labpanel=; Max-Age=0; Path=/')])
        if path == '/jobs':
            rows = ''.join('<tr><td><a href="/job/%s">%s</a></td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>' % (e(j['id']), e(j['id']), e(j['title']), e(j['owner']), fmt_time(j['start']),
                           'running' if j['running'] else ('refused (lock)' if refused(j) else 'exit %s' % e(j['exit']))) for j in p.jobs.list())
            return self.send(200, page('Jobs', '<table><tr><th>job</th><th>command</th><th>owner</th><th>start</th><th>result</th></tr>%s</table>' % rows, sess['name']))
        if path.startswith('/job/'):
            job = p.jobs.get(path.split('/')[2])
            if not job:
                return self.send(404, page('Not found', '', sess['name']))
            if path.endswith('/log'):
                return self.send(200, p.jobs.log(job['id']), 'text/plain; charset=utf-8')
            return self.send(200, page('Job ' + job['id'], job_block(p, job).replace('%CSRF%', e(sess['csrf'])) + '<p><a href="/job/%s/log">raw log</a></p>' % e(job['id']), sess['name']))
        if path == '/reports':
            return self.reports_page(sess)
        if path.startswith('/report/'):
            return self.report_page(path, sess)
        return self.send(404, page('Not found', '', sess['name']))

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        form = self.form()
        if path == '/login':
            try:
                sid = self.panel.login(form.get('name', '').strip(), form.get('password', ''))
            except ValueError as err:
                return self.login_page(str(err))
            return self.redirect('/', [('Set-Cookie', 'labpanel=%s; Path=/; HttpOnly; SameSite=Strict' % sid)])
        sid, sess = self.session()
        if not sess:
            return self.redirect('/login')
        if not hmac.compare_digest(form.get('csrf', '').encode(), sess['csrf'].encode()):
            return self.send(403, page('Refused', '<p>The form is not from this session. Reload the page.</p>', sess['name']))
        p = self.panel
        try:
            if path.startswith('/action/'):
                job = p.act(path.split('/')[2], form, sess['name'])
                return self.redirect('/job/' + job['id'])
            if path.startswith('/job/') and path.endswith('/stop'):
                p.jobs.stop(path.split('/')[2])
                return self.redirect('/job/' + path.split('/')[2])
            if path == '/compare':
                return self.compare(form, sess)
        except jobs_mod.Busy as err:
            return self.send(409, page('Busy', '<p class="warn">Another job is running: %s</p><p><a href="/">Back</a></p>' % e(err), sess['name']))
        except ValueError as err:
            return self.send(400, page('Refused', '<p class="warn">%s</p><p><a href="/">Back</a></p>' % e(err), sess['name']))
        return self.send(404, page('Not found', '', sess['name']))

    def login_page(self, error=''):
        need = bool(self.panel.c.password)
        body = '%s<form method="post" action="/login"><p><label>Your name <input type="text" name="name" autofocus></label></p>%s<p><button>Log in</button></p></form><p class="muted">The name is the owner of the lock: what you run here is held in your name.</p>' % (
            '<p class="warn bad">%s</p>' % e(error) if error else '', '<p><label>Password <input type="password" name="password"></label></p>' if need else '')
        self.send(200, page('Lab panel', body))

    def reports_page(self, sess):
        rows = reports.listing(self.panel.c.reports_dir)
        opts = ''.join('<option>%s</option>' % e(r['name']) for r in rows if r['verdict'])
        table = ''.join('<tr><td><a href="/report/%s">%s</a></td><td>%s</td><td>%s</td><td class="%s">%s</td><td>%d</td></tr>' % (e(r['name']), e(r['name']), e(r['scenario'] or ''), fmt_time(r['mtime']),
                        'ok' if r['verdict'] == 'pass' else 'bad', e(r['verdict'] or ''), r['size']) for r in rows)
        cmp_form = '<form method="post" action="/compare"><input type="hidden" name="csrf" value="%s">Compare <select name="a">%s</select> with <select name="b">%s</select> <button>compare</button></form>' % (e(sess['csrf']), opts, opts)
        self.send(200, page('Reports', '%s<table><tr><th>file</th><th>scenario</th><th>time</th><th>result</th><th>bytes</th></tr>%s</table>' % (cmp_form, table), sess['name']))

    def report_page(self, path, sess):
        parts = path.split('/')
        file = reports.safe_name(self.panel.c.reports_dir, parts[2] if len(parts) > 2 else '')
        if not file:
            return self.send(404, page('Not found', '', sess['name']))
        if path.endswith('/raw'):
            with open(file, 'rb') as f:
                return self.send(200, f.read(), 'application/json')
        d = reports.detail(file)
        out = ['<p>%s &mdash; <b class="%s">%s</b> &mdash; <a href="/report/%s/raw">raw JSON</a></p>' % (e(d['title']), 'ok' if d['verdict'] == 'pass' else 'bad', e(d['verdict']), e(parts[2]))]
        for s in d['steps']:
            out.append('<h2>Step %s</h2><p>%s</p><p>%d assertion(s): %d passed, %d failed%s</p>' % (e(s['step']), e(s['note']), s['total'], s['passed'], len(s['failed']), (', %d pending or other' % s['other']) if s['other'] else ''))
            for err in s['errors']:
                out.append('<p class="bad">error: %s</p>' % e(err if isinstance(err, str) else json.dumps(err)))
            for a in s['failed']:
                out.append('<p class="bad">FAILED %s: %s<br><span class="muted">%s</span></p>' % (e(a.get('assert')), e(a.get('message')), e(json.dumps(a.get('spec'))[:400])))
        self.send(200, page('Report ' + parts[2], ''.join(out), sess['name']))

    def compare(self, form, sess):
        a, b = (reports.safe_name(self.panel.c.reports_dir, form.get(k, '')) for k in ('a', 'b'))
        if not a or not b:
            return self.send(400, page('Refused', '<p class="warn">Choose two reports.</p>', sess['name']))
        r = subprocess.run(self.panel.c.labsim + ['compare-reports', a, b], cwd=self.panel.c.lab_dir, capture_output=True, text=True, timeout=120)
        out = jobs_mod.mask(r.stdout + r.stderr, [self.panel.c.token])
        self.send(200, page('Compare', '<p>exit %d</p><pre>%s</pre><p><a href="/reports">Back</a></p>' % (r.returncode, e(out)), sess['name']))


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


def make_server(config, host='127.0.0.1', port=8080):
    """The server; refuses to bind to a non-loopback address without LABPANEL_PASSWORD."""
    if host not in LOOPBACK and not config.password:
        raise SystemExit('refusing to listen on %s without LABPANEL_PASSWORD in the environment (without it the panel binds to 127.0.0.1 only)' % host)
    panel = Panel(config)
    handler = type('H', (Handler,), {'panel': panel})
    return Server((host, port), handler), panel


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog='panel', description='the web panel of the lab stands')
    ap.add_argument('--listen', default='127.0.0.1', help='address to bind (not a loopback address only with LABPANEL_PASSWORD set)')
    ap.add_argument('--port', type=int, default=8080)
    a = ap.parse_args(argv)
    config = Config()
    server, _ = make_server(config, a.listen, a.port)
    print('lab panel on http://%s:%d/ (%s)' % (a.listen, a.port, 'password asked' if config.password else 'no password, loopback only'), flush=True)
    if not config.token:
        print('note: ZBX_TOKEN is not set; show, run and restore will fail', file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
