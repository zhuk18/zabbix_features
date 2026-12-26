#!/usr/bin/env python3
"""Task 260 part A items 1 and 3 (model 10.2, D225, D227): the association of a Device with a host by the MAC in the inventory, and when it ends.

    ZBX_TOKEN=... python3 inventory_mac_check.py [CASE ...]       no CASE: every case; exit 0 when all hold

Two trapper reporters report neighbors whose port ID is a MAC. The rows are written as the LLD worker stores them (fixture_run.load_rule) and each step takes a full run of the server.
It EMPTIES THE TOPOLOGY TABLES of the lab database `zabbix`, as fixture_run.py does: bring the stand back afterwards (`labsim run R1 --reset`). Its hosts are deleted at the end."""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fixture_run as fr   # noqa: E402
from labsim import bench, db, model, runner, zbx   # noqa: E402
from labsim.model import LabError   # noqa: E402

REPORTERS = {'R101': '10.228.9.1', 'R102': '10.228.9.2'}
HOSTS = ('IM-H1', 'IM-H2')
MAC = 'a4:5e:60:00:00:01'
OTHER_MAC = 'a4:5e:60:00:00:02'
OLD = 'now-%d' % (db.STALE_AFTER + 86400)
N1, N2 = 'c4:5e:60:00:00:01', 'c4:5e:60:00:00:02'      # the chassis IDs of two neighbors

if not os.environ.get('ZBX_TOKEN'):
    raise SystemExit('ZBX_TOKEN is not set')
settings = model.load_lab(None).settings
api = zbx.Api(settings['zabbix']['url'])
conn = db.connect(settings)
failed = checks = 0
hostids, rules = {}, {}


def check(condition, text, detail=None):
    global failed, checks
    checks += 1
    failed += 0 if condition else 1
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' %r' % (detail,)), flush=True)


def neighbor(chassis, port, port_type='macAddress'):
    return {'raw_key': 'n-' + chassis, 'if_index': 1, 'row_json': {'rem_chassis': chassis, 'rem_chassis_type': 'macAddress', 'rem_port': port, 'rem_port_type': port_type,
                                                                   'source': 'lldp', 'loc_port_num': '1'}}


def report(reporter, *rows, clock='now', chassis=None):
    """The neighbor rows that the reporter has now, collected at `clock`; no row: the neighbor is gone."""
    now = int(time.time())
    port = {'raw_key': 'p1', 'if_index': 1, 'row_json': {'if_index': 1, 'name': 'Gi0/1', 'loc_chassis': chassis or 'a0:5e:60:00:00:%s' % reporter[-2:]}}
    fr.load_rule(conn, rules[(reporter, 'ports')], hostids[reporter], 1, {'clock': clock, 'rows': [port]}, now)
    fr.load_rule(conn, rules[(reporter, 'lldp')], hostids[reporter], 2, {'clock': clock, 'rows': list(rows)}, now)


def inventory(host, a='', b=''):
    api.call('host.update', {'hostid': str(hostids[host]), 'inventory_mode': 0, 'inventory': {'macaddress_a': a, 'macaddress_b': b}})


def run():
    return runner.run_ingest(settings)['summary']


def host_of(chassis):
    """The host of the Device with this chassis ID, by an association with `matched_by` mac."""
    found = db.rows(conn, "SELECT h.host FROM topo_identity_keys k JOIN topo_nodes d ON d.id = k.device_id JOIN topo_nodes n ON n.id = d.represented_by_node_id JOIN hosts h ON h.hostid = n.host_ref"
                          " WHERE k.key_ LIKE %s AND d.represented_by_matched_by = 'mac'", ('%' + chassis,))
    return found[0]['host'] if found else None


def ended(summary):
    return summary['hosts_dissociated_by_mac']['count']


def associated():
    """The start of most cases: R101 reports N1 with the port MAC that the inventory of IM-H1 has."""
    report('R101', neighbor(N1, MAC))
    inventory('IM-H1', a=MAC)
    summary = run()
    check(host_of(N1) == 'IM-H1' and summary['hosts_associated_by_mac']['count'] == 1, 'the neighbor is associated by the MAC of its port', host_of(N1))


def stays(what):
    for n in (1, 2):
        summary = run()
        check(host_of(N1) == 'IM-H1' and ended(summary) == 0, '%s: the association stays, run %d' % (what, n), [host_of(N1), summary['hosts_dissociated_by_mac']])


def ends(what):
    summary = run()
    check(host_of(N1) is None and ended(summary) == 1, '%s: the association ends and is counted' % what, [host_of(N1), summary['hosts_dissociated_by_mac']])


def case_switch_old():
    associated()
    report('R101', neighbor(N1, MAC), clock=OLD)
    stays('the switch does not answer, its results are old')
    report('R101', neighbor(N1, MAC))
    stays('the switch is back')


def case_neighbor_gone():
    associated()
    report('R101')
    stays('the row of the neighbor is gone and the Device has no other result')


def case_mac_cleared():
    for name, state in (('the neighbor is there', {'rows': (neighbor(N1, MAC),)}), ('the switch is old', {'rows': (neighbor(N1, MAC),), 'clock': OLD}), ('the neighbor is gone', {'rows': ()})):
        db.reset_topo(conn)
        associated()
        report('R101', *state['rows'], clock=state.get('clock', 'now'))
        inventory('IM-H1')
        ends('the MAC is cleared, ' + name)


def case_mac_on_another_device():
    associated()
    report('R101')
    report('R102', neighbor(N2, MAC))
    ends('the MAC is on another Device')
    check(host_of(N2) == 'IM-H1', 'the other Device gets the host in the same run', host_of(N2))


def case_fresh_result_with_another_mac():
    associated()
    report('R101', neighbor(N1, OTHER_MAC))
    ends('a current result has another port MAC')
    db.reset_topo(conn)
    associated()
    report('R101')
    report('R102', neighbor(N1, OTHER_MAC))
    ends('a current result of another switch has another port MAC')


def case_inventory_changed_while_away():
    associated()
    report('R101')
    inventory('IM-H1', a=OTHER_MAC)
    stays('the inventory has a MAC that no Device has, the neighbor is gone')


def case_old_result_makes_none():
    report('R101', neighbor(N1, MAC))
    run()
    report('R101', neighbor(N1, MAC), clock=OLD)
    inventory('IM-H1', a=MAC)
    summary = run()
    check(host_of(N1) is None and summary['hosts_associated_by_mac']['count'] == 0, 'an old result makes no new association', host_of(N1))
    report('R101', neighbor(N1, MAC))
    run()
    check(host_of(N1) == 'IM-H1', 'a current one does', host_of(N1))


def case_forms_and_fields():
    for field, value in (('a', N1), ('b', N1), ('a', N1.upper()), ('a', N1.replace(':', '-')), ('a', 'c45e.6000.0001')):
        db.reset_topo(conn)
        report('R101', neighbor(N1, 'p1', 'interfaceName'))
        inventory('IM-H1', **{field: value})
        run()
        check(host_of(N1) == 'IM-H1', 'the hardware MAC in "MAC address %s" as %s' % (field.upper(), value), host_of(N1))


def case_shared_mac():
    report('R101', neighbor(N1, MAC))
    inventory('IM-H1', a=MAC)
    inventory('IM-H2', a=MAC)
    summary = run()
    check(host_of(N1) is None and summary['macs_shared']['count'] == 1, 'one MAC on two hosts: nothing', [host_of(N1), summary['macs_shared']])
    inventory('IM-H2')
    report('R102', neighbor(N2, MAC))
    summary = run()
    check(host_of(N1) is None and host_of(N2) is None and summary['macs_shared']['count'] == 1, 'one MAC on two Devices: nothing', summary['macs_shared'])
    report('R102')
    run()
    check(host_of(N1) == 'IM-H1', 'one Device has it: associated', host_of(N1))
    report('R102', neighbor(N2, MAC))
    stays('a second Device gets the MAC of an associated one')


def case_mac_on_another_host():
    associated()
    inventory('IM-H1')
    inventory('IM-H2', a=MAC)
    summary = run()
    check(host_of(N1) == 'IM-H2' and ended(summary) == 1 and summary['hosts_associated_by_mac']['count'] == 1, 'the MAC moves to another host: the old one ends and the new one comes in the same run',
          [host_of(N1), summary['hosts_dissociated_by_mac']])


def case_host_becomes_a_reporter():
    report('R101', neighbor(N1, MAC))
    inventory('R102', a=MAC)
    run()
    check(host_of(N1) == 'R102', 'a host with no topology data yet is associated by the MAC', host_of(N1))
    report('R102', chassis=N1)
    run()
    inventory('R102')
    summary = run()
    check(fr.device_id_of(conn, 'host:R102') is not None and ended(summary) == 0, 'the host is a reporter: the cleared MAC does not end its association', summary['hosts_dissociated_by_mac'])


def case_operator_and_deleted_host():
    associated()
    device = str(fr.device_id_of(conn, 'host:IM-H1'))
    try:
        api.call('topologydevice.update', [{'deviceid': device, 'hostid': '0'}])
        refusal = None
    except LabError as e:
        refusal = str(e)
    check(refusal is not None and 'comes from the inventory of the host "IM-H1"' in refusal, 'the operator can not remove the association: the refusal names the host', refusal)
    api.call('host.delete', [str(hostids['IM-H1'])])
    summary = run()
    check(host_of(N1) is None and ended(summary) == 0, 'the host is deleted: the association is gone', host_of(N1))


def case_no_mac():
    report('R101', neighbor(N1, MAC))
    summary = run()
    check(host_of(N1) is None and summary['hosts_associated_by_mac']['count'] == 0 and ended(summary) == 0, 'no host has a MAC: nothing', summary['hosts_associated_by_mac'])


CASES = {name[5:]: f for name, f in list(globals().items()) if name.startswith('case_')}
wanted = sys.argv[1:] or list(CASES)
if set(wanted) - set(CASES):
    raise SystemExit('the cases are: ' + ', '.join(CASES))

try:
    bench.remove(api, log=lambda *a: None)
    ids = bench.provision(api, None, {'reporters': [{'host': h, 'ip': ip, 'cdp': False} for h, ip in REPORTERS.items()]}, log=lambda *a: None)
    hostids = {h: int(i) for h, i in ids.items()}
    groupid = api.call('hostgroup.get', {'filter': {'name': [bench.GROUP]}})[0]['groupid']
    by_id = {str(i): h for h, i in hostids.items()}
    for r in api.call('discoveryrule.get', {'hostids': list(by_id), 'output': ['itemid', 'hostid', 'key_']}):
        for kind, (key, _) in bench.RULES.items():
            if r['key_'] == key:
                rules[(by_id[r['hostid']], kind)] = int(r['itemid'])
    for name in wanted:
        print('=== ' + name)
        db.reset_topo(conn)
        for host in REPORTERS:
            inventory(host)
        for host in HOSTS:      # disabled: nothing polls them, and a disabled host is matched too (D225)
            hostids[host] = int(api.call('host.create', {'host': host, 'groups': [{'groupid': groupid}], 'status': 1, 'inventory_mode': 0, 'tags': zbx.with_stand([], bench.STAND)})['hostids'][0])
        CASES[name]()
        left = api.call('host.get', {'filter': {'host': HOSTS}, 'output': ['hostid']})
        api.call('host.delete', [h['hostid'] for h in left])
finally:
    bench.remove(api, log=lambda *a: None)
    db.reset_topo(conn)

print(('%d of %d check(s) FAILED' % (failed, checks)) if failed else ('ALL OK (%d checks)' % checks))
sys.exit(1 if failed else 0)
