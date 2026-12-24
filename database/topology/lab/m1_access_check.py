#!/usr/bin/env python3
"""Task 183 part 4 (lab spec 2.45 §9 M1; access control spec §3.2, §3.12, §8, §9 questions 5 and 6): what user A and user B read through the API on the stand m1, after step 0 and after step 1.
Users: `lab-m1-a` reads the host group lab-tenant-a (SA), `lab-m1-b` reads lab-tenant-b (SB); nobody but a Super admin reads lab-core (K). Both are Admin users with an API token; the script makes them, runs
`labsim show M1 --step 0` and `--step 1` (the stand stays up between the steps), reads topologydevice.get, topologylink.get and topologyport.get with each token and compares with the rules of the spec, as
named in the first column of the table that it prints. The expected name and address of the Device of SA that B reads are what SB heard (access control spec §3.12 item 2; lab spec 2.46 M1 step 1), taken from the remote_attrs of SB's observation; a row that fails
is a finding, not a value to adjust (tasks 183, 184).
Needs ZBX_TOKEN (a Super admin), the two lab proxies running, the M1 stand provisioned (labsim --lab stands/m1/lab-m1.yaml provision M1), mysql as `zabbix`. Removes its users, user groups and tokens in a `finally`;
the tokens and the passwords stay in memory. Exit code 1 when a row fails."""
import json, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
from zapi import Api, password  # noqa: E402

LAB = os.path.join(HERE, 'stands', 'm1', 'lab-m1.yaml')
PY = os.environ.get('LABSIM_PYTHON', os.path.expanduser('~/work/labenv/bin/python'))
PREFIX = 'lab-m1'
if not os.environ.get('ZBX_TOKEN'):
    print('ZBX_TOKEN is needed')
    sys.exit(2)
api = Api(os.environ['ZBX_TOKEN'])
rows = []


def row(step, rule, a, b, expected, ok):
    rows.append((step, rule, a, b, expected, ok))


def sql(q):
    out = subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', q], capture_output=True, text=True, check=True).stdout
    return [line.split('\t') for line in out.splitlines() if line]


def labsim(*args):
    r = subprocess.run([PY, '-m', 'labsim', '--lab', LAB] + list(args), cwd=HERE, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError('labsim %s failed:\n%s' % (' '.join(args), (r.stdout + r.stderr)[-1500:]))


def make_users():
    groups = {g['name']: g['groupid'] for g in api.call('hostgroup.get', {'output': ['groupid', 'name'], 'filter': {'name': ['lab-tenant-a', 'lab-tenant-b', 'lab-core']}})}
    if len(groups) != 3:
        raise RuntimeError('the host groups of the stand are missing (provision M1 first): %s' % sorted(groups))
    users = {}
    for key, group in (('a', 'lab-tenant-a'), ('b', 'lab-tenant-b')):
        ug = api.call('usergroup.create', {'name': '%s-ug-%s' % (PREFIX, key), 'hostgroup_rights': [{'id': groups[group], 'permission': 2}]})['usrgrpids'][0]
        uid = api.call('user.create', {'username': '%s-%s' % (PREFIX, key), 'passwd': password(), 'roleid': '2', 'usrgrps': [{'usrgrpid': ug}]})['userids'][0]
        tid = api.call('token.create', {'name': '%s-token-%s' % (PREFIX, key), 'userid': uid})['tokenids'][0]
        users[key] = {'ug': ug, 'uid': uid, 'tid': tid, 'token': api.call('token.generate', [tid])[0]['token']}
    return users


def remove_users():
    for t in api.call('token.get', {'output': ['tokenid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('token.delete', [t['tokenid']])
    for u in api.call('user.get', {'output': ['userid'], 'search': {'username': PREFIX}, 'startSearch': True}):
        api.try_call('user.delete', [u['userid']])
    for g in api.call('usergroup.get', {'output': ['usrgrpid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('usergroup.delete', [g['usrgrpid']])


def view(token, every):
    """The Devices and the links that a token reads. A Device is named by what the Super admin reads (`every`: id -> name), because a user without the host reads another name (§3.12 item 2): the
    Device of SA is named B2 for user B in step 1. `seen` maps that name to what the user reads."""
    devices = api.call('topologydevice.get', {'output': 'extend'}, token=token)
    links = api.call('topologylink.get', {'output': 'extend'}, token=token)
    seen = {every.get(d['deviceid'], '?%s' % d['deviceid']): d for d in devices}
    return seen, every, links


def pairs(links, names, every_device):
    """The links as sorted pairs of Device names, with the state (superseded or not)."""
    out = set()
    for l in links:
        a, b = every_device.get(l['src_deviceid'], '?'), every_device.get(l['dst_deviceid'], '?')
        out.add((tuple(sorted((a, b))), 'superseded' if l['superseded_at'] != '0' else 'active'))
    return out


def check_step(step, users, every, expect):
    """`expect[key]`: {'devices': set of names, 'links': set of ((a, b), state)} that the user reads."""
    seen = {}
    for key in ('a', 'b'):
        seen[key] = view(users[key]['token'], every)
    sup = view(os.environ['ZBX_TOKEN'], every)
    row(step, 'Super admin reads every Device (§3.2)', '-', '-', 'K SA SB A1 B1 B2', set(sup[0]) >= {'K', 'SA', 'SB', 'A1', 'B1', 'B2'})
    for key, who in (('a', 'A'), ('b', 'B')):
        devs, names, links = seen[key]
        got_d, got_l = set(devs), pairs(links, names, every)
        row(step, 'Devices that %s reads (§3.2: an evidence host that %s reads)' % (who, who), ' '.join(sorted(got_d)) if key == 'a' else '', ' '.join(sorted(got_d)) if key == 'b' else '',
            ' '.join(sorted(expect[key]['devices'])), got_d == expect[key]['devices'])
        row(step, 'Links that %s reads (§3.4: both ends visible, a reporter of %s confirmed it)' % (who, who), ' '.join('%s-%s' % p[0] for p in sorted(got_l)) if key == 'a' else '',
            ' '.join('%s-%s' % p[0] for p in sorted(got_l)) if key == 'b' else '', ' '.join('%s-%s' % p[0] for p in sorted(expect[key]['links'])), got_l == expect[key]['links'])
        core = devs.get('K')
        row(step, 'The core as %s reads it: a Device, no host (§3.12 items 1 and 6)' % who, 'hostid=%s association_type=%s' % (core['hostid'], core['association_type']) if core and key == 'a' else '',
            'hostid=%s association_type=%s' % (core['hostid'], core['association_type']) if core and key == 'b' else '', 'hostid=0, association_type not 0', bool(core) and core['hostid'] == '0' and core['association_type'] != '0')
    # an id of the other tenant gives the answer of an id that does not exist (§3.2)
    other = {'a': ['B1', 'B2', 'SB'], 'b': ['A1']}
    for key, who in (('a', 'A'), ('b', 'B')):
        ids = [i for i, n in every.items() if n in other[key]]
        got = api.call('topologydevice.get', {'deviceids': ids, 'output': ['deviceid']}, token=users[key]['token'])
        hidden = {n for n in other[key]} - {names[d['deviceid']] for d in got for names in [every]}
        row(step, 'Devices of the other tenant by id, as %s (§3.2)' % who, 'none' if not got and key == 'a' else ('%d' % len(got) if key == 'a' else ''), 'none' if not got and key == 'b' else ('%d' % len(got) if key == 'b' else ''),
            'none for %s' % ' '.join(sorted(other[key])), not got)
    return seen


def main():
    ok = False
    users = {}
    try:
        users = make_users()
        # step 0
        labsim('show', 'M1', '--step', '0', '--reset')
        devices = api.call('topologydevice.get', {'output': ['deviceid', 'name']})
        every = {d['deviceid']: d['name'] for d in devices}
        both_scopes = {('K', 'SA'), ('K', 'SB')}
        e0 = {'a': {'devices': {'SA', 'K', 'A1'}, 'links': {(('K', 'SA'), 'active'), (('A1', 'SA'), 'active')}},
              'b': {'devices': {'SB', 'K', 'B1', 'B2'}, 'links': {(('K', 'SB'), 'active'), (('B1', 'SB'), 'active'), (('B2', 'SB'), 'active')}}}
        check_step(0, users, every, e0)
        # step 1
        labsim('down')
        labsim('show', 'M1', '--step', '1', '--reset')
        devices = api.call('topologydevice.get', {'output': ['deviceid', 'name']})
        every = {d['deviceid']: d['name'] for d in devices}
        e1 = {'a': e0['a'],
              'b': {'devices': {'SB', 'K', 'B1', 'B2', 'SA'}, 'links': {(('K', 'SB'), 'active'), (('B1', 'SB'), 'active'), (('B2', 'SB'), 'superseded'), (('SA', 'SB'), 'active')}}}
        seen = check_step(1, users, every, e1)
        # question 5 (0.27): B reads the Device of SA, with the name and the addresses that its own reporter heard
        b_sa = seen['b'][0].get('SA')
        sa_id = next((i for i, n in every.items() if n == 'SA'), None)
        # §3.12 item 2 (D91): B reads the name and the addresses that B's own reporter heard: the `remote_attrs` of the observation of SB with this Device (read as the Super admin from topo_link_state)
        heard = [json.loads(r[0]) for r in sql("select o.remote_attrs from topo_link_state o join topo_lld_row w on w.topo_lld_rowid=o.row_id join items i on i.itemid=w.itemid join hosts h on h.hostid=i.hostid where o.device_id=%s and h.host='SB'" % sa_id)]
        want_name, want_ip = (heard[0].get('rem_sysname', ''), heard[0].get('rem_mgmt_ip', '')) if len(heard) == 1 else ('<%d observations of SB>' % len(heard), '')
        row(1, 'B reads the Device of SA with the name and the address that SB heard (§3.12 item 2; lab spec 2.46 M1 step 1)', '', 'name=%s mgmt_ip=%s' % ((b_sa or {}).get('name'), (b_sa or {}).get('mgmt_ip')),
            'name=%s mgmt_ip=%s (remote_attrs of SB)' % (want_name, want_ip), bool(b_sa) and len(heard) == 1 and b_sa['name'] == want_name and b_sa['mgmt_ip'] == want_ip)
        b_b2 = seen['b'][0].get('B2')
        row(1, 'B reads the Device of B2 (the cloned one) with what B\'s reporter heard of it (§3.12 item 2)', '', 'name=%s stale=%s' % ((b_b2 or {}).get('name'), (b_b2 or {}).get('stale')), 'a Device of B2 that B reads', bool(b_b2))
        reporters = sorted(r[0] for r in sql("select distinct h.host from topo_link_state o join topo_lld_row w on w.topo_lld_rowid=o.row_id join items i on i.itemid=w.itemid join hosts h on h.hostid=i.hostid where o.device_id=%s" % sa_id))
        row(1, 'SB is an evidence reporter of the Device of SA (§3.2)', '', 'reporters of SA: %s' % ' '.join(reporters), 'SB among the reporters', 'SB' in reporters)
        # the effects of question 5: a pseudo port, attributes, the write evidence
        ports = [p for p in api.call('topologyport.get', {'output': 'extend', 'deviceids': [sa_id]}, token=users['b']['token'])] if sa_id else []
        row(1, 'Ports of the Device of SA that B reads (§3.3: only the far ports of B\'s visible links)', '', ' '.join(sorted(p['name'] for p in ports)) or 'none', 'none (the link SB:Gi0/3 - SA is a device link: no far port)', not ports)
        ok = True
    finally:
        remove_users()
        try:
            labsim('down')
        except RuntimeError as e:
            print('down failed: %s' % e)
    print('| step | rule | A sees | B sees | expected | result |\n|---|---|---|---|---|---|')
    for step, rule, a, b, exp, good in rows:
        print('| %s | %s | %s | %s | %s | %s |' % (step, rule, a or '-', b or '-', exp, 'pass' if good else 'FAIL'))
    failed = [r for r in rows if not r[5]]
    print('%d rows, %d failed' % (len(rows), len(failed)))
    return 1 if failed or not ok else 0


if __name__ == '__main__':
    sys.exit(main())
