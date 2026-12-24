"""Tests of crawl.py on a fake API (task 208 part 5): candidates, one hop, the limit, a failed probe, the stop of the crawl, preview changes nothing.
Run from the lab directory:  python3 -m unittest discover -s crawl_proto"""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import crawl


def dev(i, name, ip, caps=('bridge',), reporter='1', extra=None):
    d = {'deviceid': str(i), 'sysname': name, 'name': name, 'mgmt_ip': ip, 'device_class': '2',
         'addresses': [{'address': ip, 'family': '4', 'management': '1', 'link_local': '0', 'not_reported_now': '0',
                        'sources': [{'hostid': reporter, 'portid': '1', 'source': 'lldp'}] if reporter else []}] + (extra or [])}
    return d, {str(i): list(caps)}


class Fake:
    def __init__(self, devices, hosts=(), duplicates=(), proxy_of_reporter=None, fail_create=()):
        self.devices = [d for d, _ in devices]
        self.caps = {}
        for _, c in devices:
            self.caps.update(c)
        self.hosts = list(hosts)          # (hostid, name, ip)
        self.duplicates, self.proxy, self.fail_create = set(duplicates), proxy_of_reporter, set(fail_create)
        self.log, self.runs, self.next_host = [], 0, 100

    def call(self, method, params):
        self.log.append((method, params))
        if method == 'topologydevice.get':
            if params.get('with_duplicates'):
                return [{'deviceid': i} for i in self.duplicates]
            return [d for d in self.devices if d['deviceid'] not in self.associated()]
        if method == 'hostinterface.get':
            return [{'hostid': h[0]} for h in self.hosts if h[2] == params['filter']['ip']]
        if method == 'host.get':
            if 'hostids' in params:
                return [{'hostid': '1', 'monitored_by': '1' if self.proxy else '0', 'proxyid': self.proxy or '0', 'proxy_groupid': '0'}]
            return [{'host': h[1]} for h in self.hosts]
        if method == 'host.create':
            ip = params['interfaces'][0]['ip']
            if ip in self.fail_create:
                raise crawl.ApiError('host.create: limit')
            self.next_host += 1
            self.hosts.append((str(self.next_host), params['host'], ip))
            return {'hostids': [str(self.next_host)]}
        if method == 'topologydevice.update':
            for u in params:
                for d in self.devices:
                    if d['deviceid'] == u['deviceid']:
                        d['hostid'] = u['hostid']
            return {'deviceids': [u['deviceid'] for u in params]}
        if method == 'item.get':
            return [{'itemid': 'i' + h} for h in params['hostids']]
        if method == 'task.create':
            return {'taskids': ['1']}
        if method == 'topologyrun.request':
            self.runs += 1
            return {'status': '1', 'requested_at': '1'}
        if method == 'topologyrun.get':
            return {'status': '3', 'finished_at': str(10 ** 11 + self.runs), 'started_at': str(10 ** 11 + self.runs - 1), 'error': ''} if self.runs else {'status': '0', 'finished_at': '0', 'started_at': '0', 'error': ''}
        raise AssertionError(method)

    # crawl.Tables of the fake: what the crawl reads by SQL
    def capabilities(self):
        return [(i, ' '.join(c)) for i, c in self.caps.items()]

    def neighbor_clocks(self, hostids):
        return [(h, 999999999999) for h in hostids]

    def associated(self):
        return {d['deviceid'] for d in self.devices if d.get('hostid')}


def cfg(**kw):
    c = dict(groupid='9', subnets=['192.0.2.0/24'], port='1611', community='zbxlab', templateids=['t1'], crawl='c1', probe=lambda a, p, c: (True, 'sys'),
             sleep=lambda s: None, config_wait=0, wait_snapshots=1, wait_run=5)
    c.update(kw)
    return c


class T(unittest.TestCase):
    def test_candidates_reasons(self):
        api = Fake([dev(1, 'A', '192.0.2.3'), dev(2, 'B', '10.0.0.1'), dev(3, 'C', '192.0.2.4', caps=('station',)), dev(4, 'D', '192.0.2.5'), dev(5, 'E', '192.0.2.6', reporter=None),
                    dev(6, 'F', '192.0.2.7')], hosts=[('50', 'existing', '192.0.2.5')], duplicates=['6'])
        rows = {r['deviceid']: r['skip'] for r in crawl.Crawl(api, cfg(tables=api)).candidates()}
        self.assertIsNone(rows['1'])
        self.assertEqual(rows['2'], 'address outside the subnets')
        self.assertIn('no bridge/router capability', rows['3'])
        self.assertEqual(rows['4'], 'a host already has the address')
        self.assertIn('no poller', rows['5'])
        self.assertEqual(rows['6'], 'a duplicate candidate')

    def test_link_local_ignored_and_same_address_once(self):
        ll = {'address': 'fe80::1', 'family': '6', 'management': '0', 'link_local': '1', 'not_reported_now': '0', 'sources': []}
        api = Fake([dev(1, 'A', '192.0.2.3', extra=[ll]), dev(2, 'B', '192.0.2.3')])
        rows = crawl.Crawl(api, cfg(tables=api)).candidates()
        self.assertEqual([r['skip'] for r in rows], [None, 'the address is taken in this pass'])

    def test_hop_creates_host_in_group_with_tag_and_associates(self):
        api = Fake([dev(1, 'Sw 1', '192.0.2.3'), dev(2, 'Sw/2', '192.0.2.4')], proxy_of_reporter='7')
        rep = crawl.Crawl(api, cfg(tables=api)).hop(1)
        creates = [p for m, p in api.log if m == 'host.create']
        self.assertEqual(len(creates), 2)
        h = creates[0]
        self.assertEqual(h['groups'], [{'groupid': '9'}])
        self.assertEqual(h['tags'], [{'tag': 'topology.crawl', 'value': 'c1'}])
        self.assertEqual((h['monitored_by'], h['proxyid']), (1, '7'))
        self.assertEqual(h['interfaces'][0]['port'], '1611')
        self.assertEqual(h['interfaces'][0]['details']['community'], 'zbxlab')
        self.assertEqual(creates[1]['host'], 'Sw2')                    # the rule of host_name: characters removed
        self.assertTrue(all(e['associated'] for e in rep['created']))
        self.assertEqual(api.runs, 1)
        self.assertEqual(rep['run']['status'], '3')
        self.assertTrue(any(m == 'task.create' for m, _ in api.log))

    def test_host_name_taken_gets_suffix(self):
        api = Fake([dev(1, 'Sw', '192.0.2.3')], hosts=[('50', 'Sw', '192.0.2.99')])
        crawl.Crawl(api, cfg(tables=api)).hop(1)
        self.assertEqual([p['host'] for m, p in api.log if m == 'host.create'], ['Sw-2'])

    def test_failed_probe_makes_no_host(self):
        api = Fake([dev(1, 'A', '192.0.2.3'), dev(2, 'B', '192.0.2.4')])
        rep = crawl.Crawl(api, cfg(tables=api, probe=lambda a, p, c: (False, 'timeout') if a.endswith('.3') else (True, 'x'))).hop(1)
        self.assertEqual([e['address'] for e in rep['created']], ['192.0.2.4'])
        self.assertEqual(rep['probe_failed'][0]['reason'], 'timeout')

    def test_host_limit_in_the_middle_of_a_hop(self):
        api = Fake([dev(i, 'S%d' % i, '192.0.2.%d' % (i + 2)) for i in range(1, 5)])
        c = crawl.Crawl(api, cfg(tables=api, max_hosts=2))
        rep = c.hop(1)
        self.assertEqual(len(rep['created']), 2)
        self.assertTrue(rep['limit'])
        self.assertEqual(sum(1 for s in rep['skipped'] if 'limit' in s['skip']), 2)
        self.assertEqual(len(c.created), 2)

    def test_create_failure_is_reported_and_the_hop_goes_on(self):
        api = Fake([dev(1, 'A', '192.0.2.3'), dev(2, 'B', '192.0.2.4')], fail_create=['192.0.2.3'])
        rep = crawl.Crawl(api, cfg(tables=api)).hop(1)
        self.assertEqual(len(rep['failed']), 1)
        self.assertEqual(len(rep['created']), 1)

    def test_preview_changes_nothing(self):
        api = Fake([dev(1, 'A', '192.0.2.3')])
        rep = crawl.Crawl(api, cfg(tables=api)).hop(1, dry=True)
        self.assertEqual(len(rep['candidates']), 1)
        self.assertFalse([m for m, _ in api.log if m in ('host.create', 'topologydevice.update', 'task.create', 'topologyrun.request')])

    def test_crawl_stops_when_a_hop_creates_nothing(self):
        api = Fake([dev(1, 'A', '192.0.2.3')])
        reports = crawl.Crawl(api, cfg(tables=api), log=lambda s: None).crawl('seed', 5)
        self.assertEqual([len(r['created']) for r in reports], [1, 0])

    def test_second_crawl_creates_nothing(self):
        api = Fake([dev(1, 'A', '192.0.2.3')])
        crawl.Crawl(api, cfg(tables=api), log=lambda s: None).crawl('seed', 3)
        again = crawl.Crawl(api, cfg(tables=api), log=lambda s: None).crawl('seed', 3)
        self.assertEqual([len(r['created']) for r in again], [0])


if __name__ == '__main__':
    unittest.main()
