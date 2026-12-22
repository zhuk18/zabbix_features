"""The run's side of the experiment (task 207 part 2): the lab run reports `reports/<SCENARIO>.json` (git-ignored, written by `labsim run`).

A report has, for every step of the scenario, what the run read and what it made of it:
  snapshot_rows  : '<host>/<rule>' -> the rows of the rule at the end of the step (what the run read; `zbx.snapshot_rows`)
  natural_state  : devices, ports (a pseudo port with `*`), links (type, ends, via, state) of the stored topology, by natural names, no ids (`db.comparable`)
  observations   : the outcome of every neighbor report, with the precision of its link
  links          : the links with their ids (the ids are kept to test identity between steps)
  id_names       : node id -> natural name
The addresses of the devices (the SNMP interface the run keys a reporter by) are not in a report: they come from the scenario (`sc.states[n].devices[name]['ip']`),
which needs the lab files and no Zabbix. Needs PyYAML (`~/work/labenv/bin/python`).
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LAB = os.path.dirname(HERE)
SCENARIOS = {'R1': 'stands/office/lab-office.yaml'}      # the other scenarios use lab.yaml


def load(scenario, report=None):
    """-> list of steps: {'step', 'note', 'snapshot_rows', 'run': natural_state, 'observations', 'links', 'ids', 'ips'}"""
    sys.path.insert(0, LAB)
    from labsim import model
    path = report or os.path.join(LAB, 'reports', '%s.json' % scenario)
    rep = json.load(open(path))
    lab = model.load_lab(os.path.join(LAB, SCENARIOS[scenario]) if scenario in SCENARIOS else None)
    sc = model.load_scenario(scenario, lab)
    out = []
    for st in rep['steps']:
        devices = sc.states[st['step']].devices
        out.append({'step': st['step'], 'note': st.get('note'), 'snapshot_rows': st['snapshot_rows'], 'run': st['natural_state'],
                    'observations': st['observations'], 'links': st['links'], 'ids': st['id_names']['nodes'],
                    'ips': {n: d.get('ip') for n, d in devices.items() if d.get('ip')}})
    return out
