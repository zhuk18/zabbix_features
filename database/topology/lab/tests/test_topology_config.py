"""Task 242 part 1 (D170): the topology is off until the administrator turns it on, and Zabbix says how to do it."""
import os
import re

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..', '..'))


def read(*path):
    with open(os.path.join(ROOT, *path)) as f:
        return f.read()


def test_conf_keeps_the_default():
    conf = read('conf', 'zabbix_server.conf')
    assert re.search(r'^# StartTopologyManagers=0$', conf, re.M)
    assert not re.search(r'^\s*StartTopologyManagers\s*=', conf, re.M)
    options = conf[conf.index('### Option: TopologyRunPeriod'):conf.index('### Option: MaxHousekeeperDelete')]
    options += conf[conf.index('### Option: StartTopologyManagers'):conf.index('### Option: HistoryCacheSize')]
    assert not re.search(r'model \d|section \d|prototype', options)
    assert 'The topology needs 1' in options


def test_trigger_names_the_option():
    template = read('templates', 'app', 'zabbix_server', 'template_app_zabbix_server.yaml')
    trigger = template[template.index("name: 'Zabbix server: Topology runs do not start'"):]
    description = re.search(r"description: '(.*)'", trigger).group(1)
    assert 'StartTopologyManagers=1' in description
    assert not re.search(r'worker|frontend', description)
