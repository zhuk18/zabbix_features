#!/usr/bin/env python3
"""Task 178 part 3 (D69; FR-B D-31, D-57; LLD spec §5; FR-C V-14): `ifAlias` on R1, from the walk to the panel.

  1. the walk of the master item of the template "Topology by SNMP" has 1.3.6.1.2.1.31.1.1.1.18 (ifAlias);
  2. SW12 (R1): its captured walk (stands/office/data/SW12-.../zbxlab.snmprec) has an alias on some ports and none on others; the rows of its Ports rule (topologysnapshot.get selectRows, task 177) give
     `alias` (the macro {#IFALIAS} of the native step) equal to the captured text on every port that has one, and no alias on a port that has none;
  3. topologyport.get gives the same `alias` for the Ports of the Device of SW12;
  4. the port panel of SW12 on the real page shows the alias of its ports (the Ports section; FR-C V-14 "Port alias").
Needs ZBX_TOKEN, ZBX_UI_USER, ZBX_UI_PASSWORD, google-chrome, R1 up. Exit code 1 when a check fails."""
import subprocess
import json, os, re, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..', 'lab', 'access_probe'))
import page_shot as P                  # noqa: E402
from zapi import Api                  # noqa: E402

for v in ('ZBX_TOKEN', 'ZBX_UI_USER', 'ZBX_UI_PASSWORD'):
    if not os.environ.get(v):
        print('%s is needed' % v)
        sys.exit(2)
api = Api(os.environ['ZBX_TOKEN'])
HOST = 'SW12-10-CORE-6000-48G'
IFALIAS = '1.3.6.1.2.1.31.1.1.1.18'
failed = 0


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str, ensure_ascii=False)[:500]), flush=True)
    failed += 0 if condition else 1


print('=== 1. the walk of the template ===')
tpl = api.call('template.get', {'output': ['templateid'], 'filter': {'host': 'Topology by SNMP'}})
walks = [i['snmp_oid'] for i in api.call('item.get', {'output': ['snmp_oid'], 'templateids': [tpl[0]['templateid']], 'filter': {'type': 20}})] if tpl else []
walk = next((w for w in walks if w.startswith('walk[') and '1.0.8802.1.1.2' in w), '')
check(IFALIAS in walk.strip('walk[]').split(','), 'the walk of the master item has %s (ifAlias)' % IFALIAS, walk)

print('=== 2. the captured walk of SW12 and the rows of its Ports rule ===')
captured = {}
with open(os.path.join(HERE, '..', 'lab', 'stands', 'office', 'data', HOST, 'zbxlab.snmprec')) as f:
    for line in f:
        oid, tag, value = (line.rstrip('\n').split('|', 2) + ['', ''])[:3]
        if oid.startswith(IFALIAS + '.'):
            captured[int(oid.rsplit('.', 1)[1])] = bytes.fromhex(value).decode('utf-8', 'replace') if tag.endswith('x') else value
with_alias = {i: a for i, a in captured.items() if a.strip() != ''}
check(len(with_alias) > 0 and len(with_alias) < len(captured), 'SW12 has an alias on %d of its %d ports in the capture (and none on the others)' % (len(with_alias), len(captured)))
hostid = api.call('host.get', {'output': ['hostid'], 'filter': {'host': HOST}})[0]['hostid']
stored = subprocess.run(['mysql', '-N', '--raw', '-uzabbix', 'zabbix', '-e', 'select r.row_json from topo_lld_row r join topo_lld_snapshot s on s.itemid = r.itemid '
                         'where s.hostid = %d and r.section = 1 and r.status = 0' % int(hostid)], capture_output=True, text=True, check=True).stdout
rows = [json.loads(line) for line in stored.splitlines()]          # the Port rows of SW12, read by SQL
by_index = {int(r['if_index']): r for r in rows if str(r.get('if_index', '')).isdigit()}
wrong = {i: [a, by_index.get(i, {}).get('alias')] for i, a in with_alias.items() if i in by_index and by_index[i].get('alias') != a}
missing = [i for i in with_alias if i not in by_index]
extra = {i: r.get('alias') for i, r in by_index.items() if i not in with_alias and r.get('alias') not in (None, '')}
check(rows and not wrong and not missing, 'the Ports rows of SW12 give alias ({#IFALIAS}) equal to the capture on the %d ports that have one' % len(with_alias), [wrong, missing])
check(not extra, 'no alias on a port that has none in the capture', extra)
sample = sorted(with_alias.items())[:3]
print('  for example: %s' % ', '.join('ifIndex %d "%s"' % (i, a) for i, a in sample))

print('=== 3. topologyport.get ===')
device = api.call('topologydevice.get', {'hostids': [hostid], 'output': ['deviceid']})
ports = api.call('topologyport.get', {'deviceids': [device[0]['deviceid']], 'output': ['portid', 'name', 'if_index', 'alias']}) if device else []
by_port = {int(p['if_index']): p for p in ports if str(p.get('if_index', '')).isdigit()}
diff = {i: [a, by_port.get(i, {}).get('alias')] for i, a in with_alias.items() if by_port.get(i, {}).get('alias') != a}
check(ports and not diff, 'topologyport.get: the alias of each Port equals the capture', diff)

print('=== 4. the port panel of SW12 on the page ===')
cookie = P.login()
chrome, ws, js = P.open_page(cookie, 'ifalias', 9870)
try:
    js("(async () => { const n = [...view.nodes.values()].find(n => n.type === 'host' && n.label === %s); await view.selectNode(n); })()" % json.dumps(HOST))
    P.until(js, "view.selected_node && view.idle", 'the panel of SW12 is open')
    P.until(js, "view.details.textContent.includes('Ports') || view.details.querySelectorAll('.topology-port-group, .topology-ports').length > 0", 'the ports of the panel are read')
    text = js("view.details.textContent.replace(/\\s+/g, ' ')")
    shown = [a for _, a in sorted(with_alias.items()) if re.sub(r'\s+', ' ', a.strip()) in text]
    check(len(shown) >= min(3, len(with_alias)), 'the panel shows the aliases of the ports (%d of %d found in its text, e.g. "%s")' % (len(shown), len(with_alias), shown[0] if shown else ''),
          [a for a in with_alias.values()][:5])
finally:
    chrome.close()
print('\n%s' % ('ALL OK' if not failed else '%d FAILED' % failed))
sys.exit(1 if failed else 0)
