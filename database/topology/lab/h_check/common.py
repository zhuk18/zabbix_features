"""Task 212: inputs of the checks of variant H (observations as objects), no Zabbix, no product change.
  scenarios()      the lab reports with `snapshot_rows` (R1, S1 ... S15, D1, M1, CAP1): {scenario: [ {rule 'host/kind': [rows]} per step ]}
  bench_steps(n)   B1 of the bench (reports/B1-300.json config: 300 reporters), steps 0, 1, 2, from labsim.bench.generate (the rows that the bench pushes; no stored snapshots exist on this machine)
  raw_key(kind, row)   the raw key of an observation row (the note, section 8 items 1 and 2): LLDP  loc_port_num / rem_chassis_type / rem_chassis / rem_port; CDP  if_index / rem_sysname / rem_port;
                      Ports  if_index; Device  one row.   raw_key_ext: the same, with the remote system name when the chassis is empty (the rows without a hardware ID).
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LAB = os.path.dirname(HERE)
sys.path.insert(0, LAB)

REPORTS = os.path.join(LAB, 'reports')
KINDS = ('device', 'ports', 'lldp', 'cdp')


def scenarios():
    out = {}
    for name in sorted(os.listdir(REPORTS)):
        if not name.endswith('.json'):
            continue
        try:
            d = json.load(open(os.path.join(REPORTS, name)))
        except ValueError:
            continue
        steps = d.get('steps') if isinstance(d, dict) else None
        if not steps or not any(isinstance(s, dict) and s.get('snapshot_rows') for s in steps):
            continue
        out[name[:-5]] = [{k: v for k, v in (s.get('snapshot_rows') or {}).items() if v is not None} for s in steps]
    return out


_FIELD = {'ifindex': 'if_index', 'ifname': 'name', 'ifdescr': 'descr', 'iftype': 'if_type', 'ifadminstatus': 'admin_status', 'ifoperstatus': 'oper_status', 'ifspeed': 'speed'}


def _snapshot_row(row):
    """A bench row ({#MACRO}: value) as the server stores it: the macro name without {# }, lower case, the interface macros under the names of the snapshot (if_index, name, ...);
    {#SOURCE} stays `source`."""
    out = {}
    for k, v in row.items():
        k = re.sub(r'^\{#|\}$', '', k).lower()
        out[_FIELD.get(k, k)] = v
    return out


def bench_steps(reporters=300, steps=(0, 1, 2)):
    from labsim import bench
    cfg = bench.load_config(None, **{'reporters': reporters, 'ports_per_reporter': 48, 'neighbor_rows_per_reporter': 88.0, 'cdp_reporters': 1.0, 'cdp_rows': 1.0,
                                     'junction_ports': 0.1})
    net = bench.generate(cfg)
    out = []
    for s in steps:
        rows = net['rows_at'](s)
        out.append({'%s/%s' % (host, kind): [_snapshot_row(r) for r in lst] for host, rules in rows.items() for kind, lst in rules.items()})
    return out, net['counts']


def raw_key(kind, row):
    g = lambda k: '' if row.get(k) is None else str(row.get(k))
    if kind == 'lldp':
        return '/'.join((g('loc_port_num'), g('rem_chassis_type'), g('rem_chassis'), g('rem_port')))
    if kind == 'cdp':
        return '/'.join((g('if_index'), g('rem_sysname'), g('rem_port')))
    if kind == 'ports':
        return g('if_index')
    return 'device'


def raw_key_ext(kind, row):
    k = raw_key(kind, row)
    if kind == 'lldp' and not row.get('rem_chassis'):
        k += '/' + ('' if row.get('rem_sysname') is None else str(row.get('rem_sysname')))
    return k


def kind_of(rule):
    return rule.rsplit('/', 1)[1]


def row_bytes(row):
    return len(json.dumps(row, sort_keys=True, separators=(',', ':')))
