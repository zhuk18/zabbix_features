#!/usr/bin/env python3
"""Stand "cap" (task 191): the walks of two MikroTik cAP ac (walks/*.walk, format `OID = TYPE: value`, taken with a small SNMP v2c client on 2026-12-11)
-> data/<device>/zbxlab.snmprec for the lab (replay devices, lab spec 4.1a). Every change to the captured data (the same for both walks):
  T1  type mapping to snmprec tags: STRING -> 4x (hex of the text), Hex-STRING -> 4x, INTEGER 2, Counter32 65, Gauge32 66, Counter64 70, OID 6, Timeticks 67; "" -> 4
  T2  the host name: the capture's sysName `cap-9D` / `cap-7A` is the name of the real hosts of the dev Zabbix; the fixture uses `lab-cap-9D` / `lab-cap-7A` (every
      STRING value that is exactly the old name: sysName, lldpLocSysName, lldpRemSysName), so that the lab does not touch the real hosts
  T3  the end record 1.3.6.1.4.1.99999.1.0 (lab spec 5.2); T4  OIDs sorted numerically
Nothing else is changed: the MACs, the port ids (`bridge1/ether2`), the management address rows (F23) are as captured.
Usage: python3 tools/make_stand.py   (from stands/cap; writes data/)"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
STAND = os.path.dirname(HERE)
TAGS = {'INTEGER': '2', 'Counter32': '65', 'Gauge32': '66', 'Counter64': '70', 'Timeticks': '67'}
RENAME = {'cap-9D': 'lab-cap-9D', 'cap-7A': 'lab-cap-7A'}


def convert(path):
    out = {}
    renamed = 0
    for raw in open(path, encoding='utf-8'):
        line = raw.rstrip('\r\n')
        if not line.strip():
            continue
        m = re.match(r'([\d.]+) = ([A-Za-z0-9-]+): ?(.*)$', line)
        if not m:
            raise ValueError(f'{path}: cannot parse {line!r}')
        oid, t, x = m.group(1), m.group(2), m.group(3)
        if t == 'STRING':
            s = x[1:-1] if len(x) >= 2 and x.startswith('"') and x.endswith('"') else x
            if s in RENAME:
                s = RENAME[s]
                renamed += 1
            rec = f'{oid}|4|' if s == '' else f'{oid}|4x|{s.encode().hex()}'
        elif t == 'Hex-STRING':
            rec = f'{oid}|4x|{x.replace(" ", "").lower()}'
        elif t == 'OID':
            rec = f'{oid}|6|{x.lstrip(".")}'
        elif t in TAGS:
            rec = f'{oid}|{TAGS[t]}|{re.match(r"-?[0-9]+", x).group(0)}'
        else:
            raise ValueError(f'{path}: unknown type {t} at {oid}')
        if oid in out:
            raise ValueError(f'{path}: duplicate OID {oid}')
        out[oid] = rec
    out['1.3.6.1.4.1.99999.1.0'] = '1.3.6.1.4.1.99999.1.0|2|1'
    return [out[k] for k in sorted(out, key=lambda s: [int(p) for p in s.split('.')])], renamed


def main():
    manifest = []
    for source, name in (('cap-9D.walk', 'lab-cap-9D'), ('cap-7A.walk', 'lab-cap-7A')):
        lines, renamed = convert(os.path.join(STAND, 'walks', source))
        os.makedirs(os.path.join(STAND, 'data', name), exist_ok=True)
        with open(os.path.join(STAND, 'data', name, 'zbxlab.snmprec'), 'w') as f:
            f.write('\n'.join(lines) + '\n')
        manifest.append({'device': name, 'source_file': 'walks/' + source, 'records': len(lines), 'renamed_values': renamed, 'synthetic': False})
        print(name, len(lines), 'records,', renamed, 'names changed')
    with open(os.path.join(STAND, 'data', 'manifest.json'), 'w') as f:
        json.dump(manifest, f, indent=1)


if __name__ == '__main__':
    sys.exit(main())
