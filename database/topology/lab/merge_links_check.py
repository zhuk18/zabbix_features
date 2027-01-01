#!/usr/bin/env python3
"""Task 264 part H item 8 (model §6.7.5): a merge of two Devices that would put two manual links on one port is refused and changes nothing.

Two manual Devices A and B have a port with the same ifIndex, each with a manual link to a third manual Device C. topologydevice.merge of B into A is refused; with one of the links
deleted the same merge goes through. A port added by hand has no ifIndex (a merge moves it), so the two ports are written to the database as discovered ports are.
Needs ZBX_TOKEN (a Super admin) and `mysql -uzabbix zabbix`. Everything it makes is removed in a `finally`. Exit code 1 when a check fails."""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
from zapi import Api   # noqa: E402
sys.path.insert(0, os.path.join(HERE, '..'))
import topo_ids   # noqa: E402

if not os.environ.get('ZBX_TOKEN'):
    print('ZBX_TOKEN is needed')
    sys.exit(2)
api = Api(os.environ['ZBX_TOKEN'])
PREFIX = 'lab264-merge'
failed = checks = 0


def check(condition, text, detail=None):
    global failed, checks
    checks += 1
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)[:400]))
    failed += 0 if condition else 1


def make_port(device, name, if_index):
    attrs = json.dumps({'name': name, 'if_index': if_index, 'pseudo': False, 'if_type': 'physical'})
    sql = "insert into topo_nodes (type, device_id, attrs, created_at, updated_at) values ('port', %d, '%s', 0, 0)" % (int(device), attrs)
    subprocess.run(['mysql', '-uzabbix', 'zabbix', '-e', topo_ids.with_id(sql)], capture_output=True, text=True, check=True)


def devices():
    return [d for d in api.call('topologydevice.get', {'output': 'extend'}) if str(d.get('sysname', '')).startswith(PREFIX)]


def ports(deviceids):
    return sorted(api.call('topologyport.get', {'output': 'extend', 'deviceids': deviceids}), key=lambda p: int(p['portid']))


def links(portids):
    return sorted(api.call('topologylink.get', {'output': 'extend', 'portids': portids}), key=lambda x: int(x['linkid']))


def cleanup():
    ids = [d['deviceid'] for d in devices()]
    if not ids:
        return
    linkids = [x['linkid'] for x in links([p['portid'] for p in ports(ids)])]
    if linkids:
        api.call('topologylink.delete', linkids)
    api.call('topologydevice.delete', ids)


def main():
    cleanup()
    try:
        made = api.call('topologydevice.create', [
            {'sysname': PREFIX + '-a', 'device_class': '1'},
            {'sysname': PREFIX + '-b', 'device_class': '1'},
            {'sysname': PREFIX + '-c', 'device_class': '1', 'ports': ['eth1', 'eth2']},
        ])['deviceids']
        a, b, c = (str(x) for x in made)
        make_port(a, 'eth1', 1)
        make_port(b, 'eth1', 1)
        of = {d: {p['name']: str(p['portid']) for p in ports([d])} for d in (a, b, c)}
        api.call('topologylink.create', [{'src_portid': of[a]['eth1'], 'dst_portid': of[c]['eth1']}, {'src_portid': of[b]['eth1'], 'dst_portid': of[c]['eth2']}])
        every = [p for d in of.values() for p in d.values()]

        def state():
            return (sorted(devices(), key=lambda d: int(d['deviceid'])), ports([a, b, c]), links(every))

        before = state()
        check(len(before[2]) == 2, 'two manual links', before[2])
        answer = api.try_call('topologydevice.merge', {'deviceid': a, 'removeids': [b]})
        check('Both ports have a manual link' in json.dumps(answer, default=str), 'the merge is refused', answer)
        after = state()
        check(after == before, 'Devices, ports and links are as before', (before, after))

        api.call('topologylink.delete', [x['linkid'] for x in before[2] if of[b]['eth1'] in (str(x['src_portid']), str(x['dst_portid']))])
        api.call('topologydevice.merge', {'deviceid': a, 'removeids': [b]})
        check(sorted(str(d['deviceid']) for d in devices()) == sorted([a, c]), 'with one link deleted the same merge goes through', devices())
    finally:
        cleanup()
    print('%d checks, %d failed' % (checks, failed))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
