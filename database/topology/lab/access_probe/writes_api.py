#!/usr/bin/env python3
"""Task 175 (level 2; access spec §4): the calls of the write probe of task 143 (writes.py, which called CTopologyPrototype without rights) as lab143-a and lab143-b through the API,
with their tokens. Each call is compared with the rule of access spec §4 for the user and the Devices (write evidence: read-write on a current
evidence host; lab143-a and lab143-b read the core reporters only). A manual link needs write evidence on the Devices of both ends (API §7.2); the links that a case deletes or changes are made
by the Super admin just before it. A discovered link is deleted by nobody. The topology tables are dumped before and restored after each call (as writes.py does). Prints the table: call, user, result, rule, verdict.

Needs R1, ZBX_TOKEN (a Super admin), mysql/mysqldump as the zabbix user. setup() makes the lab- users, groups and tokens; teardown() removes them also on failure. Exit code 1 when a result
differs from its rule."""
import json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import evidence as EV            # noqa: E402
import setup as S                # noqa: E402
import writes as W               # noqa: E402
from zapi import Api             # noqa: E402

api = Api(os.environ['ZBX_TOKEN'])
rows = []
failed = 0


def call(user, method, params):
    ok, answer = api.try_call(method, params, token=user['token'])
    return ok, answer


def record(label, who, method, ok, answer, rule, allowed):
    """allowed: True / False by the rule."""
    global failed
    text = (json.dumps(answer) if ok else str(answer))[:110]
    verdict = 'as the rule' if ok == allowed else 'DIFFERS'
    failed += verdict == 'DIFFERS'
    rows.append((label, who, method, 'ok' if ok else 'refused', text, rule, verdict))


state = S.setup()
users = state['users']
try:
    hostids = {'A': [state['hosts'][n] for n in S.A], 'B': [state['hosts'][n] for n in S.B], 'core': [state['hosts'][n] for n in S.CORE]}
    ev, rh, rep = EV.evidence()
    cls = W.classify(ev, None, hostids['A'], hostids['B'], hostids['core'])
    pick = {c: [d for d in ev if cls[d] == c and d not in rh][:3] for c in ('A', 'B', 'core', 'nobody')}
    pick_any = {c: [d for d in ev if cls[d] == c and len(W.free_ports(d)) >= 1][:3] for c in ('A', 'B', 'core', 'nobody')}
    # a Device of the class whose associated host is itself a host of that class (task 176: a Device "of A" by its evidence can be associated with a host of no lab group, e.g. SW19 seen by
    # SW18; lab143-a has no rights on that host, so the refusal was right and the expectation wrong; which Device came first depended on the ids of the --reset)
    class_hosts = {'A': set(hostids['A']), 'B': set(hostids['B']), 'core': set(hostids['core'])}
    class_hosts['nobody'] = {h for d in ev for h in ev[d]} - class_hosts['A'] - class_hosts['B'] - class_hosts['core']
    # not a host that reports the Device itself: that association cannot be removed (D243)
    own = {str(r[0]) for r in EV.sql("select id from topo_nodes where type = 'device' and represented_by_matched_by = 'reporter_self'")}
    repd = {c: [d for d in ev if cls[d] == c and d in rh and rh[d] in class_hosts[c] and str(d) not in own][:1] for c in ('A', 'B', 'core', 'nobody')}
    dump = W.snapshot()
    a = users['a']
    writable = {'A': True, 'B': False, 'core': False, 'nobody': False}      # lab143-a: read-write on tenant-a, read on core

    def case(label, method, params, rule, allowed, user=a):
        ok, answer = call(user, method, params)
        W.restore(dump)
        record(label, user['name'], method, ok, answer, rule, allowed)

    link_rule = 'Manage topology + write evidence on the Devices of both ends'

    def ports(c1, c2):
        return W.free_ports(pick_any[c1][0])[0], W.free_ports(pick_any[c2][1 if c1 == c2 else 0])[0]

    for (c1, c2) in [('A', 'A'), ('A', 'core'), ('A', 'B'), ('B', 'B'), ('nobody', 'nobody')]:
        p1, p2 = ports(c1, c2)
        both = writable[c1] and writable[c2]
        case('manual link %s port + %s port' % (c1, c2), 'topologylink.create', [{'src_portid': str(p1), 'dst_portid': str(p2)}], link_rule, both)
        case('manual link %s port -> %s Device' % (c1, c2), 'topologylink.create', [{'src_portid': str(p1), 'dst_deviceid': str(pick_any[c2][-1])}], link_rule,
             both)
    for (c1, c2) in [('A', 'A'), ('B', 'B'), ('nobody', 'nobody'), ('A', 'B')]:
        p1, p2 = ports(c1, c2)
        both = writable[c1] and writable[c2]
        for label, method, params in (('remove', 'topologylink.delete', lambda i: [i]), ('convert', 'topologylink.update', lambda i: [{'linkid': i, 'dst_portid': '0', 'keep_portid': str(p1)}])):
            linkid = api.call('topologylink.create', [{'src_portid': str(p1), 'dst_portid': str(p2)}])['linkids'][0]
            case('%s manual link %s-%s' % (label, c1, c2), method, params(str(linkid)), link_rule, both)
    found = api.call('topologylink.get', {'output': ['linkid'], 'manual': False, 'limit': 1})
    case('delete a discovered link', 'topologylink.delete', [str(found[0]['linkid'])], 'nobody deletes a discovered link', False)
    for c in ('A', 'B', 'nobody'):
        if repd[c]:
            case('remove the association of a Device of %s' % c, 'topologydevice.update', [{'deviceid': str(repd[c][0]), 'hostid': '0'}],
                 'Manage topology + read-write on the host + write evidence', writable[c])
    for (c1, c2) in [('A', 'A'), ('A', 'B'), ('B', 'B'), ('nobody', 'nobody')]:
        d1 = pick[c1][0]
        d2 = pick[c2][1 if c1 == c2 and len(pick[c2]) > 1 else 0] if c1 == c2 else pick[c2][0]
        both = writable[c1] and writable[c2]
        case('merge %s Device into %s Device' % (c2, c1), 'topologydevice.merge', {'deviceid': str(d1), 'removeids': [str(d2)]}, 'Manage topology + write evidence on K and R', both)
        case('Not the same device %s / %s' % (c1, c2), 'topologydevice.dismissduplicate', {'deviceids': [str(d1), str(d2)]}, 'Manage topology + write evidence on both Devices', both)
    for c in ('A', 'core', 'B', 'nobody'):
        case('Delete Device of %s' % c, 'topologydevice.delete', [str(pick[c][0])], 'Manage topology + write evidence on the Device', writable[c])
    # a manual Device made by lab143-a, then lab143-a and lab143-b update and delete it
    for user, allowed in ((a, True), (users['b'], False)):
        ok, answer = call(a, 'topologydevice.create', [{'sysname': 'lab-manual-a', 'device_class': '2'}])
        if user is a:
            record('create a manual Device', a['name'], 'topologydevice.create', ok, answer, 'Manage topology', True)
        new_id = answer['deviceids'][0] if ok else '0'
        ok2, answer2 = call(user, 'topologydevice.update', [{'deviceid': new_id, 'sysname': 'lab-manual-renamed'}])
        record('update the manual Device created by lab143-a', user['name'], 'topologydevice.update', ok2, answer2, 'Manage topology + write evidence (the creator, §3.2)', allowed)
        ok3, answer3 = call(user, 'topologydevice.delete', [new_id])
        record('delete the manual Device created by lab143-a', user['name'], 'topologydevice.delete', ok3, answer3, 'Manage topology + write evidence (the creator, §3.2)', allowed)
        W.restore(dump)
finally:
    S.teardown(state)

print('| # | call | user | method | result | rule (access spec §4) | verdict |')
print('|---|---|---|---|---|---|---|')
for i, r in enumerate(rows, 1):
    print('| %d | %s | %s | %s | %s | %s | %s |' % (i, r[0], r[1], r[2], r[3], r[5], r[6]))
print('\n%d calls; %d as the rule, %d differ' % (len(rows), sum(r[6] == 'as the rule' for r in rows), failed))
for r in rows:
    if r[6] == 'DIFFERS':
        print('  %s / %s: %s' % (r[0], r[1], r[4]))
sys.exit(1 if failed else 0)
