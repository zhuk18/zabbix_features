#!/usr/bin/env python3
"""Task 175 part 4 (report 171; model §10.3; API spec §10.1; C-294 "one node"): a neighbor of R1 without a host gets its host by lab/create_hosts.py, reports itself, and stays one Device.

The neighbor NA12502000654 (SW15 1/1/2, chassis 1e:e3:19:0c:28:d8 as SW15 reports it) answers SNMP as the synthetic device of stands/office/tools/gen_ap.py: the check starts its snmpsim
process on 192.0.2.95 (it is not in lab-office.yaml, so R1 and `--reset` stay as they were) and stops it at the end. Then:
  1. the Device of the neighbor: one Device with that chassis, without a host;
  2. lab/create_hosts.py --deviceid <it> --templateid "Topology by SNMP": the host is created and associated (the script's own line);
  3. lab step: the SNMP interface of the host is moved from the captured address 192.168.131.95 (not a lab address, stand README item 4) to 192.0.2.95:1611, the host gets
     {$SNMP_COMMUNITY} = zbxlab; its items are polled now (task.create, check now) and its topology rules get snapshots;
  4. a full run (the C run of the server), twice: after each the same Device (the same deviceid), associated with the same host (model §10.3), no other Device with the chassis or
     the sysname, the count of Devices of R1 is the count before (the access point reports itself: no new Device);
  5. the host is deleted, the process stopped. Restore R1 with --reset afterwards (the association and the Ports that the host's rules added stay until then).
Needs ZBX_TOKEN and R1 up. Exit code 1 when a check fails."""
import json, os, signal, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
from zapi import Api   # noqa: E402
from labsim import ctl, model, runner   # noqa: E402
from labsim.model import LabError   # noqa: E402
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import topo_prototype   # noqa: E402

if not os.environ.get('ZBX_TOKEN'):
    print('ZBX_TOKEN is needed')
    sys.exit(2)
api = Api(os.environ['ZBX_TOKEN'])
NAME, IP, PORT, CHASSIS = 'NA12502000654', '192.0.2.95', 1611, '1e:e3:19:0c:28:d8'
DATA = os.path.join(HERE, 'stands', 'office', 'data', NAME)
failed = 0


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)))
    failed += 0 if condition else 1


def sql(statement):
    return [l.split('\t') for l in subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', statement], capture_output=True, text=True).stdout.strip().split('\n') if l]


def devices_of_ap():
    return [d for d in api.call('topologydevice.get', {'output': ['deviceid', 'sysname', 'chassis_id', 'association_type', 'hostid']})
            if d['chassis_id'] == CHASSIS or d['sysname'] == NAME]


def device_count():
    return int(sql("select count(*) from topo_nodes where type = 'device'")[0][0])


def run():
    """One full run of the server, waited for."""
    try:
        runner.run_ingest(model.load_lab(None).settings)
    except LabError as e:
        return {'ok': False, 'error': str(e)}
    return {'ok': True}


subprocess.run([sys.executable, os.path.join(HERE, 'stands', 'office', 'tools', 'gen_ap.py'), os.path.dirname(DATA)], check=True, capture_output=True)
settings = {'snmp_port': PORT}
agent = subprocess.Popen([ctl.snmpsim_bin(settings), '--data-dir=%s' % DATA, '--agent-udpv4-endpoint=%s:%d' % (IP, PORT)],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
hostid = None
try:
    for _ in range(60):
        probe = subprocess.run(['snmpget', '-v2c', '-c', 'zbxlab', '-t', '1', '-r', '0', '%s:%d' % (IP, PORT), '1.3.6.1.2.1.1.5.0'], capture_output=True, text=True)
        if NAME in probe.stdout:
            break
        time.sleep(1)
    check(NAME in probe.stdout, 'the access point answers SNMP on %s:%d (sysName %s)' % (IP, PORT, NAME), probe.stdout + probe.stderr)

    print('=== 1. the Device of the neighbor, without a host ===')
    before = devices_of_ap()
    check(len(before) == 1 and before[0]['association_type'] == '0', 'one Device with the chassis %s, no host' % CHASSIS, before)
    deviceid = before[0]['deviceid']
    count = device_count()

    print('=== 2. create_hosts.py for this Device ===')
    groupid = api.call('hostgroup.get', {'output': ['groupid'], 'filter': {'name': 'Test'}})[0]['groupid']
    templateid = api.call('template.get', {'output': ['templateid'], 'filter': {'host': 'Topology by SNMP'}})[0]['templateid']
    out = subprocess.run([sys.executable, os.path.join(HERE, 'create_hosts.py'), '--groupid', groupid, '--templateid', templateid, '--deviceid', deviceid],
                         capture_output=True, text=True, env=dict(os.environ))
    print('  create_hosts.py: ' + out.stdout.strip())
    check(out.returncode == 0 and 'created host' in out.stdout and 'associated' in out.stdout, 'the host is created and associated', out.stdout + out.stderr)
    hosts = api.call('host.get', {'output': ['hostid', 'host'], 'filter': {'host': NAME}, 'selectInterfaces': 'extend'})
    check(len(hosts) == 1, 'the host is named by the sysname: %s' % NAME, hosts)
    hostid = hosts[0]['hostid']
    after = devices_of_ap()
    check(len(after) == 1 and after[0]['deviceid'] == deviceid and after[0]['hostid'] == hostid and after[0]['association_type'] != '0', 'the Device is associated with the host (association_type %s)' % after[0]['association_type'], after)
    assoc = after[0]['association_type']

    print('=== 3. lab step: the interface on the lab address, the community, a poll now ===')
    iface = hosts[0]['interfaces'][0]
    check(iface['ip'] == '192.168.131.95', 'create_hosts.py took the management address that SW15 reports (192.168.131.95)', iface)
    keep = ('interfaceid', 'type', 'main', 'useip', 'dns', 'details')
    api.call('host.update', {'hostid': hostid, 'interfaces': [dict({k: iface[k] for k in keep}, ip=IP, port=str(PORT))]})
    api.call('usermacro.create', {'hostid': hostid, 'macro': '{$SNMP_COMMUNITY}', 'value': 'zbxlab'})
    subprocess.run([os.path.join(HERE, '..', '..', '..', 'sbin', 'zabbix_server'), '-c', os.path.join(HERE, '..', '..', '..', 'conf', 'zabbix_server.conf'), '-R', 'config_cache_reload'],
                   capture_output=True)
    time.sleep(5)
    rules = api.call('discoveryrule.get', {'output': ['itemid', 'key_'], 'hostids': [hostid]})
    typed = topo_prototype.rule_ids(api.call, hostids=[hostid])
    snmp_items = [i['itemid'] for i in api.call('item.get', {'output': ['itemid'], 'hostids': [hostid], 'filter': {'type': 20}})]
    end = time.time() + 240
    snaps = []
    while time.time() < end:
        api.try_call('task.create', [{'type': 6, 'request': {'itemid': i}} for i in snmp_items + [r['itemid'] for r in rules if r['itemid'] in typed]])
        time.sleep(15)
        snaps = sql("select itemid from topo_lld_snapshot where hostid = %s and clock > 0" % int(hostid))
        if len(snaps) >= 3:
            break
    check(len(snaps) >= 3, 'the topology rules of the host have snapshots (%d)' % len(snaps), snaps)

    print('=== 4. a full run, twice: one Device, still associated ===')
    for n in (1, 2):
        r = run()
        now = devices_of_ap()
        check(r.get('ok') and len(now) == 1 and now[0]['deviceid'] == deviceid and now[0]['hostid'] == hostid and now[0]['association_type'] == assoc,
              'run %d: the same Device %s, associated with %s' % (n, deviceid, NAME), [r, now])
        check(device_count() == count, 'run %d: the count of Devices is the one before (%d): the host reports itself, no new Device' % (n, count), device_count())
    own = sql("select count(*) from topo_nodes p where p.type = 'port' and p.device_id = %s" % deviceid)[0][0]
    print('  the Device has %s Port(s) after the host reports' % own)
finally:
    if hostid:
        api.try_call('host.delete', [hostid])
    os.killpg(agent.pid, signal.SIGTERM)
    agent.wait(timeout=30)
print('\n%s' % ('ALL OK' if not failed else '%d FAILED' % failed))
print('restore R1 with --reset (the association and the Ports from the host stay until then)')
sys.exit(1 if failed else 0)
