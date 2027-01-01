#!/usr/bin/env python3
"""Task 215 part 5 (D109): the runner of a C fixture of a run test (the format is in fixtures_c/README.md).

    fixture_run.py FIXTURE.json [--case NAME] [--expected-dir DIR]     load each case into the lab, request C runs, compare with the expected files; exit 0 when all hold
    fixture_run.py FIXTURE.json [--case NAME] --write                  the same, and write the expected fingerprints (a change of an expected file is a commit of its own)

What it does, for each case:
  1. empties the topology tables (`labsim` reset: this is the lab database `zabbix`; R1 or any stand must be restored afterwards, `labsim run R1 --reset`);
  2. makes the hosts of the fixture with their trapper rules and topology prototypes (the machinery of the bench, tag lab.stand=bench), no SNMP polling;
  3. for each step: writes the rows of the rules straight into topo_lld_snapshot (the header) and topo_lld_row (the rows as the table holds them), as the LLD worker would, takes `runs`
     runs of the server (labsim.runner.run_ingest: a user request of the C run, waited for), reads the stored topology (topo_equal.py fingerprint, ids masked) and the observation rows;
  4. compares with the expected fingerprint of the step and the other expectations of the step; prints the differences by natural key.
The hosts are deleted at the end. Needs ZBX_TOKEN and a server with StartTopologyProcessor >= 1.
"""
import hashlib
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import expected_check as ec
from labsim import bench, db, model, runner, zbx
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import topo_prototype   # noqa: E402

FIXTURES = os.path.join(HERE, 'fixtures_c')
NOW_RX = __import__('re').compile(r'^now(?:([+-])(\d+))?$')


def clock_of(value, now):
    """`now`, `now-3600`, `now+10` or an integer."""
    if isinstance(value, int):
        return value
    m = NOW_RX.match(str(value))
    if not m:
        raise SystemExit('bad clock %r (now, now-N, now+N or an integer)' % (value,))
    return now + (0 if not m.group(1) else int(m.group(2)) * (1 if m.group(1) == '+' else -1))


def reserve_ids(conn, count):
    """The ids of `count` new topo_lld_row rows, taken from the table `ids` as the server takes them (zbx_db_get_maxid_num)."""
    cur = conn.cursor()
    cur.execute("SELECT nextid FROM ids WHERE table_name='topo_lld_row' AND field_name='topo_lld_rowid' FOR UPDATE")
    row = cur.fetchone()
    if row is None:
        cur.execute('SELECT COALESCE(MAX(topo_lld_rowid), 0) FROM topo_lld_row')
        base = cur.fetchone()[0]
        cur.execute("INSERT INTO ids (table_name, field_name, nextid) VALUES ('topo_lld_row', 'topo_lld_rowid', %s)", (base + count,))
    else:
        base = row[0]
        cur.execute("UPDATE ids SET nextid = nextid + %s WHERE table_name='topo_lld_row' AND field_name='topo_lld_rowid'", (count,))
    return list(range(base + 1, base + count + 1))


STALE_SETTING = 'topology_link_stale_period'     # gone from the product (D195); a fixture's value now says how old a load must be to count as old


def aged(clock, now, stale_after):
    """"Link is stale after" is a constant of 7 days: a load older than the fixture's `stale_after` seconds is moved back by the difference, so it is old for
    the product too. A newer load keeps its clock."""
    if stale_after is None or now - clock <= stale_after:
        return clock
    return clock - (db.STALE_AFTER - stale_after)


def load_rule(conn, itemid, hostid, section, load, now, stale_after=None):
    """The header and the rows of one rule as the fixture gives them. A row with the same raw_key keeps its id (the result of a row stays with it); rows that are not listed any more are deleted."""
    clock = aged(clock_of(load['clock'], now), now, stale_after)
    rows = load['rows']
    text = json.dumps([r['row_json'] for r in rows], sort_keys=True, separators=(',', ':'))
    cur = conn.cursor()
    cur.execute('SELECT generation FROM topo_lld_snapshot WHERE itemid = %s', (itemid,))
    old = cur.fetchone()
    generation = (old[0] if old else 0) + 1
    cur.execute('INSERT INTO topo_lld_snapshot (itemid, hostid, clock, rows_hash, rows_total, rows_valid, generation, rows_received) '
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON DUPLICATE KEY UPDATE clock = VALUES(clock), rows_hash = VALUES(rows_hash), rows_total = VALUES(rows_total), "
                'rows_valid = VALUES(rows_valid), generation = VALUES(generation), rows_received = VALUES(rows_received)',
                (itemid, hostid, clock, hashlib.sha256(text.encode()).hexdigest(), len(rows), len(rows), generation, len(rows)))
    # a row of a rule with several sections names its section; else it has that of the rule
    cur.execute('SELECT raw_key, topo_lld_rowid FROM topo_lld_row WHERE itemid = %s', (itemid,))
    have = dict(cur.fetchall())
    new = [r for r in rows if r['raw_key'] not in have]
    ids = iter(reserve_ids(conn, len(new)) if new else [])
    for r in rows:
        row_json = json.dumps(r['row_json'], sort_keys=True, separators=(',', ':'))
        if r.get('lost'):       # the row is not in the latest value: it stays as the last load left it
            cur.execute('UPDATE topo_lld_row SET status = 1 WHERE topo_lld_rowid = %s', (have[r['raw_key']],))
            continue
        if r['raw_key'] in have:
            cur.execute('UPDATE topo_lld_row SET section = %s, name = %s, row_json = %s, if_index = %s, status = 0, last_seen = %s WHERE topo_lld_rowid = %s',
                        (r.get('section', section), r.get('name', ''), row_json, r.get('if_index', 0), clock, have[r['raw_key']]))
        else:
            cur.execute('INSERT INTO topo_lld_row (topo_lld_rowid, itemid, raw_key, section, name, row_json, if_index, status, first_seen, last_seen) '
                        'VALUES (%s, %s, %s, %s, %s, %s, %s, 0, %s, %s)',
                        (next(ids), itemid, r['raw_key'], r.get('section', section), r.get('name', ''), row_json, r.get('if_index', 0), clock, clock))
    listed = [r['raw_key'] for r in rows]
    if listed:
        cur.execute('DELETE FROM topo_lld_row WHERE itemid = %%s AND raw_key NOT IN (%s)' % ','.join(['%s'] * len(listed)), [itemid] + listed)
    else:
        cur.execute('DELETE FROM topo_lld_row WHERE itemid = %s', (itemid,))


def stale_after_of(fx):
    value = (fx.get('settings') or {}).get(STALE_SETTING)
    return None if value is None else int(value.rstrip('s'))


def observation_state(conn):
    """The observation rows as a run leaves them: what must stay while nothing changes (the row, the reference, whether the Port is set, the first time)."""
    cur = conn.cursor()
    cur.execute('SELECT row_id, local_port_ref, local_port_id IS NOT NULL, remote_key, outcome, first_seen FROM topo_link_state ORDER BY local_port_ref, remote_key, row_id')
    return [list(r) for r in cur.fetchall()]


def rule_sections(fx, name):
    """The sections of a rule of a fixture: those of the bench rule of that name, or those that the fixture gives in "sections" {name: [section, ...]}."""
    return [bench.RULES[name][1]] if name in bench.RULES else fx['sections'][name]


SENDER = os.path.join(HERE, '..', '..', '..', 'bin', 'zabbix_sender')


def one(conn, sql, args=()):
    cur = conn.cursor()
    cur.execute(sql, args)
    row = cur.fetchone()
    cur.fetchall()
    return None if row is None else row[0]


def device_id_of(conn, key):
    """The Device with an identity key (`chassis:mac:..`, `ip:..`, a host Device: `host:<name>`)."""
    if key.startswith('host:'):
        return one(conn, 'SELECT d.id FROM topo_nodes d JOIN topo_nodes h ON d.represented_by_node_id = h.id JOIN hosts z ON z.hostid = h.host_ref WHERE z.host = %s', (key[5:],))
    return one(conn, 'SELECT device_id FROM topo_identity_keys WHERE key_ = %s ORDER BY replaced LIMIT 1', (key,))


def port_id_of(conn, device_key, name):
    device = device_id_of(conn, device_key)
    if device is None:
        raise RuntimeError('no Device with the key %s' % device_key)
    return one(conn, "SELECT id FROM topo_nodes WHERE type = 'port' AND device_id = %s AND JSON_UNQUOTE(JSON_EXTRACT(attrs, '$.name')) = %s", (device, name))  # json-ok: a Port name of the fixture, compared as text


def resolve(value, conn, hostids):
    """The references of an "api" step: {"$host": name} the hostid, {"$device": key} the id of a Device by an identity key (or `host:<name>`), {"$port": [key, name]} the id of its Port by name."""
    if isinstance(value, dict):
        if set(value) == {'$host'}:
            return str(hostids[value['$host']])
        if set(value) == {'$device'}:
            found = device_id_of(conn, value['$device'])
            if found is None:
                raise RuntimeError('no Device with the key %s' % value['$device'])
            return str(found)
        if set(value) == {'$port'}:
            found = port_id_of(conn, *value['$port'])
            if found is None:
                raise RuntimeError('no Port %s on the Device %s' % (value['$port'][1], value['$port'][0]))
            return str(found)
        return {k: resolve(v, conn, hostids) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve(v, conn, hostids) for v in value]
    return value


def make_interfaces(api, conn, hostids, spec):
    """{"R102": [{"index": 3, "name": "ether3"}, {"name": "eth9"}]}: discovered items of interfaces on the host, as an SNMP template and an agent template make them (the keys that the page reads for a bind:
    `net.if.in[ifHCInOctets.<index>]` with the tag `interface`, and `net.if.in["<name>"]` for an interface without an index). A rule and an item prototype are made on the host and the LLD data is sent with
    zabbix_sender; the call returns when the items exist."""
    import subprocess
    for host, interfaces in spec.items():
        for kind, key, rows, proto_key in (
                ('index', 'fixture.if.index', [{'{#SNMPINDEX}': str(i['index']), '{#IFNAME}': i.get('name', str(i['index']))} for i in interfaces if 'index' in i], 'net.if.in[ifHCInOctets.{#SNMPINDEX}]'),
                ('name', 'fixture.if.name', [{'{#IFNAME}': i['name']} for i in interfaces if 'index' not in i], 'net.if.in["{#IFNAME}"]')):
            if not rows:
                continue
            rule = api.call('discoveryrule.get', {'hostids': [hostids[host]], 'filter': {'key_': key}, 'output': ['itemid']})
            if rule:
                rule = rule[0]['itemid']
            else:
                rule = api.call('discoveryrule.create', {'hostid': str(hostids[host]), 'name': 'Fixture interfaces ' + kind, 'key_': key, 'type': 2})['itemids'][0]
                api.call('itemprototype.create', {'hostid': str(hostids[host]), 'ruleid': rule, 'name': 'Interface {#IFNAME}: bits received', 'key_': proto_key, 'type': 2, 'value_type': 3,
                                                  'tags': [{'tag': 'interface', 'value': '{#IFNAME}'}]})
            want = len(rows)
            deadline = time.time() + 180
            while True:
                subprocess.run([SENDER, '-z', '127.0.0.1', '-s', host, '-k', key, '-o', json.dumps({'data': rows})], capture_output=True)
                time.sleep(5)
                have = len(api.call('item.get', {'hostids': [hostids[host]], 'search': {'key_': 'net.if.in['}, 'output': ['itemid'], 'filter': {'flags': 4}}))
                if have >= want:
                    break
                if time.time() > deadline:
                    raise RuntimeError('LLD did not make the interface items of %s in 180 s' % host)


def call_controller(step):
    import subprocess
    out = subprocess.run(['php', os.path.join(HERE, 'php', 'fixture_call.php'), json.dumps(step)], capture_output=True, text=True)
    try:
        return json.loads(out.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {'ok': False, 'error': 'no answer: ' + (out.stdout + out.stderr)[-300:]}


def api_steps(step, conn, api, hostids, label):
    """The "api" list of a step, after its load and before its runs. Entries: {"method": M, "params": P} (the API by token); {"call": "topology.ports.bind", "params": {...}} (the code of the controller, php/fixture_call.php);
    {"interfaces": {host: [...]}}. "expect_error": text: the call must be refused with a message that has the text; else it must succeed. References in params: see resolve()."""
    problems = []
    for entry in step.get('api', []):
        if 'interfaces' in entry:
            make_interfaces(api, conn, hostids, entry['interfaces'])
            continue
        try:
            params = resolve(entry.get('params', {}), conn, hostids)
        except RuntimeError as e:      # an earlier call of the step did not make what this one names
            problems.append('%s: %s: %s' % (label, entry.get('method') or entry.get('call'), e))
            continue
        error = None
        if 'method' in entry:
            try:
                api.call(entry['method'], params)
            except Exception as e:      # noqa: BLE001 (the message is what the fixture compares)
                error = str(e)
        else:
            answer = call_controller({'call': entry['call'], 'params': params})
            error = None if answer.get('ok') else answer.get('error', '')
        want = entry.get('expect_error')
        if want is None and error is not None:
            problems.append('%s: %s was refused: %s' % (label, entry.get('method') or entry.get('call'), error))
        elif want is not None and (error is None or want not in error):
            problems.append('%s: %s: expected a refusal with "%s", got %s' % (label, entry.get('method') or entry.get('call'), want, 'success' if error is None else error))
    return problems


def port_attrs_problems(conn, expect, label):
    """expect.ports: [{"device": key, "port": name, "has": {attr: value}, "lacks": [attr], "absent": true}]: the attributes of a stored Port (absent: the Port is not there)."""
    problems = []
    for want in expect:
        found = None if device_id_of(conn, want['device']) is None else port_id_of(conn, want['device'], want['port'])
        if want.get('absent'):
            if found is not None:
                problems.append('%s: the Port %s of %s is there, expected none' % (label, want['port'], want['device']))
            continue
        if found is None:
            problems.append('%s: no Port %s on %s' % (label, want['port'], want['device']))
            continue
        attrs = json.loads(one(conn, 'SELECT attrs FROM topo_nodes WHERE id = %s', (found,)))
        for k, v in want.get('has', {}).items():
            if attrs.get(k) != v:
                problems.append('%s: Port %s of %s: %s = %r, expected %r' % (label, want['port'], want['device'], k, attrs.get(k), v))
        for k in want.get('lacks', []):
            if k in attrs:
                problems.append('%s: Port %s of %s has %s = %r, expected none' % (label, want['port'], want['device'], k, attrs[k]))
    return problems


def discovered_links(conn):
    """The stored links, each as (end, end, faded); an end is (identity key or sysname of the Device, Port name or None)."""
    cur = conn.cursor()
    cur.execute('SELECT id, type, device_id, attrs FROM topo_nodes')
    nodes = {i: (t, d, json.loads(a) if a else {}) for i, t, d, a in cur.fetchall()}
    cur.execute('SELECT device_id, key_ FROM topo_identity_keys ORDER BY replaced, key_')
    keys = {}
    for d, k in cur.fetchall():
        keys.setdefault(d, k)

    def end(node):
        t, device, attrs = nodes[node]
        if t == 'port' and device is None:
            print('port without a Device:', node, attrs)
        if t == 'port':
            return (keys.get(device) or (nodes[device][2] if device in nodes else {}).get('sysname'), attrs.get('name'))
        return (keys.get(node) or attrs.get('sysname'), None)

    from labsim.db import link_rows
    return sorted((tuple(sorted((end(s), end(d)), key=str)) + (bool(a.get('faded')),) for _, _, s, d, a in link_rows(cur)), key=str)


def links_problems(conn, want, label):
    """expect.links: [[key, port|null, key, port|null, "faded"?], ...]: exactly these links are stored."""
    wanted = sorted((tuple(sorted(((w[0], w[1]), (w[2], w[3])), key=str)) + (w[4:] == ['faded'],) for w in want), key=str)
    have = discovered_links(conn)
    return [] if have == wanted else ['%s: links %s, expected %s' % (label, have, wanted)]


def dotted(value, path):
    for part in path.split('.'):
        value = value.get(part) if isinstance(value, dict) else None
    return value


def run_case(fx, case, conn, api, hostids, itemids, expected_dir, write, now):
    problems = []
    states = []
    first_ids = {}
    for n, step in enumerate(case['steps']):
        for rule, load in step.get('load', {}).items():
            host, name = rule.split('/')
            load_rule(conn, itemids[(host, name)], hostids[host], rule_sections(fx, name)[0], load, now, stale_after_of(fx))
        first_summary, after_first = None, None
        problems += api_steps(step, conn, api, hostids, '%s %s step %d' % (fx['name'], case['name'], n))
        for k in range(step.get('runs', 1)):
            ingest = runner.run_ingest(settings)
            if k == 0:
                first_summary, after_first = ingest.get('summary') or {}, observation_state(conn)
        fp = ec.current_fingerprint()
        states.append(after_first)
        name = '%s.step%d' % (case['name'], n)
        label = '%s %s step %d' % (fx['name'], case['name'], n)
        expect = step.get('expect', {})
        path_base = os.path.join(expected_dir, fx['name'], name)
        if not step.get('fingerprint', True):
            pass          # the step has its rules in `expect` and no expected graph
        elif write:
            ec.store(path_base, fp)
        else:
            path = ec.path_of_file(path_base)
            if not os.path.exists(path):
                problems.append('%s: no expected file %s' % (label, os.path.relpath(path, HERE)))
            else:
                problems += ['%s: %s' % (label, l) for l in ec.differences(ec.load(path), fp)]
        for path_, want in expect.get('summary', {}).items():
            got = dotted(first_summary, path_)
            if got != want:
                problems.append('%s: summary %s = %r, expected %r' % (label, path_, got, want))
        problems += port_attrs_problems(conn, expect.get('ports', []), label)
        if 'used' in expect:      # [used, not used]: the two groups of topologyneighbor.get (API §4.4) on the rows of the fixture's hosts
            have = [int(api.call('topologyneighbor.get', {'used': used, 'hostids': [str(h) for h in hostids.values()], 'countOutput': True})) for used in (1, 0)]
            if have != expect['used']:
                problems.append('%s: used, not used = %s, expected %s' % (label, have, expect['used']))
        if 'links' in expect:
            problems += links_problems(conn, expect['links'], label)
        if 'faded_link_rows' in expect:      # the lost rows that carry a link: access to a link is read from its rows, so both ends' rows must have it
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM topo_link_state WHERE outcome = 'old_snapshot' AND linkid IS NOT NULL")
            have = cur.fetchone()[0]
            if have != expect['faded_link_rows']:
                problems.append('%s: %d lost rows with a link, expected %d' % (label, have, expect['faded_link_rows']))
        if 'device_link_hints' in expect:      # far_port_hint.rem_port of the device links, sorted
            cur = conn.cursor()
            cur.execute('SELECT far_port FROM topo_link WHERE dst_portid IS NULL')
            hints = sorted(a for (a,) in cur.fetchall())
            if hints != expect['device_link_hints']:
                problems.append('%s: far port hints %s, expected %s' % (label, hints, expect['device_link_hints']))
        if 'link_state_rows' in expect:
            have = one(conn, 'SELECT COUNT(*) FROM topo_link_state')
            if have != expect['link_state_rows']:
                problems.append('%s: %d row results, expected %d' % (label, have, expect['link_state_rows']))
        for key, port in expect.get('same_ids', []):      # the Device (port null) or the Port has the id of the step that listed it first
            have = device_id_of(conn, key) if port is None else port_id_of(conn, key, port)
            first = first_ids.setdefault((key, port), have)
            if have is None or have != first:
                problems.append('%s: the id of %s %s is %s, was %s' % (label, key, port or '', have, first))
        for state, keys in expect.get('devices', {}).items():
            for key in keys:
                if (device_id_of(conn, key) is None) != (state == 'absent'):
                    problems.append('%s: the Device %s is %sthere' % (label, key, '' if state == 'absent' else 'not '))
        if expect.get('quiet'):     # a run that finds what the run before found makes and removes nothing
            for count in ('devices_created', 'ports_created', 'links_created', 'links_removed'):
                if ingest.get('summary', {}).get(count) != 0:
                    problems.append('%s: the last run: %s = %r, expected 0' % (label, count, ingest.get('summary', {}).get(count)))
        if expect.get('observations_stable') and observation_state(conn) != after_first:
            problems.append('%s: the observation rows changed between the runs of the step (ids, references, first_seen)' % label)
        keep = expect.get('observations_keep_ids_of_step')
        if keep is not None:
            before = {r[0]: (r[1], r[5]) for r in states[keep]}
            after = {r[0]: (r[1], r[5]) for r in after_first}
            if before.keys() != after.keys() or any(before[i] != after[i] for i in before):
                problems.append('%s: the observation ids / references / first_seen differ from step %d' % (label, keep))
        for p in problems:
            if p.startswith(label):
                print('  ' + p, flush=True)
        print('%s: %s' % (label, 'written' if write else ('ok' if not any(p.startswith(label) for p in problems) else 'DIFFERENT')), flush=True)
    return problems


def main(argv):
    global settings
    if not argv or argv[0].startswith('--'):
        print(__doc__)
        return 2
    fixture_path = argv[0] if os.path.exists(argv[0]) else os.path.join(FIXTURES, argv[0])
    with open(fixture_path) as f:
        fx = json.load(f)
    only = argv[argv.index('--case') + 1] if '--case' in argv else None
    expected_dir = argv[argv.index('--expected-dir') + 1] if '--expected-dir' in argv else FIXTURES
    write = '--write' in argv
    if not os.environ.get('ZBX_TOKEN'):
        print('ZBX_TOKEN is not set')
        return 2
    lab = model.load_lab(None)
    settings = lab.settings
    api = zbx.Api(settings['zabbix']['url'])
    conn = db.connect(settings)
    net = {'reporters': [{'host': h, 'ip': spec['ip'], 'cdp': 'cdp' in spec.get('rules', ['ports', 'lldp'])} for h, spec in fx['hosts'].items()]}
    problems = []
    saved_settings = {}
    try:
        # settings of Administration -> General -> Topology for the fixture, put back at the end
        settings_of = {k: v for k, v in (fx.get('settings') or {}).items() if k != STALE_SETTING}
        if settings_of:
            saved_settings = api.call('settings.get', {'output': list(settings_of)})
            api.call('settings.update', settings_of)
        bench.remove(api, log=lambda *a: None)
        ids = bench.provision(api, None, net, log=lambda *a: None)
        for host, spec in fx['hosts'].items():      # the rules of the fixture itself: several sections in one rule
            for name in spec.get('rules', []):
                if name not in bench.RULES:
                    itemid = api.call('discoveryrule.create', {'hostid': ids[host], 'name': 'Fixture ' + name, 'key_': 'topology.fixture.' + name, 'type': 2})['itemids'][0]
                    topo_prototype.set_topology(api.call, itemid)
        time.sleep(3)
        rules = api.call('discoveryrule.get', {'hostids': list(ids.values()), 'output': ['itemid', 'hostid', 'key_']})
        itemids, hostids = {}, {h: int(i) for h, i in ids.items()}
        for host, hid in ids.items():
            for kind, (key, _) in bench.RULES.items():
                for r in rules:
                    if r['hostid'] == hid and r['key_'] == key:
                        itemids[(host, kind)] = int(r['itemid'])
            for r in rules:
                if r['hostid'] == hid and r['key_'].startswith('topology.fixture.'):
                    itemids[(host, r['key_'][len('topology.fixture.'):])] = int(r['itemid'])
        for case in fx['cases']:
            if only and case['name'] != only:
                continue
            db.reset_topo(conn)
            problems += run_case(fx, case, conn, api, hostids, itemids, expected_dir, write, int(time.time()))
    finally:
        bench.remove(api, log=lambda *a: None)
        db.reset_topo(conn)
        if saved_settings:
            api.call('settings.update', saved_settings)
    for p in problems:
        print('  ' + p)
    print('%s: %s' % (fx['name'], 'written' if write else ('all steps equal' if not problems else '%d problems' % len(problems))))
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
