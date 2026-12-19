#!/usr/bin/env python3
"""Task 232 part 5 (D133 item 4): allow the creation of the hosts of every Device again: `topologydevice.allowhost` for all the Devices (a Device without a `no_host` record: no error, nothing changes). The step after a crawl
of the lab README ("remove the no_host records that the deletion wrote"): the deletion of a crawl host writes a `no_host` record, and a record that stays makes the next crawl not create that host.
Needs ZBX_TOKEN (a Super admin). Prints the number of Devices that it called for and the number of `no_host` records that are left (a select)."""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from labsim.zbx import Api  # noqa: E402

api = Api(os.environ.get('ZBX_URL', 'http://localhost/zabbix/ui/api_jsonrpc.php'))
ids = [d['deviceid'] for d in api.call('topologydevice.get', {'output': ['deviceid']})]
for i in range(0, len(ids), 200):
    api.call('topologydevice.allowhost', {'deviceids': ids[i:i + 200]})
left = subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', "SELECT COUNT(*) FROM topo_decision WHERE kind = 'no_host'"], capture_output=True, text=True).stdout.strip()
print('allowhost for %d Device(s); no_host records left: %s' % (len(ids), left))
