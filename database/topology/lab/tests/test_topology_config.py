"""Task 242 part 1 (D170): the topology is off until the administrator turns it on, and Zabbix says how to do it."""
import os
import re

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..', '..'))


def read(*path):
    with open(os.path.join(ROOT, *path)) as f:
        return f.read()


def test_conf_keeps_the_default():
    conf = read('conf', 'zabbix_server.conf')
    assert re.search(r'^# StartTopologyProcessor=0$', conf, re.M)
    assert not re.search(r'^\s*StartTopologyProcessor\s*=', conf, re.M)
    options = conf[conf.index('### Option: TopologyUpdateFrequency'):conf.index('### Option: MaxHousekeeperDelete')]
    options += conf[conf.index('### Option: StartTopologyProcessor'):conf.index('### Option: HistoryCacheSize')]
    assert not re.search(r'model \d|section \d|prototype', options)
    assert 'The topology needs 1' in options


def test_trigger_names_the_option():
    template = read('templates', 'app', 'zabbix_server', 'template_app_zabbix_server.yaml')
    trigger = template[template.index("name: 'Zabbix server: Topology runs do not start'"):]
    description = re.search(r"description: '(.*)'", trigger).group(1)
    assert 'StartTopologyProcessor=1' in description
    assert not re.search(r'worker|frontend', description)


def test_stopped_runs_give_one_alert():
    """topology-10 section 4 (D248): status 5, the trigger on it, and the two triggers of FR-C O-18 depend on it."""
    template = read('templates', 'app', 'zabbix_server', 'template_app_zabbix_server.yaml')
    assert "key: 'zabbix[topology,stopped]'" not in template
    assert "newvalue: 'Stopped after a crash'" in template
    stopped = 'Zabbix server: Topology automatic runs stopped after a crash'
    trigger = template[template.index("              name: '%s'" % stopped):]
    assert trigger.split('\n')[1].strip() == 'priority: HIGH'
    for name in ('Zabbix server: Topology runs do not start', 'Zabbix server: Last topology run failed'):
        other = template[template.index("name: '%s'" % name):]
        other = other[:other.index('tags:')]
        assert re.search(r"dependencies:\n\s+- name: '%s'" % stopped, other), name
