#!/usr/bin/env python3
"""Discover network: a lab prototype (handoff task 208). From one seed host, hop by hop: the Devices without a host that LLDP/CDP reported, with a management
address in the allowed subnets and a bridge or router capability, get a host (a crawl host group, a tag that names the crawl), a topologydevice.update, a check now of
their walk item; then one run (topologyrun.request) and the next hop. Only API calls with the token of the user (no SQL write, no change of the server, the
frontend, the template or the lab scripts).

  ZBX_TOKEN=... crawl.py preview --seed HOST --groupid ID --subnet 192.0.2.0/24 [--crawl NAME] ...      one hop, nothing changed: the candidates and the reason of each skip
  ZBX_TOKEN=... crawl.py run     --seed HOST --groupid ID --subnet 192.0.2.0/24 --depth 3 [--max-hosts N] ...

The SNMP port and the community are inputs (the lab devices answer on 1611 with the community of the stand); the product form of API spec §10.1 uses 161 and a macro.
`create_hosts.py` of the lab is a script (it parses its arguments when imported), so its steps are done here, with `host_name` imported from the lab directory."""
import argparse, ipaddress, json, os, subprocess, sys, time, urllib.request

LAB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, LAB)
import host_name   # noqa: E402  (lab/host_name.py: the rule of the page for a host name)

TAG = 'topology.crawl'
SYSNAME = '1.3.6.1.2.1.1.5.0'
RUN_DONE, RUN_ERROR = '3', '4'


class ApiError(RuntimeError):
    pass


class Api:
    def __init__(self, url, token):
        self.url, self.token, self.calls = url, token, 0

    def call(self, method, params):
        self.calls += 1
        req = urllib.request.Request(self.url, json.dumps({'jsonrpc': '2.0', 'method': method, 'params': params, 'id': self.calls}).encode(),
                                     {'Content-Type': 'application/json-rpc', 'Authorization': 'Bearer ' + self.token})
        try:
            answer = json.load(urllib.request.urlopen(req, timeout=60))
        except urllib.error.HTTPError as e:
            answer = json.load(e)
        if 'error' in answer:
            raise ApiError('%s: %s' % (method, answer['error'].get('data') or answer['error'].get('message')))
        return answer['result']


def snmp_probe(address, port, community, timeout=2, retries=1):
    """SNMP get of sysName from the machine of the script. Returns (True, sysname) or (False, reason)."""
    try:
        p = subprocess.run(['snmpget', '-v2c', '-c', community, '-t', str(timeout), '-r', str(retries), '-Oqv', '%s:%s' % (address, port), SYSNAME],
                           capture_output=True, text=True, timeout=(timeout + 1) * (retries + 1) + 2)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, 'snmpget: %s' % e
    out = (p.stdout or p.stderr).strip()
    if p.returncode != 0 or not p.stdout.strip():
        return False, out.splitlines()[0] if out else 'no answer'
    return True, p.stdout.strip().strip('"')


class Tables:
    """What the crawl reads from the tables by SQL, read only (task 255, D218: the API has no method for it). The database: ZBX_DB, default `zabbix`."""

    def rows(self, sql):
        p = subprocess.run(['mysql', '-N', '--raw', '-uzabbix', os.environ.get('ZBX_DB', 'zabbix'), '-e', sql], capture_output=True, text=True, check=True)
        return [line.split('\t') for line in p.stdout.splitlines()]

    def capabilities(self):
        """(deviceid, rem_sys_cap) of every neighbor that a run resolved to a Device."""
        return [(device, json.loads(attrs).get('rem_sys_cap') or '') for device, attrs in
                self.rows('select device_id, remote_attrs from topo_link_state where device_id is not null and remote_attrs is not null')]

    def neighbor_clocks(self, hostids):
        """(hostid, clock) of the snapshots with neighbor rows of these hosts."""
        return [(host, int(clock)) for host, clock in self.rows('select s.hostid, s.clock from topo_lld_snapshot s where s.hostid in (%s)'
                ' and exists (select 1 from topo_lld_row r where r.itemid = s.itemid and r.section = 2)' % ','.join(str(int(h)) for h in hostids))]

    def neighbor_results(self):
        return int(self.rows('select count(*) from topo_link_state')[0][0])


class Crawl:
    """cfg keys: crawl (name), groupid, templateids, subnets, capabilities, port, community, max_hosts, poller (None: the poller of the reporter),
    wait_snapshots, wait_run, config_wait, probe (callable), sleep, now, tables."""

    def __init__(self, api, cfg, log=print):
        self.api, self.log = api, log
        c = dict(crawl='crawl', templateids=[], subnets=[], capabilities=('bridge', 'router'), port='161', community='{$SNMP_COMMUNITY}', max_hosts=None, poller=None,
                 wait_snapshots=120, wait_run=300, config_wait=12, probe=snmp_probe, sleep=time.sleep, now=time.time, probe_check=True, tables=Tables())
        c.update(cfg)
        self.cfg = c
        self.subnets = [ipaddress.ip_network(s) for s in c['subnets']]
        self.created = []          # [{'host', 'hostid', 'deviceid', 'address', 'hop'}]
        self.pollers = {}

    # ---- read: the candidates of one hop -------------------------------------------------------------------------------------------------------
    def capabilities(self):
        """deviceid -> set of capability names that any neighbor row reported for it."""
        caps = {}
        for deviceid, names in self.cfg['tables'].capabilities():
            caps.setdefault(deviceid, set()).update(names.split())
        return caps

    def candidates(self, extra_used=()):
        """The Devices without a host as [{'deviceid','name','address','reporter','caps','skip'}]: skip is None for a Device that a hop would take, else the reason."""
        c = self.cfg
        devices = self.api.call('topologydevice.get', {'output': ['deviceid', 'sysname', 'name', 'mgmt_ip', 'device_class'], 'filter': {'association_type': 0, 'stale': 0},
                                                       'selectAddresses': 'extend', 'sortfield': 'deviceid'})
        duplicates = {d['deviceid'] for d in self.api.call('topologydevice.get', {'output': ['deviceid'], 'with_duplicates': True, 'filter': {'association_type': 0, 'stale': 0}})}
        caps = self.capabilities()
        used, out = set(extra_used), []
        for d in devices:
            row = {'deviceid': d['deviceid'], 'name': d.get('name') or d.get('sysname') or '', 'address': None, 'reporter': None, 'caps': sorted(caps.get(d['deviceid'], [])),
                   'skip': None, 'device_class': d.get('device_class')}
            out.append(row)
            addrs = sorted((a for a in d['addresses'] if a['link_local'] == '0'), key=lambda a: (a['management'] != '1', a['family'] != '4'))
            if d['deviceid'] in duplicates:
                row['skip'] = 'a duplicate candidate'
                continue
            if not addrs:
                row['skip'] = 'no address'
                continue
            inside = [a for a in addrs if self.in_subnets(a['address'])]
            if not inside:
                row['address'] = addrs[0]['address']
                row['skip'] = 'address outside the subnets'
                continue
            a = inside[0]
            row['address'] = a['address']
            if not set(c['capabilities']) & set(row['caps']):
                row['skip'] = 'no %s capability (%s)' % ('/'.join(c['capabilities']), ','.join(row['caps']) or 'none reported')
                continue
            if a['address'] in used:
                row['skip'] = 'the address is taken in this pass'
                continue
            if self.api.call('hostinterface.get', {'output': ['hostid'], 'filter': {'ip': a['address']}, 'limit': 1}):
                row['skip'] = 'a host already has the address'
                continue
            if not a['sources'] and not c['poller']:
                row['skip'] = 'no reporter that the user can read: no poller'
                continue
            row['reporter'] = a['sources'][0]['hostid'] if a['sources'] else None
            used.add(a['address'])
        return out

    def in_subnets(self, address):
        try:
            ip = ipaddress.ip_address(address)
        except ValueError:
            return False
        return any(ip in n for n in self.subnets)

    def poller(self, reporter):
        """The monitored_by fields of the host that a new host copies: the reporter's, or the poller given in cfg."""
        if self.cfg['poller']:
            return self.cfg['poller']
        if reporter not in self.pollers:
            h = self.api.call('host.get', {'output': ['hostid', 'monitored_by', 'proxyid', 'proxy_groupid'], 'hostids': [reporter]})
            if not h:
                self.pollers[reporter] = None
            else:
                p = {'monitored_by': int(h[0]['monitored_by'])}
                if h[0]['monitored_by'] == '1':
                    p['proxyid'] = h[0]['proxyid']
                if h[0]['monitored_by'] == '2':
                    p['proxy_groupid'] = h[0]['proxy_groupid']
                self.pollers[reporter] = p
        return self.pollers[reporter]

    # ---- write: one hop ------------------------------------------------------------------------------------------------------------------------
    def host_name(self, row, taken):
        base = host_name.from_sysname(row['name']) or 'topo-' + row['deviceid']
        name, n = base, 1
        while name in taken:
            n += 1
            name = '%s-%d' % (base, n)
        return name

    def hop(self, number, dry=False):
        """One hop. Returns the report of the hop (a dict, also printed by `run`)."""
        c = self.cfg
        t0 = int(c['now']())
        report = {'hop': number, 'candidates': [], 'skipped': [], 'probe_failed': [], 'created': [], 'failed': [], 'limit': False}
        rows = self.candidates()
        taken = {h['host'] for h in self.api.call('host.get', {'output': ['host']})}
        for r in rows:
            if r['skip']:
                if r['address'] and not r['skip'].startswith('a host already') and not r['skip'].startswith('address outside') and r['skip'] != 'no address':
                    report['skipped'].append({k: r[k] for k in ('deviceid', 'name', 'address', 'skip')})
                continue
            report['candidates'].append({k: r[k] for k in ('deviceid', 'name', 'address', 'caps')})
        if dry:
            return report
        new = []
        for r in rows:
            if r['skip']:
                continue
            if c['max_hosts'] is not None and len(self.created) >= c['max_hosts']:
                report['limit'] = True
                report['skipped'].append({'deviceid': r['deviceid'], 'name': r['name'], 'address': r['address'], 'skip': 'host limit %d reached' % c['max_hosts']})
                continue
            if c['probe_check']:
                ok, answer = c['probe'](r['address'], c['port'], c['community'])
                if not ok:
                    report['probe_failed'].append({'deviceid': r['deviceid'], 'address': r['address'], 'reason': answer})
                    continue
            poller = self.poller(r['reporter'])
            if poller is None:
                report['failed'].append({'deviceid': r['deviceid'], 'address': r['address'], 'reason': 'the reporter host is not readable'})
                continue
            name = self.host_name(r, taken)
            host = dict({'host': name, 'groups': [{'groupid': c['groupid']}], 'tags': [{'tag': TAG, 'value': c['crawl']}],
                         'templates': [{'templateid': t} for t in c['templateids']],
                         'interfaces': [{'type': 2, 'main': 1, 'useip': 1, 'ip': r['address'], 'dns': '', 'port': str(c['port']),
                                         'details': {'version': 2, 'bulk': 1, 'community': c['community']}}]}, **poller)
            try:
                hostid = self.api.call('host.create', host)['hostids'][0]
            except ApiError as e:
                report['failed'].append({'deviceid': r['deviceid'], 'address': r['address'], 'reason': str(e)})
                continue
            taken.add(name)
            entry = {'host': name, 'hostid': hostid, 'deviceid': r['deviceid'], 'address': r['address'], 'hop': number, 'associated': False}
            try:
                self.api.call('topologydevice.update', [{'deviceid': r['deviceid'], 'hostid': hostid}])
                entry['associated'] = True
            except ApiError as e:
                entry['error'] = str(e)
            self.created.append(entry)
            report['created'].append(entry)
            new.append(entry)
        if new:
            c['sleep'](c['config_wait'])              # the server picks up the new hosts (CacheUpdateFrequency)
            items = self.api.call('item.get', {'output': ['itemid'], 'hostids': [e['hostid'] for e in new], 'filter': {'key_': ['topology.walk.core']}})
            if items:
                self.api.call('task.create', [{'type': 6, 'request': {'itemid': i['itemid']}} for i in items])
            report['no_snapshot'] = self.wait_snapshots([e['hostid'] for e in new], t0)
        report['run'] = self.run_once() if (new or number == 1) else None
        report['seconds'] = round(c['now']() - t0, 1)
        return report

    def wait_snapshots(self, hostids, since):
        """Hosts that gave no LLDP snapshot (topology_type 2) newer than `since` in wait_snapshots seconds."""
        c = self.cfg
        left, deadline = set(hostids), c['now']() + c['wait_snapshots']
        while left and c['now']() < deadline:
            for hostid, clock in c['tables'].neighbor_clocks(sorted(left)):
                if clock >= since:
                    left.discard(hostid)
            if left:
                c['sleep'](1)
        return sorted(left)

    def run_once(self):
        c = self.cfg
        before = self.api.call('topologyrun.get', {})
        asked = int(c['now']())
        self.api.call('topologyrun.request', {})
        deadline = c['now']() + c['wait_run']
        while c['now']() < deadline:
            r = self.api.call('topologyrun.get', {})
            if r['status'] in (RUN_DONE, RUN_ERROR) and int(r['finished_at']) >= asked and int(r['finished_at']) != int(before['finished_at']):
                return {'status': r['status'], 'error': r['error'], 'seconds': int(r['finished_at']) - int(r['started_at'])}
            c['sleep'](1)
        return {'status': 'timeout', 'error': 'no finished run in %d s' % c['wait_run'], 'seconds': None}

    def crawl(self, seed, depth):
        """Hops 1..depth from the seed; stops when a hop creates nothing. Returns the hop reports."""
        reports = []
        for n in range(1, depth + 1):
            rep = self.hop(n)
            reports.append(rep)
            self.log(format_hop(rep))
            if not rep['created']:
                break
        return reports


def format_hop(rep):
    lines = ['hop %d: %d candidate(s), %d created, %d skipped, %d probe failed, %d failed%s' % (
        rep['hop'], len(rep['candidates']), len(rep['created']), len(rep['skipped']), len(rep['probe_failed']), len(rep['failed']), ' (limit)' if rep.get('limit') else '')]
    for e in rep['created']:
        lines.append('  created %s %s hostid %s device %s%s' % (e['host'], e['address'], e['hostid'], e['deviceid'], '' if e['associated'] else ' NOT ASSOCIATED: ' + e.get('error', '')))
    for k in ('skipped', 'probe_failed', 'failed'):
        for e in rep[k]:
            lines.append('  %s %s %s: %s' % (k, e['deviceid'], e.get('address'), e.get('skip') or e.get('reason')))
    if rep.get('no_snapshot'):
        lines.append('  no LLDP snapshot from hostids %s' % ','.join(rep['no_snapshot']))
    if rep.get('run'):
        lines.append('  run: %s in %ss%s' % (rep['run']['status'], rep['run']['seconds'], ' ' + rep['run']['error'] if rep['run']['error'] else ''))
    return '\n'.join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('command', choices=['preview', 'run'])
    ap.add_argument('--seed', required=True, help='host name of the seed (must exist; only checked, never changed)')
    ap.add_argument('--groupid', required=True, help='the crawl host group: the only group a crawl host is made in')
    ap.add_argument('--template', action='append', default=[], help='template name (repeat); the lab: "Network Generic Device by SNMP" and "Topology by SNMP"')
    ap.add_argument('--subnet', action='append', required=True, help='allowed management subnets (repeat)')
    ap.add_argument('--crawl', default='crawl-%s' % time.strftime('%Y%m%d-%H%M%S'), help='the value of the tag %s' % TAG)
    ap.add_argument('--depth', type=int, default=1)
    ap.add_argument('--max-hosts', type=int)
    ap.add_argument('--capability', action='append', help='default bridge and router')
    ap.add_argument('--port', default='161')
    ap.add_argument('--community', default='{$SNMP_COMMUNITY}')
    ap.add_argument('--no-probe', action='store_true')
    ap.add_argument('--url', default=os.environ.get('ZBX_URL', 'http://localhost/zabbix/ui/api_jsonrpc.php'))
    ap.add_argument('--json', help='write the hop reports to this file')
    args = ap.parse_args(argv)
    token = os.environ.get('ZBX_TOKEN')
    if not token:
        sys.exit('ZBX_TOKEN is needed (read only from the environment)')
    api = Api(args.url, token)
    if not api.call('host.get', {'output': ['hostid'], 'filter': {'host': [args.seed]}}):
        sys.exit('the seed host %r does not exist or is not readable' % args.seed)
    tids = [t['templateid'] for n in args.template for t in api.call('template.get', {'output': ['templateid'], 'filter': {'host': [n]}})]
    if len(tids) != len(args.template):
        sys.exit('a template was not found')
    cfg = {'crawl': args.crawl, 'groupid': args.groupid, 'templateids': tids, 'subnets': args.subnet, 'port': args.port, 'community': args.community,
           'max_hosts': args.max_hosts, 'probe_check': not args.no_probe}
    if args.capability:
        cfg['capabilities'] = args.capability
    cr = Crawl(api, cfg)
    if args.command == 'preview':
        reports = [cr.hop(1, dry=True)]
        for c in reports[0]['candidates']:
            print('would create\t%s\t%s\t%s\t%s' % (c['deviceid'], c['address'], c['name'], ','.join(c['caps'])))
        for s in reports[0]['skipped']:
            print('skipped\t%s\t%s\t%s\t%s' % (s['deviceid'], s['address'], s['name'], s['skip']))
    else:
        reports = cr.crawl(args.seed, args.depth)
    if args.json:
        with open(args.json, 'w') as f:
            json.dump({'crawl': args.crawl, 'hops': reports, 'api_calls': api.calls}, f, indent=1)
    return 0


if __name__ == '__main__':
    sys.exit(main())
