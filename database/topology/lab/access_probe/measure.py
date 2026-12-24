import os
"""Task 143 part 5 (D20 item 2, API spec 0.8 §7.1): the read-only SQL of the evidence hosts (access spec §3.2) for a user who can read 150 of the 300 reporters of B1, in two ways."""
import json, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from zapi import *
import setup as S
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
import topology_json as tj      # the SQL conditions on JSON attrs (model §18)

def sql_rows(q, db='zabbix'):
    out = subprocess.run(['mysql', '-N', '-uzabbix', db, '-e', q], capture_output=True, text=True)
    if out.returncode:
        raise RuntimeError(out.stderr[:300])
    return [l.split('\t') for l in out.stdout.splitlines() if l]

def timed(q, runs=3):
    times = []
    count = None
    for _ in range(runs):
        t = time.time()
        rows = sql_rows(q)
        times.append(round(time.time() - t, 3))
        count = rows[0][0] if rows else None
    return times, count

CTE = """
WITH rep AS (
  SELECT DISTINCT p.device_id AS device_id, i.hostid AS hostid FROM topo_link_state o JOIN topo_lld_row w ON w.topo_lld_rowid = o.row_id JOIN items i ON i.itemid = w.itemid JOIN topo_nodes p ON p.id = o.local_port_id WHERE p.device_id IS NOT NULL
  UNION SELECT dev.id, t.host_ref FROM topo_nodes dev JOIN topo_nodes t ON t.id = dev.represented_by_node_id WHERE dev.type = 'device' AND t.type = 'host'
), ev AS (
  SELECT dev.id AS device_id, t.host_ref AS hostid FROM topo_nodes dev JOIN topo_nodes t ON t.id = dev.represented_by_node_id AND t.type = 'host' WHERE dev.type = 'device'
  UNION SELECT o.device_id, i.hostid FROM topo_link_state o JOIN topo_lld_row w ON w.topo_lld_rowid = o.row_id JOIN items i ON i.itemid = w.itemid WHERE o.device_id IS NOT NULL
  UNION SELECT IF(e.type = 'device_link', e.dst_id, dp.device_id), r.hostid FROM topo_edges e JOIN topo_nodes sp ON sp.id = e.src_id LEFT JOIN topo_nodes dp ON dp.id = e.dst_id
        JOIN rep r ON r.device_id = sp.device_id WHERE e.type IN ('physical_link', 'device_link') AND """ + tj.number('e.attrs', '$.last_seen_src') + """ IS NOT NULL
  UNION SELECT sp.device_id, r.hostid FROM topo_edges e JOIN topo_nodes sp ON sp.id = e.src_id LEFT JOIN topo_nodes dp ON dp.id = e.dst_id
        JOIN rep r ON r.device_id = IF(e.type = 'device_link', e.dst_id, dp.device_id) WHERE e.type IN ('physical_link', 'device_link') AND """ + tj.number('e.attrs', '$.last_seen_dst') + """ IS NOT NULL
)
"""

def q_a(ids):
    return CTE + "SELECT COUNT(DISTINCT device_id) FROM ev WHERE hostid IN (%s)" % ','.join(ids)

def q_b(ugsetid):
    return CTE + ("SELECT COUNT(DISTINCT ev.device_id) FROM ev JOIN host_hgset hh ON hh.hostid = ev.hostid JOIN permission p ON p.hgsetid = hh.hgsetid AND p.ugsetid = %s" % ugsetid)

def main():
    api = S.api
    hosts = {h['host']: h['hostid'] for h in api.call('host.get', {'output': ['hostid', 'host'], 'search': {'host': 'BENCH-'}, 'startSearch': True, 'limit': 400})}
    names = sorted(hosts)
    assert len(names) == 300, len(names)
    chosen = names[::2]      # every second reporter: 150
    state = {}
    try:
        gid = api.call('hostgroup.create', {'name': S.PREFIX + 'b1'})['groupids'][0]
        state['gid'] = gid
        api.call('host.massadd', {'hosts': [{'hostid': hosts[n]} for n in chosen], 'groups': [{'groupid': gid}]})
        ug = api.call('usergroup.create', {'name': S.PREFIX + 'ug-v', 'hostgroup_rights': [{'id': gid, 'permission': 2}]})['usrgrpids'][0]
        state['ug'] = ug
        pw = password()
        uid = api.call('user.create', {'username': S.PREFIX + 'v', 'passwd': pw, 'roleid': '2', 'usrgrps': [{'usrgrpid': ug}]})['userids'][0]
        state['uid'] = uid
        tid = api.call('token.create', {'name': S.PREFIX + 'token-v', 'userid': uid})['tokenids'][0]
        state['tid'] = tid
        token = api.call('token.generate', [tid])[0]['token']
        ugsetid = sql_rows("select ugsetid from user_ugset where userid=%s" % uid)[0][0]
        # the number of readable reporters
        ids_sql = sql_rows("SELECT hh.hostid FROM host_hgset hh JOIN permission p ON p.hgsetid = hh.hgsetid WHERE p.ugsetid = %s" % ugsetid)
        ids = [r[0] for r in ids_sql]
        result = {'readable_hosts': len(ids), 'ugsetid_is_set': ugsetid not in ('0', 'NULL')}
        # (a) 1: the visible host ids read once, the way getVisibleHostIds() does it (API::Host()->get as the user)
        t = []
        for _ in range(3):
            s = time.time(); r = api.call('host.get', {'output': ['hostid']}, token=token); t.append(round(time.time() - s, 3))
        result['a_host_get_s'] = t
        result['a_host_get_count'] = len(r)
        api_ids = [h['hostid'] for h in r]
        result['ids_equal'] = sorted(api_ids) == sorted(ids)
        # (a) 2: the evidence read with the id list; (b) the evidence read with the join through ugsetid
        qa, qb = q_a(api_ids), q_b(ugsetid)
        result['a_sql_s'], result['a_visible_devices'] = timed(qa)
        result['b_sql_s'], result['b_visible_devices'] = timed(qb)
        result['all_devices'] = sql_rows("select count(*) from topo_nodes where type='device'")[0][0]
        result['explain_a'] = [r for r in sql_rows("EXPLAIN " + qa)]
        result['explain_b'] = [r for r in sql_rows("EXPLAIN " + qb)]
        return result
    finally:
        errs = []
        for f in (lambda: api.call('token.delete', [state['tid']]), lambda: api.call('user.delete', [state['uid']]), lambda: api.call('usergroup.delete', [state['ug']]),
                  lambda: api.call('host.massremove', {'hostids': [hosts[n] for n in chosen], 'groupids': [state['gid']]}), lambda: api.call('hostgroup.delete', [state['gid']])):
            try:
                f()
            except Exception as e:
                errs.append(str(e)[:100])
        print('cleanup errors:', errs, 'leftovers:', S.leftovers(), file=sys.stderr)

if __name__ == '__main__':
    print(json.dumps(main(), indent=1))
