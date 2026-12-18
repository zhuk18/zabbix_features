#!/usr/bin/env python3
"""Task server/029 (D115), the crawl case on R1 (the setup of server/026 part 2).

    d115_crawl.py SEED_LAB [SWITCH [chassis]]      `chassis`: after the first case, the same switch with another chassis
    d115_crawl.py SEED_LAB SWITCH two SWITCH2      two crawl hosts deleted, the record of SWITCH2 removed: only SWITCH2 comes back (server/034); no page login needed
    d115_crawl.py SEED_LAB [SWITCH]      SEED_LAB: the lab file of the stand office with only SW12 monitored; SWITCH: default SW23-07-POE-6000-24G

Before: the stand is up from SEED_LAB (`labsim --lab SEED_LAB show R1 --step 0 --reset`), the discovery rule "Topology crawl s026" exists and is disabled, its action is enabled.
The script enables the rule with delay 1m, waits for the crawl host of SWITCH, and checks:
  a crawl host deleted through the API is not made again (two cycles and more); the no_host record is there, with the user;
  Create host and Associate on that Device removes the record, and no second host is made;
  the action of the Device panel removes the record without a host, and the crawl makes the host again.
A host made again after the removal is also the evidence that the rule was cycling while the host stayed away. At the end the rule is disabled again (delay 1h).
Needs ZBX_TOKEN, ZABBIX_UI_USER, ZABBIX_UI_PASS (or ZABBIX_UI_PASSWORD). The crawl hosts and the records stay: the caller restores the stand.
"""
import glob
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from d115_check import check, failures, page_session, rows
from labsim import db, model, runner, zbx

RULE = 'Topology crawl s026'
GROUP = 'Topology crawl'
CYCLES = 200      # seconds: delay 1m, so three cycles


def stamp():
    return time.strftime('%H:%M:%S')


def crawl_host(api, conn, address):
    """The hosts with `address` on an interface: [(hostid, name)]."""
    return rows(conn, 'SELECT h.hostid, h.host FROM hosts h JOIN interface i ON i.hostid = h.hostid WHERE i.ip = %s AND h.status IN (0, 1) ORDER BY h.hostid', (address,))


def device_of(conn, hostid):
    got = rows(conn, "SELECT d.id FROM topo_nodes d JOIN topo_nodes n ON n.id = d.represented_by_node_id WHERE d.type = 'device' AND n.host_ref = %s", (hostid,))
    return got[0][0] if got else None


def records(conn, deviceid):
    return rows(conn, "SELECT r.created_by, r.created_at FROM topo_decision r JOIN topo_identity_keys k ON k.`key` = r.key_a AND k.replaced = 0"
                      " WHERE r.kind = 'no_host' AND k.device_id = %s", (deviceid,))


def wait(what, seconds, probe):
    end = time.time() + seconds
    while time.time() < end:
        got = probe()
        if got:
            print('%s %s' % (stamp(), what), flush=True)
            return got
        time.sleep(5)
    print('%s gave up: %s' % (stamp(), what), flush=True)
    return None


NEW_CHASSIS = '02d11500c0de'


def other_chassis(api, conn, settings, lab, switch, address, rule):
    """The same switch with another chassis (model 6.7.8: a record finds a Device by its current identity keys only): after the case above, the host of SWITCH is deleted (the record), the
    chassis MAC is changed in the walks of the simulators (no code change), the neighbors are read again: the new Device is a target and gets its host; the record stays."""
    def device_by_key(key):
        got = rows(conn, "SELECT device_id FROM topo_identity_keys WHERE `key` = %s AND replaced = 0", (key,))
        return got[0][0] if got else None

    def run_now():
        time.sleep(1)
        runner.run_ingest(settings)

    host = wait('the host of %s represents its Device' % switch, 900, lambda: [h for h, _ in crawl_host(api, conn, address) if device_of(conn, h)] or (run_now() and None))
    hostid = host[0]
    old = device_of(conn, hostid)
    old_key = rows(conn, "SELECT `key` FROM topo_identity_keys WHERE device_id = %s AND `key` LIKE 'chassis:mac:%%' AND replaced = 0", (old,))[0][0]
    api.call('host.delete', [str(hostid)])
    check('chassis: the record of the old chassis is written', len(records(conn, old)) == 1, records(conn, old))
    old_mac = old_key[len('chassis:mac:'):].replace(':', '')
    changed = 0
    for path in glob.glob(os.path.join(HERE, 'data', 'R1', '*', '*.snmprec')):
        with open(path) as f:
            text = f.read()
        if old_mac in text:
            with open(path, 'w') as f:
                f.write(text.replace(old_mac, NEW_CHASSIS))
            changed += 1
    print('%s chassis %s -> %s in %d walk(s)' % (stamp(), old_mac, NEW_CHASSIS, changed), flush=True)
    new_key = 'chassis:mac:' + ':'.join(NEW_CHASSIS[i:i + 2] for i in range(0, 12, 2))
    items = api.call('item.get', {'output': ['itemid'], 'filter': {'key_': 'topology.walk.core', 'status': 0}, 'monitored': True})

    def seen():
        api.call('task.create', [{'type': 6, 'request': {'itemid': i['itemid']}} for i in items])
        time.sleep(30)
        run_now()
        return device_by_key(new_key)

    new = wait('a run has the Device of the new chassis', 900, seen)
    check('chassis: the switch with the new chassis is a new Device', bool(new) and new != old, (old, new))
    if not new:
        return
    attrs = json.loads(rows(conn, 'SELECT attrs FROM topo_nodes WHERE id = %s', (new,))[0][0])
    print('the new Device: mgmt_ip %s, duplicate_candidates %s' % (attrs.get('mgmt_ip'), attrs.get('duplicate_candidates')), flush=True)
    check('chassis: no record finds the new Device', records(conn, new) == [], records(conn, new))
    check('chassis: the record of the old chassis stays', len(records(conn, old)) == 1, records(conn, old))
    api.call('drule.update', {'druleid': rule['druleid'], 'status': 0, 'delay': '1m'})
    print('%s rule enabled' % stamp(), flush=True)
    got = wait('the crawl made the host of the new Device', 600, lambda: crawl_host(api, conn, address))
    check('chassis: the new Device is a target: the crawl makes its host', bool(got), got)


def two_deleted(api, conn, lab, switches, rule):
    """server/032 part 5 (the defect fixed by server/034): a deleted crawl host stays deleted also while the rule probes another address. SWITCH and SWITCH2 get their crawl hosts
    and are deleted; the record of SWITCH2 is removed (in the database: the page's action needs a page login), so that the rule has a target again."""
    addresses = [str(lab.devices[w]['address'] if 'address' in lab.devices[w] else lab.devices[w]['ip']) for w in switches]

    def hosted():
        found = [crawl_host(api, conn, a) for a in addresses]
        return all(f and device_of(conn, f[0][0]) for f in found) and [(f[0][0], device_of(conn, f[0][0])) for f in found]

    try:
        api.call('drule.update', {'druleid': rule['druleid'], 'status': 0, 'delay': '1m'})
        print('%s rule enabled' % stamp(), flush=True)
        got = wait('the crawl made both hosts and runs gave them their Devices', 1800, hosted)
        check('two: the hosts are made and represent Devices', bool(got), got)
        if not got:
            return
        api.call('host.delete', [str(h) for h, _ in got])
        print('%s both hosts deleted by the API' % stamp(), flush=True)
        check('two: both records are written', all(len(records(conn, d)) == 1 for _, d in got), [records(conn, d) for _, d in got])
        time.sleep(CYCLES)
        check('two: neither is made again after %d s' % CYCLES, [crawl_host(api, conn, a) for a in addresses] == [[], []], [crawl_host(api, conn, a) for a in addresses])
        cur = conn.cursor()
        cur.execute("DELETE r FROM topo_decision r JOIN topo_identity_keys k ON k.`key` = r.key_a AND k.replaced = 0 WHERE r.kind = 'no_host' AND k.device_id = %s", (got[1][1],))
        print('%s the record of %s removed (%d row)' % (stamp(), switches[1], cur.rowcount), flush=True)
        back = wait('the crawl made the host of %s again' % switches[1], 600, lambda: crawl_host(api, conn, addresses[1]))
        check('two: the host without the record is made again', bool(back), back)
        time.sleep(CYCLES)
        check('two: the other one is not, and keeps its record', crawl_host(api, conn, addresses[0]) == [] and len(records(conn, got[0][1])) == 1,
              (crawl_host(api, conn, addresses[0]), records(conn, got[0][1])))
    finally:
        api.call('drule.update', {'druleid': rule['druleid'], 'status': 1, 'delay': '1h'})
        print('%s rule disabled' % stamp(), flush=True)


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    switch = argv[1] if len(argv) > 1 else 'SW23-07-POE-6000-24G'
    lab = model.load_lab(argv[0])
    settings = model.load_lab(None).settings
    api = zbx.Api(settings['zabbix']['url'])
    conn = db.connect(settings)
    conn.autocommit = True
    rule = api.call('drule.get', {'filter': {'name': [RULE]}, 'output': ['druleid', 'status', 'delay']})[0]
    address = str(lab.devices[switch]['address'] if 'address' in lab.devices[switch] else lab.devices[switch]['ip'])
    if argv[2:3] == ['two'] and len(argv) == 4:
        two_deleted(api, conn, lab, [switch, argv[3]], rule)
        print('%d failed' % len(failures))
        return 1 if failures else 0
    if argv[2:] == ['chassis']:
        try:
            other_chassis(api, conn, settings, lab, switch, address, rule)
        finally:
            api.call('drule.update', {'druleid': rule['druleid'], 'status': 1, 'delay': '1h'})
            print('%s rule disabled' % stamp(), flush=True)
        print('%d failed' % len(failures))
        return 1 if failures else 0
    check('crawl: %s is no host before the crawl' % switch, crawl_host(api, conn, address) == [], crawl_host(api, conn, address))
    web = page_session()
    try:
        api.call('drule.update', {'druleid': rule['druleid'], 'status': 0, 'delay': '1m'})
        print('%s rule enabled' % stamp(), flush=True)

        def hosted():
            found = crawl_host(api, conn, address)
            return found and device_of(conn, found[0][0]) and (found[0][0], device_of(conn, found[0][0]))

        got = wait('the crawl made the host of %s and a run gave it its Device' % switch, 1800, hosted)
        check('crawl: the host is made and represents a Device', bool(got), got)
        if not got:
            return 1
        hostid, device = got

        api.call('host.delete', [str(hostid)])
        print('%s host deleted by the API' % stamp(), flush=True)
        r = records(conn, device)
        userid = rows(conn, 'SELECT userid FROM auditlog WHERE resourcetype = 4 AND action = 2 AND resourceid = %s', (hostid,))
        check('crawl: the record is there, with the user', len(r) == 1 and userid and r[0][0] == userid[0][0], (r, userid))
        time.sleep(CYCLES)
        check('crawl: the deleted host is not made again after %d s (delay 1m)' % CYCLES, crawl_host(api, conn, address) == [], crawl_host(api, conn, address))

        # Create host and Associate, as the page does it
        groupid = api.call('hostgroup.get', {'filter': {'name': [GROUP]}})[0]['groupid']
        new = api.call('host.create', {'host': 'd115-by-hand', 'groups': [{'groupid': groupid}],
                                       'interfaces': [{'type': 2, 'main': 1, 'useip': 1, 'ip': address, 'dns': '', 'port': '1611', 'details': {'version': 2, 'bulk': 1, 'community': '{$CRAWL_COMMUNITY}'}}]})['hostids'][0]
        answer = web.post('topology.promote', {'id': str(device), 'target_type': 'host', 'target_id': str(new)})
        print('%s host created by hand and associated' % stamp(), flush=True)
        check('crawl: Create host and Associate remove the record', answer.get('success') is True and records(conn, device) == [], (answer, records(conn, device)))
        time.sleep(CYCLES)
        check('crawl: the next cycles make no second host', [h for h, _ in crawl_host(api, conn, address)] == [int(new)], crawl_host(api, conn, address))

        # the action of the panel, without a host
        api.call('host.delete', [str(new)])
        check('crawl: deleted again: the record is written again', len(records(conn, device)) == 1, records(conn, device))
        time.sleep(CYCLES)
        check('crawl: and the host is not made again', crawl_host(api, conn, address) == [], crawl_host(api, conn, address))
        answer = web.post('topology.nohost.remove', {'id': str(device)})
        removed = time.time()
        print('%s record removed by the panel action' % stamp(), flush=True)
        check('crawl: the panel action removes the record', answer.get('success') is True and records(conn, device) == [], (answer, records(conn, device)))
        got = wait('the crawl made the host again', 600, lambda: crawl_host(api, conn, address))
        check('crawl: after the removal the next cycle makes the host again', bool(got), got)
        if got:
            print('the host is back %d s after the removal' % (time.time() - removed), flush=True)
    finally:
        api.call('drule.update', {'druleid': rule['druleid'], 'status': 1, 'delay': '1h'})
        print('%s rule disabled' % stamp(), flush=True)
    print('%d failed' % len(failures))
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
