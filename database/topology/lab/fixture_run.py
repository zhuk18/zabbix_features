#!/usr/bin/env python3
"""Task 215 part 5 (D109): the runner of a C fixture of a run test (the format is in fixtures_c/README.md).

    fixture_run.py FIXTURE.json [--case NAME] [--expected-dir DIR]     load each case into the lab, request C runs, compare with the expected files; exit 0 when all hold
    fixture_run.py FIXTURE.json [--case NAME] --write                  the same, and write the expected fingerprints (a change of an expected file is a commit of its own)

What it does, for each case:
  1. empties the topology tables (`labsim` reset: this is the lab database `zabbix`; R1 or any stand must be restored afterwards, `labsim run R1 --reset`);
  2. makes the hosts of the fixture with their trapper rules and topology prototypes (the machinery of the bench, tag lab.stand=bench), no SNMP polling;
  3. for each step: writes the rows of the rules straight into topo_lld_snapshot (the header) and topo_lld_row (the rows as the table holds them), as the LLD worker would, takes `runs`
     runs of the server (labsim.runner.run_ingest: a user request of the C run, waited for), reads the stored topology (topo_equal.py fingerprint, ids masked) and the observation rows;
  4. compares with the expected fingerprint of the step and the other expectations of the step; prints the differences by natural key.
The hosts are deleted at the end. Needs ZBX_TOKEN and a server with StartTopologyManagers >= 1.
"""
import hashlib
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import expected_check as ec
from labsim import bench, db, model, runner, zbx

FIXTURES = os.path.join(HERE, 'fixtures_c')
NOW_RX = __import__('re').compile(r'^now(?:([+-])(\d+))?$')


def clock_of(value, now):
    """`now`, `now-3600`, `now+10` or an integer."""
    if isinstance(value, int):
        return value
    m = NOW_RX.match(str(value))
    if not m:
        raise SystemExit('bad clock %r (now, now-N, now+N or an integer)' % (value,))
    return now + (0 if not m.group(1) else int(m.group(2)) * (1 if m.group(1) == '+' else -1))


def reserve_ids(conn, count):
    """The ids of `count` new topo_lld_row rows, taken from the table `ids` as the server takes them (zbx_db_get_maxid_num)."""
    cur = conn.cursor()
    cur.execute("SELECT nextid FROM ids WHERE table_name='topo_lld_row' AND field_name='topo_lld_rowid' FOR UPDATE")
    row = cur.fetchone()
    if row is None:
        cur.execute('SELECT COALESCE(MAX(topo_lld_rowid), 0) FROM topo_lld_row')
        base = cur.fetchone()[0]
        cur.execute("INSERT INTO ids (table_name, field_name, nextid) VALUES ('topo_lld_row', 'topo_lld_rowid', %s)", (base + count,))
    else:
        base = row[0]
        cur.execute("UPDATE ids SET nextid = nextid + %s WHERE table_name='topo_lld_row' AND field_name='topo_lld_rowid'", (count,))
    return list(range(base + 1, base + count + 1))


def load_rule(conn, itemid, hostid, section, load, now):
    """The header and the rows of one rule as the fixture gives them. A row with the same raw_key keeps its id (the result of a row stays with it); rows that are not listed any more are deleted."""
    clock = clock_of(load['clock'], now)
    rows = load['rows']
    text = json.dumps([r['row_json'] for r in rows], sort_keys=True, separators=(',', ':'))
    cur = conn.cursor()
    cur.execute('SELECT generation FROM topo_lld_snapshot WHERE itemid = %s', (itemid,))
    old = cur.fetchone()
    generation = (old[0] if old else 0) + 1
    cur.execute('INSERT INTO topo_lld_snapshot (itemid, hostid, clock, rows_hash, rows_json, rows_total, rows_valid, generation, rows_received) '
                "VALUES (%s, %s, %s, %s, '', %s, %s, %s, %s) ON DUPLICATE KEY UPDATE clock = VALUES(clock), rows_hash = VALUES(rows_hash), rows_total = VALUES(rows_total), "
                'rows_valid = VALUES(rows_valid), generation = VALUES(generation), rows_received = VALUES(rows_received)',
                (itemid, hostid, clock, hashlib.sha256(text.encode()).hexdigest(), len(rows), len(rows), generation, len(rows)))
    # a row of a rule with several sections names its section; else it has that of the rule
    cur.execute('SELECT raw_key, topo_lld_rowid FROM topo_lld_row WHERE itemid = %s', (itemid,))
    have = dict(cur.fetchall())
    cur.execute('SELECT topology_prototypeid FROM topology_prototype WHERE itemid = %s', (itemid,))
    proto = cur.fetchone()
    new = [r for r in rows if r['raw_key'] not in have]
    ids = iter(reserve_ids(conn, len(new)) if new else [])
    for r in rows:
        row_json = json.dumps(r['row_json'], sort_keys=True, separators=(',', ':'))
        if r['raw_key'] in have:
            cur.execute('UPDATE topo_lld_row SET section = %s, name = %s, row_json = %s, if_index = %s, status = 0, last_seen = %s WHERE topo_lld_rowid = %s',
                        (r.get('section', section), r.get('name', ''), row_json, r.get('if_index', 0), clock, have[r['raw_key']]))
        else:
            cur.execute('INSERT INTO topo_lld_row (topo_lld_rowid, itemid, topology_prototypeid, raw_key, section, name, row_json, if_index, status, first_seen, last_seen) '
                        'VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 0, %s, %s)',
                        (next(ids), itemid, proto[0] if proto else None, r['raw_key'], r.get('section', section), r.get('name', ''), row_json, r.get('if_index', 0), clock, clock))
    listed = [r['raw_key'] for r in rows]
    if listed:
        cur.execute('DELETE FROM topo_lld_row WHERE itemid = %%s AND raw_key NOT IN (%s)' % ','.join(['%s'] * len(listed)), [itemid] + listed)
    else:
        cur.execute('DELETE FROM topo_lld_row WHERE itemid = %s', (itemid,))


def observation_state(conn):
    """The observation rows as a run leaves them: what must stay while nothing changes (the id, the reference, whether the Port is set, the first time)."""
    cur = conn.cursor()
    cur.execute('SELECT id, row_id, local_port_ref, local_port_id IS NOT NULL, remote_key, outcome, first_seen FROM topo_observations ORDER BY local_port_ref, remote_key, id')
    return [list(r) for r in cur.fetchall()]


def rule_sections(fx, name):
    """The sections of a rule of a fixture: those of the bench rule of that name, or those that the fixture gives in "sections" {name: [section, ...]}."""
    return [bench.RULES[name][1]] if name in bench.RULES else fx['sections'][name]


def dotted(value, path):
    for part in path.split('.'):
        value = value.get(part) if isinstance(value, dict) else None
    return value


def run_case(fx, case, conn, api, hostids, itemids, expected_dir, write, now):
    problems = []
    states = []
    for n, step in enumerate(case['steps']):
        for rule, load in step.get('load', {}).items():
            host, name = rule.split('/')
            load_rule(conn, itemids[(host, name)], hostids[host], rule_sections(fx, name)[0], load, now)
        first_summary, after_first = None, None
        for k in range(step.get('runs', 1)):
            ingest = runner.run_ingest(settings)
            if k == 0:
                first_summary, after_first = ingest.get('summary') or {}, observation_state(conn)
        fp = ec.current_fingerprint()
        states.append(after_first)
        name = '%s.step%d' % (case['name'], n)
        label = '%s %s step %d' % (fx['name'], case['name'], n)
        expect = step.get('expect', {})
        path_base = os.path.join(expected_dir, fx['name'], name)
        if write:
            ec.store(path_base, fp)
        else:
            path = ec.path_of_file(path_base)
            if not os.path.exists(path):
                problems.append('%s: no expected file %s' % (label, os.path.relpath(path, HERE)))
            else:
                problems += ['%s: %s' % (label, l) for l in ec.differences(ec.load(path), fp)]
        for path_, want in expect.get('summary', {}).items():
            got = dotted(first_summary, path_)
            if got != want:
                problems.append('%s: summary %s = %r, expected %r' % (label, path_, got, want))
        if expect.get('observations_stable') and observation_state(conn) != after_first:
            problems.append('%s: the observation rows changed between the runs of the step (ids, references, first_seen)' % label)
        keep = expect.get('observations_keep_ids_of_step')
        if keep is not None:
            before = {r[0]: (r[2], r[6]) for r in states[keep]}
            after = {r[0]: (r[2], r[6]) for r in after_first}
            if before.keys() != after.keys() or any(before[i] != after[i] for i in before):
                problems.append('%s: the observation ids / references / first_seen differ from step %d' % (label, keep))
        print('%s: %s' % (label, 'written' if write else ('ok' if not any(p.startswith(label) for p in problems) else 'DIFFERENT')), flush=True)
    return problems


def main(argv):
    global settings
    if not argv or argv[0].startswith('--'):
        print(__doc__)
        return 2
    fixture_path = argv[0] if os.path.exists(argv[0]) else os.path.join(FIXTURES, argv[0])
    with open(fixture_path) as f:
        fx = json.load(f)
    only = argv[argv.index('--case') + 1] if '--case' in argv else None
    expected_dir = argv[argv.index('--expected-dir') + 1] if '--expected-dir' in argv else FIXTURES
    write = '--write' in argv
    if not os.environ.get('ZBX_TOKEN'):
        print('ZBX_TOKEN is not set')
        return 2
    lab = model.load_lab(None)
    settings = lab.settings
    api = zbx.Api(settings['zabbix']['url'])
    conn = db.connect(settings)
    net = {'reporters': [{'host': h, 'ip': spec['ip'], 'cdp': 'cdp' in spec.get('rules', ['ports', 'lldp'])} for h, spec in fx['hosts'].items()]}
    problems = []
    saved_macros = {}
    try:
        for macro, value in (fx.get('macros') or {}).items():      # global macros for the fixture, put back at the end
            have = api.call('usermacro.get', {'globalmacro': True, 'filter': {'macro': [macro]}, 'output': ['globalmacroid', 'value']})
            if have:
                saved_macros[macro] = (have[0]['globalmacroid'], have[0]['value'])
                api.call('usermacro.updateglobal', {'globalmacroid': have[0]['globalmacroid'], 'value': value})
            else:
                saved_macros[macro] = (api.call('usermacro.createglobal', {'macro': macro, 'value': value})['globalmacroids'][0], None)
        bench.remove(api, log=lambda *a: None)
        ids = bench.provision(api, None, net, log=lambda *a: None)
        for host, spec in fx['hosts'].items():      # the rules of the fixture itself: several sections in one rule
            for name in spec.get('rules', []):
                if name not in bench.RULES:
                    itemid = api.call('discoveryrule.create', {'hostid': ids[host], 'name': 'Fixture ' + name, 'key_': 'topology.fixture.' + name, 'type': 2})['itemids'][0]
                    api.call('topologyprototype.create', [{'itemid': itemid, 'sections': [{'section': s} for s in rule_sections(fx, name)]}])
        time.sleep(3)
        rules = api.call('discoveryrule.get', {'hostids': list(ids.values()), 'output': ['itemid', 'hostid', 'key_']})
        itemids, hostids = {}, {h: int(i) for h, i in ids.items()}
        for host, hid in ids.items():
            for kind, (key, _) in bench.RULES.items():
                for r in rules:
                    if r['hostid'] == hid and r['key_'] == key:
                        itemids[(host, kind)] = int(r['itemid'])
            for r in rules:
                if r['hostid'] == hid and r['key_'].startswith('topology.fixture.'):
                    itemids[(host, r['key_'][len('topology.fixture.'):])] = int(r['itemid'])
        for case in fx['cases']:
            if only and case['name'] != only:
                continue
            db.reset_topo(conn)
            problems += run_case(fx, case, conn, api, hostids, itemids, expected_dir, write, int(time.time()))
    finally:
        bench.remove(api, log=lambda *a: None)
        db.reset_topo(conn)
        for macro, (macroid, old) in saved_macros.items():
            if old is None:
                api.call('usermacro.deleteglobal', [macroid])
            else:
                api.call('usermacro.updateglobal', {'globalmacroid': macroid, 'value': old})
    for p in problems:
        print('  ' + p)
    print('%s: %s' % (fx['name'], 'written' if write else ('all steps equal' if not problems else '%d problems' % len(problems))))
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
