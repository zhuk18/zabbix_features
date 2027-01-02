#!/usr/bin/env python3
"""Task 264 part E (D243; model §10.3 "The association of a reporter"): "Remove association" of a reporter is refused unless the Device has the mark `reporter_chassis_change`; with the mark the next run
associates the host with the Device of the new chassis, also when there is none yet. Needs R1 loaded, the server (the C run), ZBX_TOKEN (a Super admin), ZBX_UI_USER and ZBX_UI_PASSWORD. It changes the
Device of one reporter and does NOT put R1 back: load R1 again after it. Exit code 1 when a check fails."""
import json, os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
from zapi import Api, Session    # noqa: E402

api = Api(os.environ['ZBX_TOKEN'])
REFUSAL = 'reports this device itself, so the next run would associate them again.'
failed = 0


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)[:400]))
    failed += 0 if condition else 1


def db(statement):
    return subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', statement], capture_output=True, text=True, check=True).stdout.strip()


def run():
    """A user run, as the page asks for it: waits until the server has made it."""
    def row():
        return db("SELECT status, run_id, requested_at FROM topo_run WHERE id=1").split('\t')

    def wait(condition):
        end = time.time() + 180
        while not condition(row()):
            if time.time() > end:
                raise SystemExit('the run did not finish: %s' % row())
            time.sleep(1)

    wait(lambda r: r[0] != 'running')
    before = row()[1]
    api.call('topologyrun.request', {})
    wait(lambda r: r[1] != before and r[0] != 'running' and r[2] == '0')


def remove(deviceid):
    return api.try_call('topologydevice.update', [{'deviceid': deviceid, 'hostid': '0'}])


def associate(deviceid, hostid):
    api.call('topologydevice.update', [{'deviceid': deviceid, 'hostid': hostid}])


def association(deviceid):
    return db("SELECT IFNULL(h.host_ref, 0), IFNULL(d.represented_by_matched_by, '') FROM topo_nodes d LEFT JOIN topo_nodes h ON h.id=d.represented_by_node_id WHERE d.id=%s" % deviceid).split('\t')


session = Session(os.environ['ZBX_UI_USER'], os.environ['ZBX_UI_PASSWORD'])
run()
# a reporter whose Device has a chassis key from its own MAC
# json-ok: a lab check reads one typed value
dev, hostid, chassis, key, rule = db(
    "SELECT d.id, h.host_ref, JSON_UNQUOTE(JSON_EXTRACT(d.attrs, '$.chassis_id')), k.key_, s.itemid FROM topo_nodes d JOIN topo_nodes h ON h.id=d.represented_by_node_id AND h.type='host'"
    " JOIN topo_identity_keys k ON k.device_id=d.id AND k.kind='chassis' AND k.replaced=0 JOIN topo_lld_snapshot s ON s.hostid=h.host_ref"
    " WHERE d.type='device' AND d.represented_by_matched_by='reporter_self' ORDER BY d.id, s.itemid LIMIT 1").split('\t')
rules = db("SELECT itemid FROM topo_lld_snapshot WHERE hostid=%s" % hostid).split()
print('reporter Device %s, host %s, chassis %s' % (dev, hostid, chassis))

print('=== without the mark ===')
ok, text = remove(dev)
check(not ok and REFUSAL in str(text), 'associated by itself: refused (API)', text)
answer = session.post('topology.depromote', {'id': dev})
check(REFUSAL in json.dumps(answer), 'refused by the page, with the same text', answer)
db("UPDATE topo_nodes SET represented_by_matched_by='manual' WHERE id=%s" % dev)
ok, text = remove(dev)
check(not ok and REFUSAL in str(text), 'associated by the operator: refused', text)

print('=== a rule disabled, a host not monitored ===')
for rule_id in rules:
    api.call('discoveryrule.update', {'itemid': rule_id, 'status': 1})
ok, text = remove(dev)
check(ok, 'every topology rule of the host disabled: allowed', text)
for rule_id in rules:
    api.call('discoveryrule.update', {'itemid': rule_id, 'status': 0})
associate(dev, hostid)
api.call('host.update', {'hostid': hostid, 'status': 1})
ok, text = remove(dev)
check(ok, 'a host that is not monitored: allowed', text)
associate(dev, hostid)
api.call('host.update', {'hostid': hostid, 'status': 0})

print('=== with the mark: the host reports a chassis that no Device has ===')
# the host now polls another device: its own chassis ID in the stored interface rows becomes a MAC that no neighbor reports (the stand is down: no poll writes the rows again)
new_chassis = '02:00:00:00:02:65'
db("UPDATE topo_lld_row r JOIN items i ON i.itemid=r.itemid SET r.row_json=REPLACE(r.row_json, '\"loc_chassis\":\"%s\"', '\"loc_chassis\":\"%s\"') WHERE i.hostid=%s" % (chassis, new_chassis, hostid))
# a new box has new port MACs too; left old, the neighbors' rows that name the old MAC go to the host's new Device (model §6.7.1) and the old Device goes (§8.7)
db("UPDATE topo_lld_row r JOIN items i ON i.itemid=r.itemid SET r.row_json=REPLACE(r.row_json, '\"mac\":\"%s\"', '\"mac\":\"%s\"') WHERE i.hostid=%s" % (chassis, new_chassis, hostid))
db("UPDATE topo_nodes SET represented_by_matched_by='reporter_self' WHERE id=%s" % dev)
check(db("SELECT COUNT(*) FROM topo_identity_keys WHERE key_ LIKE '%%%s%%'" % new_chassis) == '0', 'no Device has the new chassis')
run()
attrs = json.loads(db("SELECT attrs FROM topo_nodes WHERE id=%s" % dev))
check(any(c.get('reason') == 'reporter_chassis_change' for c in attrs.get('duplicate_candidates', [])), 'the run sets the mark', attrs.get('duplicate_candidates'))
ok, text = remove(dev)
check(ok, 'with the mark: allowed', text)
run()
new = db("SELECT d.id, JSON_UNQUOTE(JSON_EXTRACT(d.attrs, '$.chassis_id')) FROM topo_nodes d JOIN topo_nodes h ON h.id=d.represented_by_node_id AND h.type='host' WHERE d.type='device' AND h.host_ref=%s" % hostid).split('\t')
check(len(new) == 2 and new[0] != dev and new[1] == new_chassis, 'the next run associates the host with a Device of the new chassis', new)
check(association(dev)[0] == '0', 'the old Device stays, without a host', association(dev))

print('%d check(s) FAILED' % failed if failed else 'All checks passed.')
sys.exit(1 if failed else 0)
