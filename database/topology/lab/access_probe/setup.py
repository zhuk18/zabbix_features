import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from zapi import *

api = Api(os.environ['ZBX_TOKEN'])
PREFIX = 'lab143-'      # task 185 (D92): every host group, user, user group and token of this package has this prefix; the clean-up deletes only names that start with it (scenario M1 uses lab-*, the scripts of tasks 165 and 166 lab165 and lab166)
A = ['SW16-09-ACC-2530-48G', 'SW17-09-ACC-2530-48G', 'SW18-09-ACC-2530-48G']
B = ['SW20-07-ACC-2530-48G', 'SW21-07-ACC-2530-48G', 'SW22-07-ACC-2530-48G']
CORE = ['SW12-10-CORE-6000-48G', 'SW15-10-POE-6000-24G', 'zbx-office-gw1', 'zbx-office-gw2']


def setup():
    """Returns {'groups': {...}, 'users': {...}} ; tokens and passwords only in the returned memory structure."""
    hosts = {h['host']: h for h in api.call('host.get', {'output': ['hostid', 'host'], 'selectHostGroups': ['groupid']})}
    state = {'orig_groups': {h['host']: sorted(g['groupid'] for g in h['hostgroups']) for h in hosts.values()}, 'hosts': {n: hosts[n]['hostid'] for n in A + B + CORE}}
    gid = {}
    for name in (PREFIX + 'tenant-a', PREFIX + 'tenant-b', PREFIX + 'core'):
        gid[name] = api.call('hostgroup.create', {'name': name})['groupids'][0]
    state['groups'] = gid
    for names, group in ((A, PREFIX + 'tenant-a'), (B, PREFIX + 'tenant-b'), (CORE, PREFIX + 'core')):
        api.call('host.massadd', {'hosts': [{'hostid': hosts[n]['hostid']} for n in names], 'groups': [{'groupid': gid[group]}]})
    ug = {}
    ug['a'] = api.call('usergroup.create', {'name': PREFIX + 'ug-a', 'hostgroup_rights': [{'id': gid[PREFIX + 'tenant-a'], 'permission': 3}, {'id': gid[PREFIX + 'core'], 'permission': 2}]})['usrgrpids'][0]
    ug['b'] = api.call('usergroup.create', {'name': PREFIX + 'ug-b', 'hostgroup_rights': [{'id': gid[PREFIX + 'tenant-b'], 'permission': 3}, {'id': gid[PREFIX + 'core'], 'permission': 2}]})['usrgrpids'][0]
    ug['s'] = api.call('usergroup.create', {'name': PREFIX + 'ug-s'})['usrgrpids'][0]
    state['usergroups'] = ug
    users = {}
    for key, roleid in (('a', '2'), ('b', '2'), ('s', '3')):
        pw = password()
        uid = api.call('user.create', {'username': PREFIX + key, 'passwd': pw, 'roleid': roleid, 'usrgrps': [{'usrgrpid': ug[key]}]})['userids'][0]
        tid = api.call('token.create', {'name': PREFIX + 'token-' + key, 'userid': uid})['tokenids'][0]
        tok = api.call('token.generate', [tid])[0]['token']
        users[key] = {'userid': uid, 'name': PREFIX + key, 'password': pw, 'tokenid': tid, 'token': tok}
    state['users'] = users
    return state


def teardown(state):
    errors = []
    def tr(f):
        try:
            f()
        except Exception as e:
            errors.append(str(e)[:150])
    for u in state.get('users', {}).values():
        tr(lambda u=u: api.call('token.delete', [u['tokenid']]))
        tr(lambda u=u: api.call('user.delete', [u['userid']]))
    for g in state.get('usergroups', {}).values():
        tr(lambda g=g: api.call('usergroup.delete', [g]))
    hosts = state.get('hosts', {})
    gids = list(state.get('groups', {}).values())
    if hosts and gids:
        tr(lambda: api.call('host.massremove', {'hostids': list(hosts.values()), 'groupids': gids}))
    if gids:
        tr(lambda: api.call('hostgroup.delete', gids))
    return errors


def leftovers():
    out = []
    out += [g['name'] for g in api.call('hostgroup.get', {'output': ['name'], 'search': {'name': PREFIX}, 'startSearch': True})]
    out += [u['username'] for u in api.call('user.get', {'output': ['username'], 'search': {'username': PREFIX}, 'startSearch': True})]
    out += [g['name'] for g in api.call('usergroup.get', {'output': ['name'], 'search': {'name': PREFIX + 'ug'}, 'startSearch': True})]
    out += [t['name'] for t in api.call('token.get', {'output': ['name'], 'search': {'name': PREFIX + 'token'}, 'startSearch': True})]
    return out


def cleanup_by_name():
    errors = []
    def tr(f):
        try:
            f()
        except Exception as e:
            errors.append(str(e)[:150])
    for t in api.call('token.get', {'output': ['tokenid'], 'search': {'name': PREFIX + 'token'}, 'startSearch': True}):
        tr(lambda t=t: api.call('token.delete', [t['tokenid']]))
    for u in api.call('user.get', {'output': ['userid'], 'search': {'username': PREFIX}, 'startSearch': True}):
        tr(lambda u=u: api.call('user.delete', [u['userid']]))
    for g in api.call('usergroup.get', {'output': ['usrgrpid'], 'search': {'name': PREFIX + 'ug'}, 'startSearch': True}):
        tr(lambda g=g: api.call('usergroup.delete', [g['usrgrpid']]))
    for g in api.call('hostgroup.get', {'output': ['groupid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        tr(lambda g=g: api.call('hostgroup.delete', [g['groupid']]))
    return errors
