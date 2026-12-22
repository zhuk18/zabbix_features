#!/usr/bin/env python3
# D109 (task 215): a frozen tool of the PHP-run era. It compares the PHP run with the C run after operator decisions; ended at the freeze point (215 part 1). It stays as the record of how it was checked; it is not run any more and it is not changed (README rule 8).
"""server/011 part 4 (operator decisions through C): the same seeded state, a PHP run and a C run, compared.

Usage: ZBX_TOKEN=... python3 c_decision_compare.py CASE OUTDIR
The stand that is loaded now is used (D1 step 3 or R1). For a CASE:
  1. wipe topo_*, run PHP once (the baseline state),
  2. the operator actions of the case through CTopologyPrototype (c_decision_actions.php), the way the topology page does them,
  3. copy the topo_* tables, run PHP again (A), restore the copy, run C (B), compare A and B (all tables, summary counters),
  4. run C once more: the state must not change (P1).
CASE is one of: merge, dismiss, associate, manual_link, manual_device_link, acknowledge, accept_discovery, accept_chassis, shared_key, all
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import c_full_compare as cf
import topology_json as tj  # the SQL conditions on JSON attrs (model §18)

TABLES = ['topo_nodes', 'topo_identity_keys', 'topo_edges', 'topo_observations', 'topo_run_input', 'topo_decision']


def q(sql, *params):
    cur = cf.conn.cursor()
    cur.execute(sql, params)
    rows = cur.fetchall()
    cur.close()
    return rows


def ex(sql):
    cur = cf.conn.cursor()
    cur.execute(sql)
    cf.conn.commit()
    cur.close()


def backup():
    for t in TABLES:
        ex(f'DROP TABLE IF EXISTS bk_{t}')
        ex(f'CREATE TABLE bk_{t} LIKE {t}')
        ex(f'INSERT INTO bk_{t} SELECT * FROM {t}')


def restore():
    ex('SET FOREIGN_KEY_CHECKS=0')
    for t in TABLES:
        ex(f'DELETE FROM {t}')
    for t in TABLES:
        ex(f'INSERT INTO {t} SELECT * FROM bk_{t}')
    ex('SET FOREIGN_KEY_CHECKS=1')


def drop_backup():
    for t in TABLES:
        ex(f'DROP TABLE IF EXISTS bk_{t}')


def actions_tool(actions):
    path = os.path.join(cf.OUT, 'actions.json')
    json.dump(actions, open(path, 'w'))
    dsn = f"mysql:unix_socket={cf.settings['db_socket']};dbname=zabbix"
    p = subprocess.run(['php', os.path.join(HERE, 'c_decision_actions.php'), dsn, cf.settings.get('db_user', 'zabbix'), path],
                       capture_output=True, text=True, timeout=600)
    out = [json.loads(l) for l in p.stdout.splitlines() if l.startswith('{')]
    if p.returncode != 0:
        raise RuntimeError(f'actions tool failed: {p.stderr[-800:]}{p.stdout[-400:]}')
    return out


def devices_plain(limit=12):
    """Devices that no host represents, that have a port with no edge, in id order."""
    return [r[0] for r in q("SELECT d.id FROM topo_nodes d WHERE d.type='device' AND d.represented_by_node_id IS NULL ORDER BY d.id LIMIT %d" % limit)]


def free_ports(device_id, n=2):
    return [r[0] for r in q(("SELECT p.id FROM topo_nodes p WHERE p.type='port' AND p.device_id=%s AND NOT COALESCE(" + tj.is_true('p.attrs', '$.pseudo') + ", 0)"
                             " AND NOT EXISTS (SELECT 1 FROM topo_edges e WHERE e.src_id=p.id OR e.dst_id=p.id) ORDER BY p.id LIMIT %d") % (device_id, n))]


def case_merge():
    d = devices_plain(6)
    return [], [{'op': 'merge', 'keep': d[0], 'remove': d[1]}, {'op': 'merge', 'keep': d[0], 'remove': d[2]}]


def case_dismiss():
    d = devices_plain(6)
    return [], [{'op': 'dismiss', 'a': d[3], 'b': d[4]}]


def case_associate():
    hosts = [r[0] for r in q("SELECT h.hostid FROM hosts h WHERE h.status IN (0,1) AND h.flags=0 AND NOT EXISTS (SELECT 1 FROM topo_nodes n WHERE n.type='host' AND n.host_ref=h.hostid) ORDER BY h.hostid LIMIT 3")]
    d = devices_plain(8)
    return [], [{'op': 'promote', 'device': d[5], 'type': 'host', 'target': hosts[0]}] if hosts else []


def free_port_pairs():
    """Free (no edge) physical ports, one per device, in id order: [(device_id, port_id)]."""
    rows = q("SELECT p.device_id, MIN(p.id) FROM topo_nodes p WHERE p.type='port' AND NOT COALESCE(" + tj.is_true('p.attrs', '$.pseudo') + ", 0)"
             " AND NOT EXISTS (SELECT 1 FROM topo_edges e WHERE e.src_id=p.id OR e.dst_id=p.id) GROUP BY p.device_id ORDER BY p.device_id")
    return [(r[0], r[1]) for r in rows]


def case_manual_link():
    f = free_port_pairs()
    return [], [{'op': 'linkports', 'src': f[0][1], 'dst': f[1][1]}]


def case_manual_device_link():
    f = free_port_pairs()
    return [], [{'op': 'linkporttodevice', 'port': f[2][1], 'device': f[3][0]}]


def case_acknowledge():
    """A manual link from a port that carries a discovered link: the discovered neighbor is contradicted (hidden); a run notes it, then the
    operator keeps the manual link (acknowledges the hidden neighbor Device)."""
    rows = q("SELECT e.id, e.src_id, e.dst_id FROM topo_edges e JOIN topo_nodes s ON s.id=e.src_id JOIN topo_nodes sd ON sd.id=s.device_id"
             " WHERE e.type='physical_link' AND sd.represented_by_node_id IS NOT NULL ORDER BY e.id LIMIT 4")
    f = free_port_pairs()
    first = actions_tool([{'op': 'linkports', 'src': rows[0][1], 'dst': f[4][1]}])
    cf.run_php()
    links = cf.api.call('topologylink.get', {'manual': True, 'selectHiddenNeighbors': 'extend', 'output': ['linkid', 'contradiction']})
    acts = []
    for link in links:
        for hidden in link.get('hiddenneighbors') or link.get('hidden_neighbors') or []:
            acts.append({'op': 'keepmanual', 'edge': link['linkid'], 'device': hidden.get('deviceid') or hidden.get('device_id')})
    print('  acknowledge: first', first, 'manual links', json.dumps(links)[:300], 'keep actions', acts, flush=True)
    return [], acts


def _edit_rows(host, old, new):
    """Task 213: the stored rows of a host are the rows of topo_lld_row (the snapshot has only the header): the text `old` becomes `new` in the rows that have it, and the header hash is the
    hash of the rows as LLD computes it (the sha256 of the JSON array of the current rows in LLD's order)."""
    import hashlib
    n = 0
    for (itemid,) in q('SELECT s.itemid FROM topo_lld_snapshot s WHERE s.hostid=%s', host):
        rows = q('SELECT topo_lld_rowid, row_json, if_index FROM topo_lld_row WHERE itemid=%s AND status=0', itemid)
        if not any(old in r[1] for r in rows):
            continue
        for rowid, text, _ in rows:
            if old in text:
                ex("UPDATE topo_lld_row SET row_json='%s' WHERE topo_lld_rowid=%s" % (text.replace(old, new).replace("'", "''"), rowid))
        rows = q('SELECT row_json, if_index FROM topo_lld_row WHERE itemid=%s AND status=0', itemid)
        rows.sort(key=lambda r: (int(r[1]), r[0]))
        text = '[' + ','.join(r[0] for r in rows) + ']'
        ex("UPDATE topo_lld_snapshot SET rows_hash='%s' WHERE itemid=%s" % (hashlib.sha256(text.encode()).hexdigest(), itemid))
        n += 1
    return n


def case_accept_chassis():
    """RMA: the host reports a new chassis (its own LLDP/CDP/loc_chassis rows are changed in the stored snapshot, as the hardware swap would), the Device
    keeps the old one; a run notes the change, the operator accepts it."""
    import hashlib
    row = q("SELECT k.device_id, k.`key`, h.host_ref FROM topo_identity_keys k JOIN topo_nodes d ON d.id=k.device_id JOIN topo_nodes h ON h.id=d.represented_by_node_id"
            " WHERE k.kind='chassis' AND k.replaced=0 AND h.type='host' ORDER BY k.device_id LIMIT 1")[0]
    mac = row[1].split('chassis:mac:')[1]
    new_mac = 'de:ad:be:ef:00:01'
    n = 0
    n = _edit_rows(row[2], mac, new_mac)
    cf.run_php()
    print('  accept_chassis: device', row[0], 'host', row[2], 'was', row[1], 'snapshots changed', n, flush=True)
    return [], [{'op': 'acceptchassis', 'device': row[0]}]


def _edit_snapshots(host, old, new):
    n = _edit_rows(host, old, new)
    return n


def case_shared_key():
    """Two reporters claim one chassis (the second host's own chassis rows are changed to the first host's): `reporters_share_key`, the candidate on
    their Devices, the key reported as shared; the operator then merges nothing (no action): the state of an unresolved shared key."""
    rows = q("SELECT k.`key`, h.host_ref FROM topo_identity_keys k JOIN topo_nodes d ON d.id=k.device_id JOIN topo_nodes h ON h.id=d.represented_by_node_id"
             " WHERE k.kind='chassis' AND k.replaced=0 AND h.type='host' ORDER BY k.device_id LIMIT 2")
    a, b = rows[0], rows[1]
    n = _edit_snapshots(b[1], b[0].split('chassis:mac:')[1], a[0].split('chassis:mac:')[1])
    print('  shared_key: hosts', a[1], b[1], 'snapshots changed', n, flush=True)
    return [], []


def case_accept_discovery_manual():
    """A manual link from a busy port (contradiction), the operator accepts the discovery instead of keeping the manual link: it is replaced at the next run."""
    rows = q("SELECT e.id, e.src_id FROM topo_edges e JOIN topo_nodes s ON s.id=e.src_id JOIN topo_nodes sd ON sd.id=s.device_id"
             " WHERE e.type='physical_link' AND sd.represented_by_node_id IS NOT NULL ORDER BY e.id LIMIT 4")
    f = free_port_pairs()
    first = actions_tool([{'op': 'linkports', 'src': rows[0][1], 'dst': f[4][1]}])
    cf.run_php()
    links = cf.api.call('topologylink.get', {'manual': True, 'output': ['linkid', 'contradiction']})
    return [], [{'op': 'acceptdiscovery', 'edges': [l['linkid'] for l in links]}]


def case_accept_discovery():
    rows = q("SELECT e.id FROM topo_edges e WHERE e.type='device_link' ORDER BY e.id LIMIT 3")
    return [], [{'op': 'acceptdiscovery', 'edges': [r[0] for r in rows]}] if rows else []


CASES = {'merge': case_merge, 'dismiss': case_dismiss, 'associate': case_associate, 'manual_link': case_manual_link,
         'manual_device_link': case_manual_device_link, 'acknowledge': case_acknowledge, 'accept_chassis': case_accept_chassis, 'accept_discovery': case_accept_discovery, 'shared_key': case_shared_key, 'accept_discovery_manual': case_accept_discovery_manual}


def main():
    case, out = sys.argv[1], sys.argv[2]
    cf.OUT = out
    os.makedirs(out, exist_ok=True)
    names = list(CASES) if case == 'all' else [case]
    report = {}
    queue = list(names)
    tries = 0
    while queue:
        name = queue.pop(0)
        start_sig = cf.snap_sig()
        cf.wipe()
        ex('DELETE FROM topo_decision')
        cf.run_php()
        pre_sql, actions = CASES[name]()
        for sql in pre_sql:
            ex(sql)
        results = actions_tool(actions)
        backup()
        php_summary = cf.run_php()
        php = cf.fingerprint()
        cf.run_php()
        p1_php = cf.diff(php, cf.fingerprint(), 'p1php')
        restore()
        sig0 = cf.snap_sig()
        state = cf.run_c()
        c_data = cf.fingerprint()
        differences = []
        for table in ('nodes', 'keys', 'edges', 'observations', 'run_input'):
            differences.extend(cf.diff(php[table], c_data[table], table))
        for e in cf.diff(cf.strip_summary(php_summary.get('summary')), cf.strip_summary(state.get('summary')), 'summary'):
            differences.append(e)
        if cf.snap_sig() != start_sig and tries < 3:
            tries += 1
            print(f'  ({name}: a snapshot changed during the case, the live stand: again)', flush=True)
            queue.insert(0, name)
            continue
        state2 = cf.run_c()
        again = cf.fingerprint()
        p1 = cf.diff(c_data, again, 'p1')
        if p1 and cf.snap_sig() != sig0:
            p1 = [dict(e, note='a snapshot was refreshed by the live stand between the runs') for e in p1]
            print('  (a snapshot changed between the C runs: the P1 differences are the new clock)', flush=True)
        decisions = [list(map(str, r)) for r in q('SELECT kind,key_a,key_b,hostid,proxyid FROM topo_decision ORDER BY decisionid')]
        report[name] = {'actions': actions, 'results': results, 'decisions': decisions, 'rows': {k: len(v) for k, v in php.items()},
                        'differences': len(differences), 'p1_changes': len(p1), 'p1_changes_php': len(p1_php)}
        json.dump({'diff': differences, 'p1': p1, 'p1_php': p1_php}, open(os.path.join(out, f'{name}-diff.json'), 'w'), indent=2, default=str)
        print(f"{name}: actions {[(r['op'], r['ok']) for r in results]} decisions {len(decisions)} differences {len(differences)} p1 C {len(p1)} PHP {len(p1_php)}", flush=True)
        for e in differences[:12]:
            print('  ', json.dumps(e, default=str)[:400])
    drop_backup()
    json.dump(report, open(os.path.join(out, 'decision-report.json'), 'w'), indent=2, default=str)


if __name__ == '__main__':
    main()
