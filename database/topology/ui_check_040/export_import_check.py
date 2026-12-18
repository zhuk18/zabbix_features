#!/usr/bin/env python3
"""task 197 level 2 (LLD spec 2.29 §2.5, §7 "Configuration"): the export and the import of the frontend (the controllers of the page, a logged-in session) with a template that has a stored rule of
a topology prototype with section 3 (LEARNED_MACS; the DB upgrade makes one from such a rule). The section is set with SQL: the API refuses it. Own data ("Page topology export ..."), removed at the end.
  - frontend export of the template (`export.templates`, yaml): the file has the topology prototype with `section: LEARNED_MACS` and no error;
  - frontend import of that file with the preset of the template page: refused with the unknown-value error, nothing changed;
  - frontend import with "Delete missing" for discovery rules (the preset has it) of a file without that rule: the rule is gone from the template and from the linked host, with its snapshot rows.
Needs ZBX_UI_USER and ZBX_UI_PASSWORD (a Super admin) and ZBX_TOKEN (the data is made through the API). Exit code 1 when a check fails."""
import json, os, re, subprocess, sys, urllib.parse, urllib.request, uuid
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import page_shot as P

for var in ('ZBX_UI_USER', 'ZBX_UI_PASSWORD', 'ZBX_TOKEN'):
    if not os.environ.get(var):
        print('%s is needed' % var)
        sys.exit(2)
failed = 0
NAME = 'Page topology export T'
HOST = 'Page topology export H'
GROUP = 'Page topology export templates'
HGROUP = 'Page topology export hosts'


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail)[:600]))
    failed += 0 if condition else 1


def api(method, params):
    req = urllib.request.Request(P.BASE + 'api_jsonrpc.php', json.dumps({'jsonrpc': '2.0', 'method': method, 'params': params, 'id': 1}).encode(),
                                 {'Content-Type': 'application/json-rpc', 'Authorization': 'Bearer ' + os.environ['ZBX_TOKEN']})
    r = json.load(urllib.request.urlopen(req, timeout=60))
    if 'error' in r:
        raise SystemExit('API %s: %s' % (method, r['error']))
    return r['result']


def sql(statement):
    return subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', statement], capture_output=True, text=True, check=True).stdout.strip()


def cleanup():
    for h in api('host.get', {'search': {'host': 'Page topology export'}, 'output': ['hostid']}):
        api('host.delete', [h['hostid']])
    for t in api('template.get', {'search': {'host': 'Page topology export'}, 'output': ['templateid']}):
        api('template.delete', [t['templateid']])
    for g in api('templategroup.get', {'filter': {'name': [GROUP]}, 'output': ['groupid']}):
        api('templategroup.delete', [g['groupid']])
    for g in api('hostgroup.get', {'filter': {'name': [HGROUP]}, 'output': ['groupid']}):
        api('hostgroup.delete', [g['groupid']])


def rules_of(hostid):
    """key -> the sections of the topology prototype of the rule (None: no prototype)."""
    rules = api('discoveryrule.get', {'hostids': hostid, 'output': ['itemid', 'key_']})
    sections = {p['discoveryRule']['itemid']: [s['section'] for s in p['sections']]
                for p in api('topologyprototype.get', {'hostids': hostid, 'output': ['uuid'], 'selectSections': ['section'], 'selectDiscoveryRule': ['itemid']})}
    return {r['key_']: sections.get(r['itemid']) for r in rules}


class Page:
    def __init__(self):
        self.cookie = P.login()
        self.headers = {'Cookie': 'zbx_session=' + self.cookie.value}

    def get(self, query):
        return urllib.request.urlopen(urllib.request.Request(P.BASE + 'zabbix.php?' + query, headers=self.headers)).read().decode('utf-8', 'replace')

    def export(self, templateid):
        return self.get('action=export.templates&backurl=%s&templates[]=%s&format=yaml' % (urllib.parse.quote('zabbix.php?action=template.list'), templateid))

    def token(self):
        return re.search(r'rules_preset: "template",\s*\[CSRF_TOKEN_NAME\]: "([0-9a-f]+)"', self.get('action=template.list')).group(1)

    def import_file(self, source, rules):
        """The POST of the import popup: the preset `template` (its defaults are in the controller), the file, the boxes `rules`; returns the JSON of the answer."""
        boundary = '----t197' + uuid.uuid4().hex
        fields = [('import', '1'), ('rules_preset', 'template'), ('_csrf_token', self.token())] + [('rules[%s][%s]' % (k, o), '1') for k, opts in rules.items() for o in opts]
        body = b''
        for k, v in fields:
            body += ('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (boundary, k, v)).encode()
        body += ('--%s\r\nContent-Disposition: form-data; name="import_file"; filename="t.yaml"\r\nContent-Type: application/x-yaml\r\n\r\n' % boundary).encode() + source.encode() + \
                ('\r\n--%s--\r\n' % boundary).encode()
        h = dict(self.headers, **{'Content-Type': 'multipart/form-data; boundary=' + boundary})
        return json.loads(urllib.request.urlopen(urllib.request.Request(P.BASE + 'zabbix.php?action=popup.import', body, h)).read().decode())


RULES = {'templates': ['updateExisting', 'createMissing'], 'template_groups': ['updateExisting', 'createMissing'], 'host_groups': ['updateExisting', 'createMissing'],
         'items': ['updateExisting', 'createMissing', 'deleteMissing'], 'templateLinkage': ['createMissing', 'deleteMissing'],
         'discoveryRules': ['updateExisting', 'createMissing', 'deleteMissing']}      # what the popup of the template page offers, "Delete missing" for the discovery rules included

cleanup()
try:
    tg = api('templategroup.create', {'name': GROUP})['groupids'][0]
    hg = api('hostgroup.create', {'name': HGROUP})['groupids'][0]
    tid = api('template.create', {'host': NAME, 'groups': [{'groupid': tg}]})['templateids'][0]
    keep = api('discoveryrule.create', {'hostid': tid, 'name': 'Keep', 'key_': 'pageexp.keep', 'type': 2})['itemids'][0]
    macs = api('discoveryrule.create', {'hostid': tid, 'name': 'Macs', 'key_': 'pageexp.macs', 'type': 2})['itemids'][0]
    hid = api('host.create', {'host': HOST, 'groups': [{'groupid': hg}], 'templates': [{'templateid': tid}]})['hostids'][0]
    host_macs = sql("SELECT itemid FROM items WHERE hostid=%s AND key_='pageexp.macs'" % hid)
    api('topologyprototype.create', [{'itemid': macs, 'sections': [{'section': 1}]}])      # the host rule gets it by inheritance
    sql('UPDATE topology_prototype_section s JOIN topology_prototype p ON p.topology_prototypeid=s.topology_prototypeid SET s.section=3 WHERE p.itemid IN (%s, %s)' % (macs, host_macs))
    for item, owner in ((macs, tid), (host_macs, hid)):
        sql("INSERT INTO topo_lld_snapshot (itemid,hostid,clock,rows_hash,rows_json,rows_total,rows_valid) VALUES (%s,%s,1,'h','[]',0,0)" % (item, owner))
    page = Page()

    print('=== frontend export of a template with a stored prototype of section 3 ===')
    exported = page.export(tid)
    check('zabbix_export:' in exported and NAME in exported, 'the export gives the file of the template', exported[:200])
    check(re.search(r'^\s*topology_prototypes:$', exported, re.M) is not None and re.search(r'^\s*(- )?section: LEARNED_MACS$', exported, re.M) is not None, 'the file has the prototype with section: LEARNED_MACS', exported[-900:])
    check('Export failed' not in exported and 'unexpected constant' not in exported, 'no export error')

    print('=== frontend import of that file ===')
    before = rules_of(tid)
    answer = page.import_file(exported, RULES)
    text = json.dumps(answer)
    check('error' in answer and 'unexpected constant' in text and 'LEARNED_MACS' in text, 'refused with the error of an unknown value (the reserved type)', answer)
    check(rules_of(tid) == before and rules_of(hid) == before, 'nothing changed (the rules of the template and of the host)', [before, rules_of(tid)])

    print('=== frontend import with "Delete missing" for discovery rules ===')
    uuids = {k: v for k, v in ((r['key_'], r['uuid']) for r in api('discoveryrule.get', {'hostids': tid, 'output': ['key_', 'uuid']}))}
    t = api('template.get', {'templateids': [tid], 'output': ['uuid']})[0]['uuid']
    g = api('templategroup.get', {'groupids': [tg], 'output': ['uuid']})[0]['uuid']
    source = ("zabbix_export:\n  version: '%s'\n  template_groups:\n    - uuid: %s\n      name: '%s'\n  templates:\n    - uuid: %s\n      template: '%s'\n      name: '%s'\n"
              "      groups:\n        - name: '%s'\n      discovery_rules:\n        - uuid: %s\n          name: Keep\n          type: TRAP\n          key: pageexp.keep\n"
              % ('8.2', g, GROUP, t, NAME, NAME, GROUP, uuids['pageexp.keep']))
    answer = page.import_file(source, RULES)
    check('error' not in answer and 'success' in answer, 'the import is accepted', answer)
    check(list(rules_of(tid)) == ['pageexp.keep'] and list(rules_of(hid)) == ['pageexp.keep'], 'the rule of section 3 is gone from the template and the linked host', [rules_of(tid), rules_of(hid)])
    check(sql('SELECT COUNT(*) FROM topo_lld_snapshot WHERE itemid IN (%s, %s)' % (macs, host_macs)) == '0', 'and its snapshot rows are gone')
    check(sql('SELECT COUNT(*) FROM topology_prototype WHERE itemid IN (%s, %s)' % (macs, host_macs)) == '0', 'and its topology prototypes are gone')

    print('=== D127: the description of a topology prototype goes through export and import and is inherited ===')
    text_wanted = 'Page topology description: line 1\nline 2, ü and "quotes"'
    host_keep = sql("SELECT itemid FROM items WHERE hostid=%s AND key_='pageexp.keep'" % hid)
    api('topologyprototype.create', [{'itemid': keep, 'description': text_wanted, 'sections': [{'section': 1}]}])

    def descriptions():
        # the form and the import store a line break as CRLF, the export gives LF (as for the description of an item): compared as text
        return [api('topologyprototype.get', {'discoveryids': [item], 'output': ['description']})[0]['description'].replace('\r\n', '\n') for item in (keep, host_keep)]

    check(descriptions() == [text_wanted, text_wanted], 'the template prototype has the description, the linked host has the same (inherited)', descriptions())
    exported = page.export(tid)
    check('Page topology description: line 1' in exported and 'line 2' in exported and 'Export failed' not in exported, 'the export file has the description', exported[-600:])
    api('topologyprototype.update', [{'topology_prototypeid': api('topologyprototype.get', {'discoveryids': [keep], 'output': []})[0]['topology_prototypeid'], 'description': 'changed'}])
    check(descriptions() == ['changed', 'changed'], 'a change of the template description reaches the host', descriptions())
    answer = page.import_file(exported, RULES)
    check('error' not in answer and 'success' in answer, 'the import of the export file is accepted', answer)
    check(descriptions() == [text_wanted, text_wanted], 'the import restores the description on the template and on the host (the round trip keeps the text)', descriptions())
    host_tp = api('topologyprototype.get', {'discoveryids': [host_keep], 'output': []})[0]['topology_prototypeid']
    try:
        api('topologyprototype.update', [{'topology_prototypeid': host_tp, 'description': 'own'}])
        check(False, 'the description of an inherited prototype cannot be changed on the host')
    except SystemExit as e:
        check('inherited' in str(e), 'the description of an inherited prototype cannot be changed on the host', str(e))
finally:
    cleanup()
print('FAILED %d' % failed if failed else 'ALL OK')
sys.exit(1 if failed else 0)
