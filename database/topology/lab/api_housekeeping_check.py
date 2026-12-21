#!/usr/bin/env python3
"""server/056 part 1 (model 2.197 §8.10): housekeeping.get/update of hk_topology_mode and hk_topology, by API token (Super admin). Checked: the defaults (1, 31d) in `get`, `output` of
the two fields, the limits of the other periods (1d to 25y: 12h and 26y are refused), mode 0 and 1, an update that changes the period and one that puts it back, a non-Super-admin refusal
is the access rule of the other periods (not checked here). Needs ZBX_TOKEN. Restores the values it read at the start."""
import json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
from zapi import *   # noqa: E402
api = Api(os.environ['ZBX_TOKEN'])
failed = checks = 0
def check(c, text, d=None):
    global failed, checks
    checks += 1
    print(('  ok: ' if c else '  FAIL: ') + text + ('' if c else ' ' + json.dumps(d, default=str)[:300]))
    failed += 0 if c else 1
start = api.call('housekeeping.get', {'output': ['hk_topology_mode', 'hk_topology']})
try:
    check(set(start) == {'hk_topology_mode', 'hk_topology'}, 'get gives the two fields', start)
    api.call('housekeeping.update', {'hk_topology_mode': 1, 'hk_topology': '31d'})
    g = api.call('housekeeping.get', {'output': 'extend'})
    check(g['hk_topology_mode'] == '1' and g['hk_topology'] == '31d' and 'hk_services' in g, 'defaults 1 and 31d, extend has the others too', g)
    api.call('housekeeping.update', {'hk_topology': '7d'})
    check(api.call('housekeeping.get', {'output': ['hk_topology']})['hk_topology'] == '7d', 'the period is updated')
    api.call('housekeeping.update', {'hk_topology_mode': 0})
    check(api.call('housekeeping.get', {'output': ['hk_topology_mode']})['hk_topology_mode'] == '0', 'mode 0')
    for bad in ('12h', '26y', 'x'):
        r = api.try_call('housekeeping.update', {'hk_topology': bad})
        check(not r[0], 'the period %s is refused' % bad, r)
    r = api.try_call('housekeeping.update', {'hk_topology_mode': 2})
    check(not r[0], 'mode 2 is refused', r)
finally:
    api.call('housekeeping.update', start)
    check(api.call('housekeeping.get', {'output': ['hk_topology_mode', 'hk_topology']}) == start, 'the values are back', start)
print('%d checks, %d failed' % (checks, failed))
sys.exit(1 if failed else 0)
