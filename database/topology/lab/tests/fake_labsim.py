#!/usr/bin/env python3
"""A fake `labsim` for the tests of the panel (task 237): `python3 fake_labsim.py <labsim arguments>`. Behaviour from the JSON file named by FAKE_CFG:
{"status": {...the object of status --json...}, "sleep": seconds, "exit": code, "print_env": "ZBX_TOKEN", "handle_int": true}. It prints its arguments, LABSIM_OWNER and, if asked, an environment value."""
import json
import os
import signal
import sys
import time

cfg = {}
if os.environ.get('FAKE_CFG'):
    with open(os.environ['FAKE_CFG']) as f:
        cfg = json.load(f)
args = sys.argv[1:]
while args and args[0] == '--lab':
    args = args[2:]
if args[:2] == ['status', '--json']:
    print(json.dumps(cfg.get('status', {'stand': None, 'scenario': None, 'step': None, 'mode': None, 'lab': None, 'devices': [], 'freshness_macro': {'pending': False, 'value': None},
                                         'restore_pending': [], 'proxies': {'lab-proxy-a': {'running': False, 'pid': None}, 'lab-proxy-b': {'running': False, 'pid': None}}, 'lock': None, 'reports': []})))
    sys.exit(0)
print('args: %s' % ' '.join(args), flush=True)
print('owner: %s' % os.environ.get('LABSIM_OWNER'), flush=True)
if cfg.get('print_env'):
    print('env %s=%s' % (cfg['print_env'], os.environ.get(cfg['print_env'])), flush=True)
if cfg.get('handle_int'):
    def on_int(signum, frame):
        print('interrupted: restoring', flush=True)
        sys.exit(130)
    signal.signal(signal.SIGINT, on_int)
time.sleep(cfg.get('sleep', 0))
if cfg.get('exit') == 3:
    print('error: the lab is held by someone since 2026-01-01 00:00:00: a note', file=sys.stderr)
sys.exit(cfg.get('exit', 0))
