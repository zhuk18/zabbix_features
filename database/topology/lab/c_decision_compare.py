#!/usr/bin/env python3
"""The operator decisions on a loaded stand (D1 step 3 or R1): the cases that `expected_check.py decisions` runs. A case prepares the state and returns the actions that
c_decision_actions.php makes through CTopologyPrototype, the way the topology page does them. `expected_check.py` sets `c_full_compare.run_c` before it calls a case."""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import c_full_compare as cf

TABLES = ['topo_nodes', 'topo_identity_keys', 'topo_link', 'topo_link_ack', 'topo_link_state', 'topo_run_input', 'topo_decision']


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


# The objects of the cases are named by host, port name and identity key, never taken by the order of ids (server/061, D208): a new Device or link of the stand must not
# change what a case acts on.
SW12, SW13, SW14, SW16 = 'SW12-10-CORE-6000-48G', 'SW13-10-ACC-6000-48G', 'SW14-10-ACC-6000-48G', 'SW16-09-ACC-2530-48G'


def one(rows, what):
    if len(rows) != 1:
        raise RuntimeError('decision cases: %d objects for %s, expected one' % (len(rows), what))
    return rows[0]


def device(key):
    return one(q("SELECT DISTINCT device_id FROM topo_identity_keys WHERE key_=%s AND replaced=0", key), key)[0]


def host_id(name):
    return one(q("SELECT hostid FROM hosts WHERE host=%s", name), name)[0]


def host_device(name):
    return one(q("SELECT d.id FROM topo_nodes d JOIN topo_nodes h ON h.id=d.represented_by_node_id WHERE d.type='device' AND h.type='host' AND h.host_ref=%s", host_id(name)), name)[0]


def port(device_id, name):
    rows = q("SELECT p.id, p.attrs FROM topo_nodes p WHERE p.type='port' AND p.device_id=%s", device_id)
    return one([i for i, attrs in rows if json.loads(attrs).get('name') == name], 'port %s of device %s' % (name, device_id))


def chassis_key(name):
    return one(q("SELECT key_ FROM topo_identity_keys WHERE device_id=%s AND kind='chassis' AND replaced=0", host_device(name)), 'the chassis key of ' + name)[0]


def windows(name):
    return device('chassis:local:server:' + name)


def case_merge():
    keep = windows('ZBX-5CG55240H4')
    return [], [{'op': 'merge', 'keep': keep, 'remove': windows('ZBX-5CD225BY3Y')}, {'op': 'merge', 'keep': keep, 'remove': windows('ZBX-BV1DKC4')}]


def case_dismiss():
    return [], [{'op': 'dismiss', 'a': windows('ZBX-5CD1479M1Q'), 'b': windows('ZBX-9V1DKC4')}]


def case_associate():
    return [], [{'op': 'promote', 'device': device('chassis:mac:18:60:24:b2:bd:06'), 'type': 'host', 'target': host_id('Zabbix server')}]


def case_manual_link():
    return [], [{'op': 'linkports', 'src': port(host_device(SW12), '1/1/1'), 'dst': port(host_device(SW13), '1/1/1')}]


def case_manual_device_link():
    return [], [{'op': 'linkporttodevice', 'port': port(host_device(SW14), '1/1/1'), 'device': device('chassis:mac:7c:a8:ec:7f:b9:00')}]


def contradicting_link(local):
    """A manual link from a port of SW12 that carries a discovered link to a free port of SW16."""
    first = actions_tool([{'op': 'linkports', 'src': port(host_device(SW12), local), 'dst': port(host_device(SW16), '1')}])
    cf.run_c()
    return first


def case_acknowledge():
    """A manual link from a port that carries a discovered link: the discovered neighbor is contradicted (hidden); a run notes it, then the
    operator keeps the manual link (acknowledges the hidden neighbor Device)."""
    first = contradicting_link('1/1/35')      # the link to SW14
    links = cf.api.call('topologylink.get', {'manual': True, 'selectHiddenNeighbors': 'extend', 'output': ['linkid', 'contradiction']})
    acts = []
    for link in links:
        for hidden in link.get('hiddenneighbors') or link.get('hidden_neighbors') or []:
            acts.append({'op': 'keepmanual', 'edge': link['linkid'], 'device': hidden.get('deviceid') or hidden.get('device_id')})
    print('  acknowledge: first', first, 'manual links', json.dumps(links)[:300], 'keep actions', acts, flush=True)
    # "Keep manual" records the key of the first hidden row by `first_seen`, then row id. The same Device is hidden by the row of the link's own port and by the row of the Device itself: the link's own
    # row is made the older one, else the order of the first polls decides (task 264)
    older = ["UPDATE topo_link_state s JOIN topo_link l ON l.topo_linkid = s.linkid SET s.first_seen = s.first_seen - 1 WHERE s.local_port_id IN (l.src_portid, l.dst_portid) AND s.outcome = 'shadowed'"
             " AND l.topo_linkid IN (%s)" % ','.join(str(int(a['edge'])) for a in acts)] if acts else []
    return older, acts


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
    key, d = chassis_key(SW12), host_device(SW12)
    n = _edit_rows(host_id(SW12), key.split('chassis:mac:')[1], 'de:ad:be:ef:00:01')
    cf.run_c()
    print('  accept_chassis: device', d, 'host', SW12, 'was', key, 'snapshots changed', n, flush=True)
    return [], [{'op': 'acceptchassis', 'device': d}]


def case_shared_key():
    """Two reporters claim one chassis (the second host's own chassis rows are changed to the first host's): `reporters_share_key`, the candidate on
    their Devices, the key reported as shared; the operator then merges nothing (no action): the state of an unresolved shared key."""
    a, b = chassis_key(SW12), chassis_key(SW13)
    n = _edit_rows(host_id(SW13), b.split('chassis:mac:')[1], a.split('chassis:mac:')[1])
    print('  shared_key: hosts', SW12, SW13, 'snapshots changed', n, flush=True)
    return [], []


def case_accept_discovery_manual():
    """A manual link from a busy port (contradiction), the operator accepts the discovery instead of keeping the manual link: it is replaced at the next run."""
    contradicting_link('1/1/42')      # the link to SW13, the other holder of the chassis that the two cases before make shared
    links = cf.api.call('topologylink.get', {'manual': True, 'output': ['linkid', 'contradiction']})
    return [], [{'op': 'acceptdiscovery', 'edges': [l['linkid'] for l in links]}]


def case_accept_discovery():
    """Every device link is accepted (all of them: none is picked among them)."""
    rows = q("SELECT topo_linkid FROM topo_link WHERE dst_portid IS NULL")
    return [], [{'op': 'acceptdiscovery', 'edges': [r[0] for r in rows]}] if rows else []


CASES = {'merge': case_merge, 'dismiss': case_dismiss, 'associate': case_associate, 'manual_link': case_manual_link,
         'manual_device_link': case_manual_device_link, 'acknowledge': case_acknowledge, 'accept_chassis': case_accept_chassis, 'accept_discovery': case_accept_discovery, 'shared_key': case_shared_key, 'accept_discovery_manual': case_accept_discovery_manual}
