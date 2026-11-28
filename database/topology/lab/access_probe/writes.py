import os
import json, subprocess, sys, itertools
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import evidence as EV
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
import topology_json as tj      # the SQL conditions on JSON attrs (model §18)

TABLES = ['topo_nodes', 'topo_edges', 'topo_observations', 'topo_identity_keys', 'topo_decision']
USERS = {'a': {'userid': '9001', 'username': 'lab-a', 'type': 2}, 'b': {'userid': '9002', 'username': 'lab-b', 'type': 2}, 's': {'userid': '1', 'username': 'Admin', 'type': 3}}


def snapshot():
    return subprocess.run(['mysqldump', '-uzabbix', '--no-create-info', '--skip-extended-insert', '--skip-triggers', '--skip-add-locks', '--skip-comments', 'zabbix'] + TABLES, capture_output=True, text=True, check=True).stdout


def restore(dump):
    sql = 'SET FOREIGN_KEY_CHECKS=0;' + ''.join('DELETE FROM %s;' % t for t in TABLES) + dump + 'SET FOREIGN_KEY_CHECKS=1;'
    subprocess.run(['mysql', '-uzabbix', 'zabbix'], input=sql, text=True, check=True, capture_output=True)


def probe(fn, args, user):
    out = subprocess.run(['php', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'write_probe.php'), json.dumps({'fn': fn, 'args': args, 'user': USERS[user]})], capture_output=True, text=True, timeout=120)
    try:
        return json.loads(out.stdout.strip().splitlines()[-1])
    except Exception:
        return {'ok': False, 'error': 'probe failed: ' + (out.stderr or out.stdout)[-160:]}


def classify(ev, hosts, a_hosts, b_hosts, core_hosts):
    cls = {}
    for d, e in ev.items():
        if e & set(core_hosts):
            cls[d] = 'core'
        elif e & set(a_hosts) and not e & set(b_hosts):
            cls[d] = 'A'
        elif e & set(b_hosts) and not e & set(a_hosts):
            cls[d] = 'B'
        elif e & set(a_hosts) and e & set(b_hosts):
            cls[d] = 'AB'
        else:
            cls[d] = 'nobody'
    return cls


def free_ports(device):
    """The ports of a Device, free ones first (a busy port is allowed: a manual link supersedes the discovered link on it)."""
    return [r[0] for r in EV.sql("select p.id from topo_nodes p where p.type='port' and p.device_id=%s order by (exists (select 1 from topo_edges e where e.src_id=p.id or e.dst_id=p.id)), p.id" % device)]


def run(hostids):
    ev, rh, rep = EV.evidence()
    cls = classify(ev, None, hostids['A'], hostids['B'], hostids['core'])
    pick = {}
    pick_any = {}
    for c in ('A', 'B', 'core', 'nobody'):
        cands = [d for d in ev if cls[d] == c and d not in rh]
        pick[c] = cands[:3]
        pick_any[c] = [d for d in ev if cls[d] == c and len(free_ports(d)) >= 1][:3]
    repd = {c: [d for d in ev if cls[d] == c and d in rh][:1] for c in ('A', 'B', 'core', 'nobody')}
    dump = snapshot()
    results = []

    def case(label, fn, args, user='a', note=''):
        r = probe(fn, args, user)
        restore(dump)
        results.append({'action': label, 'user': 'lab-' + user if user != 's' else 'super admin', 'fn': fn, 'ok': r['ok'], 'detail': (r.get('error') or '')[:120], 'note': note})
        return r

    def port(c, i=0):
        """The first port of the i-th Device of the class (two ports of one class are on two Devices)."""
        return free_ports(pick_any[c][i])[0]

    # manual links
    for (c1, c2) in [('A', 'A'), ('A', 'core'), ('A', 'B'), ('B', 'B'), ('nobody', 'nobody')]:
        p1 = port(c1, 0)
        p2 = port(c2, 1 if c1 == c2 else 0) if c1 == c2 else port(c2, 0)
        case('manual link %s port + %s port' % (c1, c2), 'linkPorts', [str(p1), str(p2), '9001'])
    for (c1, c2) in [('A', 'A'), ('A', 'core'), ('A', 'B'), ('B', 'B'), ('nobody', 'nobody')]:
        case('manual device_link %s port -> %s Device' % (c1, c2), 'linkPortToDevice', [str(port(c1, 0)), str(pick_any[c2][-1]), '9001'])
    # unlink / remove / convert: a manual link made by the super admin first (inside the dump window: created then removed by restore)
    for (c1, c2) in [('A', 'A'), ('B', 'B'), ('nobody', 'nobody'), ('A', 'B')]:
        probe('linkPorts', [str(port(c1, 0)), str(port(c2, 1 if c1 == c2 else 0)), '1'], 's')
        link = EV.sql("select id, src_id, dst_id from topo_edges order by id desc limit 1")[0]
        mid = dict(zip(('id', 'src', 'dst'), link))
        for user in ('a',):
            r = probe('removeLink', [mid['id']], user)
            results.append({'action': 'remove manual link %s-%s' % (c1, c2), 'user': 'lab-a', 'fn': 'removeLink', 'ok': r['ok'], 'detail': (r.get('error') or '')[:120], 'note': ''})
            restore(dump)
            probe('linkPorts', [str(port(c1, 0)), str(port(c2, 1 if c1 == c2 else 0)), '1'], 's')
            link = EV.sql("select id, src_id, dst_id from topo_edges order by id desc limit 1")[0]
            mid = dict(zip(('id', 'src', 'dst'), link))
            r = probe('unlinkPorts', [mid['src'], mid['dst']], user)
            results.append({'action': 'unlink the ports of a manual link %s-%s' % (c1, c2), 'user': 'lab-a', 'fn': 'unlinkPorts', 'ok': r['ok'], 'detail': (r.get('error') or '')[:120], 'note': ''})
            restore(dump)
            probe('linkPorts', [str(port(c1, 0)), str(port(c2, 1 if c1 == c2 else 0)), '1'], 's')
            link = EV.sql("select id from topo_edges order by id desc limit 1")[0]
            r = probe('convertManualLink', [link[0], None, str(mid['src'])], user)
            results.append({'action': 'convert manual link %s-%s' % (c1, c2), 'user': 'lab-a', 'fn': 'convertManualLink', 'ok': r['ok'], 'detail': (r.get('error') or '')[:120], 'note': ''})
            restore(dump)
    # unlink a DISCOVERED link
    for (c1, c2) in [('A', 'A'), ('A', 'core'), ('B', 'B'), ('nobody', 'nobody')]:
        rows = EV.sql("select e.src_id, e.dst_id, s.device_id, d.device_id from topo_edges e join topo_nodes s on s.id=e.src_id join topo_nodes d on d.id=e.dst_id where e.type='physical_link' "
                      "and " + tj.text('e.attrs', '$.discovered_via') + " <> 'manual'")
        sel = [r for r in rows if {cls.get(r[2]), cls.get(r[3])} == {c1, c2}]
        if sel:
            case('unlink a discovered link %s-%s' % (c1, c2), 'unlinkPorts', [sel[0][0], sel[0][1]])
        else:
            results.append({'action': 'unlink a discovered link %s-%s' % (c1, c2), 'user': 'lab-a', 'fn': 'unlinkPorts', 'ok': None, 'detail': 'no such link in R1', 'note': ''})
    # association
    for c in ('A', 'B', 'nobody'):
        if repd[c]:
            case('depromote a Device of %s' % c, 'depromote', [str(repd[c][0])])
    # merge, delete, dismiss
    for (c1, c2) in [('A', 'A'), ('A', 'B'), ('B', 'B'), ('nobody', 'nobody')]:
        d1 = pick[c1][0]
        d2 = pick[c2][1 if c1 == c2 and len(pick[c2]) > 1 else 0] if c1 == c2 else pick[c2][0]
        case('merge %s Device into %s Device' % (c2, c1), 'mergeDevices', [str(d1), str(d2), 'lab-a'])
        case('Not the same device %s / %s' % (c1, c2), 'dismissDuplicate', [str(d1), str(d2), 'lab-a'])
    for c in ('A', 'core', 'B', 'nobody'):
        case('Delete Device of %s' % c, 'deleteDevice', [str(pick[c][0]), 'lab-a'])
    # manual Device: create by a, then by b: update / port create / delete
    r = probe('createDevice', [{'name': 'lab-manual-a', 'device_class': 'router'}, '9001'], 'a')
    results.append({'action': 'create a manual Device', 'user': 'lab-a', 'fn': 'createDevice', 'ok': r['ok'], 'detail': (r.get('error') or '')[:120], 'note': ''})
    new_id = (r.get('result') or {}).get('id') or (r.get('result') or {}).get('device_id') or (r.get('result') or {}).get('deviceid')
    if new_id:
        for user in ('a', 'b'):
            r2 = probe('updateDevice', [str(new_id), {'name': 'lab-manual-renamed', 'device_class': 'router'}, USERS[user]['userid']], user)
            results.append({'action': 'update the manual Device created by lab-a', 'user': 'lab-' + user, 'fn': 'updateDevice', 'ok': r2['ok'], 'detail': (r2.get('error') or '')[:120], 'note': ''})
            r3 = probe('deleteDevice', [str(new_id), USERS[user]['username']], user)
            results.append({'action': 'delete the manual Device created by lab-a', 'user': 'lab-' + user, 'fn': 'deleteDevice', 'ok': r3['ok'], 'detail': (r3.get('error') or '')[:120], 'note': ''})
            restore(dump)
            probe('createDevice', [{'name': 'lab-manual-a', 'device_class': 'router'}, '9001'], 'a')
    restore(dump)
    return results, {c: [str(x) for x in pick[c]] for c in pick}
