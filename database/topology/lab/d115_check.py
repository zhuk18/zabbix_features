#!/usr/bin/env python3
"""Task server/029 (D115): the operator decision `no_host`: written when a user deletes a host that represents a Device, removed only by the operator.

    d115_check.py [nokey] [record] [remove] [server]      (default: all); exit 0 when all checks hold

`server` (the server must run): a host that Zabbix server deletes writes none.

It makes its own manual Devices and hosts (names d115-*) and deletes them by id; it removes only the records and Devices that it made. Needs ZBX_TOKEN; `remove` also needs
ZABBIX_UI_USER and ZABBIX_UI_PASS (the panel action is a page action).
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from labsim import db, model, zbx
import topo_ids

GROUP = 'D115 check'
failures = []


def check(what, ok, got=None):
    print('%s %s%s' % ('PASS' if ok else 'FAIL', what, '' if ok else ' (got %r)' % (got,)))
    if not ok:
        failures.append(what)


def rows(conn, sql, args=()):
    cur = conn.cursor()
    cur.execute(sql, args)
    return cur.fetchall()


class Stand:
    """The hosts and Devices of one case."""

    def __init__(self, api, conn, groupid):
        self.api, self.conn, self.groupid = api, conn, groupid
        self.hosts, self.devices = [], []

    def host(self, name):
        hostid = self.api.call('host.create', {'host': name, 'groups': [{'groupid': self.groupid}]})['hostids'][0]
        self.hosts.append(hostid)
        return hostid

    def device(self, name):
        deviceid = self.api.call('topologydevice.create', [{'sysname': name, 'device_class': 2}])['deviceids'][0]
        self.devices.append(deviceid)
        return deviceid

    def associate(self, deviceid, hostid):
        self.api.call('topologydevice.update', [{'deviceid': deviceid, 'hostid': hostid}])

    def delete_host(self, hostid):
        self.api.call('host.delete', [hostid])
        self.hosts.remove(hostid)

    def key(self, deviceid):
        return rows(self.conn, "SELECT key_ FROM topo_identity_keys WHERE device_id = %s AND kind = 'manual'", (deviceid,))[0][0]

    def records(self, deviceid):
        return rows(self.conn, "SELECT created_by, created_at FROM topo_decision WHERE kind = 'no_host' AND key_a = %s", (self.key(deviceid),))

    def audit(self, deviceid):
        return rows(self.conn, 'SELECT userid, username, CONCAT(resourcename, " ", details) FROM auditlog WHERE resourcetype = 59 AND action = 1 AND resourceid = %s AND details LIKE "%%no_host%%" ORDER BY clock, auditid', (deviceid,))

    def close(self):
        for d in self.devices:
            keys = rows(self.conn, 'SELECT key_ FROM topo_identity_keys WHERE device_id = %s', (d,))
            for k, in keys:
                rows(self.conn, "DELETE FROM topo_decision WHERE kind IN ('no_host', 'associate') AND key_a = %s", (k,))
        if self.hosts:
            self.api.call('host.delete', self.hosts)
        if self.devices:
            for d in self.devices:      # by id; a Device of this script only
                rows(self.conn, "DELETE FROM topo_nodes WHERE id = %s AND type = 'device'", (d,))


def case_record(s):
    host, other, shared = s.host('d115-a'), s.host('d115-b'), s.host('d115-c')
    dev, dev2 = s.device('d115-dev-a'), s.device('d115-dev-c')
    s.associate(dev, host)
    s.delete_host(other)
    check('record: a host that represents no Device writes none', s.records(dev) == [] and s.records(dev2) == [], (s.records(dev), s.records(dev2)))
    before = int(time.time())
    s.delete_host(host)
    got = s.records(dev)
    userid = rows(s.conn, 'SELECT userid FROM auditlog WHERE resourcetype = 4 AND action = 2 AND resourceid = %s', (host,))
    check('record: a user deletes the host of a Device: one no_host record of the user', len(got) == 1 and userid and got[0][0] == userid[0][0] and got[0][1] >= before, (got, userid))
    audit = s.audit(dev)
    check('record: an audit record of the resource Topology names the Device, the host and the user',
          len(audit) == 1 and 'd115-a' in audit[0][2] and 'd115-dev-a' in audit[0][2] and userid and audit[0][0] == userid[0][0], audit)
    check('record: the Device stays, without a host', rows(s.conn, 'SELECT represented_by_node_id FROM topo_nodes WHERE id = %s', (dev,)) == [(None,)])
    # none if it exists already
    s.associate(dev2, shared)
    def run(statement):
        cur = s.conn.cursor()
        cur.execute(statement)
        return cur.fetchall() if cur.with_rows else None

    rows(s.conn, "INSERT INTO topo_decision (decisionid, kind, key_a, created_at, created_by) VALUES (%s, 'no_host', %s, 1, NULL)",
         (topo_ids.reserve(run, 'topo_decision'), s.key(dev2)))
    s.delete_host(shared)
    got = s.records(dev2)
    check('record: an existing record is not written twice', len(got) == 1 and got[0][1] == 1, got)
    check('record: and then no audit record', s.audit(dev2) == [], s.audit(dev2))
    kinds = s.api.call('topologydecision.get', {'output': ['kind', 'key_a'], 'kinds': [4]})
    check('record: topologydecision.get gives it as kind 4', s.key(dev) in [r['key_a'] for r in kinds] and all(r['kind'] == '4' for r in kinds), kinds)
    key = s.key(dev)
    s.api.call('topologydevice.delete', [dev])
    left = rows(s.conn, "SELECT kind FROM topo_decision WHERE key_a = %s", (key,))
    check('record: Delete Device keeps the record', left == [('no_host',)], left)
    rows(s.conn, "DELETE FROM topo_decision WHERE kind = 'no_host' AND key_a = %s", (key,))
    s.devices.remove(dev)


def page_session():
    sys.path.insert(0, os.path.join(HERE, 'access_probe'))
    from zapi import Session
    return Session(os.environ['ZABBIX_UI_USER'], os.environ.get('ZABBIX_UI_PASSWORD') or os.environ['ZABBIX_UI_PASS'])


def node_of(answer, deviceid):
    """The node of a Device in the answer of the graph, wherever it is in it."""
    if isinstance(answer, dict):
        if str(answer.get('id')) == str(deviceid) and answer.get('type') == 'device':
            return answer
        answer = list(answer.values())
    if isinstance(answer, list):
        for item in answer:
            found = node_of(item, deviceid)
            if found:
                return found
    return None


def case_remove(s):
    host, again, panel = s.host('d115-a'), s.host('d115-b'), s.host('d115-c')
    dev, dev2 = s.device('d115-dev-a'), s.device('d115-dev-c')
    s.associate(dev, host)
    s.delete_host(host)
    check('remove: the record is there after the deletion', len(s.records(dev)) == 1, s.records(dev))
    s.associate(dev, again)
    check('remove: an association (Create host and Associate take the same way) removes the record', s.records(dev) == [], s.records(dev))
    audit = s.audit(dev)
    check('remove: and writes an audit record', len(audit) == 2, audit)
    s.associate(dev2, panel)
    s.delete_host(panel)
    web = page_session()
    answer = web.json('topology.devices.get', **{'include[]': dev2})
    node = node_of(answer, dev2)
    check('remove: the panel data says who deleted the host and when', bool(node) and bool((node.get('no_host') or {}).get('at')) and bool(node['no_host'].get('by')), node and node.get('no_host'))
    answer = web.post('topology.nohost.remove', {'id': dev2})
    check('remove: the action of the panel removes the record without a host', s.records(dev2) == [] and answer.get('success') is True, (s.records(dev2), answer))
    check('remove: and writes an audit record', len(s.audit(dev2)) == 2, s.audit(dev2))
    check('remove: the Device has no host', rows(s.conn, 'SELECT represented_by_node_id FROM topo_nodes WHERE id = %s', (dev2,)) == [(None,)])


def discovered(s, ruleid, name):
    """Pushes one row to the trapper discovery rule and returns the hostid of the host that Zabbix server makes from the prototype."""
    s.api.call('history.push', [{'itemid': ruleid, 'value': json.dumps([{'{#N}': name}])}])
    for _ in range(60):
        got = s.api.call('host.get', {'filter': {'host': [name]}, 'output': ['hostid']})
        if got:
            return got[0]['hostid']
        time.sleep(2)
    return None


def case_server(s):
    parent = s.host('d115-a')
    rule = s.api.call('discoveryrule.create', {'hostid': parent, 'name': 'd115', 'key_': 'd115.lld', 'type': 2, 'lifetime_type': 2})['itemids'][0]
    s.api.call('hostprototype.create', {'host': '{#N}', 'ruleid': rule, 'groupLinks': [{'groupid': s.groupid}]})
    time.sleep(8)      # the configuration reaches the server's cache
    found = discovered(s, rule, 'd115-b')
    check('server: the prototype makes a host', bool(found), found)
    dev = s.device('d115-dev-a')
    s.associate(dev, found)
    time.sleep(8)
    s.api.call('history.push', [{'itemid': rule, 'value': '[]'}])
    for _ in range(60):
        if not s.api.call('host.get', {'hostids': [found], 'output': ['hostid']}):
            break
        time.sleep(2)
    check('server: the lifetime of the host prototype deletes the host', s.api.call('host.get', {'hostids': [found], 'output': ['hostid']}) == [])
    check('server: a host that Zabbix server deletes writes no record', s.records(dev) == [], s.records(dev))
    check('server: the Device stays, without a host', rows(s.conn, 'SELECT represented_by_node_id FROM topo_nodes WHERE id = %s', (dev,)) == [(None,)])
    # the other side: a user deletes the discovery rule, and with it the discovered host
    again = discovered(s, rule, 'd115-c')
    check('server: the prototype makes another host', bool(again), again)
    s.associate(dev, again)
    s.api.call('discoveryrule.delete', [rule])
    check('server: a user deletes the discovery rule: its discovered host goes with it and writes no record (D118 item 2)', s.api.call('host.get', {'hostids': [again], 'output': ['hostid']}) == [] and s.records(dev) == [], s.records(dev))


def case_nokey(s):
    host = s.host('d115-a')
    dev = s.device('d115-dev-a')
    s.associate(dev, host)
    key = s.key(dev)
    # a Device without a natural key: no identity key, and no reporter port of a Device with a Host (here: none at all)
    rows(s.conn, 'DELETE FROM topo_identity_keys WHERE device_id = %s', (dev,))
    before = rows(s.conn, "SELECT COUNT(*) FROM topo_decision WHERE kind = 'no_host'")
    s.delete_host(host)
    check('nokey: a Device without a natural key gets no record, and the host is deleted', rows(s.conn, "SELECT COUNT(*) FROM topo_decision WHERE kind = 'no_host'") == before
          and s.api.call('host.get', {'hostids': [host], 'output': ['hostid']}) == [])
    rows(s.conn, "DELETE FROM topo_decision WHERE key_a = %s", (key,))


CASES = {'nokey': case_nokey, 'record': case_record, 'remove': case_remove, 'server': case_server}


def main(argv):
    if not os.environ.get('ZBX_TOKEN'):
        print('ZBX_TOKEN is not set')
        return 2
    settings = model.load_lab(None).settings
    api = zbx.Api(settings['zabbix']['url'])
    conn = db.connect(settings)
    conn.autocommit = True
    if api.call('host.get', {'filter': {'host': ['d115-a', 'd115-b', 'd115-c']}, 'output': ['host']}):
        print('the hosts d115-* exist already: remove them first')
        return 2
    have = api.call('hostgroup.get', {'filter': {'name': [GROUP]}})
    groupid = have[0]['groupid'] if have else api.call('hostgroup.create', {'name': GROUP})['groupids'][0]
    try:
        for name in argv or list(CASES):
            stand = Stand(api, conn, groupid)
            try:
                CASES[name](stand)
            finally:
                stand.close()
    finally:
        api.call('hostgroup.delete', [groupid])
    print('%d failed' % len(failures))
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
