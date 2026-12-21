"""`labsim status --json` (task 236 part 1): the state of the lab as one JSON object, for the web panel (task 237) and for scripts.

It reads files and processes only: run/state.json, run/freshness.json and the other files of `restore`, run/proxies/, run/lock.json and reports/. No database, no Zabbix API, no ZBX_TOKEN.
"""
import json
import os
import time

from . import ctl, lock
from .model import HERE

REPORTS_DIR = os.path.join(HERE, 'reports')
PROXIES_DIR = os.path.join(ctl.RUN_DIR, 'proxies')
PROXIES = ('lab-proxy-a', 'lab-proxy-b')
RESTORE_FILES = {'schedule': 'schedule.json', 'sources': 'sources.json', 'freshness': 'freshness.json'}
REPORTS_LIMIT = 20


def _read_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _proxies(run_dir=None):
    """The way `setup/lab-proxies.sh status` reads it: the pid file of run/proxies/ and `kill -0` (no API call)."""
    directory = os.path.join(run_dir, 'proxies') if run_dir else PROXIES_DIR
    out = {}
    for name in PROXIES:
        pid = None
        try:
            with open(os.path.join(directory, name + '.pid')) as f:
                pid = int(f.read().strip())
        except (OSError, ValueError):
            pass
        running = pid is not None and ctl.alive(pid)
        out[name] = {'running': running, 'pid': pid if running else None}
    return out


def _reports(directory=None):
    directory = directory or REPORTS_DIR
    rows = []
    try:
        names = os.listdir(directory)
    except OSError:
        names = []
    for name in names:
        path = os.path.join(directory, name)
        try:
            st = os.stat(path)
        except OSError:
            continue
        if os.path.isfile(path):
            rows.append({'name': name, 'mtime': int(st.st_mtime), 'size': st.st_size})
    rows.sort(key=lambda r: (-r['mtime'], r['name']))
    return rows[:REPORTS_LIMIT]


def build(now=None, run_dir=None, reports_dir=None):
    """The object of `status --json`. `run_dir` and `reports_dir` are for the tests."""
    now = int(now if now is not None else time.time())
    run_dir = run_dir or ctl.RUN_DIR
    state = _read_json(os.path.join(run_dir, 'state.json'))
    devices = []
    if state:
        for name, d in sorted(state.get('devices', {}).items()):
            devices.append({'name': name, 'ip': d.get('ip'), 'pid': d.get('pid'), 'alive': ctl.alive(d['pid']) if d.get('pid') else False, 'fault': d.get('fault')})
    fresh_path = os.path.join(run_dir, RESTORE_FILES['freshness'])
    fresh = _read_json(fresh_path) if os.path.exists(fresh_path) else None
    held = lock.read(run_dir)
    if held:
        held = dict(held)
        held['age'] = max(0, now - int(held.get('since', now)))
    return {
        'stand': state.get('stand', 'lab') if state else None,
        'scenario': state.get('scenario') if state else None,
        'step': state.get('step') if state else None,
        'mode': (state.get('mode') or 'run') if state else None,
        'lab': state.get('lab') if state else None,
        'devices': devices,
        'freshness_macro': {'pending': os.path.exists(fresh_path), 'value': fresh.get('was') if isinstance(fresh, dict) else None},
        'restore_pending': [k for k, f in RESTORE_FILES.items() if os.path.exists(os.path.join(run_dir, f))],
        'proxies': _proxies(run_dir),
        'lock': held,
        'reports': _reports(reports_dir),
    }
