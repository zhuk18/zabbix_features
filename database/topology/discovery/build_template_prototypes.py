#!/usr/bin/env python3
"""Derives template_topology_by_snmp_prototypes.yaml ("Topology by SNMP (prototypes)", task 210 part 5) from template_topology_by_snmp.yaml:
the same two walk master items and four dependent rules with the same keys and steps, but every rule has Topology type None and one
topology prototype of the matching kind with no field mapped (the contract macros of the step are used as they are); the source of a
Neighbors prototype follows the step (LLDP, CDP). It has the same keys as "Topology by SNMP": the two cannot be linked to one host.
Usage: build_template_prototypes.py   (writes next to the script)"""
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
UUIDS = {  # fixed (uuid4 form), so that a rebuild gives the same file
    'template': 'ef4f6bf3ecb84d69aeb0623fdc0e8678',
    'topology.device': '64d48538ca324404ba2b9ca3e12f13d2',
    'topology.ports': '3c956b5837674aff9fefb835940b7e6c',
    'topology.lldp': 'cbee0855def1448aad249c67bb68bbe5',
    'topology.cdp': '4f5d2d91869a48c8b5bbed47d69d6f48',
    'topology.walk.core': 'd57ef772fe9949eab1131030a1ea92e3',
    'topology.walk.fdb': 'e05bc9f7974e4ab7bb345e7a0f1e22bd',
}
SOURCE = {'topology.lldp': 'LLDP', 'topology.cdp': 'CDP'}

src = open(os.path.join(HERE, 'template_topology_by_snmp.yaml')).read()
src = src.replace("version: '8.0'", "version: '8.2'")
# the technical name has no brackets (the host name rules), the visible name has
src = src.replace("template: 'Topology by SNMP'", "template: 'Topology by SNMP prototypes'").replace("name: 'Topology by SNMP'", "name: 'Topology by SNMP (prototypes)'")
src = src.replace('Replaces "Topology by SNMP (temporary JS)"; the two cannot be linked to one host.',
                  'The same walk and rules as "Topology by SNMP", but the rules have Topology type None and a topology prototype each (kind Ports, Neighbors,\n        Device) that maps the rows to the evidence; no field is mapped. The two templates have the same keys and cannot be linked to one host.')

out = []
key = None
for line in src.split('\n'):
    m = re.match(r'^(\s+)- uuid: ([0-9a-f]{32})$', line)
    m_key = re.match(r'^\s+key: (topology\.[a-z.]+)$', line)
    m_tt = re.match(r'^(\s+)topology_type: (\w+)$', line)
    if m_key:
        key = m_key.group(1)
    if m_tt:
        kind = m_tt.group(2)
        ind = m_tt.group(1)
        # the prototype goes into the rule; the type stays None (not written: default)
        pending = (ind, kind)
        continue
    out.append(line)

text = '\n'.join(out)

# add the prototype after the "description" line of each rule that had a type: do it per rule block
blocks = re.split(r'(?m)^(?=        - uuid: )', text)
res = []
in_rules = False
for b in blocks:
    mk = re.search(r'(?m)^          key: (topology\.[a-z.]+)$', b)
    if mk and mk.group(1) in ('topology.device', 'topology.ports', 'topology.lldp', 'topology.cdp') and 'master_item' in b and 'discovery_rules' not in b.split('\n')[0]:
        k = mk.group(1)
        kind = {'topology.device': 'DEVICE', 'topology.ports': 'PORTS', 'topology.lldp': 'NEIGHBORS', 'topology.cdp': 'NEIGHBORS'}[k]
        proto = "          topology_prototypes:\n            - kind: %s\n" % kind
        if k in SOURCE:
            proto += "              source: %s\n" % SOURCE[k]
        b = b.replace('          master_item:', proto + '          master_item:', 1)
    res.append(b)
text = ''.join(res)

# new uuids
def newuuid(m):
    return m.group(0)
for k, u in UUIDS.items():
    pass
uuids = re.findall(r'uuid: ([0-9a-f]{32})', text)
# template group uuid stays; the others change
keep = {uuids[0]}
mapping = {}
order = ['template', 'topology.walk.core', 'topology.walk.fdb', 'topology.device', 'topology.ports', 'topology.lldp', 'topology.cdp']
others = [u for u in uuids if u not in keep]
for u, k in zip(others, order):
    mapping[u] = UUIDS[k]
for old, new in mapping.items():
    text = text.replace(old, new)
open(os.path.join(HERE, 'template_topology_by_snmp_prototypes.yaml'), 'w').write(text)
print('written', len(mapping), 'uuids replaced')
