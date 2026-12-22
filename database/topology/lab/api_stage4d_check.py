#!/usr/bin/env python3
"""Task 171 (D54; API spec 0.21 §4.1, §5.1, §10.1; access spec §3.12; C-291, C-294), on R1, by API token: part 1 (`association_type` of a hidden host, `filter` on `stale`), and the script
`lab/create_hosts.py` as Admin A (Manage topology, read-write on one host group) and as Super admin: the dry-run list, the real run, a reconciliation, the script again (creates nothing).
Needs ZBX_TOKEN and R1 (restore R1 with --reset afterwards: the script makes hosts and associations). Makes groups, a user group, users, a role, tokens and the hosts of the script and removes
them in a `finally`. Tokens and passwords stay in memory. Exit code 1 when a check fails."""
import json, os, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
from zapi import *   # noqa: E402

if not os.environ.get('ZBX_TOKEN'):
    print('ZBX_TOKEN is needed')
    sys.exit(2)
api = Api(os.environ['ZBX_TOKEN'])
failed = checks = 0
PREFIX = 'lab171'
A = ['SW16-09-ACC-2530-48G', 'SW17-09-ACC-2530-48G', 'SW18-09-ACC-2530-48G']


def check(condition, text, detail=None):
    global failed, checks
    checks += 1
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)[:420]))
    failed += 0 if condition else 1


def sql(q):
    return [l.split('\t') for l in subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', q], capture_output=True, text=True, check=True).stdout.splitlines() if l]


def script(token, groupid, *extra):
    p = subprocess.run([sys.executable, os.path.join(HERE, 'create_hosts.py'), '--groupid', groupid, *extra], capture_output=True, text=True, env=dict(os.environ, ZBX_TOKEN=token))
    return p.returncode, [l.split('\t') for l in p.stdout.splitlines()], p.stderr


sys.path.insert(0, HERE)


def run_reconciliation():
    # the C run of the server, requested and waited for as the runner does it (task 240_fix; the PHP executor is frozen, D109)
    from labsim import model, runner
    try:
        return runner.run_ingest(model.load_lab(None).settings, timeout=300)['status'] == 'done'
    except model.LabError as e:
        print('    run: %s' % e)
        return False


_admin_role = []


def admin_role():
    """An Admin-type role with API access and the rule manage_topology on, made for this script and removed by cleanup(): the stock Admin role of a database has no API access (D144 item 5)."""
    if not _admin_role:
        _admin_role.append(api.call('role.create', {'name': PREFIX + '-admin-on', 'type': 2, 'rules': {'api.access': 1, 'api.mode': 0, 'actions': [{'name': 'manage_topology', 'status': '1'}]}})['roleids'][0])
    return _admin_role[0]


def cleanup():
    # every host the script made is deleted first: its hosts have the sysname-made names; the ids are tracked in `made` (task 176: they were deleted after the host groups, so a group that
    # still had one of them was not deleted and stayed)
    for hid in made:
        api.try_call('host.delete', [hid])
    for h in api.call('host.get', {'output': ['hostid'], 'search': {'host': PREFIX}, 'startSearch': True}):
        api.try_call('host.delete', [h['hostid']])
    for t in api.call('token.get', {'output': ['tokenid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('token.delete', [t['tokenid']])
    for u in api.call('user.get', {'output': ['userid'], 'search': {'username': PREFIX}, 'startSearch': True}):
        api.try_call('user.delete', [u['userid']])
    for r in api.call('role.get', {'output': ['roleid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('role.delete', [r['roleid']])
    for g in api.call('usergroup.get', {'output': ['usrgrpid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('usergroup.delete', [g['usrgrpid']])
    for g in api.call('hostgroup.get', {'output': ['groupid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('hostgroup.delete', [g['groupid']])


made = []
cleanup()
try:
    hosts = {h['host']: h['hostid'] for h in api.call('host.get', {'output': ['hostid', 'host']})}
    before_hosts = set(hosts.values())
    ga = api.call('hostgroup.create', {'name': PREFIX + '-a'})['groupids'][0]
    gs = api.call('hostgroup.create', {'name': PREFIX + '-s'})['groupids'][0]
    gh = api.call('hostgroup.create', {'name': PREFIX + '-hidden'})['groupids'][0]
    api.call('host.massadd', {'hosts': [{'hostid': hosts[n]} for n in A], 'groups': [{'groupid': ga}]})
    ug = api.call('usergroup.create', {'name': PREFIX + '-ug', 'hostgroup_rights': [{'id': ga, 'permission': 3}]})['usrgrpids'][0]
    password = secrets.token_urlsafe(18) + 'aA1!'
    uid = api.call('user.create', {'username': PREFIX + '-a', 'passwd': password, 'roleid': admin_role(), 'usrgrps': [{'usrgrpid': ug}]})['userids'][0]
    tok = api.call('token.generate', [api.call('token.create', {'name': PREFIX + '-token', 'userid': uid})['tokenids'][0]])[0]['token']

    print('=== part 1: association_type of a hidden host, filter on stale ===')
    all_free = api.call('topologydevice.get', {'output': ['deviceid', 'mgmt_ip'], 'filter': {'association_type': 0}})
    check(len(all_free) > 0 and all(d['deviceid'] for d in all_free), 'filter association_type 0: the Devices without a host (%d)' % len(all_free))
    check(len(api.call('topologydevice.get', {'output': ['deviceid'], 'filter': {'stale': 0}})) + len(api.call('topologydevice.get', {'output': ['deviceid'], 'filter': {'stale': 1}})) == len(api.call('topologydevice.get', {'output': ['deviceid']})), 'filter stale 0 and stale 1 together are all Devices')
    check(len(api.call('topologydevice.get', {'output': ['deviceid'], 'filter': {'device_class': 2, 'source': 0}})) > 0, 'filter on device_class and source (integers given as numbers)')
    a_free = api.call('topologydevice.get', {'output': ['deviceid', 'mgmt_ip'], 'filter': {'association_type': 0, 'stale': 0}, 'selectAddresses': 'extend'}, token=tok)
    check(len(a_free) > 0, 'A sees Devices without a host (%d)' % len(a_free))
    # a Device that A sees, with a host that A can not read: Super makes it
    victim = a_free[0]['deviceid']
    hh = api.call('host.create', {'host': PREFIX + '-hidden-host', 'groups': [{'groupid': gh}]})['hostids'][0]
    api.call('topologydevice.update', [{'deviceid': victim, 'hostid': hh}])
    d = api.call('topologydevice.get', {'deviceids': [victim], 'output': ['deviceid', 'hostid', 'proxyid', 'association_type']}, token=tok)
    check(d and d[0]['hostid'] == '0' and d[0]['proxyid'] == '0' and d[0]['association_type'] == '3', 'C-291 (API): a Device with a host A can not read: association_type 3, hostid 0, proxyid 0', d)
    check(victim not in {x['deviceid'] for x in api.call('topologydevice.get', {'output': ['deviceid'], 'filter': {'association_type': 0}}, token=tok)}, 'and it is not in the list of Devices without a host')

    print('=== the script as A (read-write on one host group) ===')
    rc, dry, err = script(tok, ga, '--dry-run')
    would = [r for r in dry if r[4] == 'would create']
    check(rc == 0 and would and victim not in {r[0] for r in dry}, 'dry-run: lists what it would do (%d), nothing about the Device with the hidden host' % len(would), err)
    check(len(api.call('host.get', {'output': ['hostid']})) == len(before_hosts) + 1, 'the dry-run created nothing')
    rc, real, err = script(tok, ga)
    created = [r for r in real if r[4].startswith('created host')]
    for r in created:
        made.append(r[4].split()[2])
    check(rc == 0 and len(created) == len(would) and created, 'the real run creates a host for each Device of the dry-run list (%d)' % len(created), [real[:3], err])
    ok_poller = all(r[2] == 'server' for r in created)
    check(ok_poller, 'the poller of each host is the poller of its reporter (server in this lab)')
    for r in real:
        print('    ' + '\t'.join(r))
    free_after = api.call('topologydevice.get', {'output': ['deviceid'], 'filter': {'association_type': 0, 'stale': 0}}, token=tok)
    ids_created = {r[0] for r in created}
    assoc = api.call('topologydevice.get', {'deviceids': sorted(ids_created), 'output': ['deviceid', 'hostid', 'association_type']}, token=tok)
    check(all(x['association_type'] == '3' and x['hostid'] != '0' for x in assoc) and len(assoc) == len(created), 'each Device is associated with its new host (manual)', assoc[:2])
    devs0 = sql("select count(*) from topo_nodes where type = 'device'")[0][0]
    check(run_reconciliation(), 'a reconciliation runs')
    check(sql("select count(*) from topo_nodes where type = 'device'")[0][0] == devs0, 'after the run each Device is still one node (%s)' % devs0)
    rc, again, err = script(tok, ga)
    check(rc == 0 and not [r for r in again if r[4].startswith('created')], 'the second pass creates nothing', again[:3])

    print('=== the script as Super admin ===')
    rc, dry, err = script(os.environ['ZBX_TOKEN'], gs, '--dry-run')
    would = [r for r in dry if r[4] == 'would create']
    reasons = sorted({r[4].split(':')[0] + ':' + r[4].split(':')[1][:30] for r in dry if r[4].startswith('skipped')})
    print('    skip reasons:', reasons)
    rc, real, err = script(os.environ['ZBX_TOKEN'], gs)
    created = [r for r in real if r[4].startswith('created host')]
    made.extend(r[4].split()[2] for r in created)
    print('    would %d, created %d; real lines that are not created or no-address:' % (len(would), len(created)), [r for r in real if not r[4].startswith('created') and 'no address' not in r[4]][:6])
    check(rc == 0 and len(created) == len(would) and created, 'Super admin: a host for each fresh Device (%d), the rest skipped with a reason' % len(created), [real[:3], err])
    check(all(r[4].startswith(('created', 'skipped')) for r in real), 'no line fails')
    check(run_reconciliation(), 'a reconciliation runs')
    rc, again, err = script(os.environ['ZBX_TOKEN'], gs)
    check(rc == 0 and not [r for r in again if r[4].startswith('created')], 'the second pass creates nothing', again[:3])
    check(sql("select count(*) from topo_nodes where type = 'device'")[0][0] == devs0, 'still one node per Device (%s)' % devs0)
finally:
    cleanup()
left = [h['host'] for h in api.call('host.get', {'output': ['host'], 'search': {'host': PREFIX}, 'startSearch': True})]
check(not left, 'no check host is left', left)
print('\nthe hosts of the script are deleted; restore R1 with --reset (the associations stay in topo_nodes until then)')
print('%s' % ('%d of %d check(s) FAILED' % (failed, checks) if failed else 'ALL OK (%d checks)' % checks))
sys.exit(1 if failed else 0)
