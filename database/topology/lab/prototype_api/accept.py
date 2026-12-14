#!/usr/bin/env python3
"""Task 210 acceptance helper (read only on the database, writes to Zabbix only through the API).
  accept.py hashes OUT.json          rows hash of every topo_lld_snapshot, by host and rule key (read-only select)
  accept.py switch A|B               the R1 hosts (the monitored devices of the stand) to "Topology by SNMP" (A) or "Topology by SNMP prototypes" (B); cap-9D, cap-7A stay as they are
  accept.py compare H1.json H2.json  the two rows hash dumps
Needs ZBX_TOKEN for switch."""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
HOSTS = ['SW12-10-CORE-6000-48G', 'SW13-10-ACC-6000-48G', 'SW14-10-ACC-6000-48G', 'SW15-10-POE-6000-24G', 'SW16-09-ACC-2530-48G',
         'SW17-09-ACC-2530-48G', 'SW18-09-ACC-2530-48G', 'SW19-09-POE-6000-24G', 'SW20-07-ACC-2530-48G', 'SW21-07-ACC-2530-48G',
         'SW22-07-ACC-2530-48G', 'SW23-07-POE-6000-24G', 'zbx-office-gw1', 'zbx-office-gw2']
NAME = {'A': 'Topology by SNMP', 'B': 'Topology by SNMP prototypes'}


def hashes():
    q = ('select h.host, i.key_, s.topology_type, s.rows_total, s.rows_valid, s.rows_hash from topo_lld_snapshot s '
         'join items i on i.itemid=s.itemid join hosts h on h.hostid=i.hostid order by h.host, i.key_')
    out = subprocess.run(['mysql', '-N', '--raw', '-uzabbix', 'zabbix', '-e', q], capture_output=True, text=True, check=True).stdout
    return {'%s|%s' % (r[0], r[1]): r[2:] for r in (l.split('\t') for l in out.splitlines() if l)}


def main():
    cmd = sys.argv[1]
    if cmd == 'hashes':
        json.dump(hashes(), open(sys.argv[2], 'w'), indent=1, sort_keys=True)
        print(len(hashes()), 'snapshots')
    elif cmd == 'switch':
        from labsim.zbx import Api
        a = Api(os.environ.get('ZBX_URL', 'http://localhost/zabbix/ui/api_jsonrpc.php'))
        src, dst = ('A', 'B') if sys.argv[2] == 'B' else ('B', 'A')
        tid = {k: a.call('template.get', {'output': ['templateid'], 'filter': {'host': v}})[0]['templateid'] for k, v in NAME.items()}
        for h in a.call('host.get', {'output': ['hostid', 'host'], 'filter': {'host': HOSTS}, 'selectParentTemplates': ['templateid']}):
            keep = [t for t in h['parentTemplates'] if t['templateid'] != tid[src]]
            a.call('host.update', {'hostid': h['hostid'], 'templates': [{'templateid': t['templateid']} for t in keep] + [{'templateid': tid[dst]}],
                                   'templates_clear': [{'templateid': tid[src]}]})
            print('switched', h['host'])
    elif cmd == 'compare':
        a, b = json.load(open(sys.argv[2])), json.load(open(sys.argv[3]))
        bad = 0
        for k in sorted(set(a) | set(b)):
            if a.get(k) != b.get(k):
                bad += 1
                print('DIFF', k, a.get(k), b.get(k))
        print('%d snapshots in A, %d in B, %d differ' % (len(a), len(b), bad))
        sys.exit(1 if bad else 0)


main()
