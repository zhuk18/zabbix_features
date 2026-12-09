#!/usr/bin/env python3
"""Task 176 part 2 (API spec 0.24 §4.3; access spec 0.24 §3.4, §3.11; model 2.159 §4.2; C-301, C-302): the cause of a replacement through topologylink.get, on R1, as the Super admin and as
the users of the lab of task 165 (access_probe/setup.py: lab143-a reads tenant-a and core, lab143-b reads tenant-b and core, lab143-s is a Super admin).

  1. C-301, the real cause: the run of R1 step 3 superseded the link of SW15 to the old NA12501003431. As the Super admin: superseded_by = the active link of SW15 that took the port (and
     selectReplacedBy gives it), superseded_reporter = the host SW15, superseded_run = a run id, superseded_userid 0. As lab143-a, who reads SW15 (core): the same.
  2. C-302, a part A can't see (lab step: the cause of that link is set by SQL to a link between two Devices of tenant-b and to the reporter SW20, a host of tenant-b; the tables are restored after):
     lab143-a gets superseded_by 0 and superseded_reporter 0, with superseded_at and the run as before (no placeholder); lab143-b, who sees them, and the Super admin get the values.
  3. C-302, a manual link that took the port (model §9.1): the Super admin of ZBX_UI_USER makes a manual link through the page (topology.ports.link) from the port of SW16 that has a discovered link
     to a free port of SW17 (both tenant-a); the discovered link is superseded with superseded_by = the manual link and the user. The Super admin and lab143-s get superseded_userid = that user; lab143-a,
     an Admin who can't see that user (user.get), gets 0 (access §3.11); superseded_by is visible to lab143-a (both ends visible).
The topology tables are dumped before and restored after each lab step (access_probe/writes.py). Needs R1 after `run R1 --reset` with the code of task 176, ZBX_TOKEN, ZBX_UI_USER, ZBX_UI_PASSWORD
(a Super admin), mysql as the zabbix user. Exit code 1 when a check fails."""
import json, os, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
import setup as S                 # noqa: E402
import writes as W                # noqa: E402
from zapi import Api, Session     # noqa: E402

for v in ('ZBX_TOKEN', 'ZBX_UI_USER', 'ZBX_UI_PASSWORD'):
    if not os.environ.get(v):
        print('%s is needed' % v)
        sys.exit(2)
api = Api(os.environ['ZBX_TOKEN'])
failed = 0
FIELDS = ['linkid', 'superseded_at', 'superseded_by', 'superseded_reporter', 'superseded_run', 'superseded_userid']


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)[:500]))
    failed += 0 if condition else 1


def sql(statement):
    return [l.split('\t') for l in subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', statement], capture_output=True, text=True, check=True).stdout.strip().split('\n') if l]


def link(linkid, token=None):
    ok, answer = api.try_call('topologylink.get', {'linkids': [linkid], 'output': FIELDS, 'selectReplacedBy': ['linkid']}, token=token)
    return answer[0] if ok and answer else None


def host_of(name):
    return sql("select hostid from hosts where host = '%s'" % name)[0][0]


# R1 has two Devices named NA12501003431 (step 3: the access point was replaced by another one with the same name): the old one is the one without an active link
old = sql("select d.id from topo_nodes d where d.type = 'device' and " + W.tj.text('d.attrs', '$.sysname') + " = 'NA12501003431' and not exists (select 1 from topo_edges e join topo_nodes p "
          "on p.id in (e.src_id, e.dst_id) where p.device_id = d.id and e.type = 'physical_link' and " + W.tj.missing('e.attrs', '$.superseded_at') + ")")
check(len(old) == 1, 'R1 has the old NA12501003431 (R1 step 3: the one without an active link)', old)
superseded = sql("select e.id from topo_edges e join topo_nodes p on p.id in (e.src_id, e.dst_id) where p.device_id = %s and e.type = 'physical_link' and " % old[0][0] +
                 W.tj.exists('e.attrs', '$.superseded_at'))[0][0]
sw15, sw20 = host_of('SW15-10-POE-6000-24G'), host_of('SW20-07-ACC-2530-48G')
admin_id = api.call('user.get', {'output': ['userid'], 'filter': {'username': os.environ['ZBX_UI_USER']}})[0]['userid']

state = S.setup()
users = state['users']
dump = W.snapshot()
try:
    print('=== 1. C-301: the cause that the run wrote (R1 step 3) ===')
    sa = link(superseded)
    by = sa['superseded_by'] if sa else '0'
    taker = sql("select " + W.tj.text('d.attrs', '$.sysname') + " from topo_edges e join topo_nodes p on p.id in (e.src_id, e.dst_id) join topo_nodes d on d.id = p.device_id where e.id = %s and d.id <> "
                "(select device_id from topo_nodes where id = (select case when (select device_id from topo_nodes where id = e2.src_id) = %s then e2.dst_id else e2.src_id end from topo_edges e2 where e2.id = %s))"
                % (by, old[0][0], superseded))
    check(sa is not None and sa['superseded_at'] != '0' and by != '0' and sa['superseded_reporter'] == sw15 and len(sa['superseded_run']) >= 8 and sa['superseded_userid'] == '0',
          'Super admin: superseded_by %s (the link to %s), superseded_reporter SW15 (%s), superseded_run %s, no user' % (by, taker, sw15, sa and sa['superseded_run']), sa)
    active = sql("select count(*) from topo_edges where id = %s and " % by + W.tj.missing('attrs', '$.superseded_at'))[0][0] if by != '0' else '0'
    check(active == '1', 'superseded_by is the active link that took the port', active)
    check(sa is not None and (sa.get('replacedby') or {}).get('linkid') == by, 'selectReplacedBy gives the link of superseded_by', sa)
    a = link(superseded, users['a']['token'])
    check(a is not None and {k: a[k] for k in FIELDS} == {k: sa[k] for k in FIELDS}, 'lab143-a (reads SW15 and NA12502000654 through core): the same cause', a)

    print('=== 2. C-302: a link and a reporter that lab143-a can\'t see (lab step: the cause set by SQL) ===')
    hidden = sql("select e.id from topo_edges e join topo_nodes s on s.id = e.src_id join topo_nodes t on t.id = e.dst_id join topo_nodes ds on ds.id = s.device_id join topo_nodes dt on dt.id = t.device_id "
                 "join topo_nodes hs on hs.id = ds.represented_by_node_id join topo_nodes ht on ht.id = dt.represented_by_node_id where e.type = 'physical_link' and " + W.tj.missing('e.attrs', '$.superseded_at') +
                 " and hs.host_ref in (%s) and ht.host_ref in (%s) limit 1" % (','.join(host_of(n) for n in S.B), ','.join(host_of(n) for n in S.B)))
    check(len(hidden) == 1, 'R1 has a link between two Devices of tenant-b (hidden from lab143-a)', hidden)
    subprocess.run(['mysql', '-uzabbix', 'zabbix', '-e', "update topo_edges set attrs = json_set(attrs, '$.superseded_by', %s, '$.superseded_reporter', %s) where id = %s" % (hidden[0][0], sw20, superseded)], check=True)
    sa, a, b = link(superseded), link(superseded, users['a']['token']), link(superseded, users['b']['token'])
    check(sa['superseded_by'] == hidden[0][0] and sa['superseded_reporter'] == sw20, 'Super admin: superseded_by %s, superseded_reporter SW20 (%s)' % (hidden[0][0], sw20), sa)
    check(a is not None and a['superseded_by'] == '0' and a['superseded_reporter'] == '0' and a['superseded_at'] == sa['superseded_at'] and a['superseded_run'] == sa['superseded_run']
          and a.get('replacedby') is None, 'lab143-a: superseded_by 0 and superseded_reporter 0 (can\'t see them), superseded_at and the run as before, no replacedby', a)
    check(b is not None and b['superseded_by'] == hidden[0][0] and b['superseded_reporter'] == sw20, 'lab143-b (reads tenant-b): the link and the reporter', b)
    W.restore(dump)

    print('=== 3. C-302: a manual link that took the port, and the user (access §3.11) ===')
    sw16 = sql("select d.id from topo_nodes d join topo_nodes h on h.id = d.represented_by_node_id where h.host_ref = %s" % host_of('SW16-09-ACC-2530-48G'))[0][0]
    sw17 = sql("select d.id from topo_nodes d join topo_nodes h on h.id = d.represented_by_node_id where h.host_ref = %s" % host_of('SW17-09-ACC-2530-48G'))[0][0]
    taken = sql("select e.id, p.id from topo_edges e join topo_nodes p on p.id in (e.src_id, e.dst_id) join topo_nodes o on o.id = case when p.id = e.src_id then e.dst_id else e.src_id end "
                "where e.type = 'physical_link' and p.device_id = %s and o.device_id not in (%s) and " % (sw16, sw17) + W.tj.missing('e.attrs', '$.superseded_at') +
                " and " + W.tj.text('e.attrs', '$.discovered_via') + " <> 'manual' order by e.id limit 1")
    free = W.free_ports(int(sw17))
    check(len(taken) == 1 and free, 'a port of SW16 with a discovered link, and a free port of SW17', [taken, free[:2]])
    web = Session(os.environ['ZBX_UI_USER'], os.environ['ZBX_UI_PASSWORD'])
    answer = web.post('topology.ports.link', {'id': taken[0][1], 'dst_id': str(free[0])})
    manual = str(answer.get('edge_id', '')) if isinstance(answer, dict) else ''
    check(answer.get('success') is True and manual != '', 'the Super admin makes the manual link through the page (edge %s)' % manual, answer)
    sa, s, a = link(taken[0][0]), link(taken[0][0], users['s']['token']), link(taken[0][0], users['a']['token'])
    check(sa['superseded_at'] != '0' and sa['superseded_by'] == manual and sa['superseded_userid'] == admin_id and sa['superseded_run'] == '' and sa['superseded_reporter'] == '0',
          'Super admin: superseded_by the manual link, superseded_userid %s (%s), no run, no reporter' % (admin_id, os.environ['ZBX_UI_USER']), sa)
    check(s is not None and s['superseded_userid'] == admin_id, 'lab143-s (a Super admin): the user', s)
    check(a is not None and a['superseded_by'] == manual and a['superseded_userid'] == '0', 'lab143-a (an Admin who can\'t see that user): superseded_userid 0, the manual link (both ends visible)', a)
finally:
    W.restore(dump)
    errors = S.teardown(state)
    print('the tables are restored; lab users removed%s' % (' (errors: %s)' % errors if errors else ''))
print('\n%s' % ('ALL OK' if not failed else '%d FAILED' % failed))
sys.exit(1 if failed else 0)
