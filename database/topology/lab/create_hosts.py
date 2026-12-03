#!/usr/bin/env python3
"""Hosts for the Devices without a host: the script of API spec 0.21 §10.1 (FR-0 Later 13, release 1 form; handoff task 171). A lab tool and an example for the documentation.
Only API calls with the token of the user: no SQL, no frontend code.
  ZBX_TOKEN=... create_hosts.py --groupid 17 [--templateid 10001] [--deviceid ID ...] [--dry-run] [--url http://host/zabbix/api_jsonrpc.php]
Per Device without a host (`filter: {association_type: 0, stale: 0}`): the management address first, link-local skipped; the poller of the reporter that saw the address (`host.get`:
monitored_by, proxyid, proxy_groupid); skipped with the reason: a duplicate candidate, an address that a host already has; `host.create` (an SNMP interface, the poller, the host group,
a host name from sysname made valid, `topo-<deviceid>` when empty, a suffix when taken); `topologydevice.update` with `hostid`. A Device whose host the user can't read has
association_type not 0 and is not in the list. Prints one line per Device: deviceid, address, poller, host, result."""
import argparse, ipaddress, json, os, re, sys, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import host_name   # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument('--groupid', required=True)
ap.add_argument('--templateid', action='append', default=[])
ap.add_argument('--dry-run', action='store_true')
ap.add_argument('--deviceid', action='append', default=[], help='only these Devices (task 175: one Device of R1, not every Device without a host)')
ap.add_argument('--url', default=os.environ.get('ZBX_URL', 'http://localhost/zabbix/ui/api_jsonrpc.php'))
args = ap.parse_args()
TOKEN = os.environ.get('ZBX_TOKEN')
if not TOKEN:
    sys.exit('ZBX_TOKEN is needed')


def call(method, params):
    req = urllib.request.Request(args.url, json.dumps({'jsonrpc': '2.0', 'method': method, 'params': params, 'id': 1}).encode(),
                                 {'Content-Type': 'application/json-rpc', 'Authorization': 'Bearer ' + TOKEN})
    try:
        answer = json.load(urllib.request.urlopen(req))
    except urllib.error.HTTPError as e:
        answer = json.load(e)
    if 'error' in answer:
        raise RuntimeError('%s: %s' % (method, answer['error'].get('data') or answer['error'].get('message')))
    return answer['result']


def valid_name(sysname, deviceid):
    # model 2.158 §10.3: the system name without the characters that a host name can't have (lab/host_name.py, the rule of the page); topo-<deviceid> when nothing is left
    return host_name.from_sysname(sysname) or 'topo-' + deviceid


devices = call('topologydevice.get', {'output': ['deviceid', 'sysname', 'mgmt_ip'], 'filter': {'association_type': 0, 'stale': 0}, 'selectAddresses': 'extend', 'sortfield': 'deviceid'})
if args.deviceid:
    devices = [d for d in devices if d['deviceid'] in args.deviceid]
duplicates = {d['deviceid'] for d in call('topologydevice.get', {'output': ['deviceid'], 'with_duplicates': True, 'filter': {'association_type': 0, 'stale': 0}})}
pollers = {}
taken = {h['host'] for h in call('host.get', {'output': ['host']})}
failed = 0
used = set()      # the addresses this pass has taken (a dry-run creates nothing, so hostinterface.get can not see them)

for d in devices:
    line = lambda address, poller, host, result: print('\t'.join([d['deviceid'], address or '-', poller or '-', host or '-', result]))
    candidates = sorted((a for a in d['addresses'] if a['link_local'] == '0'), key=lambda a: (a['management'] != '1', a['family'] != '4'))
    if d['deviceid'] in duplicates:
        line(None, None, None, 'skipped: a duplicate candidate (merge it or dismiss it first)')
        continue
    if not candidates:
        line(None, None, None, 'skipped: no address (only link-local or none)')
        continue
    address = candidates[0]
    ip = address['address']
    if ip in used or call('hostinterface.get', {'output': ['interfaceid', 'hostid'], 'filter': {'ip': ip}, 'limit': 1}):
        line(ip, None, None, 'skipped: a host already has the address')
        continue
    reporter = address['sources'][0]['hostid'] if address['sources'] else None
    if reporter is None:
        line(ip, None, None, 'skipped: no reporter that the user can read: no poller to choose')
        continue
    if reporter not in pollers:
        h = call('host.get', {'output': ['hostid', 'monitored_by', 'proxyid', 'proxy_groupid'], 'hostids': [reporter]})
        pollers[reporter] = h[0] if h else None
    h = pollers[reporter]
    if h is None:
        line(ip, None, None, 'skipped: the reporter host is not readable')
        continue
    poller = {'0': 'server', '1': 'proxy %s' % h['proxyid'], '2': 'proxy group %s' % h['proxy_groupid']}[h['monitored_by']]
    name = valid_name(d['sysname'], d['deviceid'])
    base, n = name, 1
    while name in taken:
        n += 1
        name = '%s-%d' % (base, n)
    used.add(ip)
    if args.dry_run:
        line(ip, poller, name, 'would create')
        taken.add(name)
        continue
    try:
        host = {'host': name, 'groups': [{'groupid': args.groupid}], 'monitored_by': int(h['monitored_by']),
                'interfaces': [{'type': 2, 'main': 1, 'useip': 1, 'ip': ip, 'dns': '', 'port': '161', 'details': {'version': 2, 'bulk': 1, 'community': '{$SNMP_COMMUNITY}'}}]}
        if h['monitored_by'] == '1':
            host['proxyid'] = h['proxyid']
        if h['monitored_by'] == '2':
            host['proxy_groupid'] = h['proxy_groupid']
        if args.templateid:
            host['templates'] = [{'templateid': t} for t in args.templateid]
        hostid = call('host.create', host)['hostids'][0]
        taken.add(name)
        try:
            call('topologydevice.update', [{'deviceid': d['deviceid'], 'hostid': hostid}])
        except RuntimeError as e:
            line(ip, poller, name, 'host %s created, not associated: %s' % (hostid, e))
            failed += 1
            continue
        line(ip, poller, name, 'created host %s and associated' % hostid)
    except RuntimeError as e:
        line(ip, poller, name, 'failed: %s' % e)
        failed += 1
sys.exit(1 if failed else 0)
