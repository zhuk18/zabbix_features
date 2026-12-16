#!/usr/bin/env python3
"""Task 210 part 6: tests of the topology prototype on the running dev Zabbix (API, inheritance, export/import, server mapping, rights).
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
        return self.api.call('topologyprototype.get', dict({'output': 'extend', 'selectFields': 'extend'}, **kw))


class TestApi(Base):
    def test_create_update_delete(self):
        h = self.host('crud')
        r = self.rule(h, 'a.rule')
        pid = self.api.call('topologyprototype.create', [{'itemid': r, 'kind': 2, 'source': 1,
                            'fields': [{'name': '{#REM_PORT}', 'value': 'p{#N}'}]}])['topology_prototypeids'][0]
        p = self.protos(topology_prototypeids=[pid])[0]
        self.assertEqual((p['kind'], p['source'], p['discover']), ('2', '1', '0'))
        self.assertEqual(p['fields'], [{'name': '{#REM_PORT}', 'value': 'p{#N}'}])
        self.api.call('topologyprototype.update', [{'topology_prototypeid': pid, 'source': 2, 'discover': 1,
                      'fields': [{'name': '{#REM_CHASSIS}', 'value': '{#M}'}]}])
        p = self.protos(topology_prototypeids=[pid])[0]
        self.assertEqual((p['source'], p['discover']), ('2', '1'))
        self.assertEqual([f['name'] for f in p['fields']], ['{#REM_CHASSIS}'])
        self.api.call('topologyprototype.delete', [pid])
        self.assertEqual(self.protos(topology_prototypeids=[pid]), [])

    def test_validation(self):
        h = self.host('val')
        r = self.rule(h, 'v.rule')
        self.err('topologyprototype.create', [{'itemid': r, 'kind': 3}], 'kind')
        self.err('topologyprototype.create', [{'itemid': r, 'kind': 2, 'fields': [{'name': '{#NOPE}', 'value': 'x'}]}], 'contract')
        self.err('topologyprototype.create', [{'itemid': r, 'kind': 1, 'source': 1}], 'source')
        pid = self.api.call('topologyprototype.create', [{'itemid': r, 'kind': 2}])['topology_prototypeids'][0]
        self.err('topologyprototype.create', [{'itemid': r, 'kind': 1}], 'already')
        self.api.call('topologyprototype.delete', [pid])

    def test_audit(self):
        h = self.host('audit')
        r = self.rule(h, 'au.rule')
        pid = self.api.call('topologyprototype.create', [{'itemid': r, 'kind': 5}])['topology_prototypeids'][0]
        log = self.api.call('auditlog.get', {'output': 'extend', 'filter': {'resourcetype': 63, 'resourceid': pid}})
        self.assertTrue(log and log[0]['action'] == '0')


class TestInheritance(Base):
    def test_link_edit_unlink(self):
        t = self.template('tpl')
        r = self.rule(t, 'i.rule')
        pid = self.api.call('topologyprototype.create', [{'itemid': r, 'kind': 2, 'source': 1,
                            'fields': [{'name': '{#REM_PORT}', 'value': 'a'}]}])['topology_prototypeids'][0]
        h = self.host('child', [t])
        child = self.protos(hostids=[h])
        self.assertEqual(len(child), 1)
        self.assertEqual(child[0]['templateid'], pid)
        self.assertEqual(child[0]['fields'], [{'name': '{#REM_PORT}', 'value': 'a'}])
        # the template changes: the child follows
        self.api.call('topologyprototype.update', [{'topology_prototypeid': pid, 'source': 2,
                      'fields': [{'name': '{#REM_PORT}', 'value': 'b'}]}])
        child = self.protos(hostids=[h])[0]
        self.assertEqual((child['source'], child['fields'][0]['value']), ('2', 'b'))
        # an inherited prototype: only "discover"
        cid = child['topology_prototypeid']
        self.err('topologyprototype.update', [{'topology_prototypeid': cid, 'kind': 1}], 'inherited')
        self.err('topologyprototype.delete', [cid], 'inherited')
        self.api.call('topologyprototype.update', [{'topology_prototypeid': cid, 'discover': 1}])
        self.assertEqual(self.protos(topology_prototypeids=[cid])[0]['discover'], '1')
        # unlink: the prototype stays as the host's own
        self.api.call('host.update', {'hostid': h, 'templates': []})
        own = self.protos(hostids=[h])
        self.assertEqual(len(own), 1)
        self.assertEqual(own[0]['templateid'], '0')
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
        self.api.call('topologyprototype.create', [{'itemid': r, 'kind': 1}])
        self.assertEqual(len(self.protos(hostids=[h])), 1)


class TestExportImport(Base):
    RULES = {'templates': {'createMissing': True, 'updateExisting': True},
             'discoveryRules': {'createMissing': True, 'updateExisting': True, 'deleteMissing': False}}

    def test_round_trip(self):
        t = self.template('exp')
        r = self.rule(t, 'e.rule')
        self.api.call('topologyprototype.create', [{'itemid': r, 'kind': 2, 'source': 2, 'discover': 1,
                      'fields': [{'name': '{#REM_PORT}', 'value': 'x{#N}'}, {'name': '{#LOC_PORT_NUM}', 'value': '7'}]}])
        before = self.protos(hostids=[t])[0]
        src = self.api.call('configuration.export', {'format': 'yaml', 'options': {'templates': [t]}})
        for word in ('topology_prototypes', 'kind: NEIGHBORS', 'source: CDP', 'discover: NO_DISCOVER'):
            self.assertIn(word, src)
        self.api.call('template.delete', [t])
        self.api.call('configuration.import', {'format': 'yaml', 'source': src, 'rules': self.RULES})
        t2 = self.api.call('template.get', {'output': ['templateid'], 'filter': {'host': PREFIX + 'exp'}})[0]['templateid']
        after = self.protos(hostids=[t2])[0]
        for k in ('kind', 'source', 'source_macro', 'discover'):
            self.assertEqual(before[k], after[k], k)
        self.assertEqual(sorted(before['fields'], key=lambda f: f['name']), sorted(after['fields'], key=lambda f: f['name']))
        # a second import with another source updates
        self.api.call('configuration.import', {'format': 'yaml', 'source': src.replace('source: CDP', 'source: LLDP'), 'rules': self.RULES})
        self.assertEqual(self.protos(hostids=[t2])[0]['source'], '1')

    def test_template_file_has_prototypes(self):
        # task 214: the template of the repo is "Topology by SNMP" with prototypes; imported under a test name it has the four prototypes
        path = os.path.join(HERE, '..', '..', 'discovery', 'template_topology_by_snmp.yaml')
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
        kinds = sorted((p['discoveryRule']['key_'], p['kind'], p['source']) for p in
                       self.api.call('topologyprototype.get', {'output': 'extend', 'hostids': [t], 'selectDiscoveryRule': ['key_']}))
        self.assertEqual(kinds, [('topology.cdp', '2', '2'), ('topology.device', '5', '0'), ('topology.lldp', '2', '1'), ('topology.ports', '1', '0')])
        self.api.call('template.delete', [t])

    def test_no_topology_type_on_rules(self):
        # task 214: the discovery rule has no Topology type; the API refuses the field and does not return it
        h = self.host('notype')
        r = self.rule(h, 'nt.rule')
        rule = self.api.call('discoveryrule.get', {'output': 'extend', 'itemids': [r]})[0]
        self.assertNotIn('topology_type', rule)
        with self.assertRaises(Exception):
            self.api.call('discoveryrule.update', {'itemid': r, 'topology_type': 2})


class TestRights(Base):
    def test_admin_without_group_rights(self):
        h = self.host('rights')
        r = self.rule(h, 'rt.rule')
        pid = self.api.call('topologyprototype.create', [{'itemid': r, 'kind': 2}])['topology_prototypeids'][0]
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
        self.err('topologyprototype.update', [{'topology_prototypeid': pid, 'kind': 1}], 'permissions', user)
        self.err('topologyprototype.delete', [pid], 'permissions', user)
        self.err('topologyprototype.create', [{'itemid': r, 'kind': 1}], 'permissions', user)
        # read right only: reads, does not change
        self.api.call('usergroup.update', {'usrgrpid': ug, 'hostgroup_rights': [{'id': self.group, 'permission': 2}]})
        self.assertEqual(len(user.call('topologyprototype.get', {'output': ['topology_prototypeid']})), 1)
        self.err('topologyprototype.update', [{'topology_prototypeid': pid, 'kind': 1}], 'permissions', user)
        # read-write: changes
        self.api.call('usergroup.update', {'usrgrpid': ug, 'hostgroup_rights': [{'id': self.group, 'permission': 3}]})
        user.call('topologyprototype.update', [{'topology_prototypeid': pid, 'kind': 1}])


class TestServerMapping(Base):
    """The server maps the rows of a rule with a topology prototype before the snapshot: a macro, a text with macros, a constant, an empty field (the contract macro stays)."""

    def send(self, host, key, rows):
        out = subprocess.run([SENDER, '-z', '127.0.0.1', '-s', host, '-k', key, '-o', json.dumps({'data': rows})], capture_output=True, text=True)
        return out.stdout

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
        self.api.call('topologyprototype.create', [{'itemid': r, 'kind': 2, 'source': 2, 'fields': [
            {'name': '{#REM_CHASSIS}', 'value': '{#AP_MAC}'},               # a macro
            {'name': '{#REM_PORT}', 'value': 'port-{#N}'},                   # a text with macros
            {'name': '{#LOC_PORT_NUM}', 'value': '7'},                       # a constant
            {'name': '{#REM_SYSNAME}', 'value': ''}]}])                      # empty: the contract macro stays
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


if __name__ == '__main__':
    unittest.main()
