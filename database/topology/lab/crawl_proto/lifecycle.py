#!/usr/bin/env python3
"""Disable / delete the hosts of one crawl and count what the topology keeps (task 208 part 4). ZBX_TOKEN=... lifecycle.py NAME
Steps: state, disable all (host.update status 1) + run, enable + run, delete + run; after each: the Devices (all, with a host, by association_type, the same ids as before),
links (from the API, readable by the Super admin token), results of neighbor rows (from the table); one table."""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import crawl
api = crawl.Api(os.environ.get('ZBX_URL', 'http://localhost/zabbix/ui/api_jsonrpc.php'), os.environ['ZBX_TOKEN'])
name = sys.argv[1]
hosts = api.call('host.get', {'output': ['hostid', 'host'], 'tags': [{'tag': crawl.TAG, 'value': name, 'operator': 1}]})
ids = [h['hostid'] for h in hosts]
cr = crawl.Crawl(api, {'wait_run': 120})


def state(label):
    devs = api.call('topologydevice.get', {'output': ['deviceid', 'hostid', 'association_type', 'stale']})
    by = {}
    for d in devs:
        by[d['association_type']] = by.get(d['association_type'], 0) + 1
    row = {'step': label, 'devices': len(devs), 'by_association_type': dict(sorted(by.items())), 'stale': sum(d['stale'] == '1' for d in devs),
           'links': int(api.call('topologylink.get', {'countOutput': True})), 'observations': cr.cfg['tables'].neighbor_results(),
           'device_ids': sorted(int(d['deviceid']) for d in devs)}
    return row


rows = [state('before')]
for label, act in (('disabled', lambda: api.call('host.update', [{'hostid': i, 'status': 1} for i in ids])),
                   ('enabled', lambda: api.call('host.update', [{'hostid': i, 'status': 0} for i in ids])),
                   ('deleted', lambda: api.call('host.delete', ids))):
    act()
    time.sleep(15)
    r = cr.run_once()
    rows.append(dict(state(label), run=r['status']))
base = rows[0]
for r in rows:
    print('%-9s devices %d assoc %s stale %d links %d obs %d same-ids-as-before %s run %s' % (r['step'], r['devices'], r['by_association_type'], r['stale'], r['links'], r['observations'],
          r['device_ids'] == base['device_ids'], r.get('run', '-')))
