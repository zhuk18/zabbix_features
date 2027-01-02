"""Lab description, scenarios and per-step state (topology-4-lab-simulator.md "Lab description")."""
import copy
import ipaddress
import glob
import os
import re

import yaml

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEVICE_TYPES = ('physical', 'lag')
MIBS = ('lldp', 'cdp', 'fdb', 'lag')
DEVIATION_TYPES = ('extra_lldp_neighbor', 'one_sided_cable', 'override_oid', 'omit_mib', 'ifindex_renumber',
                   'zabbix_manual_link')
FAULTS = ('unreachable', 'slow', 'wrong_community', 'lldp_error')


class LabError(Exception):
    """Invalid lab or scenario input (topology-4-lab-simulator.md "Checks"): the generator stops and writes nothing."""


def split_port(ref):
    if ':' not in ref:
        raise LabError('bad port reference %r (want Device:Port)' % ref)
    dev, port = ref.split(':', 1)
    return dev, port


def norm_cable(a, b):
    return tuple(sorted((a, b)))


class Lab:
    def __init__(self, data, base_dir=None):
        self.base_dir = base_dir or HERE                      # relative `replay:` paths are relative to the lab file
        self.settings = dict(data.get('settings', {}))
        if data.get('fdb_extra'):
            self.settings['fdb_extra'] = data['fdb_extra']     # topology-4-lab-simulator.md "Extra MACs": top-level key in lab.yaml
        self.devices = {}
        for name, d in (data.get('devices') or {}).items():
            self.devices[name] = self._device(name, d)
        self.add_corpus_devices(data.get('corpus_devices'))
        self.cables = [norm_cable(*c) for c in (data.get('cables') or [])]
        self.deviations = {}
        for d in data.get('deviations') or []:
            self.add_deviation(d)
        self.active = set()          # enabled deviation ids
        self.faults = {}             # device -> fault name
        self.stand = 'lab'           # the stand name (lab spec 2): the lab file name without .yaml; load_lab() sets it
        self.file = None

    # -- construction ------------------------------------------------------------------------------------------------
    def _device(self, name, d):
        d = copy.deepcopy(d or {})
        if 'replay' in d:
            from . import replay
            replay.check_device(name, d)
            d['replay_path'] = os.path.normpath(os.path.join(self.base_dir, d['replay']))
            d['chassis'] = None
        d.setdefault('sysname', name)
        d.setdefault('community', self.settings.get('community', 'public'))
        d.setdefault('lldp', True)
        d.setdefault('cdp', False)
        d.setdefault('cdp_device_id', 'name')
        d.setdefault('cdp_address', False)
        check_cdp_keys(name, d)
        check_capabilities(name, d)
        if d.get('lldp_index', 'three_part') not in ('three_part', 'two_part', 'both'):
            raise LabError('device %s: lldp_index is three_part, two_part or both, got %r' % (name, d['lldp_index']))
        if not isinstance(d.get('lldp_local_chassis', True), bool):
            raise LabError('device %s: lldp_local_chassis is true or false, got %r' % (name, d['lldp_local_chassis']))
        if d.get('lldp_chassis', 'chassis') not in ('chassis', 'port_mac'):
            raise LabError('device %s: lldp_chassis is chassis or port_mac, got %r' % (name, d['lldp_chassis']))
        d.setdefault('fdb', 'none')
        d.setdefault('lldp_local_port_subtype', None)
        d.setdefault('lldp_loc_port_num', 'ifindex')
        d.setdefault('ports', [])
        z = d.setdefault('zabbix', {})
        z.setdefault('monitored', False)
        z.setdefault('transport', 'lld')
        z.setdefault('proxy', None)
        z.setdefault('proxy_group', None)
        if z['proxy'] and z['proxy_group']:
            raise LabError('device %s: proxy and proxy_group are both set; a host is monitored by a proxy or by a proxy group, not both (lab spec 2.45 §4.1)' % name)
        if 'chassis' not in d:
            raise LabError('device %s has no chassis' % name)
        ch = d['chassis']
        if isinstance(ch, dict) and ch.get('subtype') not in (None, 'mac', 'networkAddress'):
            raise LabError('device %s: chassis subtype is mac or networkAddress, got %r' % (name, ch.get('subtype')))
        for what, value in (('chassis of subtype networkAddress', ch.get('value') if isinstance(ch, dict) and ch.get('subtype') == 'networkAddress' else None), ('mgmt_ip', d.get('mgmt_ip'))):
            if value is not None:
                try:
                    ipaddress.IPv4Address(value)
                except ValueError:
                    raise LabError('device %s: %s is an IPv4 address, got %r' % (name, what, value))
        if z['monitored'] and not d.get('ip'):
            raise LabError('monitored device %s has no ip' % name)
        return d

    def add_corpus_devices(self, section):
        """`corpus_devices:` (lab.yaml or a scenario patch): name -> {snmprec, ip, transport, proxy, ifindex}. `ifindex: true` adds ifIndex.N = N for every row N of ifTable/ifXTable (the corpus has no such column; IF-MIB defines its value as N). A device whose walk is a file of the vendor corpus,
        served as it is (plus the end record): no ports, no cables, no deviations, no changes in a step."""
        if section is None:
            return
        if not isinstance(section, dict):
            raise LabError('corpus_devices must be a mapping name -> {snmprec, ip, transport, proxy}')
        for name, c in section.items():
            c = c or {}
            bad = set(c) - {'snmprec', 'ip', 'transport', 'proxy', 'ifindex'}
            if bad:
                raise LabError('corpus device %s: unknown field %s (allowed: snmprec, ip, transport, proxy, ifindex)' % (name, sorted(bad)))
            if not isinstance(c.get('ifindex', False), bool):
                raise LabError('corpus device %s: ifindex must be true or false' % name)
            if name in self.devices:
                raise LabError('corpus device %s has the name of another device' % name)
            if not c.get('snmprec') or not c.get('ip'):
                raise LabError('corpus device %s needs snmprec and ip' % name)
            if c.get('transport', 'lld') not in TRANSPORTS:
                raise LabError('corpus device %s: transport must be one of %s' % (name, list(TRANSPORTS)))
            d = self._device(name, {'snmprec': c['snmprec'], 'ip': c['ip'], 'chassis': None, 'corpus_ifindex': bool(c.get('ifindex', False)),
                                    'zabbix': {'monitored': True, 'transport': c.get('transport', 'lld'), 'proxy': c.get('proxy')}})
            d['lldp'] = d['cdp'] = False                 # the file decides what the device answers
            self.devices[name] = d

    def add_deviation(self, d):
        if not d.get('id'):
            raise LabError('deviation without id: %r' % (d,))
        if not d.get('reason'):
            raise LabError('deviation %s has no reason' % d['id'])
        if d.get('type') not in DEVIATION_TYPES:
            raise LabError('deviation %s: unknown type %r' % (d['id'], d.get('type')))
        if d.get('protocols') is not None and (d['type'] != 'extra_lldp_neighbor' or not isinstance(d['protocols'], list) or not d['protocols']
                                                or set(d['protocols']) - {'lldp', 'cdp'}):
            raise LabError('deviation %s: protocols is only for extra_lldp_neighbor and is a non-empty list of lldp, cdp, got %r' % (d['id'], d['protocols']))
        from . import replay
        replay.check_deviation(d, self.devices)
        self.deviations[d['id']] = d

    def apply_patch(self, patch):
        """Scenario-level patch applied before step 0 (devices, ports, cables, deviations)."""
        self.settings.update((patch or {}).get('settings') or {})      # e.g. emit_subtypes, emit_mgmt_addr for this scenario only
        for name, d in ((patch or {}).get('devices') or {}).items():
            if name in self.devices:
                dev = self.devices[name]
                for p in d.get('add_ports') or []:
                    dev['ports'].append(p)
                if 'zabbix' in d:
                    dev['zabbix'].update(d['zabbix'])
                for k, v in d.items():
                    if k not in ('add_ports', 'zabbix'):
                        dev[k] = v
            else:
                self.devices[name] = self._device(name, d)
        self.add_corpus_devices((patch or {}).get('corpus_devices'))
        self.apply_cables(((patch or {}).get('cables') or {}))
        for d in (patch or {}).get('deviations') or []:
            self.add_deviation(d)

    def apply_cables(self, change):
        for c in change.get('remove') or []:
            nc = norm_cable(*c)
            if nc not in self.cables:
                raise LabError('cannot remove cable %s - %s: not present' % nc)
            self.cables.remove(nc)
        for c in change.get('add') or []:
            nc = norm_cable(*c)
            if nc in self.cables:
                raise LabError('cable %s - %s is already present' % nc)
            self.cables.append(nc)

    def apply_step(self, step):
        # `devices:` changes attributes of devices from this step on (lldp_local_port_subtype, lldp_loc_port_num, cdp, lldp, ...);
        # ports, zabbix and the identity of a device are not changed this way
        for name, change in (step.get('devices') or {}).items():
            if name not in self.devices:
                raise LabError('step changes unknown device %r' % name)
            if self.devices[name].get('snmprec'):
                raise LabError('step changes corpus device %s: a corpus device does not change' % name)
            if self.devices[name].get('replay'):
                raise LabError('step changes replay device %s: `devices:` can not change a replay device (use its deviations)' % name)
            bad = set(change) & {'ports', 'zabbix', 'chassis', 'ip', 'sysname'}
            if bad:
                raise LabError('step changes %s of device %s: only attributes of its LLDP/CDP/FDB behavior can change in a step' % (sorted(bad), name))
            change = dict(change)
            # task 201 (lab 2.50 §9 S15): `port_mac: {<port>: <mac>}` sets the MAC of a port from this step on (a virtual MAC on two reporters); null puts the default MAC back
            for pname, mac in (change.pop('port_mac', None) or {}).items():
                port = next((q for q in self.devices[name]['ports'] if q['name'] == pname), None)
                if port is None:
                    raise LabError('step port_mac of device %s: unknown port %r' % (name, pname))
                if mac is None:
                    port.pop('mac', None)
                else:
                    if not re.match(r'^([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$', str(mac)):
                        raise LabError('step port_mac of %s:%s: %r is not a MAC (aa:bb:cc:dd:ee:ff)' % (name, pname, mac))
                    port['mac'] = str(mac).lower()
            self.devices[name].update(change)
            check_cdp_keys(name, self.devices[name])
        for ref, load in (step.get('load') or {}).items():       # port `load` {in: %, out: %} from this step on (lab spec 4.1)
            _, p = self.port(ref)
            bad = set(load or {}) - {'in', 'out'}
            if bad:
                raise LabError('step load of %s: unknown key(s) %s (in, out)' % (ref, sorted(bad)))
            p['load'] = dict(load or {})
        self.apply_cables(step.get('cables') or {})
        dv = step.get('deviations') or {}
        for i in dv.get('enable') or []:
            if i not in self.deviations:
                raise LabError('step enables unknown deviation %r' % i)
            self.active.add(i)
        for i in dv.get('disable') or []:
            self.active.discard(i)
        for dev, fault in (step.get('faults') or {}).items():
            if dev not in self.devices:
                raise LabError('fault on unknown device %r' % dev)
            if fault in (None, 'none'):
                self.faults.pop(dev, None)
            else:
                if fault not in FAULTS:
                    raise LabError('unknown fault %r' % fault)
                self.faults[dev] = fault

    def copy(self):
        return copy.deepcopy(self)

    # -- queries -----------------------------------------------------------------------------------------------------
    def port(self, ref):
        dev, name = split_port(ref)
        if dev not in self.devices:
            raise LabError('unknown device %r in %r' % (dev, ref))
        if self.devices[dev].get('replay'):
            raise LabError('%r uses a port of replay device %s: a replay device has no ports (its neighbors are in its data)' % (ref, dev))
        for p in self.devices[dev]['ports']:
            if p['name'] == name:
                return self.devices[dev], p
        raise LabError('device %s has no port %s' % (dev, name))

    def active_deviations(self, type_=None):
        return [d for i, d in self.deviations.items() if i in self.active and (type_ is None or d['type'] == type_)]

    def monitored(self):
        return {n: d for n, d in self.devices.items() if d['zabbix']['monitored']}

    def validate(self):
        """topology-4-lab-simulator.md "Checks": reject invalid inputs, writing nothing."""
        from . import replay
        for name, d in self.devices.items():
            if d.get('replay'):
                # §5.4: the file, its order, its end record and its sysName; every deviation that names the device applies to its data
                records = replay.read_records(d['replay_path'], name)
                for dv in self.deviations.values():
                    if dv.get('device') == name:
                        replay.check_applies(records, name, dv)
                continue
            seen_idx, seen_name = set(), set()
            for p in d['ports']:
                if p['ifindex'] in seen_idx or p['name'] in seen_name:
                    raise LabError('device %s: duplicate port %s/%s' % (name, p['ifindex'], p['name']))
                seen_idx.add(p['ifindex'])
                seen_name.add(p['name'])
                if p.get('type', 'physical') not in DEVICE_TYPES:
                    raise LabError('device %s port %s: bad type' % (name, p['name']))
                for m in p.get('members') or []:
                    if m not in seen_name and m not in [q['name'] for q in d['ports']]:
                        raise LabError('device %s: LAG %s member %s does not exist' % (name, p['name'], m))
            if d['fdb'] not in ('qbridge', 'bridge', 'none'):
                raise LabError('device %s: bad fdb %r' % (name, d['fdb']))
        used = {}
        for a, b in self.cables:
            for end in (a, b):
                self.port(end)
                used.setdefault(end, []).append((a, b))
        allowed = {d['port'] for d in self.active_deviations('extra_lldp_neighbor')}
        for end, cs in used.items():
            if len(cs) > 1 and end not in allowed:
                raise LabError('port %s is used by %d cables and no deviation allows it' % (end, len(cs)))
        for d in self.deviations.values():
            for key in ('port',):
                if key in d:
                    self.port(d[key])
            for key in ('link', 'cable'):
                for ref in d.get(key) or []:
                    self.port(ref)
            for ref in d.get('neighbors') or []:
                self.port(ref)
            for key in ('device',):
                if key in d and d[key] not in self.devices:
                    raise LabError('deviation %s refers to unknown device %r' % (d['id'], d[key]))
            if 'writes' in d:
                self.port(d['writes'])


WAIT_KEYS = {'unsupported', 'timeout', 'seconds', 'until'}


def check_capabilities(name, d):
    """`lldp_capabilities` and `cdp_capabilities` (task 078, LLD spec 2.14): a list of the names of the bits the device advertises as enabled (`lldpRemSysCapEnabled`,
    `cdpCacheCapabilities`); the names are those of the script of the template."""
    from .gen import LLDP_CAPS, CDP_CAPS
    for key, names in (('lldp_capabilities', LLDP_CAPS), ('cdp_capabilities', CDP_CAPS)):
        value = d.get(key)
        if value is None:
            continue
        if not isinstance(value, list) or any(not isinstance(x, str) or x not in names for x in value):
            raise LabError('device %s: %s is a list of names from %s, got %r' % (name, key, list(names), value))


def check_cdp_keys(name, d):
    """`cdp_device_id` (lab spec 4.1, 2.21): `name` (the sysname), `mac` (the chassis MAC as 6 bytes) or a literal text; `cdp_address`: `true` (the device ip), `false`
    (none) or an IPv4 address."""
    own = d.get('own_cdp_device_id')
    if own is not None and (not isinstance(own, str) or own == ''):
        raise LabError('device %s: own_cdp_device_id is a literal text, got %r' % (name, own))
    device_id = d.get('cdp_device_id', 'name')
    if not isinstance(device_id, str) or device_id == '':
        raise LabError('device %s: cdp_device_id is "name", "mac" or a literal text, got %r' % (name, device_id))
    if device_id == 'mac' and not (d.get('chassis') or {}).get('value') and not d.get('replay'):
        raise LabError('device %s: cdp_device_id mac needs a chassis' % name)
    address = d.get('cdp_address', False)
    if isinstance(address, bool):
        if address and not d.get('ip'):
            raise LabError('device %s: cdp_address true needs an ip' % name)
        return
    try:
        if not isinstance(address, str) or ipaddress.ip_address(address).version != 4:
            raise ValueError(address)
    except ValueError:
        raise LabError('device %s: cdp_address is true, false or an IPv4 address, got %r' % (name, address))


OPERATOR_ACTIONS = ('merge', 'merge_group', 'dismiss', 'dismiss_group', 'delete', 'create_device', 'link')


def operator_actions(scenario_id, i, operator):
    """The actions of a step key `operator` (lab spec 4.5, 2.21): one mapping or a list of them, each `{merge: [A, B], keep: A}`, `{merge_group: <Device key>, keep: <end>}`,
    `{dismiss: [A, B]}`, `{dismiss_group: <Device key>}` or `{delete: A}`. Returns the list; a wrong form is an error."""
    if operator is None:
        return []
    where = 'scenario %s step %d: operator' % (scenario_id, i)
    actions = operator if isinstance(operator, list) else [operator]
    for a in actions:
        if not isinstance(a, dict):
            raise LabError('%s: each action is a mapping, got %r' % (where, a))
        kinds = [k for k in a if k in OPERATOR_ACTIONS]
        if len(kinds) != 1:
            raise LabError('%s: an action has exactly one of %s, got %r' % (where, list(OPERATOR_ACTIONS), a))
        kind = kinds[0]
        extra = set(a) - {kind} - ({'keep'} if kind in ('merge', 'merge_group') else set())
        if extra:
            raise LabError('%s: unknown key(s) %s in %s' % (where, sorted(extra), kind))
        if kind == 'create_device':
            body = a[kind]
            if not isinstance(body, dict) or not isinstance(body.get('name'), str) or not body['name'].strip() or not isinstance(body.get('class'), str):
                raise LabError('%s: create_device is {name, class, ports: [<name>, ...], chassis?, mgmt_ip?}, got %r' % (where, body))
            unknown = set(body) - {'name', 'class', 'ports', 'chassis', 'mgmt_ip'}
            if unknown or not all(isinstance(x, str) for x in body.get('ports') or []):
                raise LabError('%s: create_device: unknown key(s) %s or a port that is not a name' % (where, sorted(unknown)))
        if kind == 'link' and (not isinstance(a[kind], list) or len(a[kind]) != 2 or not all(isinstance(x, str) and ':' in x for x in a[kind])):
            raise LabError('%s: link takes a list of two <Device:port> ends, got %r' % (where, a[kind]))
        if kind in ('merge', 'dismiss') and (not isinstance(a[kind], list) or len(a[kind]) != 2):
            raise LabError('%s: %s takes a list of two Device keys, got %r' % (where, kind, a[kind]))
        if kind in ('merge', 'merge_group') and a.get('keep') is None:
            raise LabError('%s: %s needs keep' % (where, kind))
        if kind == 'merge' and str(a['keep']) not in [str(x) for x in a['merge']]:
            raise LabError('%s: keep %r is not one of the two Devices %r' % (where, a['keep'], a['merge']))
    return actions


def validate_wait(scenario_id, i, wait):
    """`wait` has two forms that can be combined: {unsupported, timeout} and {seconds: N} (topology-4-lab-simulator.md "Scenario format")."""
    if wait is None:
        return
    if not isinstance(wait, dict) or set(wait) - WAIT_KEYS:
        raise LabError('scenario %s step %d: wait takes only %s, got %r' % (scenario_id, i, sorted(WAIT_KEYS), wait))
    s = wait.get('seconds')
    if 'seconds' in wait and (isinstance(s, bool) or not isinstance(s, (int, float)) or s < 0):
        raise LabError('scenario %s step %d: wait.seconds must be a number >= 0, got %r' % (scenario_id, i, s))
    if 'until' in wait and (not isinstance(wait['until'], bool) or not wait.get('seconds')):
        raise LabError('scenario %s step %d: wait.until is true or false and needs wait.seconds (the longest wait), got %r' % (scenario_id, i, wait))


# Assertion forms (topology-4-lab-simulator.md "Assertions"): the form key -> (other keys on the assertion itself,
# keys of the form's own mapping, or None when its value is a plain scalar). snapshot_unchanged is an extension.
ASSERTION_FORMS = {
    'link': ({'state', 'stale', 'type', 'discovered_via', 'far_port_reason', 'speed_mismatch', 'ports_differ'}, None),
    'observation': ({'outcome'}, {'reporter', 'port', 'remote'}),
    'edge_id_same_as': (set(), {'step', 'link'}),
    'link_attr': (set(), {'link', 'attr', 'vs_step', 'is'}),
    'snapshot_unchanged': (set(), {'host', 'since_step'}),
    'status': (set(), {'field', 'equals'}),
    'observation_count': (set(), {'outcome', 'edge', 'equals'}),
    'contradiction': (set(), {'link', 'hidden_neighbors'}),
    'badge': (set(), {'node', 'present'}),
    'junction': (set(), {'port', 'devices', 'present', 'stale'}),          # 2.27: the Junction projection of model 12.6 on a reporter Port, by the names of the Devices behind it
    'link_items': (set(), {'link'}),
    'link_load': (set(), {'link', 'percent', 'tolerance'}),
    'link_severity': (set(), {'link', 'present'}),
    'port': ({'same_id_as_step', 'if_index', 'itemids_same_as', 'itemids', 'items'}, None),
    'device_count': (set(), {'key', 'equals', 'represented_by'}),   # 2.36: represented_by = the host that represents the single Device
    'device_keys': (set(), {'device', 'equals'}),         # 2.34: the identity keys of a Device (S13), as stored: chassis:mac:..., cdp:<segment>:<name key>
    'device_class': (set(), {'device', 'equals', 'bits'}),   # 2.36: the class (and the bits) that the view shows for a Device (model 12.2: own capabilities of a reporter, else the neighbors')
    'candidate': (set(), {'key', 'reason', 'pairs'}),
    'matches_reference': (set(), None),
    'pending': (set(), None),
}


def validate_assertion(scenario_id, i, a):
    """Reject an unknown or non-string key, so a YAML 1.1 surprise (`on:` read as True) is an error here, not a crash later."""
    where = 'scenario %s step %d: assertion %r' % (scenario_id, i, a)
    if not isinstance(a, dict):
        raise LabError('%s must be a mapping' % where)
    bad = [k for k in a if not isinstance(k, str)]
    if bad:
        raise LabError('%s has a key that is not a string: %r (quote it?)' % (where, bad[0]))
    forms = [k for k in a if k in ASSERTION_FORMS]
    if len(forms) != 1:
        raise LabError('%s must have exactly one of %s, has %s' % (where, sorted(ASSERTION_FORMS), forms or 'none'))
    extra, inner = ASSERTION_FORMS[forms[0]]
    unknown = [k for k in a if k != forms[0] and k not in extra]
    if unknown:
        raise LabError('%s: unknown key %r for %s (allowed: %s)' % (where, unknown[0], forms[0], sorted(extra) or 'none'))
    if inner is not None:
        body = a[forms[0]]
        if not isinstance(body, dict):
            raise LabError('%s: %s must be a mapping' % (where, forms[0]))
        bad = [k for k in body if not isinstance(k, str)]
        if bad:
            raise LabError('%s: %s has a key that is not a string: %r (quote it?)' % (where, forms[0], bad[0]))
        unknown = [k for k in body if k not in inner]
        if unknown:
            raise LabError('%s: unknown key %r in %s (allowed: %s)' % (where, unknown[0], forms[0], sorted(inner)))


def load_yaml(path):
    with open(path) as f:
        return yaml.safe_load(f)


def stand_name(path):
    """The name of the stand of a lab file (lab spec 2): the file name without `.yaml`, for example `lab`, `lab-office`, `lab-office-demo`. A tagged host without `lab.stand` belongs to the stand `lab`."""
    return re.sub(r'\.ya?ml$', '', os.path.basename(path))


def find_lab_file(name):
    """A lab file given to `--lab`: a path that exists, else a bare file name (with or without `.yaml`) looked up in `stands/*/` (lab spec 6.4a: `--lab lab-office.yaml`)."""
    if os.path.exists(name):
        return name
    for stem in (name, name + '.yaml'):
        hits = sorted(glob.glob(os.path.join(HERE, 'stands', '*', stem)))
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            raise LabError('lab file %s is in several stands: %s' % (name, ', '.join(hits)))
    raise LabError('no lab file %s (a path, or a file name in stands/*/)' % name)


def lab_file_of_scenario(sid):
    """The lab file of a scenario that was not given a `--lab`: `lab.yaml` for the scenarios of the lab tool, else the `base:` of the scenario of a stand (`stands/*/scenarios/<id>.yaml`)."""
    if os.path.exists(os.path.join(HERE, 'scenarios', '%s.yaml' % sid)):
        return os.path.join(HERE, 'lab.yaml')
    hits = sorted(glob.glob(os.path.join(HERE, 'stands', '*', 'scenarios', '%s.yaml' % sid)))
    if not hits:
        raise LabError('no scenario %s (scenarios/ and stands/*/scenarios/)' % sid)
    if len(hits) > 1:
        raise LabError('scenario %s is in several stands (%s): name the stand with --lab' % (sid, ', '.join(hits)))
    return os.path.join(os.path.dirname(os.path.dirname(hits[0])), load_yaml(hits[0])['base'])


def load_lab(path=None):
    path = path or os.path.join(HERE, 'lab.yaml')
    lab = Lab(load_yaml(path), os.path.dirname(os.path.abspath(path)))
    lab.stand = stand_name(path)
    lab.file = os.path.abspath(path)
    if os.environ.get('LAB_ZBX_URL'):      # server/064: the frontend of a scratch database
        lab.settings['zabbix'] = dict(lab.settings['zabbix'], url=os.environ['LAB_ZBX_URL'])
    return lab


TRANSPORTS = ('lld', 'push')
SCENARIO_SETTINGS = {'freshness_seconds', 'transport', 'sources', 'clean_provision'}
RULE_SOURCES = ('ports', 'lldp', 'cdp', 'fdb', 'lag', 'device')       # the discovery rules of "Topology by SNMP": topology.<source>


class Scenario:
    def __init__(self, data, base_lab, transport=None, sources=None):
        self.id = data['id']
        self.title = data.get('title', '')
        self.steps = data['steps']
        self.freshness_seconds = (data.get('settings') or {}).get('freshness_seconds')
        if self.freshness_seconds is not None and (not isinstance(self.freshness_seconds, int) or isinstance(self.freshness_seconds, bool)
                                                   or self.freshness_seconds < 60):
            raise LabError('scenario %s: settings.freshness_seconds must be a whole number of at least 60 (or null), got %r'
                           % (self.id, self.freshness_seconds))
        for i, step in enumerate(self.steps):
            validate_wait(self.id, i, step.get('wait'))
            if 'delay' in step and (isinstance(step['delay'], bool) or not isinstance(step['delay'], (int, float)) or step['delay'] < 0):
                raise LabError('scenario %s step %d: delay must be a number of seconds >= 0, got %r' % (self.id, i, step['delay']))
            fs = step.get('freshness_seconds')
            if 'freshness_seconds' in step and (isinstance(fs, bool) or not isinstance(fs, int) or fs < 60):
                raise LabError('scenario %s step %d: freshness_seconds must be a whole number of at least 60, got %r' % (self.id, i, fs))
            if 'poll_all' in step and not isinstance(step['poll_all'], bool):
                raise LabError('scenario %s step %d: poll_all is true or false, got %r' % (self.id, i, step['poll_all']))
            pid = step.get('poll_interface_discovery')
            if pid is not None and (not isinstance(pid, list) or not pid or not all(isinstance(x, str) for x in pid)):
                raise LabError('scenario %s step %d: poll_interface_discovery is a non-empty list of device names, got %r' % (self.id, i, pid))
            operator_actions(self.id, i, step.get('operator'))
            for a in step.get('assert') or []:
                validate_assertion(self.id, i, a)
        settings = data.get('settings') or {}
        unknown = set(settings) - SCENARIO_SETTINGS
        if unknown:
            # lab spec 2.16: no alias for an old name (the setting `roles` is `sources` now); an unknown key is an error, not ignored
            raise LabError('scenario %s: unknown settings %s (allowed: %s)' % (self.id, sorted(unknown), sorted(SCENARIO_SETTINGS)))
        # Scenario-level overrides (the CLI options --transport and --sources replace the settings): every monitored device on one
        # transport, and only some sources collected. The equivalence runs of topology-3-push-delivery.md "Acceptance criteria" use them.
        # lab 2.34 §7: only a scenario with `clean_provision: true` deletes the hosts of its own earlier provision before it makes them again
        self.clean_provision = settings.get('clean_provision', False)
        if not isinstance(self.clean_provision, bool):
            raise LabError('scenario %s: settings.clean_provision is true or false, got %r' % (self.id, self.clean_provision))
        self.transport = transport or settings.get('transport')
        if self.transport is not None and self.transport not in TRANSPORTS:
            raise LabError('scenario %s: settings.transport must be one of %s or null, got %r' % (self.id, list(TRANSPORTS), self.transport))
        self.sources = sources if sources is not None else settings.get('sources')
        if self.sources is not None and (not isinstance(self.sources, list) or set(self.sources) - set(RULE_SOURCES)):
            raise LabError('scenario %s: settings.sources must be a list of %s or null, got %r' % (self.id, list(RULE_SOURCES), self.sources))
        self.base = base_lab.copy()
        self.base.apply_patch(data.get('patch'))
        if self.transport:
            for d in self.base.monitored().values():
                d['zabbix']['transport'] = self.transport
        self.states = []             # Lab state per step (index = step number)
        lab = self.base.copy()
        for i, step in enumerate(self.steps):
            if step.get('id', i) != i:
                raise LabError('scenario %s: step ids must be 0..n in order (got %r at %d)' % (self.id, step.get('id'), i))
            lab = lab.copy()
            lab.apply_step(step)
            self.states.append(lab)
        for lab in self.states:
            lab.validate()


def load_scenario(sid, lab=None, directory=None, transport=None, sources=None):
    lab = lab or load_lab()
    if directory is None:
        # the scenarios next to the lab file (a stand has its own), else the ones of the lab tool
        near = os.path.join(lab.base_dir, 'scenarios')
        directory = near if os.path.exists(os.path.join(near, '%s.yaml' % sid)) else os.path.join(HERE, 'scenarios')
    path = os.path.join(directory, '%s.yaml' % sid)
    if not os.path.exists(path):
        raise LabError('no scenario %s (%s)' % (sid, path))
    return Scenario(load_yaml(path), lab, transport, sources)
