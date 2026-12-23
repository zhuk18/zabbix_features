#!/usr/bin/env python3
"""Task 242 part 2 (D157 item 9; UI spec 12.14): the C run takes "Link is stale after" and "Maximum neighbors on a port" from the settings, without a restart of the server, and the global macros
{$TOPOLOGY.LINK.FRESH.SECONDS} and {$TOPOLOGY.PORT.NEIGHBORS.MAX} change nothing.

  1. the two global macros are set (to 60 and to 1), the settings are at their defaults: the run has fresh_seconds 604800 and no limited port;
  2. the settings are set ("2d", 1): the next run has fresh_seconds 172800 and limited ports;
  3. the settings are put back (defaults): the next run has the values of step 1 again; the macros are removed.
"2d" is longer than the age of any snapshot of the stand, so the step changes no link. Needs ZBX_TOKEN, R1 up and the server with StartTopologyManagers=1. Exit code 1 when a check fails."""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from labsim import model, runner, zbx   # noqa: E402

SETTINGS = ['topology_link_stale_period', 'topology_max_port_neighbors']
DEFAULTS = {'topology_link_stale_period': '7d', 'topology_max_port_neighbors': '32'}
MACROS = {'{$TOPOLOGY.LINK.FRESH.SECONDS}': '60', '{$TOPOLOGY.PORT.NEIGHBORS.MAX}': '1'}
failed = 0


def check(ok, text, detail=None):
    global failed
    print(('  ok: ' if ok else '  FAIL: ') + text + ('' if ok else ' ' + json.dumps(detail, default=str)[:400]), flush=True)
    failed += 0 if ok else 1


lab = model.load_lab(None).settings
api = zbx.Api(lab['zabbix']['url'])


def run():
    return runner.run_ingest(lab)['summary']


saved = api.call('settings.get', {'output': SETTINGS})
created = []
try:
    api.call('settings.update', DEFAULTS)
    for macro, value in MACROS.items():
        if not api.call('usermacro.get', {'globalmacro': True, 'filter': {'macro': [macro]}, 'output': ['globalmacroid']}):
            created.append(api.call('usermacro.createglobal', {'macro': macro, 'value': value})['globalmacroids'][0])
    s = run()
    check(s.get('fresh_seconds') == 604800, 'the defaults: fresh_seconds is 604800 (the macro 60 is not read)', s.get('fresh_seconds'))
    check(not s.get('ports_neighbor_limit'), 'the defaults: no limited port (the macro 1 is not read)', s.get('ports_neighbor_limit'))

    api.call('settings.update', {'topology_link_stale_period': '2d', 'topology_max_port_neighbors': 1})
    s = run()
    check(s.get('fresh_seconds') == 172800, 'the next run after the change: fresh_seconds is 172800', s.get('fresh_seconds'))
    check(bool(s.get('ports_neighbor_limit')), 'the next run after the change: ports over the limit of 1 neighbor', s.get('ports_neighbor_limit'))
finally:
    api.call('settings.update', saved)
    if created:
        api.call('usermacro.deleteglobal', created)

s = run()
check(s.get('fresh_seconds') == 604800 and not s.get('ports_neighbor_limit'), 'the settings put back: the next run is as before', [s.get('fresh_seconds'), s.get('ports_neighbor_limit')])
sys.exit(1 if failed else 0)
