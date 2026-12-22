#!/usr/bin/env python3
"""Task 229 part 2 (D131 item 10): the lab stops on a monitored host that is not part of a stand.

A scenario check reads the whole stored topology, so an enabled host that the stands do not own (a real device polled through the topology templates) changes its result.
"Part of a stand" is taken from what the lab provisions: a host with `lab.managed=1` (every host of every stand, scenario, the corpus and the bench carries it; its `lab.stand` says which),
or a host named in `settings.adopt` of a lab file (`lab.yaml`, `stands/*/*.yaml`) or tagged `lab.adopted=1`. The stand files list their devices only for the office stands; the corpus and the bench make their hosts
at run time, so the tags are the one rule that covers all of them. An enabled host with a topology template (`Topology by SNMP`, `Topology by push`) that is none of these is an extra host.
Hosts are written only through the API (README rule 5).

    lab_guard.py check            exit 3 and the names when an extra host is enabled; 0 when none
    lab_guard.py disable          disable the extra hosts, remember them in run/extra-hosts.json (a second call keeps the list)
    lab_guard.py enable           enable the hosts of that list again and remove the list
Needs ZBX_TOKEN. The URL is ZBX_URL or the lab's own."""
import glob
import json
import os
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from labsim.model import LabError  # noqa: E402
from labsim.zbx import ADOPTED_TAG, TAG, Api  # noqa: E402

URL = os.environ.get('ZBX_URL', 'http://localhost/zabbix/ui/api_jsonrpc.php')
STATE = os.path.join(HERE, 'run', 'extra-hosts.json')
TEMPLATES = ('Topology by SNMP', 'Topology by push')


def adopted_names():
    names = set()
    for path in [os.path.join(HERE, 'lab.yaml')] + sorted(glob.glob(os.path.join(HERE, 'stands', '*', '*.yaml'))):
        with open(path) as f:
            names |= set(((yaml.safe_load(f) or {}).get('settings') or {}).get('adopt') or [])
    return names


def extra_hosts(api):
    """[{hostid, host}] of the enabled hosts with a topology template that no stand owns."""
    adopt = adopted_names()
    result = []
    for h in api.call('host.get', {'output': ['hostid', 'host'], 'filter': {'status': 0}, 'selectTags': ['tag', 'value'], 'selectParentTemplates': ['name']}):
        if not any(t['name'] in TEMPLATES for t in h['parentTemplates']):
            continue
        if h['host'] in adopt or any(t['tag'] in (TAG, ADOPTED_TAG) and t['value'] == '1' for t in h['tags']):
            continue
        result.append({'hostid': h['hostid'], 'host': h['host']})
    return sorted(result, key=lambda h: h['host'])


def disable(api):
    if os.path.exists(STATE):
        with open(STATE) as f:
            done = json.load(f)
    else:
        done = []
    found = extra_hosts(api)
    for h in found:
        api.call('host.update', {'hostid': h['hostid'], 'status': 1})
    done = done + [h for h in found if h['hostid'] not in {d['hostid'] for d in done}]
    with open(STATE, 'w') as f:
        json.dump(done, f)
    print('disabled %d host(s) outside the stands: %s' % (len(found), ', '.join(h['host'] for h in found) or '-'))


def enable(api):
    if not os.path.exists(STATE):
        return
    with open(STATE) as f:
        hosts = json.load(f)
    back = []
    for h in hosts:
        try:
            api.call('host.update', {'hostid': h['hostid'], 'status': 0})
            back.append(h['host'])
        except LabError as e:      # a host that was deleted meanwhile
            print('not enabled again: %s (%s)' % (h['host'], e))
    os.remove(STATE)
    print('enabled again %d host(s): %s' % (len(back), ', '.join(back) or '-'))


def refuse_text(hosts):
    return ('monitored hosts that are not part of a stand (%s): the result of a scenario depends on them; disable them or run with --disable-extra'
            % ', '.join(h['host'] for h in hosts))


def main(argv):
    if not argv or argv[0] not in ('check', 'disable', 'enable'):
        print(__doc__)
        return 2
    try:
        api = Api(URL)
        if argv[0] == 'check':
            hosts = extra_hosts(api)
            if hosts:
                print(refuse_text(hosts))
                return 3
        elif argv[0] == 'disable':
            disable(api)
        else:
            enable(api)
    except LabError as e:
        print(e)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
