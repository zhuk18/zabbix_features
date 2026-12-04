#!/usr/bin/env python3
"""Task 175 (level 2; D57; API spec §6.1): the same result as the page, for a Super admin, for each of the seven Device methods.

For each method the topology tables of R1 (topo_nodes, topo_edges, topo_observations, topo_identity_keys, topo_decision) are restored from one dump, the page's action is made through
its endpoint (a web session of ZBX_UI_USER, the CSRF token of the page), and the stored topology is taken by natural keys (topo_equal.fingerprint) with the decision records (kind, keys,
host, proxy; not the time and the user); then the same from the dump with the API call (ZBX_TOKEN). The two results must be equal, and so must the answers (both succeed or both refuse).
  create            topology.devices.create          topologydevice.create
  update            topology.devices.update          topologydevice.update            (a manual Device made first, the same on both sides)
  delete            topology.devices.delete          topologydevice.delete            (a Device without a host)
  merge             topology.devices.merge           topologydevice.merge             (two MikroTik Devices of R1 with the same address)
  dismissduplicate  topology.devices.dismissduplicate topologydevice.dismissduplicate
  revokedismissal   topology.devices.dismissduplicate revoke=1   topologydevice.revokedismissal   (dismissed first, the same on both sides)
  acceptchassis     topology.devices.acceptchassis   topologydevice.acceptchassis     (R1 has no chassis change: both refuse)
The tables are restored at the end. Needs R1, ZBX_TOKEN, ZBX_UI_USER, ZBX_UI_PASSWORD, mysql/mysqldump as the zabbix user. Exit code 1 when a method differs."""
import json, os, re, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
import topo_equal as TE                 # noqa: E402
import writes as W                      # noqa: E402
from zapi import Api, Session           # noqa: E402

for v in ('ZBX_TOKEN', 'ZBX_UI_USER', 'ZBX_UI_PASSWORD'):
    if not os.environ.get(v):
        print('%s is needed' % v)
        sys.exit(2)
api = Api(os.environ['ZBX_TOKEN'])
web = Session(os.environ['ZBX_UI_USER'], os.environ['ZBX_UI_PASSWORD'])
conn = TE._conn()
failed = 0


def sql(statement):
    return [l.split('\t') for l in __import__('subprocess').run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', statement], capture_output=True, text=True).stdout.strip().split('\n') if l]


def normal(fingerprint):
    """What a run can't make equal on two sides: the random key of a manual Device (`manual:<32 hex>`, model §9.7), the time of a dismissal (`at` in duplicate_dismissed) and the user."""
    for section in ('devices', 'ports', 'edges', 'observations'):
        # task 176: the user too (created_by, updated_by, the `by` of a dismissal): the page runs as ZBX_UI_USER and the API as the user of ZBX_TOKEN, which can be two users
        fingerprint[section] = sorted(re.sub(r'"(created_by|updated_by|by)": "[^"]*"', r'"\1": "*"', re.sub(r'"at": \d+', '"at": true', re.sub(r'manual:[0-9a-f]{32}', 'manual:*', str(x))))
                                      for x in fingerprint[section])
    return fingerprint


def state():
    conn.commit() if hasattr(conn, 'commit') else None
    decisions = sorted('|'.join(r) for r in sql('select kind, key_a, key_b, keys_b, coalesce(hostid, 0), coalesce(proxyid, 0) from topo_decision'))
    return {'topology': normal(TE.fingerprint(conn)), 'decisions': decisions}


def page(action, body):
    answer = web.post(action, body)
    return 'error' not in answer and '_not_json' not in answer and '_no_csrf_token' not in answer, answer


def call(method, params):
    return api.try_call(method, params)


def manual(name):
    return api.call('topologydevice.create', [{'sysname': name, 'device_class': '2', 'chassis_id': '02:17:50:00:00:01', 'mgmt_ip': '10.175.0.1'}])['deviceids'][0]


DELETE = sql("select d.id from topo_nodes d where d.type = 'device' and d.represented_by_node_id is null and " +
             "not exists (select 1 from topo_edges e join topo_nodes p on p.id in (e.src_id, e.dst_id) where p.device_id = d.id and " + W.tj.text('e.attrs', '$.discovered_via') + " = 'manual') order by d.id limit 1")[0][0]
# the MikroTik Devices of R1 (task 176: the ids changed with every `--reset`; the check had them fixed): two with the same address (merge), and a third one (not the same device)
mikrotik = sql("select id, coalesce(" + W.tj.text('attrs', '$.mgmt_ip') + ", '') from topo_nodes where type = 'device' and " + W.tj.text('attrs', '$.sysname') + " = 'MikroTik' order by id")
by_ip = {}
for device_id, ip in mikrotik:
    by_ip.setdefault(ip, []).append(device_id)
pair = next((ids for ip, ids in by_ip.items() if ip != '' and len(ids) >= 2), None)
if pair is None or len(mikrotik) < 3:
    print('R1 has no two MikroTik Devices with the same address and a third one: %s' % mikrotik)
    sys.exit(2)
KEEP, REMOVE = pair[0], pair[1]
OTHER = next(device_id for device_id, _ in mikrotik if device_id not in (KEEP, REMOVE))
names = {r[0]: r[1] for r in sql("select id, json_unquote(json_extract(attrs, '$.sysname')) from topo_nodes where id in (%s, %s, %s)" % (KEEP, REMOVE, OTHER))}
print('Devices of the check: delete %s; merge and dismiss %s (%s)' % (DELETE, ', '.join((KEEP, REMOVE, OTHER)), ', '.join(sorted(set(names.values())))))

cases = [
    ('create', None, ('topology.devices.create', lambda p: {'name': 'lab175-eq', 'device_class': 'switch', 'chassis_id': '02:17:50:00:00:09', 'mgmt_ip': '10.175.0.9'}),
     ('topologydevice.create', lambda p: [{'sysname': 'lab175-eq', 'device_class': '2', 'chassis_id': '02:17:50:00:00:09', 'mgmt_ip': '10.175.0.9'}])),
    ('update', lambda: manual('lab175-upd'), ('topology.devices.update', lambda p: {'id': p, 'name': 'lab175-upd2', 'mgmt_ip': '10.175.0.2'}),
     ('topologydevice.update', lambda p: [{'deviceid': p, 'sysname': 'lab175-upd2', 'mgmt_ip': '10.175.0.2'}])),
    ('delete', lambda: DELETE, ('topology.devices.delete', lambda p: {'id': p}), ('topologydevice.delete', lambda p: [p])),
    ('merge', None, ('topology.devices.merge', lambda p: {'keep_id': KEEP, 'remove_id': REMOVE}), ('topologydevice.merge', lambda p: {'deviceid': KEEP, 'removeids': [REMOVE]})),
    ('dismissduplicate', None, ('topology.devices.dismissduplicate', lambda p: {'a': KEEP, 'b': OTHER}), ('topologydevice.dismissduplicate', lambda p: {'deviceids': [KEEP, OTHER]})),
    ('revokedismissal', lambda: api.call('topologydevice.dismissduplicate', {'deviceids': [KEEP, OTHER]}) and None,
     ('topology.devices.dismissduplicate', lambda p: {'a': KEEP, 'b': OTHER, 'revoke': '1'}), ('topologydevice.revokedismissal', lambda p: {'deviceids': [KEEP, OTHER]})),
    ('acceptchassis', None, ('topology.devices.acceptchassis', lambda p: {'id': KEEP}), ('topologydevice.acceptchassis', lambda p: {'deviceid': KEEP})),
]

dump = W.snapshot()
before = state()
results = []
try:
    for label, prepare, (action, page_body), (method, api_params) in cases:
        W.restore(dump)
        p = prepare() if prepare else None
        ok_page, answer_page = page(action, page_body(p))
        after_page = state()
        W.restore(dump)
        p = prepare() if prepare else None
        ok_api, answer_api = call(method, api_params(p))
        after_api = state()
        diff = TE.compare(after_page['topology'], after_api['topology'])
        same = ok_page == ok_api and not diff and after_page['decisions'] == after_api['decisions']
        changed = after_api['topology'] != before['topology'] or after_api['decisions'] != before['decisions']
        failed += not same
        results.append((label, action, method, 'ok' if ok_page else 'refused', 'ok' if ok_api else 'refused', 'changed' if changed else 'unchanged', 'EQUAL' if same else 'DIFFERS'))
        print('%-17s page %-8s API %-8s %-9s %s' % (label, results[-1][3], results[-1][4], results[-1][5], results[-1][6]))
        if not same:
            print('    page: %s\n    API:  %s\n    topology: %s\n    decisions: page %s / API %s' % (str(answer_page)[:200], str(answer_api)[:200], str(diff)[:400],
                                                                                    after_page['decisions'], after_api['decisions']))
        elif not ok_page:
            print('    both refuse: page "%s" / API "%s"' % (str(answer_page)[:120], str(answer_api)[:120]))
finally:
    W.restore(dump)
check_back = state()
print('the tables are back as they were: %s' % ('yes' if not TE.compare(before['topology'], check_back['topology']) and before['decisions'] == check_back['decisions'] else 'NO'))
print('\n%s' % ('ALL EQUAL (7 methods)' if not failed else '%d method(s) DIFFER' % failed))
sys.exit(1 if failed else 0)
