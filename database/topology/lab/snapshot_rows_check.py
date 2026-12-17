#!/usr/bin/env python3
"""Task 177 part 1 (D62; API spec 0.25 §5.5; model §5.3, §5.4; FR-C V-8): `selectRows` of topologysnapshot.get, on R1, by API token.

  1. for a Neighbors, a Ports and a Device rule of R1 the rows equal the stored `rows_json` of topo_lld_snapshot: the same rows, in the same order, with the same values;
     every snapshot of R1 too (the rows of all 56);
  2. `limitSelects: 5` gives the first 5 rows of each snapshot; a snapshot with no rows gives `[]`; without `selectRows` there is no `rows`;
  3. a row with text from the network (quotes, `<`, a backslash, non-ASCII) comes back unchanged: a trapper topology rule on a host SNAPROWS-CHECK of its own gets the value by zabbix_sender;
  4. an Admin and a User get the permission error of the method (it is Super admin only, API §5.5), also with `selectRows`;
  5. `selectRows` with a value that is not a flag, and `limitSelects` that is not a positive number, are refused.
Needs ZBX_TOKEN, R1 up, bin/zabbix_sender, mysql as the zabbix user. The host, the users and their tokens are removed in a `finally`. Exit code 1 when a check fails."""
import json, os, subprocess, sys, tempfile, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
from zapi import Api   # noqa: E402

api = Api(os.environ['ZBX_TOKEN'])
ROOT = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
SENDER = os.path.join(ROOT, 'bin', 'zabbix_sender')
HOST = 'SNAPROWS-CHECK'
failed = checks = 0


def check(condition, text, detail=None):
    global failed, checks
    checks += 1
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str, ensure_ascii=False)[:500]), flush=True)
    failed += 0 if condition else 1


def stored():
    """itemid -> the stored rows (rows_json, decoded) of every snapshot. --raw: the batch output of mysql escapes a backslash."""
    # task 213: the rows are the current observation rows (topo_lld_row) in LLD's order (if_index, then the text of the row); the snapshot is the header
    out = subprocess.run(['mysql', '-N', '--raw', '-uzabbix', 'zabbix', '-e', 'select s.itemid, coalesce((select min(ps.section) from topology_prototype tp join topology_prototype_section ps on ps.topology_prototypeid = tp.topology_prototypeid'
                          ' where tp.itemid = s.itemid), 0), coalesce(r.if_index, \'\'), coalesce(r.row_json, \'\') from topo_lld_snapshot s'
                          ' left join topo_lld_row r on r.itemid = s.itemid and r.status = 0'], capture_output=True, text=True, check=True).stdout
    found = {}
    for line in out.splitlines():
        itemid, topology_type, if_index, row_json = line.split('\t', 3)
        found.setdefault(itemid, (topology_type, []))
        if row_json:
            found[itemid][1].append((int(if_index), row_json))
    return {i: (t, [json.loads(r[1]) for r in sorted(rs)]) for i, (t, rs) in found.items()}


def send(key, value):
    with tempfile.NamedTemporaryFile('w', suffix='.txt', encoding='utf-8') as f:
        f.write('%s\t%s\t%d\t%s\n' % (HOST, key, int(time.time()), value))
        f.flush()
        for _ in range(40):
            out = subprocess.run([SENDER, '-z', '127.0.0.1', '-p', '10051', '-T', '-i', f.name], capture_output=True, text=True).stdout
            if 'processed: 1' in out:
                return True
            time.sleep(3)
    return False


made = {'hosts': [], 'groups': [], 'users': [], 'usergroups': []}
try:
    print('=== 1. the rows equal the stored rows (R1) ===')
    db = stored()
    snaps = api.call('topologysnapshot.get', {'output': ['itemid', 'hostid', 'rows_total'], 'selectRows': 'extend'})
    by_id = {s['itemid']: s for s in snaps}
    for topology_type, name in (('2', 'Neighbor'), ('1', 'Port'), ('5', 'Device')):
        itemid = next((i for i, (t, rows) in sorted(db.items()) if t == topology_type and len(rows) >= (1 if topology_type == '5' else 2)), None)      # a Device snapshot has one row
        got = by_id.get(itemid, {}).get('rows')
        check(itemid is not None and got == db[itemid][1], '%s rule %s: %d rows, the same order and values as rows_json' % (name, itemid, len(got or [])), [got, db.get(itemid)])
    with_rows = [s for s in snaps if s['itemid'] in db]
    check(len(with_rows) == len(db) and all(s['rows'] == db[s['itemid']][1] for s in with_rows), 'every snapshot of the database (%d): the rows as stored' % len(db),
          [s['itemid'] for s in with_rows if s['rows'] != db[s['itemid']][1]][:5])
    without = [s for s in snaps if s['itemid'] not in db]
    check(all(s['rows'] == [] for s in without), 'a rule without a snapshot (%d): rows []' % len(without), without[:2])

    print('=== 2. limitSelects, an empty snapshot, no selectRows ===')
    five = api.call('topologysnapshot.get', {'output': ['itemid'], 'selectRows': 'extend', 'limitSelects': 5})
    check(all(s['rows'] == db[s['itemid']][1][:5] for s in five if s['itemid'] in db) and any(len(db[s['itemid']][1]) > 5 for s in five if s['itemid'] in db),
          'limitSelects 5: the first 5 rows of each snapshot (and all rows of a smaller one)')
    empty = next((i for i, (t, rows) in db.items() if rows == []), None)
    got = api.call('topologysnapshot.get', {'itemids': [empty], 'output': ['itemid', 'rows_total'], 'selectRows': 'extend'}) if empty else []
    check(empty is not None and got and got[0]['rows'] == [] and got[0]['rows_total'] == '0', 'a snapshot with no rows (%s) gives []' % empty, got)
    plain = api.call('topologysnapshot.get', {'output': ['itemid'], 'limit': 3})
    check(plain and all('rows' not in s for s in plain), 'without selectRows: no rows', plain)
    count = api.call('topologysnapshot.get', {'itemids': [next(iter(db))], 'selectRows': 'count'})
    check(count and count[0]['rows'] == str(len(db[next(iter(db))][1])), 'selectRows "count": the number of rows', count)

    print('=== 3. text from the network comes back unchanged ===')
    group = api.call('hostgroup.create', {'name': 'lab177-rows'})['groupids'][0]
    made['groups'].append(group)
    hostid = api.call('host.create', {'host': HOST, 'groups': [{'groupid': group}]})['hostids'][0]
    made['hosts'].append(hostid)
    ruleid = api.call('discoveryrule.create', {'hostid': hostid, 'name': 'Rows text', 'key_': 'rows.text', 'type': 2})['itemids'][0]
    api.call('topologyprototype.create', [{'itemid': ruleid, 'sections': [{'section': 2}]}])      # a topology rule: a rule with a topology prototype
    subprocess.run([os.path.join(ROOT, 'sbin', 'zabbix_server'), '-c', os.path.join(ROOT, 'conf', 'zabbix_server.conf'), '-R', 'config_cache_reload'], capture_output=True)
    time.sleep(5)
    weird = 'He said "hi" <b>&amp;</b> \\ path; Ünïcødé — 拓扑 \'x\''
    # the row as the native step gives it: LLD macros, which the contract of the server stores as the fields of model §5.3 (rem_sysname, ...)
    row = {'{#LOC_PORT_NUM}': '1', '{#LOC_PORT_ID}': 'eth<1>', '{#LOC_PORT_ID_TYPE}': 'interfaceName', '{#REM_CHASSIS}': 'aa:bb:cc:00:17:77', '{#REM_CHASSIS_TYPE}': 'macAddress',
           '{#REM_SYSNAME}': weird, '{#REM_PORT}': 'port "1"', '{#REM_PORT_TYPE}': 'interfaceName', '{#REM_PORT_DESC}': '<script>alert(1)</script>'}
    check(send('rows.text', json.dumps({'data': [row], 'topology': {'mib': 'found', 'dropped': 0}}, ensure_ascii=False)), 'the value is sent (a trapper Neighbors rule)')
    got = []
    end = time.time() + 90
    while time.time() < end:
        got = api.call('topologysnapshot.get', {'itemids': [ruleid], 'output': ['itemid', 'clock'], 'selectRows': 'extend'})
        if got and got[0]['clock'] != '0':
            break
        time.sleep(3)
    rows = got[0]['rows'] if got else None
    stored_rows = stored().get(ruleid, (None, None))[1]
    check(rows is not None and rows == stored_rows and len(rows) == 1, 'the rows of the rule equal the stored rows', [rows, stored_rows])
    check(rows and rows[0].get('rem_sysname') == weird and rows[0].get('rem_port_desc') == '<script>alert(1)</script>' and rows[0].get('loc_port_id') == 'eth<1>'
          and rows[0].get('rem_port') == 'port "1"', 'quotes, <, &, a backslash and non-ASCII come back unchanged in the JSON', rows)

    print('=== 4. an Admin and a User are refused ===')
    users = {}
    for key, roleid in (('admin', '2'), ('user', '1')):
        ug = api.call('usergroup.create', {'name': 'lab177-ug-' + key, 'hostgroup_rights': [{'id': group, 'permission': 2}]})['usrgrpids'][0]
        made['usergroups'].append(ug)
        uid = api.call('user.create', {'username': 'lab177-' + key, 'passwd': os.urandom(12).hex() + 'Aa1!', 'roleid': roleid, 'usrgrps': [{'usrgrpid': ug}]})['userids'][0]
        made['users'].append(uid)
        tid = api.call('token.create', {'name': 'lab177-token-' + key, 'userid': uid})['tokenids'][0]
        users[key] = api.call('token.generate', [tid])[0]['token']
    for key, token in users.items():
        ok, text = api.try_call('topologysnapshot.get', {'selectRows': 'extend', 'limitSelects': 1}, token=token)
        check(not ok and 'No permissions' in text, 'topologysnapshot.get with selectRows: the %s gets the permission error' % key, text)

    print('=== 5. wrong parameters ===')
    for params, what in (({'selectRows': 'rows'}, 'selectRows "rows"'), ({'selectRows': 'extend', 'limitSelects': 0}, 'limitSelects 0'),
                         ({'selectRows': 'extend', 'limitSelects': 'x'}, 'limitSelects "x"'), ({'selectRows': 'extend', 'limitSelects': -1}, 'limitSelects -1')):
        ok, text = api.try_call('topologysnapshot.get', params)
        check(not ok and 'Invalid parameter' in text, '%s is refused' % what, text)
finally:
    for uid in made['users']:
        for t in api.call('token.get', {'output': ['tokenid'], 'userids': [uid]}):
            api.try_call('token.delete', [t['tokenid']])
    if made['users']:
        api.try_call('user.delete', made['users'])
    if made['usergroups']:
        api.try_call('usergroup.delete', made['usergroups'])
    if made['hosts']:
        api.try_call('host.delete', made['hosts'])
    if made['groups']:
        api.try_call('hostgroup.delete', made['groups'])
print('\n%s' % ('ALL OK (%d checks)' % checks if not failed else '%d of %d check(s) FAILED' % (failed, checks)))
sys.exit(1 if failed else 0)
