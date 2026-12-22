#!/usr/bin/env python3
"""Task 216 part 2: the rows of the vendor corpus, checked offline (no Zabbix, no SNMP).

For every walk of corpus/librenms/ the walk text is made as C1 makes it (`corpus_walk.convert_file` with ifIndex.N = N added) and the native step (`discovery/step_golden/topo_step`, the C function that the
server runs) turns it into the rows of each source of the template "Topology by SNMP" (device, ports, lldp, cdp), with the step parameters of that template. The rows, or the message of a rejected source, are
compared with `expected/corpus-rows/<walk>.json`.

    corpus_rows_check.py [--files a,b]            check; exit 0 equal, 1 differences (printed by walk, source and row), 2 usage or setup error
    corpus_rows_check.py [--files a,b] --write    write the expected files (a change of an expected file is a commit of its own, naming the task and the reason)

The corpus is $TOPOLOGY_CORPUS or $TOPOLOGY_SPECS/corpus, as for the other corpus tools. topo_step is built with `discovery/step_golden/build.sh` when it is not there (after `make`); after a change of
the step build it again.
"""
import json
import os
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'corpus'))
import corpus_walk
sys.path.insert(0, HERE)
from labsim import gen

STEP_DIR = os.path.join(HERE, '..', 'discovery', 'step_golden')
STEP = os.path.join(STEP_DIR, 'topo_step')
TEMPLATE = os.path.join(HERE, '..', '..', '..', 'templates', 'net', 'topology_snmp', 'template_net_topology_snmp.yaml')
EXPECTED = os.path.join(HERE, 'expected', 'corpus-rows')
SHOWN = 5      # differing rows printed per walk and source
SECTIONS = {'device': 'device', 'ports': 'port', 'lldp': 'neighbor', 'cdp': 'neighbor'}


def step_parameters(path=TEMPLATE):
    """[(source, missing_mib, mac_limit)] of each source of the steps of the template, in the order of the template (the lists of a step, LLD spec 2.34 §4.2, taken apart)."""
    with open(path, encoding='utf-8') as f:
        rules = yaml.safe_load(f)['zabbix_export']['templates'][0]['discovery_rules']
    out = []
    for r in rules:
        for s in r.get('preprocessing', []):
            if s['type'] != 'SNMP_WALK_TO_TOPOLOGY':
                continue
            sources, actions = s['parameters'][0].split(','), s['parameters'][1].split(',')
            out += [(source, actions[i if len(actions) > 1 else 0], s['parameters'][2]) for i, source in enumerate(sources)]
    return out


def walk_roots(path=TEMPLATE):
    """The OID roots of the core master walk[] item of the template (`corpus_walk.CORE_ROOTS` is the list of the lab fixtures and lacks ifAlias)."""
    with open(path, encoding='utf-8') as f:
        items = yaml.safe_load(f)['zabbix_export']['templates'][0]['items']
    oid = next(i['snmp_oid'] for i in items if i['key'] == 'topology.walk.core')
    return oid[len('walk['):-1].split(',')


def write_walk(path, roots, scratch):
    """The walk text of a corpus file, as C1 serves it (ifIndex.N = N added), in `scratch`; its path."""
    walk = os.path.join(scratch, 'walk')
    with open(walk, 'w', encoding='utf-8', errors='surrogateescape') as f:
        # the records that the lab serves for C1 (ifIndex.N added, a value ending in a space or tab kept), not the file as `corpus_walk.read_snmprec` reads it
        records = gen.corpus_records(path, ifindex=True)
        f.write('\n'.join(corpus_walk.convert_rows([('.'.join(map(str, oid)), tag, value) for oid, (tag, value) in records.items()], roots)) + '\n')
    return walk


def walk_rows(path, parameters, roots, scratch):
    """{source: {"rows": [...]} or {"rejected": message}} of one walk file. The rows are sorted: their order carries no meaning (step_golden/README.md)."""
    walk = write_walk(path, roots, scratch)
    out = {}
    for params in parameters:
        p = subprocess.run([STEP, walk] + list(params), capture_output=True, text=True, errors='replace')
        if p.returncode == 1:
            out[params[0]] = {'rejected': p.stdout.strip()}
        elif p.returncode == 0:
            rows = json.loads(p.stdout)['data']
            for row in rows:      # D121: every row names its section; the expected rows are the ones without it
                if row.pop('{#SECTION}', None) != SECTIONS[params[0]]:
                    raise RuntimeError('topo_step gave a row of %s without its section %s: %s' % (path, params[0], canonical(row)))
            out[params[0]] = {'rows': sorted(rows, key=canonical)}
        else:
            raise RuntimeError('topo_step failed on %s %s (status %d): %s' % (path, params[0], p.returncode, p.stderr.strip()[-300:]))
    return out


def canonical(row):
    return json.dumps(row, sort_keys=True, ensure_ascii=False)


def differences(expected, current):
    lines = []
    for source in sorted(set(expected) | set(current)):
        e, c = expected.get(source), current.get(source)
        if e == c:
            continue
        if not e or not c or 'rows' not in e or 'rows' not in c:
            lines.append('%s: expected %s, now %s' % (source, json.dumps(e)[:300], json.dumps(c)[:300]))
            continue
        a, b = [canonical(r) for r in e['rows']], [canonical(r) for r in c['rows']]
        gone, new = list(a), []
        for r in b:
            gone.remove(r) if r in gone else new.append(r)
        lines.append('%s: %d rows expected, %d now' % (source, len(a), len(b)))
        lines += ['  only expected: %s' % r for r in gone[:SHOWN]] + ['  only now:      %s' % r for r in new[:SHOWN]]
    return lines


def main(argv):
    write = '--write' in argv
    files = argv[argv.index('--files') + 1].split(',') if '--files' in argv else None
    if not os.path.exists(STEP) and subprocess.run(['sh', os.path.join(STEP_DIR, 'build.sh')]).returncode != 0:
        print('topo_step could not be built (make the server first)')
        return 2
    corpus = os.path.join(corpus_walk.CORPUS, 'librenms')
    names = sorted(f[:-len('.snmprec')] for f in os.listdir(corpus) if f.endswith('.snmprec')) if os.path.isdir(corpus) else []
    if files:
        names = [n for n in names if n in files]
    if not names:
        print('no walk files in %s' % corpus)
        return 2
    parameters, roots = step_parameters(), walk_roots()
    bad = 0
    if write:
        os.makedirs(EXPECTED, exist_ok=True)
    elif not files:      # an expected file without a walk is a difference too
        for extra in sorted(set(f[:-len('.json')] for f in os.listdir(EXPECTED) if f.endswith('.json')) - set(names)):
            print('%s: an expected file, but no walk' % extra)
            bad += 1
    with tempfile.TemporaryDirectory() as scratch:
        for name in names:
            current = walk_rows(os.path.join(corpus, name + '.snmprec'), parameters, roots, scratch)
            path = os.path.join(EXPECTED, name + '.json')
            if write:
                with open(path, 'w', encoding='utf-8') as f:      # one row per line: a readable diff in git
                    f.write('{\n' + ',\n'.join('%s: {"rows": [\n%s\n]}' % (json.dumps(s), ',\n'.join(canonical(r) for r in v['rows'])) if 'rows' in v
                                               else '%s: %s' % (json.dumps(s), canonical(v)) for s, v in sorted(current.items())) + '\n}\n')
                continue
            if not os.path.exists(path):
                print('%s: no expected file' % name)
                bad += 1
                continue
            with open(path, encoding='utf-8') as f:
                lines = differences(json.load(f), current)
            if lines:
                bad += 1
                print('%s: DIFFERENT' % name)
                for line in lines:
                    print('   ', line)
    print('%d walks %s' % (len(names), 'written' if write else 'checked, %d different' % bad))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
