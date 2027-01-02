"""Read-only access to topo_* state, by natural keys (topology-4-lab-simulator.md "Assertions").

The only writes in this module are the ones the spec names: `reset_topo()` (topology-4-lab-simulator.md "Reset") and `set_runs_stopped()` (8.2 "No other run in a scenario run").
Manual links are created by php/manual_link.php through the UI code path, not here.
Everything refuses to run unless the connected database is the configured one and that is `zabbix`.
"""
import os
import json

import mysql.connector

from .model import LabError

# the SQL conditions on JSON attrs that give one result on MariaDB and MySQL 8.4 (model §18, 2.111): database/topology/topology_json.py
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.abspath(_os.path.join(_os.path.dirname(__file__), '..', '..')))
import topology_json as tj  # noqa: E402

REQUIRED_DATABASE = 'zabbix'


class DatabaseGuard(LabError):
    pass


def connect(settings):
    name = os.environ.get('LAB_DATABASE') or settings.get('database')      # server/064: a scratch database for a measurement
    if name != REQUIRED_DATABASE and not str(name).startswith('topo_t_'):
        raise DatabaseGuard('refusing to start: database is %r, only %r is allowed' % (name, REQUIRED_DATABASE))
    where = {'unix_socket': settings['db_socket']} if settings.get('db_socket') else {'host': settings.get('db_host', 'localhost')}
    conn = mysql.connector.connect(user=settings.get('db_user', 'zabbix'), password=settings.get('db_password', ''),
                                   database=name, autocommit=True, **where)
    cur = conn.cursor()
    cur.execute('SELECT DATABASE()')
    actual = cur.fetchone()[0]
    if actual != name:
        conn.close()
        raise DatabaseGuard('refusing to start: connected to %r, only %r is allowed' % (actual, REQUIRED_DATABASE))
    return conn


def rows(conn, sql, args=()):
    cur = conn.cursor(dictionary=True)
    cur.execute(sql, args)
    return cur.fetchall()


def snapshots(conn):
    """The topology rules that have a snapshot, with their current rows in the order LLD stores them in (if_index, then the text of the row): [{'itemid', 'hostid', 'host', 'key_',
    'sections' (the types of all rows of the rule), 'rows'}]. Read only."""
    out = {}
    for r in rows(conn, 'SELECT s.itemid, i.hostid, h.host, i.key_ FROM topo_lld_snapshot s JOIN items i ON i.itemid = s.itemid JOIN hosts h ON h.hostid = i.hostid'):
        out[r['itemid']] = dict(r, sections=set(), stored=[])
    for r in rows(conn, 'SELECT itemid, section, status, if_index, row_json FROM topo_lld_row'):
        rule = out.get(r['itemid'])
        if rule is None:
            continue
        rule['sections'].add(int(r['section']))
        if int(r['status']) == 0:
            rule['stored'].append((int(r['if_index']), r['row_json'].encode(), r['row_json']))
    for rule in out.values():
        rule['rows'] = [_j(text) for _, _, text in sorted(rule.pop('stored'))]
        rule['sections'] = sorted(rule['sections'])
    return list(out.values())


# API §4.3: far_port_reason by its number
FAR_PORT_REASONS = ('', 'port_unmatched', 'port_shared_id', 'lag_ambiguous', 'lldp_cdp_ports_differ', 'manual', 'fdb_mac_only', 'port_not_advertised', 'several_far_ports')
LINK_COLUMNS = ('topo_linkid,src_portid,dst_deviceid,dst_portid,discovered_via,last_seen,faded,far_port_reason,far_port,far_port_descr,far_port_type,lldp_port,cdp_port,'
                'accepted_at,accepted_by,created_at,created_by')


def link_rows(cur):
    """The links of topo_link and topo_link_ack as (id, type, src, dst, attrs), ordered by id: the form that the lab's comparisons and scenarios read since before D240. `type` is
    'physical_link' when the far Port is known (dst: the Port) and 'device_link' when it is not (dst: the Device)."""
    cur.execute('SELECT a.topo_linkid,a.topo_deviceid,a.remote_key,a.clock,u.username FROM topo_link_ack a LEFT JOIN users u ON u.userid=a.userid'
                ' ORDER BY a.topo_linkid,a.clock,a.topo_deviceid')
    acks = {}
    for link, device, key, clock, user in cur.fetchall():
        acks.setdefault(link, []).append({'device_id': device, 'remote_key': key, 'at': clock, 'by': '' if user is None else str(user)})
    cur.execute('SELECT %s FROM topo_link ORDER BY topo_linkid' % LINK_COLUMNS)
    out = []
    for i, src, ddev, dport, via, seen, faded, reason, far, descr, ftype, lldp, cdp, acc_at, acc_by, cr_at, cr_by in cur.fetchall():
        manual = via == 'manual'
        a = {'discovered_via': via}
        hint = {k: v for k, v in (('rem_port', far), ('rem_port_desc', descr), ('rem_port_type', ftype), ('lldp', lldp), ('cdp', cdp)) if v}
        if dport is None:
            a['far_port_reason'] = FAR_PORT_REASONS[reason]
            if hint:
                a['far_port_hint'] = hint
        elif hint:
            a['ports_differ'] = hint
        if not manual or seen:
            a['last_seen'] = seen
        if faded:
            a['faded'] = True
        if manual and cr_at:
            a['created_at'] = cr_at
            if cr_by is not None:
                a['created_by'] = str(cr_by)
        if acc_at:
            a['accepted_at'] = acc_at
            a['accepted_by'] = '' if acc_by is None else str(acc_by)
        if i in acks:
            a['shadow_ack'] = acks[i]
        out.append((i, 'device_link' if dport is None else 'physical_link', src, ddev if dport is None else dport, a))
    return out


def _j(text):
    return json.loads(text) if text else {}


def id_names(conn):
    """Natural names of the ids a report can hold (lab spec 8.4, compare-reports): an item id of a rule with a snapshot as `<host>:<item key>`, a node
    id as the natural key of the node (a Device: sysname/chassis id; a Port: Device:port name; a Host/Proxy: host:<name> / proxy:<name>)."""
    items = {str(r['itemid']): '%s:%s' % (r['host'], r['key_']) for r in rows(conn,
             'SELECT i.itemid, h.host, i.key_ FROM items i JOIN hosts h ON h.hostid = i.hostid WHERE i.itemid IN (SELECT itemid FROM topo_lld_snapshot)')}
    nodes = {r['id']: r for r in rows(conn, 'SELECT id, type, device_id, host_ref, proxy_ref, attrs FROM topo_nodes')}
    hosts = {r['hostid']: r['host'] for r in rows(conn, 'SELECT hostid, host FROM hosts WHERE hostid IN (SELECT host_ref FROM topo_nodes WHERE host_ref IS NOT NULL)')}

    def dev(n):
        a = _j(n['attrs'])
        return '%s/%s' % (a.get('sysname') or '', a.get('chassis_id') or '')

    names = {}
    for i, n in nodes.items():
        if n['type'] == 'device':
            names[str(i)] = dev(n)
        elif n['type'] == 'port' and n['device_id'] in nodes:
            names[str(i)] = '%s:%s' % (dev(nodes[n['device_id']]), _j(n['attrs']).get('name'))
        elif n['type'] == 'host':
            names[str(i)] = 'host:%s' % hosts.get(n['host_ref'], n['host_ref'])
        elif n['type'] == 'proxy':
            names[str(i)] = 'proxy:%s' % n['proxy_ref']
    return {'items': items, 'nodes': names}


def current_rule_keys(conn):
    """The topology rules of the current provisioning: {(host, kind): [item key, ...]} sorted by item id; kind is the master item (`core`, `fdb`) of
    `topology.walk.<kind>`. Read only; used to name the item ids of an old report (compare-reports)."""
    out = {}
    for r in rows(conn, "SELECT h.host, m.key_ AS master, i.itemid, i.key_ FROM items i JOIN items m ON m.itemid = i.master_itemid "
                        "JOIN hosts h ON h.hostid = i.hostid WHERE m.key_ LIKE 'topology.walk.%' ORDER BY h.host, i.itemid"):
        out.setdefault((r['host'], r['master'].split('.')[-1]), []).append(r['key_'])
    return out


def natural_state(conn):
    """Devices, ports, links, represented_by and observations by natural keys (no ids)."""
    nodes = {r['id']: r for r in rows(conn, 'SELECT * FROM topo_nodes')}
    for n in nodes.values():
        n['a'] = _j(n['attrs'])

    def dev_name(node):
        a = node['a']
        return a.get('sysname') or a.get('chassis_id') or a.get('mac') or ('device#%s' % node['id'])

    def port_label(pid):
        p = nodes[pid]
        return '%s:%s' % (dev_name(nodes[p['device_id']]), p['a'].get('name'))

    def end_label(nid):
        n = nodes[nid]
        return port_label(nid) if n['type'] == 'port' else dev_name(n)

    devices = sorted(dev_name(n) for n in nodes.values() if n['type'] == 'device')
    ports = {}
    for n in nodes.values():
        if n['type'] == 'port':
            ports.setdefault(dev_name(nodes[n['device_id']]), []).append(
                n['a'].get('name') + ('*' if n['a'].get('pseudo') else ''))
    ports = {k: sorted(v) for k, v in sorted(ports.items())}

    hostnames = {r['hostid']: r['host'] for r in rows(conn, 'SELECT hostid, host FROM hosts')}
    represented = {}
    represented_by_id = {}
    for n in nodes.values():
        if n['type'] == 'device' and n['represented_by_node_id']:
            t = nodes[n['represented_by_node_id']]
            represented[dev_name(n)] = hostnames.get(t['host_ref'], 'host#%s' % t['host_ref']) if t['host_ref'] \
                else 'proxy#%s' % t['proxy_ref']
            represented_by_id[n['id']] = represented[dev_name(n)]
    represented = dict(sorted(represented.items()))

    def end_parts(nid):
        # (label, Device node id, port name or None): the structured end that an assertion key is matched against (lab spec 8.3)
        n = nodes[nid]
        if n['type'] == 'port':
            return end_label(nid), n['device_id'], n['a'].get('name')
        return end_label(nid), nid, None

    links = []
    for i, t, s, t2, a in link_rows(conn.cursor()):
        e = {'id': i, 'type': t, 'src_id': s, 'dst_id': t2}
        parts = [end_parts(e['src_id']), end_parts(e['dst_id'])]
        if e['type'] == 'physical_link':
            parts.sort(key=lambda x: x[0])
        ends = [x[0] for x in parts]
        # task 120: both ends are ports that are up with known, different speeds (model 2.100 §12.3 "Speed mismatch"; the page marks it, CTopologySpeed::mismatch)
        ends_up = [nodes[x]['a'] for x in (e['src_id'], e['dst_id']) if nodes[x]['type'] == 'port' and nodes[x]['a'].get('oper_status') == 'up']
        speeds = [int(p['speed']) for p in ends_up if str(p.get('speed', '')).lstrip('-').isdigit() and int(p['speed']) > 0]
        links.append({'id': e['id'], 'type': e['type'], 'ends': ends, 'discovered_via': a.get('discovered_via'), 'speed_mismatch': len(speeds) == 2 and speeds[0] != speeds[1], 'ports_differ': bool(a.get('ports_differ')),
                      'state': 'faded' if a.get('faded') else 'active',      # model §8.4: only lost or old rows make a faded link
                      'far_port_reason': a.get('far_port_reason'), 'attrs': a,
                      'end_devices': [x[1] for x in parts], 'end_ports': [x[2] for x in parts]})
    links.sort(key=lambda l: (l['type'], l['ends']))

    obs = []
    for o in rows(conn, 'SELECT o.*, o.row_id AS id, h.host AS reporter FROM topo_link_state o JOIN topo_lld_row w ON w.topo_lld_rowid=o.row_id '
                        'JOIN items i ON i.itemid=w.itemid JOIN hosts h ON h.hostid=i.hostid ORDER BY o.row_id'):
        obs.append({'id': o['id'], 'reporter': o['reporter'], 'port': port_label(o['local_port_id']).split(':', 1)[1] if o['local_port_id'] is not None else None,      # None: an `old_snapshot` row whose port is not resolved (2.60)
                    'remote_key': o['remote_key'], 'outcome': o['outcome'], 'edge_id': o['linkid'],
                    'link_precision': o['link_precision'],
                    'device': dev_name(nodes[o['device_id']]) if o['device_id'] in nodes else None, 'device_id': o['device_id']})
    port_nodes = [{'device': dev_name(nodes[n['device_id']]), 'name': n['a'].get('name'), 'id': n['id'], 'if_index': n['a'].get('if_index'),
                   'itemids': [], 'pseudo': bool(n['a'].get('pseudo'))}
                  for n in nodes.values() if n['type'] == 'port' and n['device_id'] in nodes]
    keys_of = {}
    for k in rows(conn, 'SELECT device_id, key_ AS k FROM topo_identity_keys WHERE replaced = 0 ORDER BY key_'):
        keys_of.setdefault(k['device_id'], []).append(k['k'])
    device_nodes = [{'id': n['id'], 'sysname': n['a'].get('sysname'), 'chassis_id': n['a'].get('chassis_id'), 'mac': n['a'].get('mac'), 'keys': keys_of.get(n['id'], []), 'host': represented_by_id.get(n['id']),
                     'candidates': [{'device_id': c.get('device_id'), 'reason': c.get('reason')} for c in n['a'].get('duplicate_candidates') or []]}
                    for n in nodes.values() if n['type'] == 'device']
    # the monitoring scopes of a key (model §6.7.0): `{proxy:NAME}` and `{pg:NAME}` in an expected key stand for the id of the proxy and of the proxy group (task 183)
    scope_ids = {'proxy:' + r['name']: str(r['proxyid']) for r in rows(conn, 'SELECT proxyid, name FROM proxy')}
    scope_ids.update({'pg:' + r['name']: str(r['proxy_groupid']) for r in rows(conn, 'SELECT proxy_groupid, name FROM proxy_group')})
    return {'device_nodes': device_nodes, 'port_nodes': port_nodes, 'devices': devices, 'ports': ports, 'represented_by': represented, 'links': links, 'observations': obs,
            'hostnames': hostnames, 'scope_ids': scope_ids}


def comparable(state):
    """The part of natural_state() that S0 compares: no ids, no attrs, no observation ids."""
    return {
        'devices': state['devices'],
        'ports': state['ports'],
        'represented_by': state['represented_by'],
        'links': [{'type': l['type'], 'ends': l['ends'], 'discovered_via': l['discovered_via'], 'state': l['state']} for l in state['links']],
    }


def rule_lastchecks(conn, ruleids):
    """rule itemid -> the time (`item_discovery.lastcheck`) of the last LLD run that made or kept an item of the rule; 0 for a rule that has made no item yet.
    The interface discovery rule has no topology type (model §3.2, 2.93), so it has no snapshot: this is the sign that a run of the rule has finished (lab spec 2.31 §4.5)."""
    ids = sorted({int(r) for r in ruleids})
    if not ids:
        return {}
    out = {r: 0 for r in ids}
    for r in rows(conn, 'SELECT p.lldruleid AS lldruleid, MAX(d.lastcheck) AS last FROM item_discovery d JOIN item_discovery p ON p.itemid = d.parent_itemid WHERE p.lldruleid IN (%s) GROUP BY p.lldruleid' % ','.join(str(i) for i in ids)):
        out[int(r['lldruleid'])] = int(r['last'] or 0)
    return out


def snapshot_clocks(conn):
    return {r['itemid']: r['clock'] for r in rows(conn, 'SELECT itemid, clock FROM topo_lld_snapshot')}


def counts(conn):
    out = {}
    for t in ('topo_lld_snapshot', 'topo_nodes', 'topo_link', 'topo_link_state'):
        out[t] = rows(conn, 'SELECT COUNT(*) c FROM %s' % t)[0]['c']
    return out


DISCARD_UNCHANGED_HEARTBEAT = 20       # item_preproc.type "Discard unchanged with heartbeat" (ZBX_PREPROC_THROTTLE_TIMED_VALUE)


STALE_AFTER = 604800      # "Link is stale after", a constant of the product (D195)
# the times that say when a link or a Device was seen, in topo_link and inside topo_nodes.attrs
SEEN_KEYS = ('last_seen',)


def age_topo(conn, stale_after):
    """Make the stored data old: what was stored before this call is `STALE_AFTER - stale_after` seconds older, so it passes the product's threshold when it is
    `stale_after` seconds old (the meaning of `freshness_seconds`). Moved: the times of the links and Devices, of the observations, and the clock of the snapshots
    (`old_snapshot` depends on it). The rows of the snapshots stay: the lifetime of a lost row is counted from them. Returns the seconds and the changed rows."""
    seconds = STALE_AFTER - stale_after
    cur = conn.cursor()
    moved = {}
    cur.execute('UPDATE topo_lld_snapshot SET clock = clock - %s', (seconds,))
    moved['snapshots'] = cur.rowcount
    cur.execute('UPDATE topo_link_state SET first_seen = first_seen - %s, last_seen = last_seen - %s', (seconds, seconds))
    moved['observations'] = cur.rowcount
    cur.execute('UPDATE topo_link SET last_seen = last_seen - %s WHERE last_seen <> 0', (seconds,))
    moved['links'] = cur.rowcount
    for table, where, name in (('topo_nodes', "type = 'device'", 'devices'),):
        changed = set()
        for key in SEEN_KEYS:
            path = "'$.%s'" % key
            # json-ok: a time of the run is a number; the type test and the cast below read it the same way on MySQL and MariaDB
            test = "%s AND JSON_TYPE(JSON_EXTRACT(attrs, %s)) <> 'NULL'" % (where, path)
            cur.execute('SELECT id FROM %s WHERE %s' % (table, test))
            changed.update(r[0] for r in cur.fetchall())
            # json-ok: the stored number is cast before the subtraction and written back as a number
            cur.execute('UPDATE %s SET attrs = JSON_SET(attrs, %s, CAST(JSON_UNQUOTE(JSON_EXTRACT(attrs, %s)) AS SIGNED) - %%s) WHERE %s'
                        % (table, path, path, test), (seconds,))
        moved[name] = len(changed)
    return {'seconds': seconds, 'rows': moved}


def reset_topo(conn, keep_hosts=()):
    """topology-4-lab-simulator.md "Reset": delete every row of every topo_* table, except the topo_lld_snapshot rows of the rules that have the step "Discard unchanged
    with heartbeat" (FR-B D-23): such a rule does not store an unchanged value again, so after a full clean its ports would have no item ids (model §3.2) until the
    heartbeat. The rule is found by its preprocessing step (item_preproc), not by its key. Only the rules of the hosts in `keep_hosts` (the hosts of the scenario)
    keep their row: the snapshot of a host that the scenario does not use would be a reporter in a scenario that does not have it. No `keep_hosts`: nothing stays."""
    cur = conn.cursor()
    cur.execute('SET FOREIGN_KEY_CHECKS = 0')
    for t in ('topo_identity_keys', 'topo_link_state', 'topo_link_ack', 'topo_link', 'topo_nodes', 'topo_decision'):      # a reset of the lab model also clears the operator's decisions (task 129)
        cur.execute('DELETE FROM %s' % t)
    keep = list(keep_hosts)
    if keep:
        cur.execute("DELETE FROM topo_lld_snapshot WHERE itemid NOT IN (SELECT i.itemid FROM items i JOIN hosts h ON h.hostid = i.hostid "
                    "JOIN item_preproc p ON p.itemid = i.itemid WHERE p.type = %d AND h.host IN (%s))" % (DISCARD_UNCHANGED_HEARTBEAT, ','.join(['%s'] * len(keep))), keep)
    else:
        cur.execute('DELETE FROM topo_lld_snapshot')
    # task 213: the rows of the rules whose header is gone (the rows of a kept header stay with it)
    cur.execute('DELETE FROM topo_lld_row WHERE itemid NOT IN (SELECT itemid FROM topo_lld_snapshot)')
    # task 242: the foreign keys are off here, so nothing cascades: the sources of the snapshots that are gone
    cur.execute('DELETE FROM topo_lld_source WHERE itemid NOT IN (SELECT itemid FROM topo_lld_snapshot)')
    cur.execute('SET FOREIGN_KEY_CHECKS = 1')


RUN_WAIT_SECONDS = 120


RUN_LOCK_TIMEOUT = 120      # seconds: TOPOLOGY_RUN_LOCK_TIMEOUT of the executors (a lease whose heartbeat is older is free)
RUN_ROW_COLUMNS = ('status', 'started_at', 'finished_at', 'started_by', 'started_reason', 'run_id', 'requested_at', 'requested_reason', 'executor_seen_at')


def run_row(conn):
    """Task 196 (D103 item 1): the run row as the walk record keeps it (RUN_ROW_COLUMNS), with the owner, the heartbeat and the clock of the database (`now`); None without a row."""
    row = rows(conn, 'SELECT %s, owner, heartbeat, UNIX_TIMESTAMP() AS now FROM topo_run WHERE id = 1' % ', '.join(RUN_ROW_COLUMNS))
    return {k: (int(v) if k in ('started_at', 'finished_at', 'requested_at', 'executor_seen_at', 'heartbeat', 'now') else v) for k, v in row[0].items()} if row else None


def foreign_run_reason(where):
    return 'a run not requested by the runner ran in the %s' % where


def foreign_run(reads, own, where='walk'):
    """Task 196 (D103 item 1), task 205 (lab spec 8.2). `reads` are three reads of the run row: before the first change of a walk (C1: after the reset) or of a scenario step, right before the run of
    the runner, and after the read of the stored state. `own` is the record of the run of the runner (runner.run_ingest: `run_id`, `started_at`). Returns None when no other run ran, else the
    reason with the values of that run. The executor writes `started_at` and `run_id` into the run row when it takes the lease, so the second read must equal the first in both (no run before the
    run of the runner), no run may be in progress at the first read, and the third read must be the run of the runner (no run after it, before the state is read)."""
    first, second, third = reads
    reason = foreign_run_reason(where)
    if first['status'] == 'running':
        return '%s: in progress at its start; the run: %s' % (reason, _run_values(first))
    if (second['started_at'], second['run_id']) != (first['started_at'], first['run_id']):
        return '%s: between %s and the run of the runner; the run: %s' % (reason, 'the reset' if where == 'walk' else 'the start of the step', _run_values(second))
    if (third['started_at'], third['run_id']) != (int(own.get('started_at') or 0), own.get('run_id')):
        return '%s: after the run of the runner and before the state was read; the run: %s' % (reason, _run_values(third))
    return None


def _run_values(row):
    return ', '.join('%s=%s' % (k, row.get(k)) for k in RUN_ROW_COLUMNS)


def hosts_on_addresses(conn, addresses):
    """Task 198 (report server/016 part 3): the enabled hosts (`status = 0`, no templates) with an SNMP-polled interface (`useip = 1`) whose address is one of `addresses`: hostid, host, ip.
    `flags` 0 (a host) or 4 (a discovered host): a host prototype (flags 2) is not polled (task 199 part 4). The server polls such a host during a walk and writes a snapshot for it from the data of the walk's simulator."""
    addresses = sorted(set(addresses))
    if not addresses:
        return []
    return rows(conn, 'SELECT h.hostid, h.host, i.ip FROM hosts h JOIN interface i ON i.hostid = h.hostid WHERE h.status = 0 AND h.flags IN (0, 4) AND i.useip = 1 AND i.ip IN (%s) ORDER BY h.host, i.ip'
                % ', '.join(['%s'] * len(addresses)), addresses)


def run_in_progress(conn):
    """Task 196 (D103 item 2, D97 item 4): a run is in progress as the server sees it: the row has an owner and its heartbeat is not older than the lock timeout (120 s). The status does not
    count: a row `done` that still has an owner (a run being finished) is a run, a row `running` whose owner died more than 120 s ago is none."""
    row = rows(conn, 'SELECT owner, heartbeat, UNIX_TIMESTAMP() AS now FROM topo_run WHERE id = 1')
    return bool(row) and row[0]['owner'] != '' and int(row[0]['heartbeat']) >= int(row[0]['now']) - RUN_LOCK_TIMEOUT


def wait_no_run(conn, timeout=RUN_WAIT_SECONDS, poll=1.0, sleep=None, now=None, in_progress=None):
    """Task 190 (D97 item 4): wait until no run is in progress, so a reset of the topology is not written over by a run that started before it. Past `timeout` seconds the caller gets a LabError with the
    reason (a run still in progress); nothing is reset then. `sleep`, `now` and `in_progress` are for the unit test."""
    import time as _time
    sleep = sleep or _time.sleep
    now = now or _time.time
    in_progress = in_progress or (lambda: run_in_progress(conn))
    deadline = now() + timeout
    while in_progress():
        if now() >= deadline:
            raise LabError('a topology run is still in progress after %ss: the reset of topo_* is not made (wait for the run or stop it)' % timeout)
        sleep(poll)


def runs_stopped(conn):
    """`topo_run.automatic_runs_stopped` (topology-10 §7.1 item 4): 0 or 1; None without a run row."""
    row = rows(conn, 'SELECT automatic_runs_stopped FROM topo_run WHERE id = 1')
    return int(row[0]['automatic_runs_stopped']) if row else None


def set_runs_stopped(conn, value):
    conn.cursor().execute('UPDATE topo_run SET automatic_runs_stopped = %s WHERE id = 1', (int(value),))


def crash_marked(conn):
    """The server found a crashed run and no run has been taken since (topology-10 §7.1 item 3): the stop is then the server's own."""
    row = rows(conn, 'SELECT crash_mark FROM topo_run WHERE id = 1')
    return bool(row and row[0]['crash_mark'])


TOPO_TABLES = ('topo_nodes', 'topo_link', 'topo_link_ack', 'topo_identity_keys', 'topo_link_state', 'topo_lld_snapshot', 'topo_decision')


def topo_counts(conn):
    """The row count of each topo_* table (lab spec 8.4: right after --reset)."""
    cur = conn.cursor()
    out = {}
    for t in TOPO_TABLES:
        cur.execute('SELECT COUNT(*) FROM %s' % t)
        out[t] = int(cur.fetchone()[0])
    return out


def port_node_id(conn, device, port):
    r = rows(conn, "SELECT p.id FROM topo_nodes p JOIN topo_nodes d ON d.id=p.device_id WHERE p.type='port' "
                   "AND " + tj.text('d.attrs', '$.sysname') + "=%s AND " + tj.text('p.attrs', '$.name') + "=%s",
             (device, port))
    return r[0]['id'] if r else None


def edge_between(conn, port_a, port_b):
    """The id of the link between two ports (canonical direction), or None."""
    r = rows(conn, "SELECT topo_linkid AS id FROM topo_link WHERE src_portid=%s AND dst_portid=%s ORDER BY topo_linkid DESC",
             (min(port_a, port_b), max(port_a, port_b)))
    return r[0]['id'] if r else None


def item_history(conn, itemid, n=2):
    """The last n values of an item, newest first: [(clock, value)]. The table follows the value type of the item (float -> history, unsigned -> history_uint)."""
    vt = rows(conn, 'SELECT value_type FROM items WHERE itemid=%s', (itemid,))
    table = 'history' if vt and int(vt[0]['value_type']) == 0 else 'history_uint'
    return [(r['clock'], r['value']) for r in rows(conn, 'SELECT clock, value FROM %s WHERE itemid=%%s ORDER BY clock DESC, ns DESC LIMIT %d' % (table, int(n)), (itemid,))]
