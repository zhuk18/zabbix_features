#!/usr/bin/env python3
"""Delete the hosts of one crawl (tag topology.crawl=NAME), by the API. Only hosts with that tag are touched.  ZBX_TOKEN=... cleanup.py NAME"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import crawl
api = crawl.Api(os.environ.get('ZBX_URL', 'http://localhost/zabbix/ui/api_jsonrpc.php'), os.environ['ZBX_TOKEN'])
hs = api.call('host.get', {'output': ['hostid', 'host'], 'tags': [{'tag': crawl.TAG, 'value': sys.argv[1], 'operator': 1}]})
if hs:
    api.call('host.delete', [h['hostid'] for h in hs])
print('deleted %d host(s): %s' % (len(hs), ', '.join(h['host'] for h in hs)))
