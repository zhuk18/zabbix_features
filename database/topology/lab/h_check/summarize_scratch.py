#!/usr/bin/env python3
"""Task 212: tables from results/scratch.json (scratch.py): the read cost (median of three, cold and warm; with and without the JSON decode) and the sizes."""
import json, os, statistics
d = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'results', 'scratch.json')))
print('## Read cost: the run\'s input of every rule (seconds, median of 3; min-max in brackets)\n')
print('| data | read | cold + decode | warm + decode | cold, fetch only | warm, fetch only |')
print('|---|---|---|---|---|---|')
f = lambda v: '%.3f (%.3f-%.3f)' % (statistics.median(v), min(v), max(v))
for label, name, row in d['reads']:
    print('| %s | %s | %s | %s | %s | %s |' % (label, name, f(row['decode'][0]), f(row['decode'][1]), f(row['fetch'][0]), f(row['fetch'][1])))
print('\n## Sizes (MariaDB InnoDB; data + index bytes; table_rows is the engine estimate)\n')
for p, label, ns, no, nr, nt, kinds, sz in d['sizes']:
    print('### %s: %d rules; observation rows (H, one per raw key; Neighbors, Ports and Device rows) %d; result rows %d; today\'s topo_observations rows %d; rows by kind %s\n' % (label, ns, no, nr, nt, kinds))
    print('| table | role | rows | data | index | total |')
    print('|---|---|---|---|---|---|')
    role = {'snap': 'today: topo_lld_snapshot (rows_json)', 'hdr': 'H: header', 'obs': 'H: observation rows (key + fields JSON)', 'res': 'H: result per Neighbors observation', 'tobs': 'today: topo_observations (same neighbors)'}
    tot = {}
    for t, rows, dl, il in sz:
        k = t.split('_', 1)[1]
        tot[k] = int(dl) + int(il)
        print('| %s | %s | %s | %d | %d | %d |' % (t, role.get(k, k), rows, int(dl), int(il), int(dl) + int(il)))
    today = tot['snap'] + tot['tobs']
    h = tot['hdr'] + tot['obs'] + tot['res']
    print('\ntoday (snapshot + observations) %d bytes; H (header + rows + result) %d bytes; H / today = %.2f\n' % (today, h, h / today))
live = d['live']
print('Live `zabbix` database (read only), R1 stand: %s' % live['tables'])
