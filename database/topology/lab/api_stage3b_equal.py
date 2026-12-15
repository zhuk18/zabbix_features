#!/usr/bin/env python3
"""Task 166: for a Super admin the answer of every new read equals what the prototype gives today, on the data that is loaded now (R1, D1, B1): observations by outcome (topology.observations.get),
the snapshots (topology.snapshots.get), the run and its summary (topology.ingest.status), the duplicate candidates and the contradictions with their hidden neighbors (topology.devices.get), the decisions
(the table: the prototype has no list of them). Prints the counts; exit code 1 on a difference (a finding: the prototype is not changed). `--time` prints the times on B1.
    ZBX_TOKEN=... python3 api_stage3b_equal.py [GROUPNAME_OF_THE_PAGE] [--time]"""
import json, os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
from zapi import *   # noqa: E402

api = Api(os.environ['ZBX_TOKEN'])
args = [a for a in sys.argv[1:] if not a.startswith('--')]
group = args[0] if args else 'Test'
failed = 0
OUT = ['applied', 'device_only', 'shadowed', 'conflict', 'ambiguous', 'old_snapshot', 'port_limit', 'local_port_unresolved']
NUM = {'applied': '0', 'device_only': '1', 'shadowed': '2', 'conflict': '3', 'ambiguous': '4', 'local_port_unresolved': '5', 'old_snapshot': '6', 'port_limit': '7'}


def sql(q):
    return [l.split('\t') for l in subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', q], capture_output=True, text=True, check=True).stdout.splitlines() if l]


def check(c, text, detail=None):
    global failed
    print(('  ok: ' if c else '  FAIL: ') + text + ('' if c else ' ' + json.dumps(detail, default=str)[:300]))
    failed += 0 if c else 1


password = secrets.token_urlsafe(18) + 'aA1!'
ug = api.call('usergroup.create', {'name': 'lab166-eq-ug'})['usrgrpids'][0]
uid = api.call('user.create', {'username': 'lab166-eq', 'passwd': password, 'roleid': '3', 'usrgrps': [{'usrgrpid': ug}]})['userids'][0]
try:
    page = Session('lab166-eq', password)
    if '--no-page' in sys.argv:
        # B1: the prototype's endpoints give at most 5 000 rows an outcome and one scope: compare with the tables, and time
        n_obs = int(sql("select count(*) from topo_observations o join items i on i.itemid = o.itemid and i.status = 0 join topo_lld_snapshot s on s.itemid = o.itemid and s.topology_type = (select tp.kind from topology_prototype tp where tp.itemid = i.itemid and tp.discover = 0) join hosts h on h.hostid = i.hostid and h.status = 0")[0][0])
        got = api.call('topologyobservation.get', {'countOutput': True})
        check(got == str(n_obs), 'observations: %s in the API, %d in the tables' % (got, n_obs))
        for o, n in sql("select outcome, count(*) from topo_observations group by outcome"):
            check(api.call('topologyobservation.get', {'outcomes': [NUM[o]], 'countOutput': True}) == n, 'observations %s: %s' % (o, n))
        check(len(api.call('topologysnapshot.get', {})) == int(sql("select count(*) from items i join hosts h on h.hostid = i.hostid where exists (select 1 from topology_prototype tp where tp.itemid = i.itemid) and i.flags in (1, 4) and h.status in (0, 1)")[0][0]), 'snapshots: every rule')
        check(api.call('topologyrun.get', {})['status'] in ('3', '0', '4'), 'topologyrun.get answers')
        pairs = sum(len(d['duplicatecandidates']) for d in api.call('topologydevice.get', {'selectDuplicateCandidates': 'extend', 'output': ['deviceid']}))
        print('  duplicate candidates in the API: %d pairs' % pairs)
        sys.argv.append('--time')
        args_time = True
    if '--no-page' not in sys.argv:
        t = time.time()
        api_obs = api.call('topologyobservation.get', {'output': ['observationid', 'outcome', 'deviceid', 'linkid', 'hostid']})
        t_obs = time.time() - t
        proto = {}
        for o in OUT:
            proto[o] = page.json('topology.observations.get', **{'outcome[]': o, 'limit': 5000})
        p_ids = {str(r['id']) for o in OUT for r in (proto[o] if isinstance(proto[o], list) else proto[o].get('observations', []))}
        print('observations: API %d; prototype %d' % (len(api_obs), len(p_ids)))
        for o in OUT:
            rows = proto[o] if isinstance(proto[o], list) else proto[o].get('observations', [])
            n_api = len([r for r in api_obs if r['outcome'] == NUM[o]])
            check(len(rows) == n_api, 'observations %s: prototype %d, API %d' % (o, len(rows), n_api))
        check(p_ids == {r['observationid'] for r in api_obs}, 'the observations of the API are the observations of the prototype (the same ids)', [len(p_ids), len(api_obs)])
        snaps = []
        p = 1
        while True:
            r = page.json('topology.snapshots.get', page=p, page_size=1000)
            snaps += r['snapshots']
            if len(snaps) >= r['total']:
                break
            p += 1
        api_snaps = api.call('topologysnapshot.get', {'output': ['itemid', 'state', 'clock']})
        st = {'fresh': '0', 'old': '1', 'not_used': '2', 'none': '3'}
        check({(str(x['itemid']), st[x['state']]) for x in snaps} == {(x['itemid'], x['state']) for x in api_snaps}, 'snapshots: %d rules, the same states' % len(api_snaps))
        status = page.json('topology.ingest.status')
        run = api.call('topologyrun.get', {'selectSummary': True})
        check((status.get('started_at') or 0) == int(run['started_at']) and (status.get('finished_at') or 0) == int(run['finished_at']) and (status.get('summary') or None) == (run['summary'] or None), 'the run and its summary equal topology.ingest.status', [status.get('status'), run['status']])
        dev = page.json('topology.devices.get', **{'groupids[]': sql("select groupid from hstgrp where name = '%s'" % group)[0][0]})
        page_pairs = {(str(d['id']), str(c['device_id'])) for d in dev['devices'] if d['type'] == 'device' for c in d.get('duplicates', [])}
        api_pairs = {(d['deviceid'], c['deviceid']) for d in api.call('topologydevice.get', {'selectDuplicateCandidates': 'extend', 'output': ['deviceid']}) for c in d['duplicatecandidates']}
        page_ids = {str(d['id']) for d in dev['devices'] if d['type'] == 'device'}
        check({p for p in api_pairs if p[0] in page_ids} == page_pairs, 'duplicate candidates: the pairs of the page (%d) are the pairs of the API (%d in all)' % (len(page_pairs), len(api_pairs)), [sorted(page_pairs)[:3], sorted(api_pairs)[:3]])
        contradictions = dev.get('contradictions', [])
        manual = api.call('topologylink.get', {'manual': True, 'selectHiddenNeighbors': 'extend', 'selectAcknowledgments': 'extend', 'output': ['linkid', 'contradiction']})
        by_link = {l['linkid']: l for l in manual}
        ok = True
        for c in contradictions:
            l = by_link.get(str(c['edge_id']))
            hidden = {str(s['hidden_device_id']) for s in c['shadows'] if s['hidden_device_id'] is not None}
            acks = {str(a['device_id']) for a in c['acks']}
            ok = ok and l is not None and l['contradiction'] == ('1' if c['contradicted'] else '2') and {h['deviceid'] for h in l['hiddenneighbors']} == hidden and {a['deviceid'] for a in l['acknowledgments']} == acks
        check(ok, 'contradictions: %d on the page; each manual link has the same state, hidden neighbors and acknowledgments in the API (%d manual links)' % (len(contradictions), len(manual)))
        check(len([l for l in manual if l['contradiction'] != '0']) == len(contradictions), 'no manual link is contradicted in the API that the page does not list', [l['linkid'] for l in manual if l['contradiction'] != '0'])
        dec = api.call('topologydecision.get', {})
        check(len(dec) == int(sql('select count(*) from topo_decision')[0][0]), 'decisions: the %d records of the table' % len(dec))
        # task 167: the Devices that the keys of a record find (the rule of the run) against what the run says: a record that finds no Device is in `decisions_not_applied`, one that finds several in `decisions_ambiguous`
        devices_all = api.call('topologydevice.get', {'output': ['deviceid']})
        if dec and len(devices_all) <= 600:
            found = {r['decisionid']: set() for r in dec}
            for d in devices_all:
                for r in api.call('topologydecision.get', {'deviceids': [d['deviceid']]}):
                    found[r['decisionid']].add(d['deviceid'])
            summary = run['summary'] or {}
            none = sorted(k for k, v in found.items() if not v)
            many = sorted(k for k, v in found.items() if len(v) > 1)
            check(len(summary.get('decisions_not_applied', [])) == len(none) and len(summary.get('decisions_ambiguous', [])) == len(many), 'decision keys: the run lists %d records as not applied and %d as ambiguous; the API finds no Device for %d and several for %d' % (len(summary.get('decisions_not_applied', [])), len(summary.get('decisions_ambiguous', [])), len(none), len(many)), [none, many])
    if '--time' in sys.argv:
        print('times (s), 3 calls:')
        for label, method, params in (('topologyobservation.get all rows', 'topologyobservation.get', {'output': ['observationid']}), ('topologylink.get all links with selectSeverity', 'topologylink.get', {'output': ['linkid'], 'selectSeverity': True})):
            ts = []
            for _ in range(3):
                t = time.time()
                api.call(method, params)
                ts.append(round(time.time() - t, 2))
            print('  Super admin, %s: %s' % (label, ts))
        bench = api.call('hostgroup.get', {'output': ['groupid'], 'filter': {'name': 'lab-bench'}})
        if bench:
            hosts = sorted(h['hostid'] for h in api.call('host.get', {'output': ['hostid'], 'groupids': [bench[0]['groupid']]}))
            half = hosts[::2]
            g = api.call('hostgroup.create', {'name': 'lab166-half'})['groupids'][0]
            api.call('host.massadd', {'hosts': [{'hostid': h} for h in half], 'groups': [{'groupid': g}]})
            ug2 = api.call('usergroup.create', {'name': 'lab166-half-ug', 'hostgroup_rights': [{'id': g, 'permission': 2}]})['usrgrpids'][0]
            u2 = api.call('user.create', {'username': 'lab166-half', 'passwd': secrets.token_urlsafe(18) + 'aA1!', 'roleid': '2', 'usrgrps': [{'usrgrpid': ug2}]})['userids'][0]
            tid = api.call('token.create', {'name': 'lab166-half-token', 'userid': u2})['tokenids'][0]
            token = api.call('token.generate', [tid])[0]['token']
            try:
                for label, method, params in (('topologyobservation.get all rows', 'topologyobservation.get', {'output': ['observationid']}), ('topologylink.get all links with selectSeverity', 'topologylink.get', {'output': ['linkid'], 'selectSeverity': True})):
                    ts = []
                    for _ in range(3):
                        t = time.time()
                        r = api.call(method, params, token=token)
                        ts.append(round(time.time() - t, 2))
                    print('  user who reads %d of %d reporters, %s (%d rows): %s' % (len(half), len(hosts), label, len(r), ts))
            finally:
                api.try_call('token.delete', [tid])
                api.try_call('user.delete', [u2])
                api.try_call('usergroup.delete', [ug2])
                api.try_call('hostgroup.delete', [g])
finally:
    api.try_call('user.delete', [uid])
    api.try_call('usergroup.delete', [ug])
print('\n%s' % ('FAILED' if failed else 'ALL OK'))
sys.exit(1 if failed else 0)
