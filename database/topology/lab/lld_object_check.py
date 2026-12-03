#!/usr/bin/env python3
"""Task 174 part 1 (D56 item 2; LLD spec 2.25 §4.3): Zabbix LLD takes the rows of `{"data":[…],"topology":{…}}` and ignores the second key.

One trapper host with two LLD rules (no topology type), each with the same LLD macro path, LLD filter and item prototype. Rule `arr` gets the legacy
bare array, rule `obj` the same rows as `{"data":[…],"topology":{"source":"present","dropped":2}}`. Both must discover the same items (the filter
drops one row, the macro path fills a key part). A third value to `obj` with the same rows and another `topology` must not fail the rule.
Needs ZBX_TOKEN and a running server (trapper on 127.0.0.1:10051). Makes a host group and a host and removes them in a `finally`.
Exit code 1 when a check fails."""
import json, os, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'access_probe'))
from zapi import Api   # noqa: E402

if not os.environ.get('ZBX_TOKEN'):
    print('ZBX_TOKEN is needed')
    sys.exit(2)
api = Api(os.environ['ZBX_TOKEN'])
SENDER = os.path.join(HERE, '..', '..', '..', 'bin', 'zabbix_sender')
SERVER = os.path.join(HERE, '..', '..', '..', 'sbin', 'zabbix_server')
CONF = os.path.join(HERE, '..', '..', '..', 'conf', 'zabbix_server.conf')
HOST = 'lab-lld-object-check'
ROWS = [{'{#NAME}': 'keep1', 'p': 'x1'}, {'{#NAME}': 'keep2', 'p': 'x2'}, {'{#NAME}': 'drop3', 'p': 'x3'}]
failed = []


def check(name, ok, detail=''):
    print('  %s  %s %s' % ('PASS' if ok else 'FAIL', name, detail))
    if not ok:
        failed.append(name)


def send(key, value):
    p = subprocess.run([SENDER, '-z', '127.0.0.1', '-s', HOST, '-k', key, '-o', json.dumps(value)], capture_output=True, text=True)
    return 'processed: 1' in p.stdout, p.stdout.strip().splitlines()[-1] if p.stdout else p.stderr


def cleanup():
    for h in api.call('host.get', {'output': ['hostid'], 'filter': {'host': HOST}}):
        api.try_call('host.delete', [h['hostid']])
    for g in api.call('hostgroup.get', {'output': ['groupid'], 'filter': {'name': HOST}}):
        api.try_call('hostgroup.delete', [g['groupid']])


cleanup()
try:
    groupid = api.call('hostgroup.create', {'name': HOST})['groupids'][0]
    hostid = api.call('host.create', {'host': HOST, 'groups': [{'groupid': groupid}]})['hostids'][0]
    rules = {}
    for name in ('arr', 'obj'):
        rules[name] = api.call('discoveryrule.create', {
            'hostid': hostid, 'name': 'rule ' + name, 'key_': 'rule.' + name, 'type': 2, 'lifetime_type': 1,
            'lld_macro_paths': [{'lld_macro': '{#P}', 'path': '$.p'}],
            'filter': {'evaltype': 0, 'conditions': [{'macro': '{#NAME}', 'value': '^keep', 'operator': 8}]},
        })['itemids'][0]
        api.call('itemprototype.create', {'hostid': hostid, 'ruleid': rules[name], 'name': name + ' {#NAME} {#P}',
                                          'key_': name + '.item[{#NAME},{#P}]', 'type': 2, 'value_type': 3})
    # the configuration cache must know the trapper items before the values are sent
    subprocess.run([SERVER, '-c', CONF, '-R', 'config_cache_reload'], capture_output=True)
    time.sleep(5)

    ok, line = send('rule.arr', ROWS)
    check('legacy array accepted by the trapper', ok, line)
    ok, line = send('rule.obj', {'data': ROWS, 'topology': {'source': 'present', 'dropped': 2}})
    check('object with data and topology accepted by the trapper', ok, line)

    want = {'arr': {'arr.item[keep1,x1]', 'arr.item[keep2,x2]'}, 'obj': {'obj.item[keep1,x1]', 'obj.item[keep2,x2]'}}
    got = {}
    for _ in range(60):
        items = api.call('item.get', {'output': ['key_'], 'hostids': [hostid], 'filter': {'flags': 4}})
        got = {n: {i['key_'] for i in items if i['key_'].startswith(n + '.item')} for n in want}
        if got == want:
            break
        time.sleep(2)
    check('legacy array: items discovered (filter dropped drop3, macro path filled {#P})', got.get('arr') == want['arr'], sorted(got.get('arr', [])))
    check('object form: the same items discovered', got.get('obj') == want['obj'], sorted(got.get('obj', [])))

    for name in rules:
        r = api.call('discoveryrule.get', {'output': ['state', 'error'], 'itemids': [rules[name]]})[0]
        check('rule %s supported, no error' % name, r['state'] == '0' and r['error'] == '', json.dumps(r))

    ok, line = send('rule.obj', {'data': ROWS, 'topology': {'source': 'absent', 'dropped': 0}})
    check('object form, same rows, other topology accepted', ok, line)
    time.sleep(10)
    r = api.call('discoveryrule.get', {'output': ['state', 'error'], 'itemids': [rules['obj']]})[0]
    items = api.call('item.get', {'output': ['key_'], 'hostids': [hostid], 'filter': {'flags': 4}})
    check('rule obj still supported, items kept', r['state'] == '0' and {i['key_'] for i in items if i['key_'].startswith('obj.')} == want['obj'], json.dumps(r))
finally:
    cleanup()

print('%d failed' % len(failed) if failed else 'all passed')
sys.exit(1 if failed else 0)
