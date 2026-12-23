#!/usr/bin/env python3
"""Task 210 part 6, task 223 part 4 (sections): tests of the topology prototype on the running dev Zabbix (API, inheritance, export/import, server mapping, rights).
Needs ZBX_TOKEN (Super admin) in the environment, the server running, bin/zabbix_sender in the repo. Makes its own template, hosts and
user (the password of the test user is random, kept in memory only) and deletes them at the end. Run from database/topology/lab:
    ~/work/labenv/bin/python -m unittest prototype_api.test_topology_prototype_api -v
Never writes to the `zbx` database."""
import json
import os
import re
import secrets
import subprocess
import sys
import time
import unittest
import urllib.request
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from labsim.model import LabError  # noqa: E402
from labsim.zbx import Api  # noqa: E402

URL = os.environ.get('ZBX_URL', 'http://localhost/zabbix/ui/api_jsonrpc.php')
SENDER = os.path.join(HERE, '..', '..', '..', '..', 'bin', 'zabbix_sender')
PREFIX = 'tp210-'


def sql(query):
    """The lab database, for what the API does not show."""
    return subprocess.run(['mysql', '-N', '--raw', '-uzabbix', 'zabbix', '-e', query], capture_output=True, text=True, check=True).stdout.strip()


class Base(unittest.TestCase):
    api = None

    @classmethod
    def setUpClass(cls):
        cls.api = Api(URL)
        cls.cleanup()
        cls.group = cls.api.call('hostgroup.create', {'name': PREFIX + 'group'})['groupids'][0]
        cls.tgroup = cls.api.call('templategroup.create', {'name': PREFIX + 'tgroup'})['groupids'][0]

    @classmethod
    def tearDownClass(cls):
        cls.cleanup()

    @classmethod
    def cleanup(cls):
        a = cls.api
        hosts = a.call('host.get', {'output': ['hostid'], 'search': {'host': PREFIX}})
        if hosts:
            a.call('host.delete', [h['hostid'] for h in hosts])
        t = a.call('template.get', {'output': ['templateid'], 'search': {'host': PREFIX}})
        if t:
            a.call('template.delete', [x['templateid'] for x in t])
        u = a.call('user.get', {'output': ['userid'], 'search': {'username': PREFIX}})
        if u:
            a.call('user.delete', [x['userid'] for x in u])
        ug = a.call('usergroup.get', {'output': ['usrgrpid'], 'search': {'name': PREFIX}})
        if ug:
            a.call('usergroup.delete', [x['usrgrpid'] for x in ug])
        g = a.call('hostgroup.get', {'output': ['groupid'], 'search': {'name': PREFIX}})
        if g:
            a.call('hostgroup.delete', [x['groupid'] for x in g])
        g = a.call('templategroup.get', {'output': ['groupid'], 'search': {'name': PREFIX}})
        if g:
            a.call('templategroup.delete', [x['groupid'] for x in g])

    def err(self, method, params, text, api=None):
        with self.assertRaises(LabError) as cm:
            (api or self.api).call(method, params)
        self.assertIn(text, str(cm.exception))

    def host(self, name, templates=()):
        return self.api.call('host.create', {'host': PREFIX + name, 'groups': [{'groupid': self.group}],
                                             'templates': [{'templateid': t} for t in templates]})['hostids'][0]

    def template(self, name):
        return self.api.call('template.create', {'host': PREFIX + name, 'groups': [{'groupid': self.tgroup}]})['templateids'][0]

    def rule(self, hostid, key, **kw):
        return self.api.call('discoveryrule.create', dict({'hostid': hostid, 'name': key, 'key_': key, 'type': 2}, **kw))['itemids'][0]

    def protos(self, **kw):
        return self.api.call('topologyprototype.get', dict({'output': 'extend', 'selectSections': 'extend'}, **kw))

    def create(self, itemid, *sections, **kw):
        return self.api.call('topologyprototype.create', [dict({'itemid': itemid, 'sections': list(sections)}, **kw)])['topology_prototypeids'][0]


PORT, NEIGHBOR, DEVICE = 1, 2, 5


def section(number, **kw):
    return dict({'section': number}, **kw)


def fields(**kw):
    return [{'name': '{#%s}' % k, 'value': v} for k, v in kw.items()]


def mapping(prototype):
    """What a copy must keep of a prototype: every section with its content."""
    return [(x['section'], x['source'], x['source_macro'], x['name_template'], x['key_template'], sorted((f['name'], f['value']) for f in x['fields']))
            for x in prototype['sections']]


THREE = [section(PORT, name_template='p {#IFNAME}'), section(NEIGHBOR, source=1, fields=fields(REM_PORT='a')), section(DEVICE, key_template='device')]


class TestApi(Base):
    def test_create_update_delete(self):
        h = self.host('crud')
        r = self.rule(h, 'a.rule')
        pid = self.create(r, section(NEIGHBOR, source=1, fields=fields(REM_PORT='p{#N}')), section(PORT))
        p = self.protos(topology_prototypeids=[pid])[0]
        self.assertNotIn('kind', p)
        self.assertEqual(p['discover'], '0')
        self.assertEqual([x['section'] for x in p['sections']], ['1', '2'])
        self.assertEqual((p['sections'][1]['source'], p['sections'][1]['fields']), ('1', fields(REM_PORT='p{#N}')))
        # update replaces the array: one section changed, one gone, one new
        self.api.call('topologyprototype.update', [{'topology_prototypeid': pid, 'discover': 1,
                      'sections': [section(NEIGHBOR, source=2, fields=fields(REM_CHASSIS='{#M}')), section(DEVICE)]}])
        p = self.protos(topology_prototypeids=[pid])[0]
        self.assertEqual(p['discover'], '1')
        self.assertEqual([x['section'] for x in p['sections']], ['2', '5'])
        self.assertEqual((p['sections'][0]['source'], p['sections'][0]['fields']), ('2', fields(REM_CHASSIS='{#M}')))
        # without `sections` the sections stay
        self.api.call('topologyprototype.update', [{'topology_prototypeid': pid, 'discover': 0}])
        self.assertEqual([x['section'] for x in self.protos(topology_prototypeids=[pid])[0]['sections']], ['2', '5'])
        self.api.call('topologyprototype.delete', [pid])
        self.assertEqual(self.protos(topology_prototypeids=[pid]), [])

    def test_validation(self):
        h = self.host('val')
        r = self.rule(h, 'v.rule')
        self.err('topologyprototype.create', [{'itemid': r}], 'sections')
        self.err('topologyprototype.create', [{'itemid': r, 'sections': []}], 'cannot be empty')
        for reserved in (3, 4):
            self.err('topologyprototype.create', [{'itemid': r, 'sections': [section(reserved)]}], 'value must be one of 1, 2, 5')
        self.err('topologyprototype.create', [{'itemid': r, 'sections': [section(PORT), section(PORT)]}], 'already exists')
        self.err('topologyprototype.create', [{'itemid': r, 'kind': 2}], 'unexpected parameter "kind"')
        self.err('topologyprototype.create', [{'itemid': r, 'sections': [section(NEIGHBOR, fields=fields(NOPE='x'))]}], 'contract')
        self.err('topologyprototype.create', [{'itemid': r, 'sections': [section(PORT, source=1)]}], 'source')
        pid = self.create(r, section(NEIGHBOR))
        self.err('topologyprototype.create', [{'itemid': r, 'sections': [section(PORT)]}], 'already')
        self.err('topologyprototype.update', [{'topology_prototypeid': pid, 'sections': []}], 'cannot be empty')
        self.api.call('topologyprototype.delete', [pid])

    def test_audit(self):
        h = self.host('audit')
        r = self.rule(h, 'au.rule')
        pid = self.create(r, section(DEVICE, fields=fields(LOC_SYSNAME='{#A}')))
        self.api.call('topologyprototype.update', [{'topology_prototypeid': pid, 'sections': [section(DEVICE, fields=fields(LOC_SYSNAME='{#B}')), section(PORT)]}])
        log = self.api.call('auditlog.get', {'output': 'extend', 'filter': {'resourcetype': 63, 'resourceid': pid}, 'sortfield': 'clock'})
        self.assertEqual(sorted(x['action'] for x in log), ['0', '1'])
        update = json.loads([x for x in log if x['action'] == '1'][0]['details'])
        changed = [k for k, v in update.items() if k.startswith('topologyprototype.sections[') and v[0] == 'update' and k.endswith('.value')]
        self.assertEqual([update[k][1:] for k in changed], [['{#B}', '{#A}']], update)
        self.assertIn('add', [v[0] for k, v in update.items() if k.startswith('topologyprototype.sections[')], update)

    def test_change_drops_rows(self):
        h = self.host('drop')
        r = self.rule(h, 'd.rule')
        pid = self.create(r, section(PORT))

        def seed():
            for q in ('delete from topo_lld_snapshot where itemid=%d', "insert into topo_lld_snapshot (itemid,hostid,clock,rows_hash) select itemid,hostid,1,'x' from items where itemid=%d",
                      "insert into topo_lld_source (itemid,source,mib_state,rows_dropped) values (%d,'ports',1,0)"):
                sql(q % int(r))

        def left():
            return sql('select (select count(*) from topo_lld_snapshot where itemid=%d),(select count(*) from topo_lld_source where itemid=%d)' % (int(r), int(r)))

        seed()
        self.api.call('topologyprototype.update', [{'topology_prototypeid': pid, 'sections': [section(PORT, name_template='n')]}])
        self.assertEqual(left(), '1\t1', 'a name template is not a change of the mapping')
        for sections in ([section(PORT, name_template='n'), section(DEVICE)], [section(DEVICE)], [section(DEVICE, key_template='k')], [section(DEVICE, fields=fields(LOC_SYSNAME='s'))]):
            seed()
            self.api.call('topologyprototype.update', [{'topology_prototypeid': pid, 'sections': sections}])
            self.assertEqual(left(), '0\t0', sections)


class TestInheritance(Base):
    """The copy paths of LLD spec §2.4: 1 template to host, 2 template to template, 5 linking by the server (a host of a host prototype), 6 nested LLD, 7 unlink, unlink and clear.
    Path 3 (full clone) is in the page check ui_check_040/topology_prototype_check.py (the frontend only has it)."""

    def test_link_edit_unlink(self):
        t = self.template('tpl')
        r = self.rule(t, 'i.rule')
        pid = self.create(r, *THREE)
        h = self.host('child', [t])
        child = self.protos(hostids=[h])
        self.assertEqual(len(child), 1)
        self.assertEqual(child[0]['templateid'], pid)
        self.assertEqual(mapping(child[0]), mapping(self.protos(topology_prototypeids=[pid])[0]))
        # the template changes: the child follows
        self.api.call('topologyprototype.update', [{'topology_prototypeid': pid, 'sections': [section(NEIGHBOR, source=2, fields=fields(REM_PORT='b'))]}])
        child = self.protos(hostids=[h])[0]
        self.assertEqual(mapping(child), mapping(self.protos(topology_prototypeids=[pid])[0]))
        # an inherited prototype: only "discover"
        cid = child['topology_prototypeid']
        self.err('topologyprototype.update', [{'topology_prototypeid': cid, 'sections': [section(PORT)]}], 'inherited')
        self.err('topologyprototype.delete', [cid], 'inherited')
        self.api.call('topologyprototype.update', [{'topology_prototypeid': cid, 'discover': 1}])
        self.assertEqual(self.protos(topology_prototypeids=[cid])[0]['discover'], '1')
        # unlink: the prototype stays as the host's own, with its sections
        self.api.call('host.update', {'hostid': h, 'templates': []})
        own = self.protos(hostids=[h])
        self.assertEqual(len(own), 1)
        self.assertEqual(own[0]['templateid'], '0')
        self.assertEqual(mapping(own[0]), mapping(child))
        # link again: it is taken over
        self.api.call('host.update', {'hostid': h, 'templates': [{'templateid': t}]})
        self.assertEqual(self.protos(hostids=[h])[0]['templateid'], pid)
        # unlink and clear: the rule and its prototype go
        self.api.call('host.update', {'hostid': h, 'templates': [], 'templates_clear': [{'templateid': t}]})
        self.assertEqual(self.protos(hostids=[h]), [])
        # deleting the template prototype deletes the children
        self.api.call('host.update', {'hostid': h, 'templates': [{'templateid': t}]})
        self.assertEqual(len(self.protos(hostids=[h])), 1)
        self.api.call('topologyprototype.delete', [pid])
        self.assertEqual(self.protos(hostids=[h]), [])

    def test_new_prototype_reaches_existing_hosts(self):
        t = self.template('tpl2')
        r = self.rule(t, 'i2.rule')
        h = self.host('child2', [t])
        self.assertEqual(self.protos(hostids=[h]), [])
        self.create(r, *THREE)
        self.assertEqual(len(self.protos(hostids=[h])[0]['sections']), 3)

    def test_template_to_template(self):
        t = self.template('outer')
        r = self.rule(t, 'n.rule')
        pid = self.create(r, *THREE)
        t2 = self.template('inner')
        self.api.call('template.update', {'templateid': t2, 'templates': [{'templateid': t}]})
        h = self.host('nested', [t2])
        for hostid in (t2, h):
            self.assertEqual(mapping(self.protos(hostids=[hostid])[0]), mapping(self.protos(topology_prototypeids=[pid])[0]))
        self.api.call('topologyprototype.update', [{'topology_prototypeid': pid, 'sections': [section(DEVICE)]}])
        for hostid in (t2, h):
            self.assertEqual([x['section'] for x in self.protos(hostids=[hostid])[0]['sections']], ['5'])


class TestServerCopies(Base):
    """The copies that the server makes (LLD spec §2.4 items 5 and 6)."""

    def send_until(self, host, key, rows, found):
        deadline = time.time() + 180
        while time.time() < deadline:
            subprocess.run([SENDER, '-z', '127.0.0.1', '-s', host, '-k', key, '-o', json.dumps({'data': rows})], capture_output=True)
            time.sleep(6)
            result = found()
            if result:
                return result
        self.fail('the server did not make the object in 180 s')

    def test_host_prototype_links_template(self):
        t = self.template('hp')
        r = self.rule(t, 'hp.rule')
        pid = self.create(r, *THREE)
        h = self.host('parent')
        outer = self.rule(h, 'outer.rule')
        self.api.call('hostprototype.create', {'ruleid': outer, 'host': PREFIX + 'made-{#H}', 'groupLinks': [{'groupid': self.group}],
                      'templates': [{'templateid': t}]})
        made = self.send_until(PREFIX + 'parent', 'outer.rule', [{'{#H}': '1'}],
                               lambda: self.api.call('host.get', {'output': ['hostid'], 'filter': {'host': PREFIX + 'made-1'}}))
        # the host is made first and the server copies the prototype to it a pass later (task 233: the first read can be early)
        child = self.send_until(PREFIX + 'parent', 'outer.rule', [{'{#H}': '1'}], lambda: self.protos(hostids=[made[0]['hostid']]))[0]
        self.assertEqual(child['templateid'], pid)
        self.assertEqual(mapping(child), mapping(self.protos(topology_prototypeids=[pid])[0]))

    def test_nested_lld(self):
        h = self.host('lld')
        outer = self.rule(h, 'o.rule')
        rp = self.api.call('discoveryruleprototype.create', {'hostid': h, 'ruleid': outer, 'name': 'r {#N}', 'key_': 'i.rule[{#N}]', 'type': 2})['itemids'][0]
        pid = self.create(rp, *THREE)
        made = self.send_until(PREFIX + 'lld', 'o.rule', [{'{#N}': '1'}],
                               lambda: self.api.call('discoveryrule.get', {'output': ['itemid'], 'hostids': [h], 'filter': {'key_': 'i.rule[1]'}}))
        child = self.send_until(PREFIX + 'lld', 'o.rule', [{'{#N}': '1'}], lambda: self.protos(discoveryids=[made[0]['itemid']]))[0]
        self.assertEqual(mapping(child), mapping(self.protos(topology_prototypeids=[pid])[0]))
        # the rule prototype changes: the discovered rule follows with the next value
        self.api.call('topologyprototype.update', [{'topology_prototypeid': pid, 'sections': [section(DEVICE)]}])
        self.send_until(PREFIX + 'lld', 'o.rule', [{'{#N}': '1'}],
                        lambda: [x['section'] for x in self.protos(discoveryids=[made[0]['itemid']])[0]['sections']] == ['5'])


class TestExportImport(Base):
    RULES = {'templates': {'createMissing': True, 'updateExisting': True},
             'discoveryRules': {'createMissing': True, 'updateExisting': True, 'deleteMissing': False}}

    def import_(self, src):
        self.api.call('configuration.import', {'format': 'yaml', 'source': src, 'rules': self.RULES})

    def templateid(self, name):
        return self.api.call('template.get', {'output': ['templateid'], 'filter': {'host': PREFIX + name}})[0]['templateid']

    def test_round_trip(self):
        t = self.template('exp')
        r = self.rule(t, 'e.rule')
        self.create(r, section(NEIGHBOR, source=2, fields=fields(REM_PORT='x{#N}', LOC_PORT_NUM='7')), section(DEVICE, name_template='d'), discover=1)
        before = self.protos(hostids=[t])[0]
        src = self.api.call('configuration.export', {'format': 'yaml', 'options': {'templates': [t]}})
        for word in ('topology_prototypes', 'sections', 'section: NEIGHBOR', 'section: DEVICE', 'source: CDP', 'discover: NO_DISCOVER'):
            self.assertIn(word, src)
        self.assertNotIn('kind:', src)
        self.api.call('template.delete', [t])
        self.import_(src)
        t2 = self.templateid('exp')
        after = self.protos(hostids=[t2])[0]
        self.assertEqual((before['discover'], mapping(before)), (after['discover'], mapping(after)))
        # a second import with another source updates
        self.import_(src.replace('source: CDP', 'source: LLDP'))
        self.assertEqual(self.protos(hostids=[t2])[0]['sections'][0]['source'], '1')
        # the reserved sections are refused as an unknown value
        self.err('configuration.import', {'format': 'yaml', 'source': src.replace('section: DEVICE', 'section: LAG'), 'rules': self.RULES}, 'unexpected constant "LAG"')

    def old_file(self, name, rule_lines):
        t = self.template(name)
        self.rule(t, 'o.rule')
        src = self.api.call('configuration.export', {'format': 'yaml', 'options': {'templates': [t]}})
        match = re.search(r'\n( +)key: o\.rule\n', src)
        indent = match.group(1)
        self.api.call('template.delete', [t])
        return src[:match.end()] + ''.join(indent + line + '\n' for line in rule_lines) + src[match.end():]

    def test_import_older_forms(self):
        # task 214: a prototype with its type (the key of those files is `kind`) is one section of it
        self.import_(self.old_file('old1', ['topology_prototypes:', '  - kind: NEIGHBORS', '    source: CDP', '    fields:', '      - name: \'{#REM_PORT}\'',
                                            '        value: v']))
        got = self.protos(hostids=[self.templateid('old1')])[0]
        self.assertEqual(mapping(got), [('2', '2', '', '', '', [('{#REM_PORT}', 'v')])])
        # task 214, older still: `topology_type` of the rule
        self.import_(self.old_file('old2', ['topology_type: PORTS']))
        self.assertEqual(mapping(self.protos(hostids=[self.templateid('old2')])[0]), [('1', '0', '', '', '', [])])

    def test_template_file_has_prototypes(self):
        # task 214: the template of the repo is "Topology by SNMP" with prototypes; imported under a test name it has one rule with one prototype of three sections (task 223)
        path = os.path.join(HERE, '..', '..', '..', '..', 'templates', 'net', 'topology_snmp', 'template_net_topology_snmp.yaml')
        with open(path) as f:
            body = f.read()
        self.assertNotIn('topology_type', body)
        body = body.replace("template: 'Topology by SNMP'", "template: '" + PREFIX + "snmpfile'").replace("name: 'Topology by SNMP'", "name: '" + PREFIX + "snmpfile'")
        # new uuids for the copy (the template group keeps its own): an import matches a template by uuid, so with the file's uuids it renames and rewrites the real "Topology by SNMP" of the lab
        head, sep, rest = body.partition('\n  templates:\n')
        self.assertTrue(sep)
        body = head + sep + re.sub(r'\buuid: [0-9a-f]{32}\b', lambda m: 'uuid: ' + uuid.uuid4().hex, rest)
        self.api.call('configuration.import', {'format': 'yaml', 'source': body, 'rules': dict(self.RULES, template_groups={'createMissing': True, 'updateExisting': False}, items={'createMissing': True, 'updateExisting': True, 'deleteMissing': False})})
        t = self.api.call('template.get', {'output': ['templateid'], 'filter': {'host': PREFIX + 'snmpfile'}})[0]['templateid']
        got = sorted((p['discoveryRule']['key_'], [(x['section'], x['source']) for x in p['sections']]) for p in
                     self.protos(hostids=[t], selectDiscoveryRule=['key_']))
        self.assertEqual(got, [('topology.discovery', [('1', '0'), ('2', '0'), ('5', '0')])])
        self.api.call('template.delete', [t])

    def test_delete_missing(self):
        # task 242 part 6 (LLD spec §2.5): "Delete missing" removes the prototype of a rule that the file has without one; without it the prototype stays
        t = self.template('delmissing')
        r = self.rule(t, 'd.rule')
        self.create(r, section(DEVICE))
        src = self.api.call('configuration.export', {'format': 'yaml', 'options': {'templates': [t]}})
        lines = src.split('\n')
        start = next(i for i, line in enumerate(lines) if line.strip() == 'topology_prototypes:')
        indent = len(lines[start]) - len(lines[start].lstrip())
        end = next((i for i in range(start + 1, len(lines)) if lines[i].strip() and len(lines[i]) - len(lines[i].lstrip()) <= indent), len(lines))
        without = '\n'.join(lines[:start] + lines[end:])
        self.assertNotIn('topology_prototypes', without)
        self.import_(without)
        self.assertEqual(len(self.protos(hostids=[t])), 1)
        self.api.call('configuration.import', {'format': 'yaml', 'source': without, 'rules': dict(self.RULES, discoveryRules={'createMissing': True, 'updateExisting': True, 'deleteMissing': True})})
        self.assertEqual(self.protos(hostids=[t]), [])

    def test_no_topology_type_on_rules(self):
        # task 214: the discovery rule has no Topology type; the API refuses the field and does not return it
        h = self.host('notype')
        r = self.rule(h, 'nt.rule')
        rule = self.api.call('discoveryrule.get', {'output': 'extend', 'itemids': [r]})[0]
        self.assertNotIn('topology_type', rule)
        with self.assertRaises(Exception):
            self.api.call('discoveryrule.update', {'itemid': r, 'topology_type': 2})

    def test_import_full_mapping(self):
        # an older file with the whole default mapping imports into the same prototype as a file with none; the export writes no `fields`
        full = ['topology_prototypes:', '  - sections:', '      - section: PORT', '        fields:'] + \
               sum([['          - name: \'%s\'' % m, '            value: \'%s\'' % m] for m in ('{#IFINDEX}', '{#IFNAME}', '{#IFSPEED}')], []) + \
               ['      - section: DEVICE']
        self.import_(self.old_file('full', full))
        t = self.templateid('full')
        got = self.protos(hostids=[t])[0]
        self.assertEqual(mapping(got), [('1', '0', '', '', '', []), ('5', '0', '', '', '', [])])
        src = self.api.call('configuration.export', {'format': 'yaml', 'options': {'templates': [t]}})
        self.assertIn('section: PORT', src)
        self.assertNotIn('fields:', src[src.index('topology_prototypes'):])


class TestRights(Base):
    def test_admin_without_group_rights(self):
        h = self.host('rights')
        r = self.rule(h, 'rt.rule')
        pid = self.create(r, section(NEIGHBOR))
        other = self.api.call('hostgroup.create', {'name': PREFIX + 'other'})['groupids'][0]
        ug = self.api.call('usergroup.create', {'name': PREFIX + 'ug', 'hostgroup_rights': [{'id': other, 'permission': 3}]})['usrgrpids'][0]
        password = secrets.token_urlsafe(24) + 'Aa1!'
        role = self.api.call('role.get', {'output': ['roleid'], 'filter': {'type': 2}})[0]['roleid']
        self.api.call('user.create', {'username': PREFIX + 'admin', 'passwd': password, 'roleid': role, 'usrgrps': [{'usrgrpid': ug}]})
        req = urllib.request.Request(URL, json.dumps({'jsonrpc': '2.0', 'method': 'user.login', 'id': 1,
                                     'params': {'username': PREFIX + 'admin', 'password': password}}).encode(), {'Content-Type': 'application/json-rpc'})
        token = json.load(urllib.request.urlopen(req))['result']
        user = Api(URL, token)
        self.assertEqual(user.call('topologyprototype.get', {'output': ['topology_prototypeid']}), [])
        self.err('topologyprototype.update', [{'topology_prototypeid': pid, 'discover': 1}], 'permissions', user)
        self.err('topologyprototype.delete', [pid], 'permissions', user)
        self.err('topologyprototype.create', [{'itemid': r, 'sections': [section(PORT)]}], 'permissions', user)
        # read right only: reads, does not change
        self.api.call('usergroup.update', {'usrgrpid': ug, 'hostgroup_rights': [{'id': self.group, 'permission': 2}]})
        self.assertEqual(len(user.call('topologyprototype.get', {'output': ['topology_prototypeid']})), 1)
        self.err('topologyprototype.update', [{'topology_prototypeid': pid, 'discover': 1}], 'permissions', user)
        # read-write: changes
        self.api.call('usergroup.update', {'usrgrpid': ug, 'hostgroup_rights': [{'id': self.group, 'permission': 3}]})
        user.call('topologyprototype.update', [{'topology_prototypeid': pid, 'discover': 1}])


class TestServerMapping(Base):
    """The server maps the rows of a rule with a topology prototype before the snapshot: a macro, a text with macros, a constant, an empty field (the contract macro stays)."""

    def send(self, host, key, rows):
        out = subprocess.run([SENDER, '-z', '127.0.0.1', '-s', host, '-k', key, '-o', json.dumps({'data': rows})], capture_output=True, text=True)
        return out.stdout

    def send_until(self, host, key, rows, found):
        deadline = time.time() + 180
        while time.time() < deadline:
            self.send(host, key, rows)
            time.sleep(6)
            result = found()
            if result:
                return result
        self.fail('the server did not make the object in 180 s')

    def snapshot(self, itemid):
        """The stored rows of the snapshot (read only select, as snapshot_rows_check.py does), or None."""
        out = subprocess.run(['mysql', '-N', '--raw', '-uzabbix', 'zabbix', '-e',
                              'select concat(\'[\', coalesce(group_concat(row_json order by if_index, row_json separator \',\'), \'\'), \']\') from topo_lld_row '
                              'where itemid=%d and status=0' % int(itemid)],
                             capture_output=True, text=True, check=True).stdout.strip()
        return json.loads(out) if out and out != '[]' else None      # task 213: the rows are in topo_lld_row

    def test_mapping(self):
        h = self.host('map')
        r = self.rule(h, 'm.rule')
        self.create(r, section(NEIGHBOR, source=2, fields=[
            {'name': '{#REM_CHASSIS}', 'value': '{#AP_MAC}'},               # a macro
            {'name': '{#REM_PORT}', 'value': 'port-{#N}'},                   # a text with macros
            {'name': '{#LOC_PORT_NUM}', 'value': '7'}]))                     # a constant; {#REM_SYSNAME} has no mapping: the default macro (task 228)
        rows = [{'{#AP_MAC}': '00:11:22:33:44:55', '{#N}': '3', '{#REM_SYSNAME}': 'sw-x'}]
        snap = None
        deadline = time.time() + 120
        while time.time() < deadline and not snap:
            self.send(PREFIX + 'map', 'm.rule', rows)
            time.sleep(6)
            snap = self.snapshot(r)
        self.assertIsNotNone(snap, 'no snapshot (config sync?)')
        text = json.dumps(snap)
        for expect in ('00:11:22:33:44:55', 'port-3', '7', 'sw-x'):
            self.assertIn(expect, text)
        self.assertIn('cdp', text.lower())

    # ---- task 228 (D132): the mapping is stored as differences over the default macros

    def test_defaults_dropped(self):
        h = self.host('dflt')
        r = self.rule(h, 'd.rule')
        pid = self.create(r, section(PORT, fields=fields(IFINDEX='{#IFINDEX}', IFNAME='{#IFNAME}', IFDESCR='x{#D}')),
                          section(NEIGHBOR, source=1, fields=fields(REM_PORT='{#REM_PORT}', REM_CHASSIS='{#REM_CHASSIS}', REM_SYS_CAP='')),
                          section(DEVICE))
        got = {x['section']: sorted((f['name'], f['value']) for f in x['fields']) for x in self.protos(topology_prototypeids=[pid])[0]['sections']}
        # an entry equal to its default macro is not stored; a changed one and '' (not used) are
        self.assertEqual(got, {'1': [('{#IFDESCR}', 'x{#D}')], '2': [('{#REM_SYS_CAP}', '')], '5': []})
        # update drops too, and `fields` of a section may be left out
        self.api.call('topologyprototype.update', [{'topology_prototypeid': pid, 'sections': [section(PORT, fields=fields(IFDESCR='{#IFDESCR}')), section(DEVICE)]}])
        got = {x['section']: x['fields'] for x in self.protos(topology_prototypeids=[pid])[0]['sections']}
        self.assertEqual(got, {'1': [], '5': []})

    def test_empty_refused(self):
        h = self.host('empt')
        r = self.rule(h, 'e.rule')
        self.err('topologyprototype.create', [{'itemid': r, 'sections': [section(PORT, fields=fields(IFINDEX=''))]}],
                 '/1/sections/1/fields/1/value')
        self.err('topologyprototype.create', [{'itemid': r, 'sections': [section(PORT, fields=fields(IFINDEX=''))]}], 'cannot be "not used"')
        self.err('topologyprototype.create', [{'itemid': r, 'sections': [section(NEIGHBOR, fields=fields(REM_SYSNAME=''))]}], '{#REM_SYSNAME}')
        self.err('topologyprototype.create', [{'itemid': r, 'sections': [section(DEVICE, fields=fields(LOC_CHASSIS=''))]}], 'cannot be "not used"')
        self.err('topologyprototype.create', [{'itemid': r, 'sections': [section(NEIGHBOR, fields=fields(LOC_PORT_NUM=''))]}], 'Neighbor')

    def test_same_rows_hash(self):
        # a prototype with the whole default mapping stored (a database before the patch) and one with none take the same rows
        rows = [{'{#SECTION}': 'port', '{#IFINDEX}': '3', '{#IFNAME}': 'e3', '{#IFSPEED}': '1000'}]
        ids = []
        for name in ('hasha', 'hashb'):
            h = self.host(name)
            r = self.rule(h, 'h.rule')
            self.create(r, section(PORT))
            ids.append((name, r))
        sec = sql('select topology_prototype_sectionid from topology_prototype_section s join topology_prototype p on p.topology_prototypeid=s.topology_prototypeid where p.itemid=%s' % ids[0][1])
        nextid = int(sql('select coalesce(max(topology_prototype_fieldid),0)+1 from topology_prototype_field'))
        for i, m in enumerate(('{#IFINDEX}', '{#IFNAME}', '{#IFSPEED}')):
            sql("insert into topology_prototype_field (topology_prototype_fieldid,topology_prototype_sectionid,name,value) values (%d,%s,'%s','%s')" % (nextid + i, sec, m, m))
        hashes = []
        for name, r in ids:
            self.send_until(PREFIX + name, 'h.rule', rows, lambda r=r: self.snapshot(r))
            hashes.append(sql('select rows_hash from topo_lld_snapshot where itemid=%s' % r))
        self.assertNotEqual(hashes[0], '')
        self.assertEqual(hashes[0], hashes[1])

    def drop_topology_of(self, chassis):
        """The run of the rule made a Device of this chassis in the stored topology: the test takes it out (the stand stays as it was)."""
        ids = [x for x in sql("select id from topo_nodes where type = 'device' and json_unquote(json_extract(attrs, '$.chassis_id')) = '%s'" % chassis).split() if x]
        if not ids:
            return
        i = ','.join(ids)
        sql('delete from topo_edges where src_id in (select id from topo_nodes where device_id in (%s)) or dst_id in (select id from topo_nodes where device_id in (%s))' % (i, i))
        sql('delete from topo_identity_keys where device_id in (%s)' % i)
        sql("delete from topo_nodes where type = 'port' and device_id in (%s)" % i)
        sql('delete from topo_nodes where id in (%s)' % i)

    def test_not_used(self):
        self.addCleanup(self.drop_topology_of, 'aa:bb:cc:dd:ee:01')
        h = self.host('unused')
        r = self.rule(h, 'u.rule')
        self.create(r, section(NEIGHBOR, source=1, fields=fields(REM_PORT='', REM_PORT_DESC='')))
        rows = [{'{#IFINDEX}': '4', '{#REM_CHASSIS}': 'aa:bb:cc:dd:ee:01', '{#REM_SYSNAME}': 'sw-keep', '{#REM_PORT}': 'p9', '{#REM_PORT_DESC}': 'pdesc9'}]
        snap = self.send_until(PREFIX + 'unused', 'u.rule', rows, lambda: self.snapshot(r))
        text = json.dumps(snap)
        self.assertIn('aa:bb:cc:dd:ee:01', text)
        self.assertIn('sw-keep', text)
        self.assertNotIn('p9', text)
        self.assertNotIn('pdesc9', text)


if __name__ == '__main__':
    unittest.main()
