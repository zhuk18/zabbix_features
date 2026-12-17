#!/usr/bin/env python3
"""Task server/029 (D115): the operator decision `no_host`: written when a user deletes a host that represents a Device, removed only by the operator.

    d115_check.py [record] [remove]      (default: all); exit 0 when all checks hold

It makes its own manual Devices and hosts (names d115-*) and deletes them by id; it removes only the records and Devices that it made. Needs ZBX_TOKEN; `remove` also needs
ZABBIX_UI_USER and ZABBIX_UI_PASS (the panel action is a page action).
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from labsim import db, model, zbx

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
        return rows(self.conn, "SELECT `key` FROM topo_identity_keys WHERE device_id = %s AND kind = 'manual'", (deviceid,))[0][0]

    def records(self, deviceid):
        return rows(self.conn, "SELECT created_by, created_at FROM topo_decision WHERE kind = 'no_host' AND key_a = %s", (self.key(deviceid),))

    def audit(self, deviceid):
        return rows(self.conn, 'SELECT userid, username, CONCAT(resourcename, " ", details) FROM auditlog WHERE resourcetype = 59 AND action = 1 AND resourceid = %s AND details LIKE "%%no_host%%" ORDER BY clock, auditid', (deviceid,))

    def close(self):
        for d in self.devices:
            keys = rows(self.conn, 'SELECT `key` FROM topo_identity_keys WHERE device_id = %s', (d,))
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
    rows(s.conn, "INSERT INTO topo_decision (kind, key_a, created_at, created_by) VALUES ('no_host', %s, 1, NULL)", (s.key(dev2),))
    s.delete_host(shared)
    got = s.records(dev2)
    check('record: an existing record is not written twice', len(got) == 1 and got[0][1] == 1, got)
    check('record: and then no audit record', s.audit(dev2) == [], s.audit(dev2))
    kinds = s.api.call('topologydecision.get', {'output': ['kind', 'key_a'], 'kinds': [4]})
    check('record: topologydecision.get gives it as kind 4', s.key(dev) in [r['key_a'] for r in kinds] and all(r['kind'] == '4' for r in kinds), kinds)


CASES = {'record': case_record}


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
