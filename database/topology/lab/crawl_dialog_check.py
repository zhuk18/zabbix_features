#!/usr/bin/env python3
"""server/055 part 3 (UI spec 0.16 §12.12, FR-C O-19): the dialog "Discover network", through the controllers of the page with a session (`topology.crawl.options`, `topology.crawl.discover`).
Checked: the options (groups, templates, the default "Topology by SNMP", the hosts that have it with their address and /24); "Discover" from a host makes the rule (topology mode, the allowed subnets,
enabled, one SNMP check with the credentials of the host's interface) and its action (conditions this rule and status up; add host, add to the group, link the template, tag topology.crawl=<rule>), named
"Topology: discover <subnets>"; the same subnets again (in another order) update the same rule and action, nothing is duplicated; from a host with SNMP fields the rule takes them and the host keeps its own; from an address a new host is made (SNMP interface with the community,
group, template); the undo: a new start host is deleted when the rule fails, a new rule is deleted when the action fails, the status of an old rule comes back when the action update fails; a User type gets nothing.
Needs ZBX_TOKEN (the Super admin of the lab), a web frontend at ZBX_URL. Makes a host group, users, hosts, rules and actions with the prefix lab055d and removes them in a `finally`.
"""
import json, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
from zapi import *   # noqa: E402

if not os.environ.get('ZBX_TOKEN'):
    print('ZBX_TOKEN is needed')
    sys.exit(2)
api = Api(os.environ['ZBX_TOKEN'])
failed = checks = 0
PREFIX = 'lab055d'
NAME = 'Topology: discover '


def check(condition, text, detail=None):
    global failed, checks
    checks += 1
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)[:600]))
    failed += 0 if condition else 1


def cleanup():
    for t in api.call('token.get', {'output': ['tokenid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('token.delete', [t['tokenid']])
    for a in api.call('action.get', {'output': ['actionid'], 'filter': {'eventsource': 1}, 'search': {'name': NAME + '10.215.'}, 'startSearch': True}):
        api.try_call('action.delete', [a['actionid']])
    for r in api.call('drule.get', {'output': ['druleid'], 'search': {'name': NAME + '10.215.'}, 'startSearch': True}):
        api.try_call('drule.delete', [r['druleid']])
    for h in api.call('host.get', {'output': ['hostid'], 'search': {'host': [PREFIX, '10.215.']}, 'searchByAny': True, 'startSearch': True}):
        api.try_call('host.delete', [h['hostid']])
    for u in api.call('user.get', {'output': ['userid'], 'search': {'username': PREFIX}, 'startSearch': True}):
        api.try_call('user.delete', [u['userid']])
    for g in api.call('hostgroup.get', {'output': ['groupid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('hostgroup.delete', [g['groupid']])
    for r in api.call('role.get', {'output': ['roleid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('role.delete', [r['roleid']])


def rules(subnets=None):
    found = api.call('drule.get', {'output': ['druleid', 'name', 'iprange', 'status', 'target_type'], 'selectDChecks': 'extend', 'search': {'name': NAME + '10.215.'}, 'startSearch': True})
    return found if subnets is None else [r for r in found if r['name'] == NAME + subnets]


def actions(name=None):
    found = api.call('action.get', {'output': ['actionid', 'name', 'status'], 'filter': {'eventsource': 1}, 'search': {'name': NAME + '10.215.'}, 'startSearch': True, 'selectOperations': 'extend', 'selectFilter': 'extend'})
    return found if name is None else [a for a in found if a['name'] == name]


cleanup()
try:
    print('=== the lab: a group, a Super admin with a password, a User, a start host ===')
    group = api.call('hostgroup.create', {'name': PREFIX + '-g'})['groupids'][0]
    templates = api.call('template.get', {'output': ['templateid'], 'filter': {'name': 'Topology by SNMP'}})
    check(bool(templates), 'the template "Topology by SNMP" exists', templates)
    template = templates[0]['templateid']
    super_role = api.call('role.get', {'output': ['roleid'], 'filter': {'type': 3}})[0]['roleid']
    user_role = api.call('role.create', {'name': PREFIX + '-user', 'type': 1, 'rules': {'api.access': 1, 'api.mode': 0}})['roleids'][0]
    pw_s, pw_u = password(), password()
    api.call('user.create', {'username': PREFIX + '-super', 'passwd': pw_s, 'roleid': super_role, 'usrgrps': [{'usrgrpid': api.call('usergroup.get', {'output': ['usrgrpid'], 'filter': {'name': 'Zabbix administrators'}})[0]['usrgrpid']}]})
    api.call('user.create', {'username': PREFIX + '-user', 'passwd': pw_u, 'roleid': user_role, 'usrgrps': [{'usrgrpid': api.call('usergroup.get', {'output': ['usrgrpid'], 'filter': {'name': 'Zabbix administrators'}})[0]['usrgrpid']}]})
    start = api.call('host.create', {'host': PREFIX + '-start', 'groups': [{'groupid': group}], 'templates': [{'templateid': template}],
                                      'interfaces': [{'type': 2, 'main': 1, 'useip': 1, 'ip': '10.215.77.10', 'dns': '', 'port': '161', 'details': {'version': 2, 'bulk': 1, 'community': 'commA'}}]})['hostids'][0]
    S = Session(PREFIX + '-super', pw_s)
    U = Session(PREFIX + '-user', pw_u)

    print('=== the options ===')
    o = S.json('topology.crawl.options')
    check(any(g['id'] == group for g in o.get('groups', [])), 'the host group is offered', o)
    check(o.get('default_template') == template, 'the default template is "Topology by SNMP"', o.get('default_template'))
    mine = [h for h in o.get('hosts', []) if h['id'] == start]
    check(mine and mine[0]['address'] == '10.215.77.10' and mine[0]['subnet'] == '10.215.77.0/24', 'the start host is offered with its address and the /24', mine)
    u = U.json('topology.crawl.options')
    check('groups' not in u, 'a User type gets no options', u)

    print('=== Discover from a host ===')
    r = S.post('topology.crawl.discover', {'start_hostid': start, 'subnets': '10.215.77.0/24,10.215.78.0/24', 'groupid': group, 'templateid': template})
    res = r.get('result', {})
    check(res and not res['host_created'] and res['rule_created'] and res['action_created'], 'a rule and an action are made, no host', r)
    name = NAME + '10.215.77.0/24,10.215.78.0/24'
    rl = rules('10.215.77.0/24,10.215.78.0/24')
    check(len(rl) == 1 and rl[0]['iprange'] == '10.215.77.0/24,10.215.78.0/24' and rl[0]['target_type'] == '1' and rl[0]['status'] == '0', 'the rule: topology mode, the subnets, enabled', rl)
    dchecks = rl[0]['dchecks'] if rl else []
    check(len(dchecks) == 1 and dchecks[0]['type'] == '11' and dchecks[0]['snmp_community'] == 'commA' and dchecks[0]['key_'] == '1.3.6.1.2.1.1.5.0' and dchecks[0]['uniq'] == '1', 'the check: SNMPv2 sysName.0 with the community of the host, unique', dchecks)
    ac = actions(name)
    check(len(ac) == 1 and ac[0]['status'] == '0', 'the action with the same name, enabled', ac)
    if ac and rl:
        conds = sorted((c['conditiontype'], c['operator'], c['value']) for c in ac[0]['filter']['conditions'])
        check(conds == sorted([('18', '0', rl[0]['druleid']), ('10', '0', '0')]), 'conditions: this rule and status up', conds)
        types = sorted(op['operationtype'] for op in ac[0]['operations'])
        check(types == ['13', '2', '4', '6'], 'operations: add host, group, template, tag', types)
        ops = {op['operationtype']: op for op in ac[0]['operations']}
        check(ops['4']['opgroup'][0]['groupid'] == group and ops['6']['optemplate'][0]['templateid'] == template, 'the group and the template of the dialog', ops)
        check(ops['13']['optag'][0]['tag'] == 'topology.crawl' and ops['13']['optag'][0]['value'] == rl[0]['druleid'], 'the tag topology.crawl with the rule', ops['13'])
    druleid, actionid = (rl[0]['druleid'], ac[0]['actionid']) if rl and ac else (None, None)

    print('=== the same subnets again: an update, no copy ===')
    r = S.post('topology.crawl.discover', {'start_hostid': start, 'subnets': '10.215.78.0/24, 10.215.77.0/24', 'groupid': group, 'templateid': template})
    res = r.get('result', {})
    check(res and not res['rule_created'] and not res['action_created'] and res['druleid'] == druleid and res['actionid'] == actionid, 'the same rule and action are updated', r)
    check(len(rules()) == 1 and len(actions()) == 1, 'one rule and one action of this dialog', (rules(), actions()))

    print('=== Discover from a host with other SNMP credentials ===')
    r = S.post('topology.crawl.discover', {'start_hostid': start, 'snmp_version': '2', 'snmp_community': 'commC', 'subnets': '10.215.83.0/24', 'groupid': group, 'templateid': template})
    rl = rules('10.215.83.0/24')
    check(len(rl) == 1 and rl[0]['dchecks'][0]['snmp_community'] == 'commC', 'the rule has the community of the dialog', (r, rl))
    h = api.call('host.get', {'output': ['hostid'], 'hostids': [start], 'selectInterfaces': ['details']})
    check(h[0]['interfaces'][0]['details']['community'] == 'commA', 'the start host keeps its own', h)

    print('=== Discover from an address: a new host ===')
    r = S.post('topology.crawl.discover', {'start_ip': '10.215.79.5', 'snmp_version': '2', 'snmp_community': 'commB', 'subnets': '10.215.79.0/24', 'groupid': group, 'templateid': template})
    res = r.get('result', {})
    check(res and res['host_created'] and res['rule_created'], 'a host, a rule and an action are made', r)
    h = api.call('host.get', {'output': ['hostid', 'host'], 'filter': {'host': '10.215.79.5'}, 'selectInterfaces': ['ip', 'type', 'details'], 'selectHostGroups': ['groupid'], 'selectParentTemplates': ['templateid']})
    check(len(h) == 1 and h[0]['interfaces'][0]['details']['community'] == 'commB' and h[0]['hostgroups'][0]['groupid'] == group and h[0]['parentTemplates'][0]['templateid'] == template,
          'the new host: SNMP interface with the community, the group, the template', h)
    rl = rules('10.215.79.0/24')
    check(len(rl) == 1 and rl[0]['dchecks'][0]['snmp_community'] == 'commB', 'its rule has the community of the dialog', rl)

    print('=== undo ===')
    r = S.post('topology.crawl.discover', {'start_ip': '10.215.81.6', 'snmp_version': '2', 'snmp_community': 'c', 'subnets': 'not-a-subnet', 'groupid': group, 'templateid': template})
    check('error' in r, 'a wrong subnet is refused', r)
    check(not api.call('host.get', {'output': ['hostid'], 'filter': {'host': '10.215.81.6'}}), 'the new start host is deleted again', None)
    check(not rules('not-a-subnet'), 'no rule', None)
    before = (len(rules()), len(actions()))
    r = S.post('topology.crawl.discover', {'start_hostid': start, 'subnets': '10.215.80.0/24', 'groupid': group, 'templateid': '999999999'})
    check('error' in r, 'a template that does not exist is refused by the action', r)
    check((len(rules()), len(actions())) == before and not rules('10.215.80.0/24'), 'the rule made before the failed action is deleted', (rules(), actions()))
    api.call('drule.update', {'druleid': druleid, 'status': 1})
    r = S.post('topology.crawl.discover', {'start_hostid': start, 'subnets': '10.215.77.0/24,10.215.78.0/24', 'groupid': group, 'templateid': '999999999'})
    check('error' in r, 'an update with a wrong template is refused', r)
    rl = rules('10.215.77.0/24,10.215.78.0/24')
    check(len(rl) == 1 and rl[0]['status'] == '1' and len(rl[0]['dchecks']) == 1, 'the old rule has the status it had (disabled) and its check', rl)
    ac = actions(name)
    check(len(ac) == 1 and len(ac[0]['operations']) == 4, 'the old action is as it was', ac)
    u = U.post('topology.crawl.discover', {'start_hostid': start, 'subnets': '10.215.82.0/24', 'groupid': group, 'templateid': template})
    check('result' not in u and not rules('10.215.82.0/24'), 'a User type makes nothing', u)
finally:
    cleanup()

print('%d checks, %d failed' % (checks, failed))
sys.exit(1 if failed else 0)
