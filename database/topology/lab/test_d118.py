#!/usr/bin/env python3
"""Task server/030 (D118 item 10): a topology prototype on a discovery rule prototype, through the API.

    python3 test_d118.py          needs ZBX_TOKEN (a Super admin) and the server; the clone tests also need ZBX_UI_USER and ZBX_UI_PASSWORD (a Super admin).

It makes and removes its own template group, templates, host group, hosts and users. The automatic runs are stopped while it runs.
The values it sends are collected: restore R1 (`labsim run R1 --reset`) after it.
"""
import json
import os
import re
import secrets
import unittest
import urllib.parse
import urllib.request

import test_d111 as pages
import test_d112 as t
from labsim import zbx

api = t.api
PREFIX = 'd118-'
OUTER, INNER, DEEP = 'd118.outer', 'd118.inner[{#X}]', 'd118.deep[{#X},{#Y}]'
TOP = 'd118.top'
# the topology prototype of each rule prototype: each has its own content, so a copy of the wrong one is seen
CONTENT = {
    INNER: {'sections': [{'section': 2, 'name_template': 'inner {#LOC_PORT_ID}', 'fields': [{'name': '{#REM_PORT}', 'value': 'p{#N}'}]}, {'section': 5, 'name_template': 'me'}]},
    DEEP: {'sections': [{'section': 2, 'name_template': 'deep {#LOC_PORT_ID}', 'fields': [{'name': '{#REM_PORT}', 'value': 'q{#N}'}]}]},
}
TOP_SECTIONS = [{'section': 1, 'name_template': 'top'}, {'section': 2, 'name_template': 'top n'}]


def named(name_template):
    """The content of the INNER prototype with another name template."""
    return [dict(CONTENT[INNER]['sections'][0], name_template=name_template)]


def outer_value(x='a'):
    return json.dumps([{'{#X}': x}]).encode()


class Base(t.Base):
    """A host group, a template group, the automatic runs stopped. No template of t.Base."""

    @classmethod
    def setUpClass(cls):
        t.CONN = t.db.connect(t.settings)
        cls.addClassCleanup(t.CONN.close)
        cls.saved = t.query('SELECT automatic_runs_stopped, requested_at, requested_by, requested_reason FROM topo_run WHERE id = 1')[0]
        cls.addClassCleanup(cls.restore_run)
        cls.run_sql('UPDATE topo_run SET automatic_runs_stopped = 1 WHERE id = 1')
        cls.remove_leftovers()
        cls.groupid = api.call('hostgroup.create', {'name': PREFIX + 'hosts'})['groupids'][0]
        cls.addClassCleanup(api.call, 'hostgroup.delete', [cls.groupid])
        cls.tgroupid = api.call('templategroup.create', {'name': PREFIX + 'templates'})['groupids'][0]
        cls.addClassCleanup(api.call, 'templategroup.delete', [cls.tgroupid])

    @classmethod
    def remove_leftovers(cls):
        own_hosts = api.call('host.get', {'output': ['hostid'], 'filter': {'flags': 0}, 'search': {'host': PREFIX}, 'startSearch': True})
        for h in own_hosts:
            api.call('host.delete', [h['hostid']])
        for tpl in api.call('template.get', {'output': ['templateid'], 'search': {'host': PREFIX}, 'startSearch': True}):
            api.call('template.delete', [tpl['templateid']])
        for method, key in (('hostgroup', 'hosts'), ('templategroup', 'templates')):
            got = api.call(method + '.get', {'filter': {'name': [PREFIX + key]}, 'output': ['groupid']})
            if got:
                api.call(method + '.delete', [g['groupid'] for g in got])

    def tearDown(self):
        own_hosts = api.call('host.get', {'output': ['hostid'], 'filter': {'flags': 0}, 'search': {'host': PREFIX}, 'startSearch': True})
        for h in own_hosts:
            api.call('host.delete', [h['hostid']])
        # children before parents: a linked template first
        for name in ('d118-b', 'd118-clone', 'd118-a'):
            for tpl in api.call('template.get', {'output': ['templateid'], 'filter': {'host': [name]}}):
                api.call('template.delete', [tpl['templateid']])

    def make_template(self, name='d118-a', protos=True, deep=True):
        """A template with the rules of make_rules()."""
        templateid = api.call('template.create', {'host': name, 'groups': [{'groupid': self.tgroupid}]})['templateids'][0]
        return templateid, self.make_rules(templateid, protos, deep)

    def make_rules(self, templateid, protos=True, deep=True):
        """outer rule > rule prototype > rule prototype; with protos a topology prototype on both rule prototypes."""
        outer = api.call('discoveryrule.create', {'hostid': templateid, 'name': 'd118 outer', 'key_': OUTER, 'type': 2})['itemids'][0]
        ids = {OUTER: outer}
        ids[INNER] = api.call('discoveryruleprototype.create', {'hostid': templateid, 'ruleid': outer, 'name': 'd118 inner {#X}', 'key_': INNER, 'type': 2})['itemids'][0]
        if deep:
            ids[DEEP] = api.call('discoveryruleprototype.create', {'hostid': templateid, 'ruleid': ids[INNER], 'name': 'd118 deep {#Y}', 'key_': DEEP, 'type': 2})['itemids'][0]
        if protos:
            for key in (INNER, DEEP):
                if key in ids:
                    api.call('topologyprototype.create', [dict(CONTENT[key], itemid=ids[key])])
        return ids

    def assert_content(self, host, keys=(INNER, DEEP), parent=None):
        """The rule prototypes of the host have the topology prototypes; parent: the host whose prototypes they are linked to."""
        got = t.rules(host)
        for key in keys:
            self.assertIn(key, got)
            self.assertIsNotNone(got[key]['proto'], '%s of %s has no topology prototype' % (key, host))
            self.assertEqual(got[key]['sections'], t.mapping(CONTENT[key]['sections']), key)
            if parent is not None:
                self.assertEqual(got[key]['proto_parent'], t.rules(parent)[key]['proto'], key)
            else:
                self.assertIsNone(got[key]['proto_parent'], key)


class Api(Base):
    """Part 1."""

    def get(self, **options):
        return api.call('topologyprototype.get', dict({'output': 'extend', 'selectSections': 'extend'}, **options))

    def test_create_get_update_delete_on_a_rule_prototype_of_a_template(self):
        templateid, ids = self.make_template(protos=False)
        protoid = api.call('topologyprototype.create', [dict(CONTENT[INNER], itemid=ids[INNER])])['topology_prototypeids'][0]
        got = self.get(discoveryids=[ids[INNER]], selectDiscoveryRule=['key_'], selectDiscoveryRulePrototype=['key_'])
        self.assertEqual([(p['topology_prototypeid'], [(x['section'], x['fields']) for x in p['sections']]) for p in got],
                         [(protoid, [('2', CONTENT[INNER]['sections'][0]['fields']), ('5', [])])])
        self.assertEqual((got[0]['discoveryRule'], got[0]['discoveryRulePrototype']['key_']), ([], INNER))
        self.assertEqual([p['topology_prototypeid'] for p in self.get(hostids=[templateid])], [protoid])
        self.assertEqual([p['topology_prototypeid'] for p in self.get(hostids=[templateid], editable=True)], [protoid])
        api.call('topologyprototype.update', [{'topology_prototypeid': protoid, 'sections': named('changed')}])
        self.assertEqual(self.get(topology_prototypeids=[protoid])[0]['sections'][0]['name_template'], 'changed')
        api.call('topologyprototype.delete', [protoid])
        self.assertEqual(self.get(discoveryids=[ids[INNER]]), [])

    def test_a_second_one_on_a_rule_prototype_is_refused(self):
        _, ids = self.make_template(protos=False, deep=False)
        api.call('topologyprototype.create', [dict(CONTENT[INNER], itemid=ids[INNER])])
        with self.assertRaisesRegex(Exception, 'already has a topology prototype'):
            api.call('topologyprototype.create', [dict(CONTENT[INNER], itemid=ids[INNER])])

    def test_a_discovered_rule_and_a_discovered_rule_prototype_are_read_only(self):
        host = 'd118-host'
        hostid = api.call('host.create', {'host': host, 'groups': [{'groupid': self.groupid}]})['hostids'][0]
        self.make_rules(hostid)
        t.send(host, OUTER, outer_value())
        # a discovered rule (flags 5) and a discovered rule prototype (flags 7), each with the prototype LLD gave it
        t.wait('the discovered rules', lambda: all((t.rules(host).get(k) or {}).get('proto') for k in ('d118.inner[a]', 'd118.deep[a,{#Y}]')))
        for key in ('d118.inner[a]', 'd118.deep[a,{#Y}]'):
            r = t.rules(host)[key]
            with self.assertRaisesRegex(Exception, 'discovered rule', msg=key):
                api.call('topologyprototype.update', [{'topology_prototypeid': str(r['proto']), 'sections': named('mine')}])
            with self.assertRaisesRegex(Exception, 'discovered rule', msg=key):
                api.call('topologyprototype.delete', [str(r['proto'])])
            self.assertEqual(t.rules(host)[key]['sections'], r['sections'], key)
            t.CONN.commit()
            self.run_sql('DELETE FROM topology_prototype WHERE topology_prototypeid = %s', (r['proto'],))
            with self.assertRaisesRegex(Exception, 'discovered rule', msg=key):
                api.call('topologyprototype.create', [{'itemid': str(r['itemid']), 'sections': [{'section': 2}]}])

    def test_a_user_without_write_reads_and_cannot_change(self):
        templateid, ids = self.make_template(protos=False)
        protoid = api.call('topologyprototype.create', [dict(CONTENT[INNER], itemid=ids[INNER])])['topology_prototypeids'][0]
        usrgrpid = api.call('usergroup.create', {'name': PREFIX + 'readers', 'templategroup_rights': [{'id': self.tgroupid, 'permission': 2}]})['usrgrpids'][0]
        self.addCleanup(api.call, 'usergroup.delete', [usrgrpid])
        # its own role: the API access of the lab's "Admin role" is off
        roleid = api.call('role.create', {'name': PREFIX + 'role', 'type': 2, 'rules': {'api.access': 1, 'api.mode': 0}})['roleids'][0]
        self.addCleanup(api.call, 'role.delete', [roleid])
        userid = api.call('user.create', {'username': PREFIX + 'reader', 'passwd': secrets.token_urlsafe(24) + 'aA1!', 'roleid': roleid,
                                          'usrgrps': [{'usrgrpid': usrgrpid}]})['userids'][0]
        self.addCleanup(api.call, 'user.delete', [userid])
        tokenid = api.call('token.create', [{'name': PREFIX + 'token', 'userid': userid}])['tokenids'][0]
        self.addCleanup(api.call, 'token.delete', [tokenid])
        reader = zbx.Api(t.settings['zabbix']['url'], api.call('token.generate', [tokenid])[0]['token'])
        self.assertEqual([p['topology_prototypeid'] for p in reader.call('topologyprototype.get', {'discoveryids': [ids[INNER]]})], [protoid])
        self.assertEqual(reader.call('topologyprototype.get', {'discoveryids': [ids[INNER]], 'editable': True}), [])
        for method, params in (('create', [dict(CONTENT[DEEP], itemid=ids[DEEP])]), ('update', [{'topology_prototypeid': protoid, 'sections': named('mine')}]),
                               ('delete', [protoid])):
            with self.assertRaisesRegex(Exception, 'No permissions', msg=method):
                reader.call('topologyprototype.' + method, params)


class Copies(Base):
    """Part 2: the copy paths (LLD spec 2.4). Server-side linking and nested LLD are in test_d112.py."""

    def test_link_of_a_template_to_a_host_unlink_and_unlink_and_clear(self):
        templateid, _ = self.make_template()
        hostid = api.call('host.create', {'host': 'd118-host', 'groups': [{'groupid': self.groupid}]})['hostids'][0]
        api.call('host.update', {'hostid': hostid, 'templates': [{'templateid': templateid}]})
        self.assert_content('d118-host', parent='d118-a')
        api.call('host.update', {'hostid': hostid, 'templates': []})
        self.assert_content('d118-host')
        api.call('host.update', {'hostid': hostid, 'templates': [{'templateid': templateid}]})
        self.assert_content('d118-host', parent='d118-a')
        api.call('host.update', {'hostid': hostid, 'templates_clear': [{'templateid': templateid}]})
        self.assertEqual(t.rules('d118-host'), {})
        self.assertEqual(t.query('SELECT COUNT(*) AS n FROM topology_prototype p JOIN items i ON i.itemid = p.itemid WHERE i.hostid = %s', (hostid,))[0]['n'], 0)

    def test_a_template_linked_to_a_template_and_changes_after_the_link(self):
        a, ids = self.make_template(protos=False)
        b = api.call('template.create', {'host': 'd118-b', 'groups': [{'groupid': self.tgroupid}]})['templateids'][0]
        hostid = api.call('host.create', {'host': 'd118-host', 'groups': [{'groupid': self.groupid}]})['hostids'][0]
        api.call('template.update', {'templateid': b, 'templates': [{'templateid': a}]})
        api.call('host.update', {'hostid': hostid, 'templates': [{'templateid': b}]})
        # made after the link: goes down through both levels
        protos = {key: api.call('topologyprototype.create', [dict(CONTENT[key], itemid=ids[key])])['topology_prototypeids'][0] for key in (INNER, DEEP)}
        self.assert_content('d118-b', parent='d118-a')
        self.assert_content('d118-host', parent='d118-b')
        api.call('topologyprototype.delete', list(protos.values()))
        for host in ('d118-b', 'd118-host'):
            self.assertEqual([t.rules(host)[k]['proto'] for k in (INNER, DEEP)], [None, None], host)

    def test_a_template_with_prototypes_linked_to_a_template(self):
        a, _ = self.make_template()
        api.call('template.create', {'host': 'd118-b', 'groups': [{'groupid': self.tgroupid}], 'templates': [{'templateid': a}]})
        self.assert_content('d118-b', parent='d118-a')

    def top_rule(self, hostid):
        """An ordinary rule (not a prototype) with a topology prototype."""
        itemid = api.call('discoveryrule.create', {'hostid': hostid, 'name': 'd118 top', 'key_': TOP, 'type': 2})['itemids'][0]
        api.call('topologyprototype.create', [{'itemid': itemid, 'sections': TOP_SECTIONS}])

    def assert_top(self, host):
        r = t.rules(host)[TOP]
        self.assertEqual(r['sections'], t.mapping(TOP_SECTIONS), host)

    def ui(self):
        page = pages.super_page()

        def token(action, idname, objectid):
            body = page.opener.open(page.base + 'zabbix.php?' + urllib.parse.urlencode({'action': action, idname: objectid}), timeout=120).read().decode()
            found = re.search(r'_csrf_token\\?" value=\\?"([^"\\]+)', body)
            self.assertIsNotNone(found, 'no CSRF token in ' + action)
            return found.group(1)

        def post(action, data):
            request = urllib.request.Request(page.base + 'zabbix.php?action=' + action, json.dumps(data).encode(), {'Content-Type': 'application/json'})
            answer = page.opener.open(request, timeout=120).read().decode()
            self.assertIn('"success"', answer)

        return token, post

    def test_clone_of_a_template(self):
        token, post = self.ui()
        a, _ = self.make_template()
        self.top_rule(a)
        post('template.create', {'_csrf_token': token('template.edit', 'templateid', a), 'template_name': 'd118-clone', 'visiblename': 'd118-clone', 'template_groups': [self.tgroupid],
                                 'clone': 1, 'clone_templateid': a})
        self.assert_content('d118-clone')
        self.assert_top('d118-clone')

    def test_full_clone_of_a_host(self):
        token, post = self.ui()
        templateid, ids = self.make_template()
        # a host with its own rules (cloned by copy) - an unlinked template - and one with a linked template (cloned by linking)
        own = api.call('host.create', {'host': 'd118-own', 'groups': [{'groupid': self.groupid}], 'templates': [{'templateid': templateid}]})['hostids'][0]
        api.call('host.update', {'hostid': own, 'templates': []})
        self.top_rule(own)
        def clone(src, name, **more):
            post('host.create', dict({'_csrf_token': token('host.edit', 'hostid', src), 'host': name, 'visiblename': name, 'groups': [self.groupid], 'status': 0,
                                      'ipmi_authtype': -1, 'ipmi_privilege': 2, 'tls_connect': 1, 'tls_accept': 1, 'inventory_mode': -1, 'clone': 1, 'clone_hostid': src}, **more))

        clone(own, 'd118-own-clone')
        self.assert_content('d118-own-clone')
        self.assert_top('d118-own-clone')
        linked = api.call('host.create', {'host': 'd118-linked', 'groups': [{'groupid': self.groupid}], 'templates': [{'templateid': templateid}]})['hostids'][0]
        clone(linked, 'd118-linked-clone', templates=[templateid])
        self.assert_content('d118-linked-clone', parent='d118-a')


class Server(Base):
    """The server's side of part 2: a template linked by a host prototype (LLD spec 2.4 item 5) and rules made by nested LLD, two levels (item 6)."""

    def test_a_host_of_a_host_prototype_and_the_rules_nested_lld_makes(self):
        templateid, _ = self.make_template()
        parent = api.call('host.create', {'host': 'd118-parent', 'groups': [{'groupid': self.groupid}]})['hostids'][0]
        ruleid = api.call('discoveryrule.create', {'hostid': parent, 'name': 'd118 hosts', 'key_': 'd118.hosts', 'type': 2})['itemids'][0]
        api.call('hostprototype.create', {'host': 'd118-child-{#H}', 'ruleid': ruleid, 'groupLinks': [{'groupid': self.groupid}], 'templates': [{'templateid': templateid}]})
        t.send('d118-parent', 'd118.hosts', b'[{"{#H}":"a"}]')
        child = 'd118-child-a'
        t.wait('the discovered host with the template', lambda: len(t.rules(child)) == 3)
        self.assert_content(child, parent='d118-a')

        def copy_of(key, of):
            r = t.rules(child).get(key)
            return r and r['proto'] and r['proto_parent'] is None and r['sections'] == t.mapping(CONTENT[of]['sections'])

        t.send(child, OUTER, outer_value())
        t.wait('the first level', lambda: copy_of('d118.inner[a]', INNER) and copy_of('d118.deep[a,{#Y}]', DEEP))
        t.send(child, 'd118.inner[a]', b'[{"{#Y}":"b"}]')
        t.wait('the second level', lambda: copy_of('d118.deep[a,b]', DEEP))


class ExportImport(Base):
    """Part 3: a rule prototype with its topology prototype is exported and imported back equal."""

    RULES = {'templates': {'createMissing': True, 'updateExisting': True}, 'discoveryRules': {'createMissing': True, 'updateExisting': True},
             'template_groups': {'createMissing': True}}

    def prototypes(self, name):
        templateid = api.call('template.get', {'filter': {'host': [name]}, 'output': ['templateid']})[0]['templateid']
        got = api.call('topologyprototype.get', {'hostids': [templateid], 'output': ['uuid', 'discover'],
                                                 'selectSections': 'extend', 'selectDiscoveryRule': ['key_'], 'selectDiscoveryRulePrototype': ['key_']})
        out = {}
        for p in got:
            parent = p.pop('discoveryRule') or p.pop('discoveryRulePrototype')
            for k in ('topology_prototypeid', 'discoveryRule', 'discoveryRulePrototype'):
                p.pop(k, None)
            out[parent['key_']] = p
        return templateid, out

    def test_round_trip(self):
        self.make_template()
        templateid, before = self.prototypes('d118-a')
        self.assertEqual(sorted(before), sorted([INNER, DEEP]))
        source = api.call('configuration.export', {'format': 'yaml', 'options': {'templates': [templateid]}})
        self.assertEqual(source.count('topology_prototypes:'), 2, source)
        api.call('template.delete', [templateid])
        for _ in ('a new template', 'over the same one'):
            api.call('configuration.import', {'format': 'yaml', 'source': source, 'rules': self.RULES})
            self.assertEqual(self.prototypes('d118-a')[1], before)


if __name__ == '__main__':
    unittest.main()
