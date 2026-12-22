"""The reference of the offline experiment (resolve.py) over the rows of a lab step, in the projection of project.py (task 207 part 2).

`resolve.py` is a simplified first full run: it reads a directory of host files and builds the Devices, Ports and links once, from an empty state, with the rules of the model as
read by the author of the experiment. It is not the run. This module gives it the rows that the server stored at a step (through adapter.py) and reports what it made, so
that "resolve.py against the run" can be told apart from "an engine against the run".
"""
import json
import os
import tempfile

import adapter
import engines as E
import project

R = E.R
_DEFAULTS = {'sysDescr': '', 'sysObjectID': '', 'lag': [], 'learned_macs_full': []}


def resolve(hosts):
    """-> the resolve.py model (Devices, links) of the host dicts of adapter.py."""
    with tempfile.TemporaryDirectory() as d:
        for h in hosts:
            row = dict(_DEFAULTS, **{k: v for k, v in h.items() if not k.startswith('_')})
            with open(os.path.join(d, '%s.json' % h['device']), 'w') as f:
                json.dump(row, f)
        return R.run(d, E.FORMS)


def projection(hosts):
    RM, _rows, links, _devlinks, _cl = resolve(hosts)
    names = {i: D['name'] for i, D in RM.dev.items()}
    ports = {}
    for i, D in RM.dev.items():
        for p in D['ports'].values():
            ports.setdefault(D['name'], []).append(p['name'])
        for p in D['pseudo'].values():
            ports.setdefault(D['name'], []).append(p['name'].rstrip('*') + '*')

    def end(e):
        d, kind, x = e
        D = RM.dev[d]
        name = D['ports'][x]['name'] if kind == 'port' else D['pseudo'][x]['name']
        return '%s:%s' % (D['name'], name.rstrip('*'))

    return {'devices': sorted(names.values()), 'ports': {k: sorted(v) for k, v in sorted(ports.items())}, 'reporters': sorted(D['name'] for D in RM.dev.values() if D['reporter']),
            'links': sorted(sorted((end(L['a']), end(L['b']))) for L in links.values())}
