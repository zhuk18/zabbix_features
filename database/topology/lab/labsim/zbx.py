"""Zabbix API client and host provisioning (topology-4-lab-simulator.md "Zabbix provisioning"). The token comes only from the ZBX_TOKEN environment variable."""
import json
import os
import time
import urllib.request

from .model import LabError

TAG = 'lab.managed'
SCENARIO_TAG = 'lab.scenario'    # lab 2.33 §7: the scenario that made the host; the next provision of that scenario deletes the host and makes it again (no items of an earlier run are left)
ADOPTED_TAG = 'lab.adopted'      # lab spec 2.49 §2 (task 200): an existing host that the lab took over; no path of the lab deletes it
STAND_TAG = 'lab.stand'          # lab spec 2 (2.27): the stand that provisioned the host; a tagged host without it belongs to the stand `lab`


class Api:
    def __init__(self, url, token=None):
        self.url = url
        self.token = token or os.environ.get('ZBX_TOKEN')
        if not self.token:
            raise LabError('ZBX_TOKEN is not set (the API token is read only from the environment)')
        self._id = 0

    def call(self, method, params):
        self._id += 1
        req = urllib.request.Request(self.url, json.dumps({'jsonrpc': '2.0', 'method': method, 'params': params,
                                                          'id': self._id}).encode(),
                                     {'Content-Type': 'application/json-rpc', 'Authorization': 'Bearer ' + self.token})
        r = json.load(urllib.request.urlopen(req, timeout=60))
        if 'error' in r:
            raise LabError('API %s: %s %s' % (method, r['error'].get('message'), r['error'].get('data')))
        return r['result']


def snmp_details(host):
    return {'version': '2', 'bulk': '1', 'community': host['community'], 'max_repetitions': '10'}


def _has_tag(h):
    return any(t['tag'] == TAG and t['value'] == '1' for t in h.get('tags', []))


def stand_of(h):
    """The stand of a lab host (lab spec 2): the value of `lab.stand`; a host with `lab.managed=1` and no `lab.stand` belongs to the stand `lab`."""
    return next((t['value'] for t in h.get('tags', []) if t['tag'] == STAND_TAG), 'lab')


def with_stand(tags, stand, scenario=None):
    """The tags of a host with `lab.managed=1` and `lab.stand=<stand>` (other tags stay); with `scenario`, also `lab.scenario=<scenario>`."""
    # tag.get returns `automatic` on every tag, and host.update refuses it in a tag object (Zabbix 8): a tag that stays (lab.adopted, a person's tag) goes back as tag and value only
    out = [{'tag': t['tag'], 'value': t['value']} for t in tags if t['tag'] not in (TAG, STAND_TAG, SCENARIO_TAG)]
    return out + [{'tag': TAG, 'value': '1'}, {'tag': STAND_TAG, 'value': stand}] + ([{'tag': SCENARIO_TAG, 'value': scenario}] if scenario else [])


def scenario_of(h):
    """The scenario that made a lab host (`lab.scenario`), or None."""
    return next((t['value'] for t in h.get('tags', []) if t['tag'] == SCENARIO_TAG), None)


def is_adopted(h, adopt=()):
    """Lab spec 2.49 §2: a host is adopted when it carries `lab.adopted=1` or its name is in `settings.adopt` of the lab file in use. No path of the lab deletes such a host, whatever its other tags."""
    return h.get('host') in set(adopt) or any(t['tag'] == ADOPTED_TAG and t['value'] == '1' for t in h.get('tags', []))


def stale_hosts(existing, stand, scenario, adopt=()):
    """lab 2.33 §7: the hosts that an earlier run of this scenario made: lab hosts of this stand with `lab.scenario=<scenario>`. Provision deletes them, with their items, and makes them again.
    A host without the scenario tag, of another scenario or of another stand is never in the list, and neither is an adopted host (task 200: a show writes `lab.scenario` on the adopted hosts it uses)."""
    if not scenario:
        return []
    return sorted(name for name, h in existing.items()
                  if _has_tag(h) and stand_of(h) == stand and scenario_of(h) == scenario and not is_adopted(dict(h, host=name), adopt))


def _check_interface_rule(api, templateid, name):
    """The interface discovery rule of the template (`net.if.discovery`) has no topology prototype (FR-B D-49, model §3.2, lab 2.31 §7; task 214: the kind of a rule is its topology prototype): the view
    finds the items of a port from the items of the host, so the interface rule is not a PORTS rule and a host that links it is no reporter because of it. The tool never makes a prototype on it. A template
    with no such rule, or one with a topology prototype on it, is an error."""
    rules = api.call('discoveryrule.get', {'hostids': [templateid], 'output': ['itemid', 'key_'],
                                           'filter': {'key_': 'net.if.discovery'}})
    if not rules:
        raise LabError('template %r has no interface discovery rule (net.if.discovery)' % name)
    if api.call('topologyprototype.get', {'output': ['itemid'], 'discoveryids': [rules[0]['itemid']]}):
        raise LabError('the interface discovery rule of template %r has a topology prototype; the official interface templates have none (FR-B D-49): import the template file of the tree (templates/net/generic_snmp)' % name)


def monitor_params(w, proxies, groups):
    """The host.create / host.update fields of how a host is monitored (lab spec 2.45 §4.1): the server (monitored_by 0), a proxy (1) or a proxy group (2). `proxies` and `groups` map a name to its id."""
    if w.get('proxy') and w.get('proxy_group'):
        raise LabError('host %s: proxy and proxy_group are both set' % w['host'])
    if w.get('proxy'):
        if w['proxy'] not in proxies:
            raise LabError('proxy %r does not exist' % w['proxy'])
        return {'monitored_by': '1', 'proxyid': proxies[w['proxy']]}
    if w.get('proxy_group'):
        if w['proxy_group'] not in groups:
            raise LabError('proxy group %r does not exist' % w['proxy_group'])
        return {'monitored_by': '2', 'proxy_groupid': groups[w['proxy_group']]}
    return {'monitored_by': '0'}


def ensure_proxies(api, wanted, stand, log=print, members=None):
    """A proxy or a proxy group that the lab file names and Zabbix does not have is created (lab spec 2.45 §7): an active proxy, a proxy group with the default failover. A proxy and a proxy group have no tags in the API, so the stand
    is written in the description (`lab.managed=1 stand=<id>`). `members` (`settings.proxy_groups`, task 183 part 3): proxy group name -> [{proxy, local_address, local_port}]; a listed proxy is put into the group (an active
    proxy in a group needs the address and the port that the group's other proxies reach it on); a proxy group that has members is created even when no host uses it. Returns the maps name -> id of the proxies and of the proxy groups."""
    note = '%s=1 %s=%s' % (TAG, STAND_TAG, stand)
    proxies = {p['name']: p['proxyid'] for p in api.call('proxy.get', {'output': ['proxyid', 'name']})}
    groups = {g['name']: g['proxy_groupid'] for g in api.call('proxygroup.get', {'output': ['proxy_groupid', 'name']})}
    members = members or {}
    for name in sorted(({w['proxy'] for w in wanted.values() if w.get('proxy')} | {m['proxy'] for ms in members.values() for m in ms}) - set(proxies)):
        proxies[name] = api.call('proxy.create', {'name': name, 'operating_mode': 0, 'description': note})['proxyids'][0]
        log('  created proxy %s (%s)' % (name, proxies[name]))
    for name in sorted(({w['proxy_group'] for w in wanted.values() if w.get('proxy_group')} | set(members)) - set(groups)):
        groups[name] = api.call('proxygroup.create', {'name': name, 'description': note})['proxy_groupids'][0]
        log('  created proxy group %s (%s)' % (name, groups[name]))
    current = {p['proxyid']: p for p in api.call('proxy.get', {'output': ['proxyid', 'proxy_groupid', 'local_address', 'local_port']})}
    for group, ms in sorted(members.items()):
        for m in ms:
            want = {'proxy_groupid': groups[group], 'local_address': m['local_address'], 'local_port': str(m['local_port'])}
            have = current.get(proxies[m['proxy']], {})
            if any(have.get(k) != v for k, v in want.items()):
                api.call('proxy.update', dict({'proxyid': proxies[m['proxy']]}, **want))
                log('  proxy %s is in proxy group %s' % (m['proxy'], group))
    return proxies, groups


def ensure_host_groups(api, wanted, default, log=print):
    """The host group of each host: `zabbix.group` of the device, else the group of `settings.zabbix.group` (which must exist, as before). A group that a device names and Zabbix does not have is created (a host group has no
    tags either; it is found by its name). Returns the map name -> id."""
    found = api.call('hostgroup.get', {'filter': {'name': [default]}})
    if not found:
        have = {}
    else:
        have = {default: found[0]['groupid']}
    named = {w['group'] for w in wanted.values() if w.get('group')} - set(have)
    if named:
        have.update({g['name']: g['groupid'] for g in api.call('hostgroup.get', {'filter': {'name': sorted(named)}, 'output': ['groupid', 'name']})})
    for name in sorted(named - set(have)):
        have[name] = api.call('hostgroup.create', {'name': name})['groupids'][0]
        log('  created host group %s (%s)' % (name, have[name]))
    if default not in have:
        raise LabError('host group %r does not exist' % default)
    return have


def provision(api, scenario, prune=False, log=print):
    lab = scenario.states[0]
    stand = getattr(lab, 'stand', 'lab')
    s = lab.settings
    z = s['zabbix']
    export_dir = os.path.expanduser(s.get('export_dir', '~/work/lab-backup'))
    adopt = set(s.get('adopt') or [])
    wanted = {h['host']: h for h in __import__('labsim.gen', fromlist=['x']).hosts_json(scenario)}

    tmpl = {}
    for key in ('template_lld', 'template_push') + (('template_interfaces',) if z.get('template_interfaces') else ()):
        r = api.call('template.get', {'filter': {'host': [z[key]]}, 'output': ['templateid', 'host']})
        tmpl[key] = r[0]['templateid'] if r else None
    if z.get('template_interfaces'):
        if not tmpl['template_interfaces']:
            raise LabError('template %r does not exist' % z['template_interfaces'])
        _check_interface_rule(api, tmpl['template_interfaces'], z['template_interfaces'])
    existing = {h['host']: h for h in api.call('host.get', {
        'filter': {'host': list(wanted)}, 'output': ['hostid', 'host', 'monitored_by', 'proxyid', 'proxy_groupid'], 'selectTags': 'extend',
        'selectInterfaces': 'extend', 'selectParentTemplates': ['templateid'], 'selectHostGroups': ['groupid']})}

    # lab 2.33 §7: the hosts that an earlier run of this scenario made are deleted with their items and made again (S12 failed on interface items left from an earlier run)
    scenario_id = getattr(scenario, 'id', None)
    # lab 2.34 §7: only a scenario with settings.clean_provision: true (S12); without it nothing is deleted (provision R1 from scratch would make the whole office stand again with new host ids)
    for name in (stale_hosts(existing, stand, scenario_id, adopt) if getattr(scenario, 'clean_provision', False) else []):
        api.call('host.delete', [existing[name]['hostid']])
        log('  deleted host %s (made by an earlier provision of %s)' % (name, scenario_id))
        del existing[name]

    proxies, groups = ensure_proxies(api, wanted, stand, log, s.get('proxy_groups'))
    hostgroups = ensure_host_groups(api, wanted, z['group'], log)

    # Plan first, change after: nothing is touched before the adopted hosts are exported.
    plan = []
    for name, w in sorted(wanted.items()):
        h = existing.get(name)
        tkey = 'template_lld' if w['transport'] == 'lld' else 'template_push'
        if not tmpl[tkey]:
            raise LabError('template %r does not exist' % z[tkey])
        if h is None:
            plan.append(('create', name, w, None))
            continue
        if not _has_tag(h):
            if name not in adopt:
                raise LabError('host %s exists without the %s=1 tag and is not in settings.adopt; refusing to touch it'
                               % (name, TAG))
            plan.append(('adopt', name, w, h))
        else:
            plan.append(('update', name, w, h))

    to_export = [h['hostid'] for kind, n, w, h in plan if kind == 'adopt']
    if to_export:
        os.makedirs(export_dir, exist_ok=True)
        path = os.path.join(export_dir, 'adopted-hosts-%s.json' % time.strftime('%Y%m%d-%H%M%S'))
        data = api.call('configuration.export', {'format': 'json', 'options': {'hosts': to_export}})
        with open(path, 'w') as f:
            f.write(data)
        log('  exported %d host(s) to %s before adopting them' % (len(to_export), path))

    changed = False
    for kind, name, w, h in plan:
        tkey = 'template_lld' if w['transport'] == 'lld' else 'template_push'
        want_if = {'ip': w['ip'], 'port': str(w['port']), 'dns': '', 'useip': '1', 'main': '1', 'type': '2',
                   'details': snmp_details(w)}
        proxy_params = monitor_params(w, proxies, groups)
        if kind == 'create':
            r = api.call('host.create', dict({'host': w['host'], 'groups': [{'groupid': hostgroups[w.get('group') or z['group']]}],
                                              'tags': with_stand([], stand, scenario_id),
                                              'templates': [{'templateid': t} for t in [tmpl[tkey]] + ([tmpl['template_interfaces']] if tmpl.get('template_interfaces') else [])],
                                              'interfaces': [want_if]}, **proxy_params))
            log('  created host %s (%s)' % (name, r['hostids'][0]))
            changed = True
            continue
        changes = {}
        # lab spec 2, 6.4a (2.27): the stand that starts owns the host; the tag moves to it (the same host name in two stands is one Zabbix host), nothing else of another stand is touched
        # task 200 (lab 2.49 §2): an adopted host carries `lab.adopted=1`; a host adopted before the tag existed (kind update, name in settings.adopt) gets it now. with_stand keeps it on every later provision.
        needs_adopted_tag = (kind == 'adopt' or name in adopt) and not any(t['tag'] == ADOPTED_TAG and t['value'] == '1' for t in h['tags'])
        if kind == 'adopt' or stand_of(h) != stand or not any(t['tag'] == STAND_TAG for t in h['tags']) or scenario_of(h) != scenario_id or needs_adopted_tag:
            changes['tags'] = with_stand(h['tags'], stand, scenario_id) + ([{'tag': ADOPTED_TAG, 'value': '1'}] if needs_adopted_tag else [])
        linked = {t['templateid'] for t in h['parentTemplates']}
        # one transport per host: the other lab template is unlinked (and cleared), so a transport override moves the host over
        other = tmpl['template_push' if tkey == 'template_lld' else 'template_lld']
        keep = (linked - {other}) | {tmpl[tkey]} | ({tmpl['template_interfaces']} if tmpl.get('template_interfaces') else set())
        if keep != linked:
            changes['templates'] = [{'templateid': t} for t in sorted(keep)]
            if other in linked:
                changes['templates_clear'] = [{'templateid': other}]
        if w.get('group') and hostgroups[w['group']] not in {g['groupid'] for g in h.get('hostgroups', [])}:
            changes['groups'] = [{'groupid': g['groupid']} for g in h.get('hostgroups', [])] + [{'groupid': hostgroups[w['group']]}]
        if (h['monitored_by'], h.get('proxyid') or '0', h.get('proxy_groupid') or '0') != \
                (proxy_params['monitored_by'], proxy_params.get('proxyid', '0'), proxy_params.get('proxy_groupid', '0')):
            changes.update(proxy_params)
        main = next((i for i in h['interfaces'] if i['type'] == '2' and i['main'] == '1'), None)
        if main is None:
            raise LabError('host %s has no main SNMP interface' % name)
        d = main.get('details') or {}
        if (main['ip'], main['port'], main['useip'], d.get('community'), d.get('version'), d.get('bulk')) != \
                (w['ip'], str(w['port']), '1', w['community'], '2', '1'):
            # Zabbix 8.x has no hostinterface.update: the interface goes through host.update (the interface with its id is updated, the others stay), task 106
            others = [{'interfaceid': i['interfaceid']} for i in h['interfaces'] if i['interfaceid'] != main['interfaceid']]
            changes['interfaces'] = [{'interfaceid': main['interfaceid'], 'type': '2', 'main': '1', 'ip': w['ip'], 'port': str(w['port']), 'dns': '', 'useip': '1', 'details': snmp_details(w)}] + others
            log('  updating the interface of %s' % name)
        if changes:
            api.call('host.update', dict({'hostid': h['hostid']}, **changes))
            changed = True
            log('  %s host %s: %s' % ('adopted' if kind == 'adopt' else 'updated', name, ', '.join(sorted(changes))))
        elif kind == 'update':
            log('  host %s unchanged' % name)

    if changed:
        log('  waiting for the server to pick up the configuration')
        time.sleep(CONFIG_SYNC_WAIT)        # values sent to a trapper item before that are rejected ("item not found")
    if prune:
        # lab spec 7 (2.27): only the hosts of this stand; a host of another stand is never pruned
        for h in api.call('host.get', {'tags': [{'tag': TAG, 'value': '1', 'operator': 1}], 'output': ['hostid', 'host'],
                                       'selectTags': 'extend'}):
            if h['host'] not in wanted and _has_tag(h) and stand_of(h) == stand and not is_adopted(h, adopt):
                api.call('host.delete', [h['hostid']])
                log('  pruned host %s' % h['host'])


def removable_hosts(api, scenario):
    """Task 200: the hosts that `labsim remove <scenario>` may delete. They are selected by the device names of the scenario (after its `base:` and `patch:`: the hosts that `provision` of the scenario makes), and among them
    only the hosts with `lab.managed=1` of the scenario's stand that are not adopted (`is_adopted`: `lab.adopted=1` or a name in `settings.adopt`). Never by a tag alone. Returns rows {hostid, host, ip}, sorted by name."""
    lab = scenario.states[0]
    stand = getattr(lab, 'stand', 'lab')
    adopt = lab.settings.get('adopt') or ()
    names = sorted({h['host'] for h in __import__('labsim.gen', fromlist=['x']).hosts_json(scenario)})
    found = api.call('host.get', {'filter': {'host': names}, 'output': ['hostid', 'host'], 'selectTags': 'extend', 'selectInterfaces': ['ip', 'port', 'main', 'type']}) if names else []
    out = []
    for h in sorted(found, key=lambda h: h['host']):
        if h['host'] in names and _has_tag(h) and stand_of(h) == stand and not is_adopted(h, adopt):
            main = next((i for i in h.get('interfaces', []) if i.get('main') == '1'), None) or next(iter(h.get('interfaces', [])), {})
            out.append({'hostid': h['hostid'], 'host': h['host'], 'ip': main.get('ip', '')})
    return out


def remove(api, scenario, yes=False, log=print):
    """`labsim remove <scenario>` (lab spec 2.49 §2): print the hosts of the scenario that may go; delete them only with `yes`. Returns the rows."""
    rows = removable_hosts(api, scenario)
    log('hosts of %s that may be removed (lab.managed=1 of stand %s, not adopted): %d' % (getattr(scenario, 'id', '?'), getattr(scenario.states[0], 'stand', 'lab'), len(rows)))
    for r in rows:
        log('  %-28s hostid %-8s %s' % (r['host'], r['hostid'], r['ip']))
    if not rows:
        return rows
    if not yes:
        log('nothing deleted: run again with --yes to delete them')
        return rows
    for i in range(0, len(rows), 100):
        api.call('host.delete', [r['hostid'] for r in rows[i:i + 100]])
    log('deleted %d host(s)' % len(rows))
    return rows


PUSH_RULE_PREFIX = 'topology.push.'


def masters(api, hostnames):
    """host -> {'core': item} (the walk[] master item of the template; release 1 has one, FR-B D-31), the rule items depending on it, and for a push host
    {'push': {rule key: itemid}} (the trapper discovery rules; such a host has no master items)."""
    out = {}
    hosts = api.call('host.get', {'filter': {'host': list(hostnames)}, 'output': ['hostid', 'host']})
    for h in hosts:
        items = api.call('item.get', {'hostids': h['hostid'], 'output': ['itemid', 'key_', 'state', 'error', 'status', 'lastclock']})
        rules = api.call('discoveryrule.get', {'hostids': h['hostid'], 'output': ['itemid', 'key_', 'master_itemid', 'status']})
        core = next((i for i in items if i['key_'] == 'topology.walk.core'), None)
        # "Topology by push": the trapper discovery rules (topology.push.ports, topology.push.lldp, ...), by key
        push = {i['key_']: i['itemid'] for i in rules if i['key_'].startswith(PUSH_RULE_PREFIX)}
        info = {i['itemid']: {'key': i['key_'], 'status': i['status']} for i in rules}
        # the standard interface discovery rule (no topology prototype, 2.31): it makes the items of the ports; "check now" runs the rule itself
        ifdisc = next((i for i in rules if i['key_'] == 'net.if.discovery' and i['status'] == '0'), None)
        out[h['host']] = {'hostid': h['hostid'], 'core': core, 'push': push, 'rule_info': info,
                          'ifdisc': {'itemid': ifdisc['itemid']} if ifdisc else None,
                          'rules': {'core': [i['itemid'] for i in rules if core and i['master_itemid'] == core['itemid'] and i['status'] == '0'],
                                    'ifdisc': [ifdisc['itemid']] if ifdisc else []}}
    return out


def set_sources(api, masters_by_host, sources, state_file, log=print):
    """Collect only `sources` (rule keys topology.<source>) on the LLD hosts for the run: the other discovery rules are disabled. The
    ids go to state_file first, so restore_sources() can enable them again after a failure or a killed run. Push hosts have only
    the rules the template defines (topology.push.*); they are not touched. Updates masters_by_host to the enabled rules."""
    if os.path.exists(state_file):
        restore_sources(api, state_file, log)
    if any(i['key'] == 'topology.discovery' for m in masters_by_host.values() for i in m['rule_info'].values()):
        raise LabError('the sources to collect cannot be chosen: "Topology by SNMP" has one discovery rule for all of them')
    off = []
    for m in masters_by_host.values():
        for itemid, i in m['rule_info'].items():
            source = i['key'][len('topology.'):] if i['key'].startswith('topology.') and not i['key'].startswith(PUSH_RULE_PREFIX) else None
            if source in ('ports', 'lldp', 'cdp', 'fdb', 'lag') and source not in sources and i['status'] == '0':
                off.append(itemid)
        m['rules']['core'] = [r for r in m['rules']['core'] if r not in off]
    if not off:
        return
    os.makedirs(os.path.dirname(state_file), exist_ok=True)
    with open(state_file, 'w') as f:
        json.dump(off, f)
    for itemid in off:
        api.call('discoveryrule.update', {'itemid': itemid, 'status': 1})
    log('  %d discovery rule(s) disabled for the run (only %s collected)' % (len(off), ', '.join(sources)))


def restore_sources(api, state_file, log=print):
    if not os.path.exists(state_file):
        return False
    with open(state_file) as f:
        off = json.load(f)
    for itemid in off:
        try:
            api.call('discoveryrule.update', {'itemid': itemid, 'status': 0})
        except LabError as e:
            log('  could not enable discovery rule %s: %s' % (itemid, e))
    os.remove(state_file)
    log('  %d discovery rule(s) enabled again' % len(off))
    return True


def check_now(api, itemids):
    if itemids:
        api.call('task.create', [{'type': 6, 'request': {'itemid': i}} for i in itemids])


def close_problems(api, log=print, wait=30):
    """lab spec 8.2: close every open problem that allows manual close on the hosts with the tag lab.managed=1 (event.acknowledge, action "close problem").
    A problem that stays open after `wait` seconds is not closed. Returns {'count': n, 'triggers': [problem names], 'left': [problem names]}."""
    hosts = api.call('host.get', {'output': ['hostid'], 'tags': [{'tag': TAG, 'value': '1', 'operator': 1}]})
    result = {'count': 0, 'triggers': [], 'left': []}
    if not hosts:
        return result
    problems = api.call('problem.get', {'hostids': [h['hostid'] for h in hosts], 'source': 0, 'object': 0, 'output': ['eventid', 'objectid', 'name']})
    if not problems:
        return result
    triggers = api.call('trigger.get', {'triggerids': sorted({p['objectid'] for p in problems}), 'output': ['triggerid', 'manual_close']})
    closable = {t['triggerid'] for t in triggers if str(t['manual_close']) == '1'}
    todo = {p['eventid']: p['name'] for p in problems if p['objectid'] in closable}
    if not todo:
        return result
    api.call('event.acknowledge', {'eventids': sorted(todo), 'action': 1})
    end = time.time() + wait
    left = set(todo)
    while left and time.time() < end:
        time.sleep(1)
        left = {p['eventid'] for p in api.call('problem.get', {'eventids': sorted(left), 'source': 0, 'object': 0, 'output': ['eventid']})}
    result['triggers'] = sorted(name for e, name in todo.items() if e not in left)
    result['count'] = len(result['triggers'])
    result['left'] = sorted(todo[e] for e in left)
    log('reset: %d open problem(s) with manual close closed%s' % (result['count'], ('; still open: %d' % len(left)) if left else ''))
    return result


CONFIG_SYNC_WAIT = 12            # the server's CacheUpdateFrequency is 10 s
SCHEDULE_SUSPENDED = '1d'        # the API's maximum update interval is 86400 s


def suspend_schedule(api, masters_by_host, state_file, log=print):
    """Stop Zabbix's own periodic polling of the lab hosts for the duration of a run.

    A scheduled poll that lands between two steps writes a snapshot the runner did not ask for, which changes ingest
    counters from run to run. The master items get a long interval; the original intervals are written to state_file
    first, so restore_schedule() can put them back after a failure or a killed run.
    """
    import json
    if os.path.exists(state_file):
        restore_schedule(api, state_file, log)
    items = {}
    for host, m in masters_by_host.items():
        if m.get('core'):
            items[m['core']['itemid']] = None
    if not items:
        return
    for it in api.call('item.get', {'itemids': list(items), 'output': ['itemid', 'delay']}):
        items[it['itemid']] = it['delay']
    os.makedirs(os.path.dirname(state_file), exist_ok=True)
    with open(state_file, 'w') as f:
        json.dump(items, f)
    for itemid in items:
        api.call('item.update', {'itemid': itemid, 'delay': SCHEDULE_SUSPENDED})
    log('  scheduled polling of %d master item(s) suspended for the run' % len(items))
    time.sleep(CONFIG_SYNC_WAIT)          # let the server's configuration sync pick the change up


def restore_schedule(api, state_file, log=print):
    import json
    if not os.path.exists(state_file):
        return False
    with open(state_file) as f:
        items = json.load(f)
    for itemid, delay in items.items():
        try:
            api.call('item.update', {'itemid': itemid, 'delay': delay})
        except LabError as e:           # the item may be gone (host pruned): nothing to restore
            log('  could not restore delay of item %s: %s' % (itemid, e))
    os.remove(state_file)
    log('  scheduled polling restored on %d master item(s)' % len(items))
    return True


FRESH_MACRO = '{$TOPOLOGY.LINK.FRESH.SECONDS}'       # topology-1-model.md "Freshness threshold"; one definition: ui/include/classes/topology/CTopologyFreshness.php


def get_fresh_macro(api):
    """The global macro as it is now: {'globalmacroid', 'value'}, or None when it does not exist."""
    r = api.call('usermacro.get', {'globalmacro': True, 'filter': {'macro': FRESH_MACRO}, 'output': ['globalmacroid', 'value']})
    return r[0] if r else None


def set_fresh_macro(api, seconds, state_file, log=print):
    """Set the freshness macro for a run (topology-4-lab-simulator.md "Freshness threshold override").

    The original state ({'was': value or None}) is written to state_file first, so restore_fresh_macro() can put it back
    after a failure or a killed run. Returns (before, during): the macro text before the change ('absent' if it did not
    exist) and as read back after it.
    """
    if os.path.exists(state_file):
        restore_fresh_macro(api, state_file, log)
    current = get_fresh_macro(api)
    before = current['value'] if current else None
    os.makedirs(os.path.dirname(state_file), exist_ok=True)
    with open(state_file, 'w') as f:
        json.dump({'macro': FRESH_MACRO, 'was': before}, f)
    if current:
        api.call('usermacro.updateglobal', {'globalmacroid': current['globalmacroid'], 'value': str(seconds)})
    else:
        api.call('usermacro.createglobal', {'macro': FRESH_MACRO, 'value': str(seconds)})
    during = get_fresh_macro(api)
    log('  freshness macro set to %s (was %s)' % (seconds, before if before is not None else 'absent'))
    return before if before is not None else 'absent', during['value'] if during else 'absent'


def restore_fresh_macro(api, state_file, log=print):
    """Put the freshness macro back: the old value, or deletion if it did not exist. Returns the state read back
    ('absent' or the text), or None when there was nothing to restore."""
    if not os.path.exists(state_file):
        return None
    with open(state_file) as f:
        saved = json.load(f)
    current = get_fresh_macro(api)
    if saved['was'] is None:
        if current:
            api.call('usermacro.deleteglobal', [current['globalmacroid']])
    elif current:
        api.call('usermacro.updateglobal', {'globalmacroid': current['globalmacroid'], 'value': saved['was']})
    else:
        api.call('usermacro.createglobal', {'macro': FRESH_MACRO, 'value': saved['was']})
    os.remove(state_file)
    after = get_fresh_macro(api)
    log('  freshness macro restored (%s)' % (saved['was'] if saved['was'] is not None else 'absent'))
    return after['value'] if after else 'absent'


def reseed_interface_rule(api, template_name, log=print):
    """Make the standard interface discovery rule store its next value. The rule keeps "Discard unchanged with heartbeat" (FR-B D-23), so an unchanged value is
    not stored again, and a rule without a snapshot (a fresh database, a deleted row) would stay without one for the heartbeat time. The server forgets the
    last value when the step changes: the heartbeat parameter of the template rule goes 4h -> 3h -> its old value (about two configuration syncs), the
    template ends as it was."""
    t = api.call('template.get', {'filter': {'host': [template_name]}, 'output': ['templateid']})
    rules = api.call('discoveryrule.get', {'hostids': [t[0]['templateid']], 'filter': {'key_': 'net.if.discovery'}, 'output': ['itemid'],
                                           'selectPreprocessing': 'extend'}) if t else []
    if not rules or not rules[0]['preprocessing']:
        return False
    original = rules[0]['preprocessing']
    changed = [dict(step, params='3h' if step['params'] != '3h' else '4h') for step in original]
    api.call('discoveryrule.update', {'itemid': rules[0]['itemid'], 'preprocessing': changed})
    time.sleep(CONFIG_SYNC_WAIT)
    api.call('discoveryrule.update', {'itemid': rules[0]['itemid'], 'preprocessing': original})
    log('  reseeded the interface discovery rule of template %r (the heartbeat parameter was changed and restored)' % template_name)
    return True


def snapshot_rows(api):
    """'<host>/<rule>' -> the rows of the topology snapshot (normalized fields, as the server stored them): what ingest reads. Through the API (task 177; API spec 0.25 §5.5, §10, the row
    `snapshot_rows`): topologysnapshot.get with selectRows; was an SQL read of topo_lld_snapshot. Only the rules that have a snapshot (state not "none"), as the table had them.
    <rule> is the discovery rule's key without its prefix (topology.push.lldp is 'lldp'). The one rule of "Topology by SNMP" (task 223) is split by what a row is, into 'device', 'ports', 'lldp' and
    'cdp', so that a report of an LLD run and of a push run compare."""
    snaps = [s for s in api.call('topologysnapshot.get', {'output': ['itemid', 'hostid', 'state'], 'selectRows': 'extend'}) if s['state'] != SNAPSHOT_NONE]
    if not snaps:
        return {}
    keys = {i['itemid']: i['key_'] for i in api.call('discoveryrule.get', {'output': ['itemid', 'key_'], 'itemids': [s['itemid'] for s in snaps]})}
    hosts = {h['hostid']: h['host'] for h in api.call('host.get', {'output': ['hostid', 'host'], 'hostids': sorted({s['hostid'] for s in snaps})})}
    out = {}
    for s in sorted(snaps, key=lambda s: (hosts.get(s['hostid'], ''), keys.get(s['itemid'], ''))):
        rule = keys.get(s['itemid'], 'item%s' % s['itemid']).replace('topology.push.', '').replace('topology.', '')
        host = hosts.get(s['hostid'], 'host%s' % s['hostid'])
        if rule != 'discovery':
            out['%s/%s' % (host, rule)] = s['rows']
            continue
        for row in s['rows']:
            part = row.get('source') if row.get('source') in ('lldp', 'cdp') else 'ports' if 'if_index' in row else 'device'
            out.setdefault('%s/%s' % (host, part), []).append(row)
    return out


SNAPSHOT_NONE = '3'      # topologysnapshot.get `state`: 0 fresh, 1 old, 2 not used, 3 none (API §4.5): a rule without a snapshot
