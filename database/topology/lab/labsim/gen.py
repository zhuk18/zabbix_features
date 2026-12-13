"""Generator: lab state -> snmpsim data (topology-4-lab-simulator.md "Generator")."""
import hashlib
import json
import os
import re
import shutil

from . import replay
from .model import LabError, split_port

# A record after every walked OID. Without it the last walked column (ifName) is the end of the device's MIB, and a bulk walk
# of it ends in endOfMibView inside the table: push.py counts that as a truncated walk (topology-3-push-delivery.md "Design
# rules" 3). A real device always has more MIB after ifXTable. Enterprise 99999 sorts after CDP (…4.1.9) and is never walked.
LAB_TAIL = (1, 3, 6, 1, 4, 1, 99999, 1)

# subtree name -> root OID. A subtree that changes in any step of the scenario goes through labmultiplex.
SUBTREES = {
    'lldp': (1, 0, 8802, 1, 1, 2),
    'lag': (1, 2, 840, 10006, 300, 43),
    'mib2': (1, 3, 6, 1, 2, 1),
    'cdp': (1, 3, 6, 1, 4, 1, 9, 9, 23),
    'tail': LAB_TAIL,
}
CONTROL_SUFFIX = (99999, 0)

# OID roots of the two master items of "Topology by SNMP" (template_topology_by_snmp.yaml; the template is the source).
CORE_ROOTS = [(1, 3, 6, 1, 2, 1, 1, 5), (1, 3, 6, 1, 2, 1, 2, 2, 1), (1, 3, 6, 1, 2, 1, 31, 1, 1, 1, 1),
              (1, 3, 6, 1, 2, 1, 31, 1, 1, 1, 15), (1, 0, 8802, 1, 1, 2, 1, 3, 2), (1, 0, 8802, 1, 1, 2, 1, 3, 7),
              (1, 0, 8802, 1, 1, 2, 1, 4, 1), (1, 0, 8802, 1, 1, 2, 1, 4, 2), (1, 2, 840, 10006, 300, 43, 1, 2, 1, 1, 13),
              (1, 3, 6, 1, 4, 1, 9, 9, 23, 1, 2, 1, 1), (1, 3, 6, 1, 4, 1, 9, 9, 23, 1, 3, 1),
              (1, 0, 8802, 1, 1, 2, 1, 3, 3), (1, 0, 8802, 1, 1, 2, 1, 3, 6), (1, 3, 6, 1, 4, 1, 9, 9, 23, 1, 3, 4),
              (1, 0, 8802, 1, 1, 2, 1, 3, 1)]
FDB_ROOTS = [(1, 3, 6, 1, 2, 1, 17, 1, 4, 1, 2), (1, 3, 6, 1, 2, 1, 17, 7, 1, 2, 2, 1), (1, 3, 6, 1, 2, 1, 17, 4, 3, 1)]

LLDP_CAPS = ('other', 'repeater', 'bridge', 'wlanAccessPoint', 'router', 'telephone', 'docsisCableDevice', 'stationOnly')
CDP_CAPS = ('router', 'transBridge', 'srcRouteBridge', 'switch', 'host', 'igmp', 'repeater', 'voip', 'remotelyManaged', 'cvtaStpDispute', 'twoPortMacRelay')

LLDP_REM = (1, 0, 8802, 1, 1, 2, 1, 4, 1, 1)
SYMBOLIC = {   # oid names accepted by override_oid
    'lldpRemChassisIdSubtype': LLDP_REM + (4,), 'lldpRemChassisId': LLDP_REM + (5,),
    'lldpRemPortIdSubtype': LLDP_REM + (6,), 'lldpRemPortId': LLDP_REM + (7,),
    'lldpRemPortDesc': LLDP_REM + (8,), 'lldpRemSysName': LLDP_REM + (9,),
    'lldpLocChassisId': (1, 0, 8802, 1, 1, 2, 1, 3, 2), 'sysName': (1, 3, 6, 1, 2, 1, 1, 5),
    'ifName': (1, 3, 6, 1, 2, 1, 31, 1, 1, 1, 1), 'ifDescr': (1, 3, 6, 1, 2, 1, 2, 2, 1, 2),
}


def oid_str(t):
    return '.'.join(map(str, t))


def parse_oid(s):
    return tuple(int(x) for x in s.strip('.').split('.'))


def mac_bytes(mac):
    return bytes(int(x, 16) for x in mac.split(':'))


def chassis_code(dev):
    """lldpRemChassisIdSubtype of a device (lab spec 2.45 §4.1): 4 macAddress (default) or 5 networkAddress (`chassis: {subtype: networkAddress, value: 10.0.0.1}`)."""
    return 5 if (dev.get('chassis') or {}).get('subtype') == 'networkAddress' else 4


def chassis_bytes(dev):
    """The octets of the chassis ID: a MAC, or for networkAddress the address family 1 (IPv4) and the four octets of the address (IANA address family numbers, LLDP-MIB LldpChassisId)."""
    value = dev['chassis']['value']
    if chassis_code(dev) == 5:
        return b'\x01' + bytes(int(x) for x in value.split('.'))
    return mac_bytes(value)


def mac_text(b):
    return ':'.join('%02x' % x for x in b)


def enc_str(s):
    b = s.encode() if isinstance(s, str) else s
    if all(32 <= c < 127 for c in b) and b == b.strip():
        return '4', b.decode()
    return '4x', b.hex()


def long_name(name):
    m = re.match(r'^Gi(\d.*)$', name)
    return 'GigabitEthernet' + m.group(1) if m else name


def default_port_mac(dev, p):
    prefix = dev.get('port_mac_prefix')
    if prefix:
        return '%s:00:%02x' % (prefix, p['ifindex'])
    h = hashlib.sha1(('%s/%s' % (dev['sysname'], p['name'])).encode()).digest()
    return '02:' + ':'.join('%02x' % x for x in h[:5])


def port_mac(dev, p):
    return (p.get('mac') or default_port_mac(dev, p)).lower()


class Records(dict):
    """oid tuple -> (tag, value)."""

    def put(self, oid, tag, value):
        self[tuple(oid)] = (tag, str(value))

    def put_str(self, oid, s):
        tag, v = enc_str(s)
        self.put(oid, tag, v)

    def put_hex(self, oid, b):
        self.put(oid, '4x', b.hex())


def _loc_port_num(dev, p):
    mode = dev.get('lldp_loc_port_num', 'ifindex')
    if mode == 'ifindex':
        return p['ifindex']
    if mode == 'sequential':
        return [q['ifindex'] for q in sorted(dev['ports'], key=lambda q: q['ifindex'])].index(p['ifindex']) + 1
    m = re.match(r'^offset:(-?\d+)$', str(mode))
    if m:
        return p['ifindex'] + int(m.group(1))
    raise LabError('device %s: bad lldp_loc_port_num %r' % (dev['sysname'], mode))


SUBTYPE_CODES = {'interfaceName': 5, 'macAddress': 3, 'local': 7}


def _port_id(dev, p):
    sub = dev.get('lldp_local_port_subtype') or 'interfaceName'
    if sub == 'interfaceName':
        return 5, p['name']
    if sub == 'macAddress':
        return 3, bytes.fromhex(port_mac(dev, p).replace(':', ''))
    return 7, str(_loc_port_num(dev, p))     # the local port number: an ifIndex only when lldp_loc_port_num is ifindex


SNMPREC_LINE = re.compile(r'^(\d+(?:\.\d+)*)\|(\d+[xe]?)\|(.*)$')


IF_ENTRY = (1, 3, 6, 1, 2, 1, 2, 2, 1)           # ifEntry: column, ifIndex
IFX_ENTRY = (1, 3, 6, 1, 2, 1, 31, 1, 1, 1)      # ifXEntry: column, ifIndex

# counters that grow with time (lab spec 5.1): column -> (direction, width). The 32-bit ifTable counters are the low 32 bits of the 64-bit ifXTable ones.
COUNTER_COLUMNS = {IFX_ENTRY + (6,): ('in', 64), IFX_ENTRY + (10,): ('out', 64), IF_ENTRY + (10,): ('in', 32), IF_ENTRY + (16,): ('out', 32)}


def port_load(lab, p):
    """(in %, out %) of a port: its own `load`, else the setting `load` of the lab (default 0)."""
    default = float(lab.settings.get('load', 0) or 0)
    own = p.get('load') or {}
    return float(own.get('in', default)), float(own.get('out', default))


def counter_spec(lab, name, ports):
    """The counters of a device in one lab state: ({oid: [key, width]}, {key: initial}, {key: octets per second}). The rate is speed / 8 * load / 100."""
    oids, initial, rates = {}, {}, {}
    for p in ports:
        i = p['ifindex']
        load_in, load_out = port_load(lab, p)
        speed = float(p.get('speed', lab.settings.get('speed', 1000000000)))
        for direction, pct in (('in', load_in), ('out', load_out)):
            key = '%d:%s' % (i, direction)
            initial[key] = 5000000 * i + (1000 if direction == 'out' else 0)
            rates[key] = speed / 8.0 * pct / 100.0
        for column, (direction, width) in COUNTER_COLUMNS.items():
            oids[oid_str(column + (i,))] = ['%d:%s' % (i, direction), width]
    return oids, initial, rates


def corpus_records(path, ifindex=False):
    """The records of a corpus file (snmprec) plus the end record of "Generator" (lab spec §5.2). A line that does not parse stops the
    generator: nothing is written. The OIDs are sorted numerically when the lines are written (see lines())."""
    r = Records()
    try:
        with open(path, 'rb') as f:
            raw = f.read()
    except OSError as e:
        raise LabError('corpus file %s: %s' % (path, e.strerror))
    for n, line in enumerate(raw.decode('utf-8', errors='surrogateescape').splitlines(), 1):
        if line.strip() == '':
            continue
        m = SNMPREC_LINE.match(line)
        if not m:
            raise LabError('corpus file %s line %d does not parse: %r' % (path, n, line[:60]))
        tag, value = m.group(2), m.group(3)
        if tag in ('4', '4e') and value[-1:] in (' ', '\t'):
            # snmpsim strips the trailing white space of a line, except in a hex value: an octet string that ends in 0x20 or 0x09 (a MAC such as 8c:6d:77:f8:64:20) would be served one octet short
            # (task 135 part 2, F22). The same bytes go out as `4x`, so the device sends what the corpus recorded.
            raw_bytes = value.encode('latin-1', errors='replace').decode('unicode_escape').encode('latin-1') if tag == '4e' else value.encode('utf-8', errors='surrogateescape')
            tag, value = '4x', raw_bytes.hex()
        r[parse_oid(m.group(1))] = (tag, value)
    if not r:
        raise LabError('corpus file %s has no records' % path)
    if ifindex:
        # ifIndex of IF-MIB is the index of the row by definition (ifIndex.N = N); the corpus does not record that column
        for oid in list(r):
            for entry in (IF_ENTRY, IFX_ENTRY):
                if len(oid) == len(entry) + 2 and oid[:len(entry)] == entry and not (entry is IF_ENTRY and oid[len(entry)] == 1):
                    r.setdefault(IF_ENTRY + (1, oid[-1]), ('2', str(oid[-1])))
    r.put_str(LAB_TAIL + (0,), 'end of lab data')
    return r


def device_records(lab, name):
    """All SNMP records of one monitored device in one lab state."""
    dev = lab.devices[name]
    if dev.get('replay'):
        return Records(replay.records_at(lab, name))
    if dev.get('snmprec'):
        return corpus_records(dev['snmprec'], dev.get('corpus_ifindex', False))
    s = lab.settings
    omit = {d['mib'] for d in lab.active_deviations('omit_mib') if d['device'] == name}
    renum = {}
    for d in lab.active_deviations('ifindex_renumber'):
        if d['device'] == name:
            for i, p in enumerate(sorted(dev['ports'], key=lambda q: q['ifindex'])):
                renum[p['name']] = d['map'][p['name']] if 'map' in d and p['name'] in d['map'] \
                    else p['ifindex'] + int(d.get('offset', 0))
    ports = []
    for p in dev['ports']:
        q = dict(p)
        q['ifindex'] = renum.get(p['name'], p['ifindex'])
        ports.append(q)
    by_name = {p['name']: p for p in ports}
    dev = dict(dev, ports=ports)
    r = Records()

    # system group: sysName is walked by the template; sysDescr/sysUpTime serve the fault files
    r.put_str((1, 3, 6, 1, 2, 1, 1, 1, 0), 'lab device %s' % name)
    r.put((1, 3, 6, 1, 2, 1, 1, 3, 0), '67', 0)
    r.put_str((1, 3, 6, 1, 2, 1, 1, 5, 0), dev['sysname'])

    # IF-MIB
    base = (1, 3, 6, 1, 2, 1, 2, 2, 1)
    xbase = (1, 3, 6, 1, 2, 1, 31, 1, 1, 1)
    for p in ports:
        i = p['ifindex']
        r.put(base + (1, i), '2', i)
        r.put_str(base + (2, i), p['name'])
        r.put(base + (3, i), '2', 161 if p.get('type') == 'lag' else 6)
        r.put(base + (4, i), '2', 1500)
        r.put(base + (5, i), '66', p.get('speed', s.get('speed', 1000000000)))
        r.put_hex(base + (6, i), bytes.fromhex(port_mac(dev, p).replace(':', '')))
        r.put(base + (7, i), '2', 2 if p.get('admin') == 'down' else 1)
        r.put(base + (8, i), '2', 2 if p.get('oper') == 'down' else 1)
        r.put(base + (9, i), '67', 0)
        for column in (10, 16):                                      # ifInOctets, ifOutOctets: the value is the initial one; labmultiplex makes it grow (counters.json)
            r.put(base + (column, i), '65', 0)
        for column in (13, 14, 19, 20):                              # ifInDiscards, ifInErrors, ifOutDiscards, ifOutErrors
            r.put(base + (column, i), '65', 0)
        r.put_str(xbase + (1, i), p['name'])
        for column in (6, 10):                                       # ifHCInOctets, ifHCOutOctets
            r.put(xbase + (column, i), '70', 0)
        r.put(xbase + (15, i), '66', int(p.get('speed', s.get('speed', 1000000000))) // 1000000)           # ifHighSpeed in Mbit/s
        r.put_str(xbase + (18, i), p.get('alias') or '')            # ifAlias

    # LAG
    if 'lag' not in omit:
        for p in ports:
            if p.get('type') == 'lag':
                for m in p.get('members') or []:
                    r.put((1, 2, 840, 10006, 300, 43, 1, 2, 1, 1, 13, by_name[m]['ifindex']), '2', p['ifindex'])

    # neighbors per local port: (far device name, far port name)
    neighbors = {}
    for a, b in lab.cables:
        for near, far in ((a, b), (b, a)):
            nd, np_ = split_port(near)
            fd, fp = split_port(far)
            neighbors.setdefault((nd, np_), []).append((fd, fp))
    for d in lab.active_deviations('one_sided_cable'):
        a, b = d['cable']
        writer = d['writes']
        silent = b if writer == a else a
        sd, sp = split_port(silent)
        neighbors[(sd, sp)] = [n for n in neighbors.get((sd, sp), []) if '%s:%s' % n != writer]
    # An extra neighbor with `protocols` is written only to the tables of these protocols (a lab extension, task 047: the LLDP rule of a reporter shows X on a port while
    # its CDP rule shows Y). Without the key it is in both, as before.
    only_in = {}      # (near device, near port, far device, far port) -> protocols that carry it
    for d in lab.active_deviations('extra_lldp_neighbor'):
        nd, np_ = split_port(d['port'])
        for far in d['neighbors']:
            fd, fp = split_port(far)
            if (fd, fp) not in neighbors.setdefault((nd, np_), []):
                neighbors[(nd, np_)].append((fd, fp))
            if d.get('protocols') is not None:
                only_in[(nd, np_, fd, fp)] = set(d['protocols'])
    carries = lambda near_port, far_dev, far_port, protocol: protocol in only_in.get((name, near_port, far_dev, far_port), (protocol,))

    # LLDP
    if dev['lldp'] and 'lldp' not in omit:
        with_sub = bool(s.get('emit_subtypes')) or bool(dev.get('lldp_local_port_subtype'))
        loc_table = bool(dev.get('lldp_local_port_subtype')) or dev.get('lldp_loc_port_num', 'ifindex') != 'ifindex' \
            or bool(s.get('emit_loc_port_table'))
        lb = (1, 0, 8802, 1, 1, 2, 1, 3)
        own_chassis = dev.get('lldp_local_chassis', True)      # lab 2.50 §4.1: false = no lldpLocChassisIdSubtype and no lldpLocChassisId (RouterOS 7.11, 7.13)
        if own_chassis:
            r.put_hex(lb + (2, 0), chassis_bytes(dev))
        # the own data of the device (lab spec 4.1, 2.34; LLD spec 2.19 source `device`): its system name and enabled capabilities
        r.put_str(lb + (3, 0), dev['sysname'])
        if dev.get('lldp_capabilities'):
            r.put_hex(lb + (6, 0), bytes([sum(0x80 >> LLDP_CAPS.index(c) for c in dev['lldp_capabilities']), 0]))
        if own_chassis and (s.get('emit_subtypes') or chassis_code(dev) != 4):
            r.put(lb + (1, 0), '2', chassis_code(dev))
        if loc_table:
            for p in ports:
                n = _loc_port_num(dev, p)
                sub, pid = _port_id(dev, p)
                r.put(lb + (7, 1, 2, n), '2', sub)
                (r.put_hex if isinstance(pid, bytes) else r.put_str)(lb + (7, 1, 3, n), pid)
                r.put_str(lb + (7, 1, 4, n), p.get('desc') or long_name(p['name']))
        for p in ports:
            n = _loc_port_num(dev, p)
            for k, (fd, fp) in enumerate(neighbors.get((name, p['name']), []), 1):
                if not carries(p['name'], fd, fp, 'lldp'):
                    continue
                if fd not in lab.devices:
                    raise LabError('cable to unknown device %s' % fd)
                far = lab.devices[fd]
                if not far['lldp']:
                    continue                                   # a CDP-only device (lldp: false, cdp: true): its neighbors get only a CDP entry (lab spec 4.1)
                fport = next((q for q in far['ports'] if q['name'] == fp), None)
                if fport is None:
                    raise LabError('unknown port %s:%s' % (fd, fp))
                # `lldp_index` of the near device (task 082, LLD spec 2.17): `three_part` (default) TimeMark.LocalPortNum.RemIndex; `two_part` LocalPortNum.RemIndex, the TimeMark left out
                # (TP-Link JetStream T2600G HW v4); `both` the neighbor in both forms (a device that lists it twice)
                lldp_index = dev.get('lldp_index', 'three_part')
                for ix in {'three_part': [(0, n, k)], 'two_part': [(n, k)], 'both': [(n, k), (0, n, k)]}[lldp_index]:
                    # lab 2.50 §4.1 `lldp_chassis: port_mac`: the neighbor's row names this device by the MAC of the sending port (subtype 4), not by `chassis`
                    sending_port_mac = far.get('lldp_chassis', 'chassis') == 'port_mac'
                    if with_sub or far.get('lldp_local_port_subtype') or s.get('emit_subtypes') or chassis_code(far) != 4:
                        r.put(LLDP_REM + (4,) + ix, '2', 4 if sending_port_mac else chassis_code(far))
                        fsub, fpid = _port_id(far, fport)
                        r.put(LLDP_REM + (6,) + ix, '2', fsub)
                    else:
                        fpid = fport['name']
                        if sending_port_mac:
                            r.put(LLDP_REM + (4,) + ix, '2', 4)
                    r.put_hex(LLDP_REM + (5,) + ix, mac_bytes(port_mac(far, fport)) if sending_port_mac else chassis_bytes(far))
                    (r.put_hex if isinstance(fpid, bytes) else r.put_str)(LLDP_REM + (7,) + ix, fpid)
                    r.put_str(LLDP_REM + (8,) + ix, fport.get('desc') or long_name(fport['name']))
                    r.put_str(LLDP_REM + (9,) + ix, far['sysname'])
                    if far.get('lldp_capabilities'):
                        # lldpRemSysCapEnabled (LLD spec 2.14): LldpSystemCapabilitiesMap, bit 0 = the most significant bit of the first octet
                        r.put_hex(LLDP_REM + (12,) + ix, bytes([sum(0x80 >> LLDP_CAPS.index(c) for c in far['lldp_capabilities']), 0]))
                    if s.get('emit_mgmt_addr') and (far.get('mgmt_ip') or far.get('ip')):
                        # `mgmt_ip` of a device that has no ip of its own (a neighbor that is no host); lab spec 2.45 §4.1
                        ip = bytes(int(x) for x in (far.get('mgmt_ip') or far['ip']).split('.'))
                        r.put((1, 0, 8802, 1, 1, 2, 1, 4, 2, 1, 3) + ix + (1, 4) + tuple(ip), '2', 2)

    # CDP
    if dev['cdp'] and 'cdp' not in omit:
        r.put((1, 3, 6, 1, 4, 1, 9, 9, 23, 1, 3, 1, 0), '2', 1)
        # cdpGlobalDeviceId: the value that its neighbors get as cdpCacheDeviceId (`cdp_device_id`), or `own_cdp_device_id` (S13: a device that its neighbors know by an old name)
        own_id = dev.get('own_cdp_device_id', dev.get('cdp_device_id', 'name'))
        if own_id == 'name':
            r.put_str((1, 3, 6, 1, 4, 1, 9, 9, 23, 1, 3, 4, 0), dev['sysname'])
        elif own_id == 'mac':
            r.put_hex((1, 3, 6, 1, 4, 1, 9, 9, 23, 1, 3, 4, 0), mac_bytes(dev['chassis']['value']))
        else:
            r.put_str((1, 3, 6, 1, 4, 1, 9, 9, 23, 1, 3, 4, 0), own_id)
        cb = (1, 3, 6, 1, 4, 1, 9, 9, 23, 1, 2, 1, 1)
        for p in ports:
            for k, (fd, fp) in enumerate(neighbors.get((name, p['name']), []), 1):
                far = lab.devices[fd]
                if not far['cdp'] or not carries(p['name'], fd, fp, 'cdp'):
                    continue
                ix = (p['ifindex'], k)
                # cdpCacheDeviceId (lab spec 4.1, 2.21): the sysname (default), the chassis MAC as 6 binary bytes, or a literal text
                device_id = far.get('cdp_device_id', 'name')
                if device_id == 'name':
                    r.put_str(cb + (6,) + ix, far['sysname'])
                elif device_id == 'mac':
                    r.put_hex(cb + (6,) + ix, mac_bytes(far['chassis']['value']))
                else:
                    r.put_str(cb + (6,) + ix, device_id)
                r.put_str(cb + (7,) + ix, fp)
                if far.get('cdp_capabilities'):
                    # cdpCacheCapabilities (LLD spec 2.14): a 32-bit number, the names by the value of the bit (router 0x01, transBridge 0x02, ...)
                    r.put_hex(cb + (9,) + ix, sum(1 << CDP_CAPS.index(c) for c in far['cdp_capabilities']).to_bytes(4, 'big'))
                # cdpCacheAddress: `true` the device ip, `false` none (default), or an IPv4 address (another device's: the VRRP case of S8)
                address = far.get('cdp_address', False)
                address = far.get('ip') if address is True else (address or None)
                if address:
                    r.put(cb + (3,) + ix, '2', 1)
                    r.put_hex(cb + (4,) + ix, bytes(int(x) for x in str(address).split('.')))

    # FDB
    if dev['fdb'] != 'none' and 'fdb' not in omit:
        macs = {}      # ifindex -> [mac bytes]
        for p in ports:
            for fd, fp in neighbors.get((name, p['name']), []):
                far = lab.devices[fd]
                fport = next(q for q in far['ports'] if q['name'] == fp)
                macs.setdefault(p['ifindex'], []).append(bytes.fromhex(port_mac(far, fport).replace(':', '')))
        # synthetic MACs behind a port: lab.yaml fdb_extra, kept in settings as {Dev:Port: {count, vlan}}
        for ref, e in (s.get('fdb_extra') or {}).items():
            ed, ep = split_port(ref)
            if ed == name and ep in by_name:
                for k in range(int(e['count'])):
                    macs.setdefault(by_name[ep]['ifindex'], []).append(bytes([2, 0xfe, 0, by_name[ep]['ifindex'] & 255, k >> 8, k & 255]))
        for p in ports:
            r.put((1, 3, 6, 1, 2, 1, 17, 1, 4, 1, 2, p['ifindex']), '2', p['ifindex'])
        for i, ml in macs.items():
            for m in ml:
                if dev['fdb'] == 'qbridge':
                    r.put((1, 3, 6, 1, 2, 1, 17, 7, 1, 2, 2, 1, 2, 1) + tuple(m), '2', i)
                    r.put((1, 3, 6, 1, 2, 1, 17, 7, 1, 2, 2, 1, 3, 1) + tuple(m), '2', 3)
                else:
                    r.put_hex((1, 3, 6, 1, 2, 1, 17, 4, 3, 1, 1) + tuple(m), m)
                    r.put((1, 3, 6, 1, 2, 1, 17, 4, 3, 1, 2) + tuple(m), '2', i)
                    r.put((1, 3, 6, 1, 2, 1, 17, 4, 3, 1, 3) + tuple(m), '2', 3)

    r.put_str(LAB_TAIL + (0,), 'end of lab data')

    # override_oid deviations (last: they replace values written above)
    for d in lab.active_deviations('override_oid'):
        if d['device'] != name:
            continue
        key = SYMBOLIC.get(d['oid'])
        prefix = key if key else parse_oid(d['oid'])
        hit = [o for o in r if o[:len(prefix)] == prefix and (len(prefix) < len(o) or not key)]
        if 'row' in d:      # restrict to the row of a local port (lldpRem* rows only)
            n = _loc_port_num(dev, by_name[d['row']])
            hit = [o for o in hit if len(o) > len(prefix) + 1 and o[len(prefix) + 1] == n]
        if not hit:
            raise LabError('deviation %s: no OID matches %s' % (d['id'], d['oid']))
        for o in hit:
            if 'value_hex' in d:
                r.put(o, '4x', d['value_hex'])
            else:
                tag, v = enc_str(str(d['value']))
                r.put(o, tag, v)
    return r


def split_subtrees(records):
    out = {k: {} for k in SUBTREES}
    for oid, v in records.items():
        for k, root in SUBTREES.items():
            if oid[:len(root)] == root:
                out[k][oid] = v
                break
        else:
            raise LabError('record %s is outside every subtree' % oid_str(oid))
    return out


def lines(recs):
    return ''.join('%s|%s|%s\n' % (oid_str(o), t, v) for o, (t, v) in sorted(recs.items()))


def master_of(oid):
    for r in CORE_ROOTS:
        if oid[:len(r)] == r:
            return 'core'
    for r in FDB_ROOTS:
        if oid[:len(r)] == r:
            return 'fdb'
    return None


def changed_masters(prev, cur):
    """Which master items (core / fdb) see different data between two record sets."""
    out = set()
    for oid in set(prev) | set(cur):
        if prev.get(oid) != cur.get(oid):
            m = master_of(oid)
            if m:
                out.add(m)
    return out


def generate(scenario, out_dir, variation_dir=None):
    """Write data/<device>/... for a scenario. Returns a manifest dict (also written to manifest.json)."""
    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(out_dir)
    manifest = {'scenario': scenario.id, 'devices': {}, 'steps': len(scenario.steps)}
    monitored = sorted(set().union(*[set(l.monitored()) for l in scenario.states]))
    for name in monitored:
        dev = scenario.states[0].devices[name]
        if dev.get('replay'):
            manifest['devices'][name] = _generate_replay(scenario, name, os.path.join(out_dir, name))
            continue
        if dev.get('snmprec'):
            # a corpus device is one static file (no step changes it): no subtree is split, no master item is ever "changed"
            ddir = os.path.join(out_dir, name)
            os.makedirs(ddir)
            with open(os.path.join(ddir, '%s.snmprec' % dev['community']), 'w', encoding='utf-8', errors='surrogateescape') as f:
                f.write(lines(device_records(scenario.states[0], name)))
            manifest['devices'][name] = {'ip': dev['ip'], 'community': dev['community'], 'dir': ddir, 'mux': {},
                                         'step_masters': [[] for _ in scenario.states], 'step_hashes': [], 'corpus': dev['snmprec']}
            continue
        per_step = []
        for lab in scenario.states:
            if name in lab.monitored():
                per_step.append(split_subtrees(device_records(lab, name)))
            else:
                per_step.append(None)
        if any(p is None for p in per_step):
            raise LabError('device %s is monitored in some steps only; a scenario must not toggle it' % name)
        dev = scenario.states[0].devices[name]
        ddir = os.path.join(out_dir, name)
        os.makedirs(ddir)
        main = {}
        mux = {}
        changing = {k for k in SUBTREES if any(per_step[0][k] != p[k] for p in per_step[1:])}
        changing.add('mib2')          # the counters of IF-MIB grow with time: labmultiplex serves mib2 of every device (counters.json)
        for k, root in SUBTREES.items():
            if k in changing:
                ctl = root + CONTROL_SUFFIX
                kdir = os.path.join(ddir, k)
                os.makedirs(kdir)
                for n, p in enumerate(per_step):
                    with open(os.path.join(kdir, '%05d.snmprec' % n), 'w') as f:
                        f.write(lines(p[k]))
                if k == 'mib2':
                    specs = []
                    for lab in scenario.states:
                        dev_state = lab.devices[name]
                        ports_state = [dict(q) for q in dev_state['ports']]
                        specs.append(counter_spec(lab, name, ports_state))
                    with open(os.path.join(kdir, 'counters.json'), 'w') as f:
                        json.dump({'oids': specs[0][0], 'initial': specs[0][1], 'rates': [sp[2] for sp in specs]}, f, indent=1, sort_keys=True)
                mux[k] = {'root': oid_str(root), 'control': oid_str(ctl), 'dir': kdir}
            else:
                main.update(per_step[0][k])
        text = ''.join(l for l in [lines(main)])
        recs = [(o, '%s|%s|%s\n' % (oid_str(o), t, v)) for o, (t, v) in main.items()]
        for k, m in mux.items():
            recs.append((parse_oid(m['root']), '%s|:labmultiplex|dir=%s,control=%s\n' % (m['root'], m['dir'], m['control'])))
        recs.sort(key=lambda x: x[0])
        with open(os.path.join(ddir, '%s.snmprec' % dev['community']), 'w') as f:
            f.write(''.join(l for _, l in recs))
        # per-step master changes, for the runner's "check now"
        masters = [sorted(set().union(*[set()])) for _ in per_step]
        flat = [{o: v for k in SUBTREES for o, v in p[k].items()} for p in per_step]
        step_masters = [[]] + [sorted(changed_masters(flat[i - 1], flat[i])) for i in range(1, len(flat))]
        manifest['devices'][name] = {'ip': dev['ip'], 'community': dev['community'], 'dir': ddir,
                                     'mux': mux, 'step_masters': step_masters,
                                     'step_hashes': [hashlib.sha1(json.dumps(sorted((oid_str(o), v) for o, v in f.items())).encode()).hexdigest() for f in flat]}
    with open(os.path.join(out_dir, 'manifest.json'), 'w') as f:
        json.dump(manifest, f, indent=1)
    return manifest


def _generate_replay(scenario, name, ddir):
    """A replay device (lab spec §4.1a, §5.3). Static (no deviation of the device active in any step): the file is copied as it is. Otherwise the MIB roots that differ
    between steps go through labmultiplex (one file per step), the rest of the data (with the deviations of step 0 that never change) stays in the main file."""
    dev = scenario.states[0].devices[name]
    os.makedirs(ddir)
    target = os.path.join(ddir, '%s.snmprec' % dev['community'])
    per_step = [replay.records_at(lab, name) for lab in scenario.states]
    changing = replay.subtree_roots(per_step[0], per_step[1:])
    mux = {}
    if not changing:
        if any(lab.active_deviations() and any(d.get('device') == name for d in lab.active_deviations()) for lab in scenario.states):
            with open(target, 'w', encoding='utf-8', errors='surrogateescape') as f:
                f.write(lines(per_step[0]))
        else:
            shutil.copyfile(dev['replay_path'], target)             # the tool never changes replay data
    else:
        roots = list(changing.values())
        main = {o: v for o, v in per_step[0].items() if not any(o[:len(r)] == r for r in roots)}
        recs = [(o, '%s|%s|%s\n' % (oid_str(o), t, v)) for o, (t, v) in main.items()]
        for key, root in sorted(changing.items()):
            kdir = os.path.join(ddir, key)
            os.makedirs(kdir)
            for n, records in enumerate(per_step):
                with open(os.path.join(kdir, '%05d.snmprec' % n), 'w', encoding='utf-8', errors='surrogateescape') as f:
                    f.write(lines({o: v for o, v in records.items() if o[:len(root)] == root}))
            control = root + CONTROL_SUFFIX
            mux[key] = {'root': oid_str(root), 'control': oid_str(control), 'dir': kdir}
            recs.append((root, '%s|:labmultiplex|dir=%s,control=%s\n' % (oid_str(root), kdir, oid_str(control))))
        recs.sort(key=lambda x: x[0])
        with open(target, 'w', encoding='utf-8', errors='surrogateescape') as f:
            f.write(''.join(l for _, l in recs))
    step_masters = [[]] + [sorted(changed_masters(per_step[i - 1], per_step[i])) for i in range(1, len(per_step))]
    return {'ip': dev['ip'], 'community': dev['community'], 'dir': ddir, 'mux': mux, 'step_masters': step_masters,
            'step_hashes': [hashlib.sha1(json.dumps(sorted((oid_str(o), v) for o, v in r.items())).encode()).hexdigest() for r in per_step],
            'replay': dev['replay_path']}


def hosts_json(scenario):
    """Provisioning input: one entry per monitored device (topology-4-lab-simulator.md "Architecture")."""
    lab = scenario.states[0]
    out = []
    for name, d in sorted(lab.monitored().items()):
        out.append({'host': name, 'ip': d['ip'], 'port': lab.settings.get('snmp_port', 161), 'community': d['community'],
                    'transport': d['zabbix']['transport'], 'proxy': d['zabbix']['proxy'],
                    'proxy_group': d['zabbix'].get('proxy_group'), 'group': d['zabbix'].get('group')})
    return out


def _printable(b):
    return all(0x20 <= c < 0x7f or c in (9, 10, 11, 12, 13) for c in b)


def _walk_string(b):
    """STRING or Hex-STRING text of an octet string as the Zabbix `walk[]` item writes it (topology-2-lld-delivery.md §4.1; the rule of
    checks_snmp.c zbx_sprint_asn_octet_str_dyn, measured in task 023): no NUL, not 6 bytes long, ASCII bytes printable or white space and valid UTF-8 ->
    text, else net-snmp's rule (all bytes printable ASCII or white space -> text, else Hex-STRING). `\\` and `"` are escaped, a line feed stays raw,
    an empty string is `""` with no type. Same function in database/topology/corpus/corpus_walk.py (walk_string)."""
    if b == b'':
        return '""'
    utf8 = b'\0' not in b and len(b) != 6 and all(c >= 0x80 or 0x20 <= c < 0x7f or c in (9, 10, 11, 12, 13) for c in b)
    if utf8:
        try:
            b.decode('utf-8')
        except UnicodeDecodeError:
            utf8 = False
    if utf8 or _printable(b):
        return 'STRING: "%s"' % b.decode('utf-8', errors='surrogateescape').replace('\\', '\\\\').replace('"', '\\"')
    return 'Hex-STRING: ' + ' '.join('%02X' % c for c in b) + ' '


def export_walk(lab, name):
    """Walk text of a device (the text of the `walk[]` item, topology-2-lld-delivery.md §4.1; "Golden fixtures" format), sorted by OID."""
    if lab.devices[name].get('snmprec'):
        raise LabError('device %s is a corpus device: its walk text comes from the corpus converter (database/topology/corpus/corpus_walk.py)' % name)
    out = []
    for oid, (tag, v) in sorted(device_records(lab, name).items()):
        if tag in ('4', '4x'):
            out.append('.%s = %s' % (oid_str(oid), _walk_string(v.encode('utf-8') if tag == '4' else bytes.fromhex(v))))
        elif tag == '2':
            out.append('.%s = INTEGER: %s' % (oid_str(oid), v))
        elif tag == '66':
            out.append('.%s = Gauge32: %s' % (oid_str(oid), v))
        elif tag == '65':
            out.append('.%s = Counter32: %s' % (oid_str(oid), v))
        elif tag == '70':
            out.append('.%s = Counter64: %s' % (oid_str(oid), v))
        elif tag == '67':
            out.append('.%s = Timeticks: (%s)' % (oid_str(oid), v))
        else:
            out.append('.%s = %s: %s' % (oid_str(oid), tag, v))
    return '\n'.join(out) + '\n'
