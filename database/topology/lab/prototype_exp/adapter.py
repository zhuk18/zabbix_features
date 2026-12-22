"""Input adapter (task 207 part 1): the rows of `topo_lld_snapshot` of a lab step -> the host dicts that the engines read.

The engines (engines.py, engines2.py) and the reference (resolve.py) read the rows of the offline experiment: one dict per host with the LLD macros as keys
(`{#IFINDEX}`, `{#LOC_PORT_ID}` ...), values as strings. The rows that the server stores (`topologysnapshot.get`, `rows_json`, what ingest reads; lab report
`steps[n]['snapshot_rows']`) are the same rows after the macro paths: lower case field names (`if_index`, `rem_chassis`), values already normalized by the server
(MAC in lower case with colons, the LLDP port id subtypes as names, `source` of the row), integers as numbers. This module maps one to the other, nothing else:
no value is changed except int -> str. It reads no database; the snapshot rows come from a dict.

  snapshot_rows : {'<host>/<rule>': [row, ...]}, <rule> in device | ports | lldp | cdp   (zbx.snapshot_rows of the lab, the same keys)
  ips           : {'<host>': '<SNMP interface address>'}  (the engines key a reporter by chassis and SNMP address; the run does the same: the address is the host's interface)

The engines call the rules of a host `device`, `ports`, `lldp`, `cdp` (the four discovery rules of the template); `RULES`.
"""
import hashlib
import json
import re

RULES = ('device', 'ports', 'lldp', 'cdp')

# the field names of the ports rows (the template's macro paths: ifTable names, not the field name upper-cased)
_PORT_MACROS = {'if_index': '{#IFINDEX}', 'name': '{#IFNAME}', 'descr': '{#IFDESCR}', 'alias': '_ifalias', 'if_type': '{#IFTYPE}', 'mac': '{#IFMAC}',
                'admin_status': '{#IFADMINSTATUS}', 'oper_status': '{#IFOPERSTATUS}', 'speed': '{#IFSPEED}'}
# the CDP rows name the local port by its ifIndex and ifName
_CDP_MACROS = {'if_index': '{#IFINDEX}', 'if_name': '{#IFNAME}'}


def _macro(table, field):
    return table.get(field) or '{#%s}' % field.upper()


def _value(v):
    return v if isinstance(v, str) else str(v)


_MAC = re.compile(r'^([0-9a-f]{2}[:-]){5}[0-9a-f]{2}$', re.I)


def _chassis_type(value, given):
    """A chassis without a subtype is read as a MAC address when it is one: the ingest accepts `null`, `''` and `macAddress` alike (IngestObserve, IngestSelf), and the rows of the
    older lab scenarios (lab.yaml, S1 to S15) carry no `*_chassis_type`."""
    return given if given else ('macAddress' if isinstance(value, str) and _MAC.match(value) else None)


def to_macro_row(rule, row):
    """One snapshot row -> the macro row of the experiment."""
    table = _PORT_MACROS if rule == 'ports' else _CDP_MACROS if rule == 'cdp' else {}
    out = {_macro(table, k): _value(v) for k, v in row.items() if v is not None}
    for side in ('loc', 'rem'):
        t = _chassis_type(row.get(side + '_chassis'), row.get(side + '_chassis_type'))
        if t and row.get(side + '_chassis') is not None:
            out['{#%s_CHASSIS_TYPE}' % side.upper()] = t
    return out


def rows_hash(rows):
    """The identity of the input of a rule for the mode `changed only`: the hash of its rows (the server compares `rows_hash` the same way)."""
    return hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def host_dict(name, rules, ip):
    """The host dict of the engines from the snapshot rows of one host: `rules` is {rule: [rows]} (a rule without a snapshot is not in it).

    sysName: `loc_sysname` of the device rule (the host name when there is none). loc_chassis: of the device rule, else of the first row of any rule (every row carries it).
    """
    device = (rules.get('device') or [{}])[0]
    any_row = next((r for rule in ('ports', 'lldp', 'cdp') for r in rules.get(rule, [])), {})
    chassis = device.get('loc_chassis') or any_row.get('loc_chassis')
    chassis_type = _chassis_type(chassis, device.get('loc_chassis_type') or any_row.get('loc_chassis_type'))
    h = {'device': name, 'sysName': device.get('loc_sysname') or name, 'snmp_ip': ip,
         'loc_chassis': {'{#LOC_CHASSIS_TYPE}': chassis_type, '{#LOC_CHASSIS}': chassis} if chassis else {},
         'ports': [to_macro_row('ports', r) for r in rules.get('ports', [])],
         'neighbors_lldp': [to_macro_row('lldp', r) for r in rules.get('lldp', [])],
         'neighbors_cdp': [to_macro_row('cdp', r) for r in rules.get('cdp', [])],
         '_rules': sorted(rules, key=RULES.index),
         '_hash': {rule: rows_hash(rows) for rule, rows in rules.items()}}
    return h


def hosts_from_snapshot_rows(snapshot_rows, ips=None):
    """{'<host>/<rule>': rows} -> the list of host dicts, sorted by host name. A host the engines need an address for and `ips` has none: the address is None (no ip key)."""
    ips = ips or {}
    per_host = {}
    for key, rows in snapshot_rows.items():
        host, _, rule = key.rpartition('/')
        if rule in RULES:
            per_host.setdefault(host, {})[rule] = rows
    return [host_dict(h, per_host[h], ips.get(h)) for h in sorted(per_host)]
