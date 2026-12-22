#!/usr/bin/env python3
"""server/055 part 4 (UI spec 0.16 §12.12): the state block, through `topology.crawl.state` with a session.
Checked: no block data without a topology rule; a rule made by the dialog is listed with its links, the counts by reason (the rows of topo_crawl_target) with the Devices of each count, the hosts it made (tag
topology.crawl with the rule), running when a host was found in the last delay and idle when not; "Keep discovering" on: a run with no target does not stop the rule; off: a run after the last "Discover" that took
no target disables the rule and the block says "finished", a run that took a target does not, rows from before the last "Discover" do not; the rule is an ordinary rule (status disabled by the page only).
Needs ZBX_TOKEN. Makes users, a group, a start host, rules, an action and rows of topo_crawl_target with the prefix lab055s and removes them in a `finally`.
"""
import json, os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
from zapi import *   # noqa: E402

if not os.environ.get('ZBX_TOKEN'):
    print('ZBX_TOKEN is needed')
    sys.exit(2)
api = Api(os.environ['ZBX_TOKEN'])
failed = checks = 0
PREFIX = 'lab055s'
NAME = 'Topology: discover '


def check(condition, text, detail=None):
    global failed, checks
    checks += 1
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)[:600]))
    failed += 0 if condition else 1


def sqlx(q):
    subprocess.run(['mysql', '-uzabbix', 'zabbix', '-e', q], capture_output=True, text=True, check=True)


def cleanup():
    for a in api.call('action.get', {'output': ['actionid'], 'filter': {'eventsource': 1}, 'search': {'name': NAME + '10.216.'}, 'startSearch': True}):
        api.try_call('action.delete', [a['actionid']])
    for r in api.call('drule.get', {'output': ['druleid'], 'search': {'name': NAME + '10.216.'}, 'startSearch': True}):
        api.try_call('drule.delete', [r['druleid']])
    for h in api.call('host.get', {'output': ['hostid'], 'search': {'host': PREFIX}, 'startSearch': True}):
        api.try_call('host.delete', [h['hostid']])
    for u in api.call('user.get', {'output': ['userid'], 'search': {'username': PREFIX}, 'startSearch': True}):
        api.try_call('user.delete', [u['userid']])
    for g in api.call('hostgroup.get', {'output': ['groupid'], 'search': {'name': PREFIX}, 'startSearch': True}):
        api.try_call('hostgroup.delete', [g['groupid']])


def rule(state, name):
    found = [r for r in state.get('rules', []) if r['name'] == name]
    return found[0] if found else None


cleanup()
try:
    group = api.call('hostgroup.create', {'name': PREFIX + '-g'})['groupids'][0]
    template = api.call('template.get', {'output': ['templateid'], 'filter': {'name': 'Topology by SNMP'}})[0]['templateid']
    ug = api.call('usergroup.get', {'output': ['usrgrpid'], 'filter': {'name': 'Zabbix administrators'}})[0]['usrgrpid']
    pw = password()
    api.call('user.create', {'username': PREFIX + '-super', 'passwd': pw, 'roleid': '3', 'usrgrps': [{'usrgrpid': ug}]})
    start = api.call('host.create', {'host': PREFIX + '-start', 'groups': [{'groupid': group}], 'templates': [{'templateid': template}],
                                      'interfaces': [{'type': 2, 'main': 1, 'useip': 1, 'ip': '10.216.77.10', 'dns': '', 'port': '161', 'details': {'version': 2, 'bulk': 1, 'community': 'commS'}}]})['hostids'][0]
    S = Session(PREFIX + '-super', pw)
    devices = [r[0] for r in [l.split('\t') for l in subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', "select id from topo_nodes where type='device' order by id limit 4"], capture_output=True, text=True).stdout.splitlines()]]
    check(len(devices) == 4, 'the stand has 4 Devices to count', devices)

    print('=== a rule that keeps discovering ===')
    st = S.json('topology.crawl.state')
    check('rules' in st and not [r for r in st['rules'] if r['name'].startswith(NAME + '10.216.')], 'no rule of this check yet', st)
    r = S.post('topology.crawl.discover', {'start_hostid': start, 'subnets': '10.216.77.0/24', 'groupid': group, 'templateid': template, 'keep': '1'})
    druleid = r['result']['druleid']
    name = NAME + '10.216.77.0/24'
    now = int(time.time())
    for dev, address, reason in ((devices[0], '10.216.77.1', 'target'), (devices[1], '10.216.77.2', 'target'), (devices[2], '', 'has_host'), (devices[3], '', 'duplicate')):
        sqlx("insert into topo_crawl_target (druleid, deviceid, address, reason, clock) values (%s, %s, %s, '%s', %d)" % (druleid, dev, "'%s'" % address if address else 'NULL', reason, now + 5))
    st = S.json('topology.crawl.state')
    rl = rule(st, name)
    check(rl is not None and rl['druleid'] == druleid and rl['iprange'] == '10.216.77.0/24', 'the rule is listed', st)
    by = {x['reason']: x for x in (rl or {}).get('reasons', [])}
    check([x['reason'] for x in rl['reasons']] == ['target', 'has_host', 'duplicate'], 'the reasons in the order of the table', rl['reasons'])
    check(by['target']['count'] == 2 and sorted(by['target']['deviceids']) == sorted(devices[:2]) and by['has_host']['deviceids'] == [devices[2]], 'counts and the Devices of each', by)
    check(rl['hosts'] == 0 and rl['state'] == 'idle' and rl['actionid'] and rl['rule_url'].startswith('zabbix.php?') and rl['action_url'].startswith('zabbix.php?'), 'no host yet, idle, links to the rule and the action', rl)
    h = api.call('host.create', {'host': PREFIX + '-made', 'groups': [{'groupid': group}], 'tags': [{'tag': 'topology.crawl', 'value': druleid}]})['hostids'][0]
    sqlx("insert into dhosts (dhostid, druleid, status, lastup, lastdown) values (9055201, %s, 0, %d, 0)" % (druleid, int(time.time())))
    rl = rule(S.json('topology.crawl.state'), name)
    check(rl['hosts'] == 1 and rl['state'] == 'running' and abs(rl['last_cycle'] - int(time.time())) < 30, 'a host made with the tag, a cycle in the last delay: running', rl)
    sqlx("delete from dhosts where dhostid = 9055201")
    sqlx("delete from topo_crawl_target where druleid = %s and reason = 'target'" % druleid)
    rl = rule(S.json('topology.crawl.state'), name)
    check(rl['state'] != 'finished' and api.call('drule.get', {'output': ['status'], 'druleids': [druleid]})[0]['status'] == '0', 'keep on: a run with no target does not stop the rule', rl)

    print('=== a rule that does not keep discovering ===')
    r = S.post('topology.crawl.discover', {'start_hostid': start, 'subnets': '10.216.78.0/24', 'groupid': group, 'templateid': template, 'keep': '0'})
    d2 = r['result']['druleid']
    name2 = NAME + '10.216.78.0/24'
    sqlx("insert into topo_crawl_target (druleid, deviceid, address, reason, clock) values (%s, %s, '10.216.78.1', 'target', %d)" % (d2, devices[0], int(time.time()) + 5))
    rl = rule(S.json('topology.crawl.state'), name2)
    check(rl['state'] != 'finished' and api.call('drule.get', {'output': ['status'], 'druleids': [d2]})[0]['status'] == '0', 'a run that took a target: the rule goes on', rl)
    sqlx("update topo_crawl_target set reason = 'has_host' where druleid = %s" % d2)
    rl = rule(S.json('topology.crawl.state'), name2)
    check(rl['state'] == 'finished' and api.call('drule.get', {'output': ['status'], 'druleids': [d2]})[0]['status'] == '1', 'a run with no target: the rule is disabled, the block says finished', rl)
    rl = rule(S.json('topology.crawl.state'), name2)
    check(rl['state'] == 'finished', 'it stays finished on the next read', rl)
    r = S.post('topology.crawl.discover', {'start_hostid': start, 'subnets': '10.216.78.0/24', 'groupid': group, 'templateid': template, 'keep': '0'})
    sqlx("update topo_crawl_target set clock = %d where druleid = %s" % (int(time.time()) - 600, d2))
    rl = rule(S.json('topology.crawl.state'), name2)
    check(r['result']['druleid'] == d2 and rl['state'] != 'finished' and api.call('drule.get', {'output': ['status'], 'druleids': [d2]})[0]['status'] == '0',
          'another Discover starts it again, and the rows of the run before it do not stop it', rl)
finally:
    cleanup()

print('%d checks, %d failed' % (checks, failed))
sys.exit(1 if failed else 0)
