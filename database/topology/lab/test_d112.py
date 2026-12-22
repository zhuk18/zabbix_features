#!/usr/bin/env python3
"""Task 218 (D112 item 2): the server keeps the topology prototypes on every path by which it copies a discovery rule (LLD spec 2.4 items 5 to 7).

    python3 test_d112.py          needs ZBX_TOKEN (a Super admin), the server, bin/zabbix_sender, snmpsim and the generated data of R1 (lab/data/R1).

It starts its own simulator on 192.0.2.240 and stops it, and makes and removes its own template, host group, hosts, discovery rule and actions. The automatic runs are stopped while it runs.
The values it sends are collected: restore R1 (`labsim run R1 --reset`) after it.
"""
import json
import os
import socket
import struct
import subprocess
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import corpus_run_check as walk_check
import expected_check
from labsim import c1, ctl, db, model, zbx

GROUP = 'd112-test'
TEMPLATE = 'd112-template'
SIM_IP, SIM_PORT, SIM_DEVICE = '192.0.2.240', 1611, 'SW12-10-CORE-6000-48G'
SNMP_TEMPLATE = 'Topology by SNMP'
# one LLDP row as the native step gives it
ROWS = json.dumps([{'{#LOC_PORT_ID}': 'e1', '{#LOC_PORT_NUM}': '1', '{#REM_CHASSIS_TYPE}': 'macAddress', '{#REM_CHASSIS}': 'aa:bb:cc:dd:12:01', '{#REM_PORT_TYPE}': 'macAddress',
                    '{#REM_PORT}': 'aa:bb:cc:dd:12:02', '{#SOURCE}': 'lldp'}]).encode()
FIELDS = [{'name': '{#REM_PORT}', 'value': 'p{#N}'}]

settings = model.load_lab(c1.STAND_FILE).settings
api = zbx.Api(settings['zabbix']['url'])


def query(sql, params=()):
    CONN.commit()      # a new read view
    return db.rows(CONN, sql, params)


def wait(what, probe, timeout=180):
    deadline = time.time() + timeout
    while True:
        got = probe()
        if got:
            return got
        if time.time() > deadline:
            raise AssertionError('not seen in %d s: %s' % (timeout, what))
        time.sleep(1)


def reload():
    subprocess.run([walk_check.SERVER, '-c', walk_check.SERVER_CONF, '-R', 'config_cache_reload'], capture_output=True, timeout=60)
    time.sleep(2)


def send(host, key, value):
    """A trapper value; sent again while the server does not know the rule yet."""
    line = '%s\t%s\t%d\t%s\n' % (host, key, int(time.time()), value.decode())

    def once():
        with walk_check.tempfile.NamedTemporaryFile('w', suffix='.txt') as f:
            f.write(line)
            f.flush()
            out = subprocess.run([walk_check.bench.SENDER, '-z', '127.0.0.1', '-p', '10051', '-T', '-i', f.name], capture_output=True, text=True, timeout=60).stdout
        return 'failed: 0' in out
    reload()
    wait('the server takes a value of %s %s' % (host, key), once, 60)


SECTION_FIELDS = ('section', 'source', 'source_macro', 'name_template', 'key_template')


def mapping(sections):
    """The sections of a prototype (as the API takes them) in the form of rules(): (section, source, source_macro, name_template, key_template, ((name, value), ...)) each."""
    return [tuple([x['section'], x.get('source', 0), x.get('source_macro', ''), x.get('name_template', ''), x.get('key_template', '')])
            + (tuple((f['name'], f['value']) for f in x.get('fields', [])),) for x in sorted(sections, key=lambda x: x['section'])]


def rules(host):
    """key_ => the rule of the host with its topology prototype (or None), its sections (as mapping()) and its collected state."""
    out = {}
    for r in query('SELECT i.itemid, i.key_, i.templateid AS parent, p.topology_prototypeid AS proto, p.templateid AS proto_parent,'
                   ' (SELECT COUNT(*) FROM topo_lld_snapshot s WHERE s.itemid = i.itemid) AS headers,'
                   ' (SELECT COUNT(*) FROM topo_lld_row w WHERE w.itemid = i.itemid) AS row_count'
                   ' FROM items i JOIN hosts h ON h.hostid = i.hostid LEFT JOIN topology_prototype p ON p.itemid = i.itemid WHERE h.host = %s AND i.flags IN (1, 3, 5, 7)', (host,)):
        r['sections'] = []
        for x in query('SELECT topology_prototype_sectionid AS id, section, source, source_macro, name_template, key_template FROM topology_prototype_section'
                       ' WHERE topology_prototypeid = %s ORDER BY section', (r['proto'] or 0,)):
            found = tuple((f['name'], f['value']) for f in query('SELECT name, value FROM topology_prototype_field WHERE topology_prototype_sectionid = %s ORDER BY topology_prototype_fieldid', (x['id'],)))
            r['sections'].append(tuple(x[k] for k in SECTION_FIELDS) + (found,))
        out[r['key_']] = r
    return out


def collected(host, key):
    r = rules(host).get(key)
    return r if r and r['headers'] == 1 and r['row_count'] > 0 else None


def hostid_of(name):
    got = api.call('host.get', {'filter': {'host': [name]}, 'output': ['hostid']})
    return got[0]['hostid'] if got else None


def delete_hosts(names):
    ids = [hostid_of(n) for n in names]
    if any(ids):
        api.call('host.delete', [i for i in ids if i])


def register(name, metadata):
    """What an agent with active checks sends first; the server makes an autoregistration event of it."""
    reload()
    body = json.dumps({'request': 'active checks', 'host': name, 'host_metadata': metadata, 'ip': '192.0.2.239', 'port': 10050}).encode()
    with socket.create_connection(('127.0.0.1', 10051), timeout=30) as s:
        s.sendall(b'ZBXD\x01' + struct.pack('<Q', len(body)) + body)
        s.recv(65536)


class Base(unittest.TestCase):
    """The host group, the template with its topology prototypes, the run row."""

    @classmethod
    def setUpClass(cls):
        global CONN
        CONN = db.connect(settings)
        cls.addClassCleanup(CONN.close)
        cls.saved = query('SELECT automatic_runs_stopped, requested_at, requested_by, requested_reason FROM topo_run WHERE id = 1')[0]
        cls.addClassCleanup(cls.restore_run)
        cls.run_sql('UPDATE topo_run SET automatic_runs_stopped = 1 WHERE id = 1')
        for t in api.call('template.get', {'filter': {'host': [TEMPLATE]}, 'output': ['templateid']}):
            api.call('template.delete', [t['templateid']])
        got = api.call('hostgroup.get', {'filter': {'name': [GROUP]}, 'output': ['groupid']})
        cls.groupid = got[0]['groupid'] if got else api.call('hostgroup.create', {'name': GROUP})['groupids'][0]
        cls.addClassCleanup(api.call, 'hostgroup.delete', [cls.groupid])
        tgroup = api.call('templategroup.get', {'filter': {'name': ['Templates/Network devices']}, 'output': ['groupid']})[0]['groupid']
        cls.templateid = api.call('template.create', {'host': TEMPLATE, 'groups': [{'groupid': tgroup}]})['templateids'][0]
        cls.addClassCleanup(api.call, 'template.delete', [cls.templateid])
        cls.protos = {}
        for key, sections in (('d112.lldp', [{'section': 2}]), ('d112.fields', [{'section': 1}, {'section': 2, 'fields': FIELDS}, {'section': 5}])):
            itemid = api.call('discoveryrule.create', {'hostid': cls.templateid, 'name': key, 'key_': key, 'type': 2})['itemids'][0]
            cls.protos[key] = api.call('topologyprototype.create', [{'itemid': itemid, 'sections': sections}])['topology_prototypeids'][0]

    @classmethod
    def run_sql(cls, sql, params=()):
        cur = CONN.cursor()
        cur.execute(sql, params)
        cur.close()
        CONN.commit()

    @classmethod
    def restore_run(cls):
        cls.run_sql('UPDATE topo_run SET automatic_runs_stopped = %s, requested_at = %s, requested_by = %s, requested_reason = %s WHERE id = 1',
                    tuple(cls.saved[k] for k in ('automatic_runs_stopped', 'requested_at', 'requested_by', 'requested_reason')))

    def assert_copy_of_template(self, host):
        got = rules(host)
        want = rules(TEMPLATE)
        for key, t in want.items():
            h = got[key]
            self.assertEqual(str(h['parent']), str(t['itemid']), key)
            self.assertIsNotNone(h['proto'], '%s of %s has no topology prototype' % (key, host))
            self.assertEqual(h['proto_parent'], t['proto'], key)
            self.assertEqual(h['sections'], t['sections'], key)


class Autoregistration(Base):
    """Part 1: a host made by an autoregistration action; the relink by a second registration."""

    # a name of its own for each run: the server remembers the last registration of a name (also after its host is deleted) and ignores a repeat with the same data
    NAME = 'd112-autoreg-%d' % time.time()

    def setUp(self):
        delete_hosts([self.NAME])
        self.addCleanup(delete_hosts, [self.NAME])
        actionid = api.call('action.create', {'name': 'd112-autoreg', 'eventsource': 2,
                                              'filter': {'evaltype': 0, 'conditions': [{'conditiontype': 22, 'operator': 2, 'value': self.NAME}]},
                                              'operations': [{'operationtype': 2}, {'operationtype': 4, 'opgroup': [{'groupid': self.groupid}]},
                                                             {'operationtype': 6, 'optemplate': [{'templateid': self.templateid}]}]})['actionids'][0]
        self.addCleanup(api.call, 'action.delete', [actionid])

    def linked(self):
        return len(rules(self.NAME)) == 2

    def test_the_host_has_the_prototypes_and_collects(self):
        register(self.NAME, 'first')
        wait('the registered host with the template', self.linked)
        self.assert_copy_of_template(self.NAME)
        send(self.NAME, 'd112.lldp', ROWS)
        wait('a header and rows', lambda: collected(self.NAME, 'd112.lldp'))

    def test_a_relink_takes_the_new_mapping_and_drops_what_the_old_one_collected(self):
        register(self.NAME, 'first')
        wait('the registered host with the template', self.linked)
        send(self.NAME, 'd112.lldp', ROWS)
        before = wait('a header and rows', lambda: collected(self.NAME, 'd112.lldp'))
        api.call('host.update', {'hostid': hostid_of(self.NAME), 'templates': []})
        self.assertIsNone(rules(self.NAME)['d112.lldp']['proto_parent'])
        api.call('topologyprototype.update', [{'topology_prototypeid': self.protos['d112.lldp'], 'sections': [{'section': 2, 'fields': FIELDS}]}])
        self.addCleanup(api.call, 'topologyprototype.update', [{'topology_prototypeid': self.protos['d112.lldp'], 'sections': [{'section': 2}]}])
        register(self.NAME, 'second')
        wait('the template linked again', lambda: rules(self.NAME)['d112.lldp']['proto_parent'] is not None)
        self.assert_copy_of_template(self.NAME)
        after = rules(self.NAME)['d112.lldp']
        self.assertEqual(after['proto'], before['proto'])
        self.assertEqual((after['headers'], after['row_count']), (0, 0))


class HostPrototype(Base):
    """Part 1: a host made from a host prototype whose template has topology rules."""

    PARENT, CHILD = 'd112-parent', 'd112-child-a'

    def test_the_host_has_the_prototypes_and_collects(self):
        delete_hosts([self.CHILD, self.PARENT])
        parent = api.call('host.create', {'host': self.PARENT, 'groups': [{'groupid': self.groupid}]})['hostids'][0]
        self.addCleanup(delete_hosts, [self.CHILD, self.PARENT])
        ruleid = api.call('discoveryrule.create', {'hostid': parent, 'name': 'd112 hosts', 'key_': 'd112.hosts', 'type': 2})['itemids'][0]
        api.call('hostprototype.create', {'host': 'd112-child-{#H}', 'ruleid': ruleid, 'groupLinks': [{'groupid': self.groupid}], 'templates': [{'templateid': self.templateid}]})
        send(self.PARENT, 'd112.hosts', b'[{"{#H}":"a"}]')
        wait('the discovered host with the template', lambda: len(rules(self.CHILD)) == 2)
        self.assert_copy_of_template(self.CHILD)
        send(self.CHILD, 'd112.lldp', ROWS)
        wait('a header and rows', lambda: collected(self.CHILD, 'd112.lldp'))


class NestedRule(Base):
    """Part 2: a rule made from a rule prototype follows the topology prototype of the rule prototype (made through the API, server/030)."""

    HOST, KEY = 'd112-nested', 'd112.inner[a]'

    def outer(self, note):
        send(self.HOST, 'd112.outer', json.dumps([{'{#X}': 'a', '{#NOTE}': note}]).encode())

    def test_the_discovered_rule_follows_the_rule_prototype(self):
        delete_hosts([self.HOST])
        hostid = api.call('host.create', {'host': self.HOST, 'groups': [{'groupid': self.groupid}]})['hostids'][0]
        self.addCleanup(delete_hosts, [self.HOST])
        outer = api.call('discoveryrule.create', {'hostid': hostid, 'name': 'd112 outer', 'key_': 'd112.outer', 'type': 2})['itemids'][0]
        inner = api.call('discoveryruleprototype.create', {'hostid': hostid, 'ruleid': outer, 'name': 'd112 inner {#X}', 'key_': 'd112.inner[{#X}]', 'type': 2})['itemids'][0]
        protoid = api.call('topologyprototype.create', [{'itemid': inner, 'sections': [{'section': 2}]}])['topology_prototypeids'][0]

        self.outer('1')
        # the server writes the rule and then, in a transaction of its own, its topology prototype: wait for both
        got = wait('the discovered rule with its topology prototype', lambda: (rules(self.HOST).get(self.KEY) or {}).get('proto') and rules(self.HOST)[self.KEY])
        self.assertIsNone(got['proto_parent'])
        self.assertEqual(got['sections'], mapping([{'section': 2}]))
        send(self.HOST, self.KEY, ROWS)
        before = wait('a header and rows', lambda: collected(self.HOST, self.KEY))

        self.outer('2')      # nothing changed in the mapping: what was collected stays
        time.sleep(5)
        same = rules(self.HOST)[self.KEY]
        self.assertEqual((same['proto'], same['headers'], same['row_count']), (before['proto'], 1, before['row_count']))

        api.call('topologyprototype.update', [{'topology_prototypeid': protoid, 'sections': [{'section': 2, 'fields': FIELDS}]}])
        self.outer('3')
        new = mapping([{'section': 2, 'fields': FIELDS}])
        changed = wait('the new mapping', lambda: rules(self.HOST)[self.KEY]['sections'] == new and rules(self.HOST)[self.KEY])
        self.assertEqual((changed['proto'], changed['headers'], changed['row_count']), (before['proto'], 0, 0))

        api.call('topologyprototype.delete', [protoid])
        self.outer('4')
        wait('the prototype of the discovered rule removed', lambda: rules(self.HOST)[self.KEY]['proto'] is None)


class Discovery(Base):
    """Part 1: a host made by a network discovery action that links "Topology by SNMP"; unlink and unlink-and-clear of that host."""

    def test_the_host_has_the_prototypes_collects_unlinks_and_clears(self):
        template = api.call('template.get', {'filter': {'host': [SNMP_TEMPLATE]}, 'output': ['templateid']})[0]['templateid']
        data = os.path.join(HERE, 'data', 'R1', SIM_DEVICE)
        community = [f for f in os.listdir(data) if f.endswith('.snmprec')][0][:-len('.snmprec')]
        sim = subprocess.Popen([ctl.snmpsim_bin(settings), '--data-dir=%s' % data, '--agent-udpv4-endpoint=%s:%d' % (SIM_IP, SIM_PORT),
                                '--variation-modules-dir=%s' % ctl.stock_variation_dir(settings), '--variation-modules-dir=%s' % ctl.OUR_VARIATION],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(sim.wait, 30)
        self.addCleanup(sim.terminate)

        def found():
            return api.call('host.get', {'output': ['hostid', 'host'], 'filter': {'ip': SIM_IP}})

        def remove_found():
            ids = [h['hostid'] for h in found()]
            if ids:
                api.call('host.delete', ids)

        self.assertEqual(found(), [], 'a host already has the address %s' % SIM_IP)
        self.addCleanup(remove_found)
        druleid = api.call('drule.create', {'name': 'd112-discovery', 'iprange': SIM_IP, 'delay': '10s',
                                            'dchecks': [{'type': 11, 'key_': '1.3.6.1.2.1.1.5.0', 'snmp_community': community, 'ports': str(SIM_PORT)}]})['druleids'][0]
        self.addCleanup(api.call, 'drule.delete', [druleid])
        actionid = api.call('action.create', {'name': 'd112-discovery', 'eventsource': 1,
                                              'filter': {'evaltype': 0, 'conditions': [{'conditiontype': 18, 'operator': 0, 'value': druleid}]},
                                              'operations': [{'operationtype': 2}, {'operationtype': 4, 'opgroup': [{'groupid': self.groupid}]},
                                                             {'operationtype': 6, 'optemplate': [{'templateid': template}]}]})['actionids'][0]
        self.addCleanup(api.call, 'action.delete', [actionid])
        reload()

        want = rules(SNMP_TEMPLATE)
        host = wait('the discovered host', found)[0]
        name, hostid = host['host'], host['hostid']
        wait('the template on the discovered host', lambda: len(rules(name)) == len(want))
        api.call('action.update', {'actionid': actionid, 'status': 1})      # the next discovery must not link again
        self.assert_copy_of_snmp(name, want)

        def poll():
            masters = api.call('item.get', {'hostids': hostid, 'output': ['itemid'], 'filter': {'type': 20}})
            api.call('task.create', [{'type': 6, 'request': {'itemid': m['itemid']}} for m in masters])
            time.sleep(10)
            return collected(name, 'topology.discovery')
        reload()
        wait('a header and rows of topology.discovery', poll)

        api.call('host.update', {'hostid': hostid, 'templates': []})
        kept = rules(name)
        self.assertEqual(sorted(kept), sorted(want))
        for key, r in kept.items():
            self.assertIsNotNone(r['proto'], key)
            self.assertIsNone(r['proto_parent'], key)

        api.call('host.update', {'hostid': hostid, 'templates': [{'templateid': template}]})
        self.assert_copy_of_snmp(name, want)
        api.call('host.update', {'hostid': hostid, 'templates_clear': [{'templateid': template}]})
        self.assertEqual(rules(name), {})
        self.assertEqual(query('SELECT COUNT(*) AS n FROM topo_lld_snapshot WHERE hostid = %s', (hostid,))[0]['n'], 0)

    def assert_copy_of_snmp(self, name, want):
        got = rules(name)
        for key, t in want.items():
            h = got[key]
            self.assertIsNotNone(h['proto'], '%s has no topology prototype' % key)
            self.assertEqual((h['proto_parent'], h['sections']), (t['proto'], t['sections']), key)


if __name__ == '__main__':
    unittest.main()
