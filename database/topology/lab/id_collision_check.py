#!/usr/bin/env python3
"""Task 241 item 4 (D165 item 4): the server and the frontend take the ids of topo_nodes from the same place.

A run creates a Device (the far end of an LLDP row of an own host), a manual Device with 200 ports is made through the API, and a run creates a second Device. Before D165 item 4 the frontend took ids
by AUTO_INCREMENT without updating the table "ids", so the second run could get an id that was in use. The second run must end done and both Devices must exist.

The host IDCOLL-CHECK-<pid> and its host group are removed at the end, and so are the three Devices (the far ends and the manual one); the rest of the stored topology is not touched.
Needs ZBX_TOKEN, bin/zabbix_sender and the server with a topology processor. Exit code 1 when a check fails."""
import json, os, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import topo_prototype   # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, '..', '..', '..')
URL = os.environ.get('ZBX_URL', 'http://localhost/zabbix/ui/api_jsonrpc.php')
NAME = 'IDCOLL-CHECK-%d' % os.getpid()
FAR = ['%s-A' % NAME, '%s-B' % NAME]
MANUAL = '%s-MANUAL' % NAME
PORTS = 200
failed = 0

if not os.environ.get('ZBX_TOKEN'):
    print('ZBX_TOKEN is needed')
    sys.exit(2)


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail)))
    failed += 0 if condition else 1


def api(method, params):
    request = urllib.request.Request(URL, json.dumps({'jsonrpc': '2.0', 'method': method, 'params': params, 'id': 1}).encode(),
                                     {'Content-Type': 'application/json-rpc', 'Authorization': 'Bearer ' + os.environ['ZBX_TOKEN']})
    answer = json.load(urllib.request.urlopen(request))
    if 'error' in answer:
        raise RuntimeError('%s: %s' % (method, answer['error']))
    return answer['result']


def sql(query):
    out = subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', query], capture_output=True, text=True, check=True).stdout
    return [line.split('\t') for line in out.splitlines()]


def devices(name):
    return [int(row[0]) for row in sql("SELECT id FROM topo_nodes WHERE type='device' AND json_value(attrs,'$.sysname')='%s'" % name)]


def send(key, value):
    with tempfile.NamedTemporaryFile('w', suffix='.txt') as f:
        f.write('%s\t%s\t%d\t%s\n' % (NAME, key, int(time.time()), value))
        f.flush()
        for _ in range(40):
            out = subprocess.run([os.path.join(ROOT, 'bin', 'zabbix_sender'), '-z', '127.0.0.1', '-p', '10051', '-T', '-i', f.name], capture_output=True, text=True).stdout
            if 'processed: 1' in out:
                return True
            time.sleep(3)
    return False


def ports():
    """The two local Ports of the own host: a neighbor row needs one."""
    return json.dumps({'data': [{'{#IFINDEX}': str(i), '{#IFNAME}': 'p%d' % i, '{#LOC_CHASSIS}': chassis(0xff)} for i in (1, 2)],
                       'topology': {'sources': [{'source': 'ports', 'mib': 'found', 'dropped': 0}]}}, separators=(',', ':'))


def chassis(last):
    return '02:5e:%02x:%02x:00:%02x' % (os.getpid() % 256, os.getpid() // 256 % 256, last)


def rows(count):
    """count LLDP rows: port i sees the Device FAR[i]."""
    return json.dumps({'data': [{'{#LOC_PORT_NUM}': str(i + 1), '{#SOURCE}': 'lldp', '{#REM_CHASSIS}': chassis(i + 1), '{#REM_SYSNAME}': FAR[i], '{#REM_PORT}': 'p1',
                                 '{#LOC_CHASSIS}': chassis(0xff)} for i in range(count)],
                       'topology': {'sources': [{'source': 'lldp', 'mib': 'found', 'dropped': 0}]}}, separators=(',', ':'))


def run_until(name):
    """Requests runs until the Device of the name exists: the value can still be in the queue of the server when the first run starts."""
    for _ in range(4):
        api('topologyrun.request', [])
        request = sql('SELECT requested_at FROM topo_run')[0][0]
        for _ in range(90):
            time.sleep(1)
            status, requested = sql('SELECT status,requested_at FROM topo_run')[0]
            if status != 'running' and requested != request or status != 'running' and requested in ('0', 'NULL'):
                break
        if devices(name):
            break
    return sql("SELECT status,ifnull(error,'') FROM topo_run")[0]


group_id = host_id = None
try:
    group_id = api('hostgroup.create', {'name': NAME})['groupids'][0]
    host_id = api('host.create', {'host': NAME, 'groups': [{'groupid': group_id}]})['hostids'][0]
    for key, name, section in (('idcoll.ports', 'Ports', 1), ('idcoll.neighbors', 'Neighbors', 2)):
        itemid = api('discoveryrule.create', {'hostid': host_id, 'name': name, 'key_': key, 'type': 2})['itemids'][0]
        topo_prototype.set_topology(api, itemid)
    subprocess.run([os.path.join(ROOT, 'sbin', 'zabbix_server'), '-c', os.path.join(ROOT, 'conf', 'zabbix_server.conf'), '-R', 'config_cache_reload'], capture_output=True)
    time.sleep(5)

    check(send('idcoll.ports', ports()), 'the ports are sent')
    check(send('idcoll.neighbors', rows(1)), 'the first LLD value is sent')
    status, error = run_until(FAR[0])
    first = devices(FAR[0])
    check(status == 'done' and len(first) == 1, 'the first run is done and made the Device %s' % FAR[0], [status, error, first])

    deviceid = api('topologydevice.create', [{'sysname': MANUAL, 'device_class': '1', 'ports': [{'name': 'p%d' % i} for i in range(PORTS)]}])['deviceids'][0]
    count = int(sql('SELECT count(*) FROM topo_nodes WHERE id=%s OR device_id=%s' % (deviceid, deviceid))[0][0])
    check(count == PORTS + 1, 'the manual Device and its %d ports are stored' % PORTS, count)
    nextid, last = sql("SELECT (SELECT nextid FROM ids WHERE table_name='topo_nodes' AND field_name='id'),(SELECT max(id) FROM topo_nodes)")[0]
    check(int(nextid) >= int(last), 'the table "ids" has the ids of the frontend (nextid %s, max(id) %s)' % (nextid, last))

    check(send('idcoll.neighbors', rows(2)), 'the second LLD value is sent')
    status, error = run_until(FAR[1])
    second = devices(FAR[1])
    check(status == 'done' and len(second) == 1, 'the second run is done and made the Device %s' % FAR[1], [status, error, second])
    check(devices(FAR[0]) == first, 'the Device of the first run is the same', [devices(FAR[0]), first])
finally:
    if host_id:
        api('host.delete', [host_id])
    if group_id:
        api('hostgroup.delete', [group_id])
    # the reporter Device of the own host stays after the host: it goes by its name, as the far ends and the manual Device
    mine = [row[0] for row in sql("SELECT id FROM topo_nodes WHERE type='device' AND (json_value(attrs,'$.sysname') LIKE '%s%%' OR json_value(attrs,'$.chassis_id')='%s')" % (NAME, chassis(0xff)))]
    if mine:
        sql('DELETE FROM topo_nodes WHERE id IN (%s)' % ','.join(mine))

print('id collision check: %s' % ('%d FAILED' % failed if failed else 'all checks passed'))
sys.exit(1 if failed else 0)
