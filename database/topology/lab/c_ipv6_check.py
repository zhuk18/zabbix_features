#!/usr/bin/env python3
# D109 (task 215): a frozen tool of the PHP-run era. It compares the PHP run with the C run on four corpus walks (through c_corpus_compare.py); the C run is checked by expected_check.py corpus. It is not run any more.
"""task 195 (D103 item 18): the C run reads an IPv6 address in every build. The C normalization (zbx_topology_normalize_ip, topology_address_flags) once read IPv6 text only under HAVE_IPV6;
a build without it dropped the IPv6 entries of rem_man_addrs that the PHP run keeps, so the stored mgmt_ip / rem_mgmt_ip differed. There is no C unit frame (README-tests.md), so the case is checked
through the corpus comparison on the four walks of report 193 part 5, each with one kind of value:
  cumulus_bgp-vx            an IPv6 link-local only                       PHP and C: fe80::4ac2:b0ff:fe2d:106
  eltex-mes23xx_mes2324b    an IPv6 ULA with an IPv4 link-local            fd00:2:1::120 (not 169.254.2.120);  an IPv4-compatible IPv6   ::a9fe:27a
  eltex-mes24xx_mes2424bac  an IPv6 link-local and ::a9fe:28c
  fs-switch_s3900           a global IPv6                                  2001:b030:1436:5700::1
The assertion: for each walk the PHP full run and the C full run store the same rows (0 differences; c_corpus_compare.py compares every Device attribute and every remote_attrs value, mgmt_ip included).
It fails on a build without IPv6 before task 195 (4 walks with 2, 11, 4 and 2 differences, all of mgmt_ip / rem_mgmt_ip).

Usage: ZBX_TOKEN=... CF_SERVER_CONF=etc/zabbix_server.conf python3 c_ipv6_check.py [OUTDIR]     (a running server, R1 `--reset` afterwards: the topo tables are emptied)
Never writes a token or a password anywhere."""
import json, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = sys.argv[1] if len(sys.argv) > 1 else '/tmp/c_ipv6_check'
WALKS = ('cumulus_bgp-vx', 'eltex-mes23xx_mes2324b', 'eltex-mes24xx_mes2424bac', 'fs-switch_s3900')
run = subprocess.run([sys.executable, os.path.join(HERE, 'c_corpus_compare.py'), OUT, '--files', ','.join(WALKS)], text=True)
failed = 0
for walk in WALKS:
    try:
        r = json.load(open(os.path.join(OUT, walk + '.json')))
    except OSError:
        print('FAIL: no result for %s' % walk)
        failed += 1
        continue
    diffs = r.get('differences') or []
    ok = r.get('status') == 'ok' and not diffs
    print('%s: %s %s' % ('ok' if ok else 'FAIL', walk, '' if ok else json.dumps({'status': r.get('status'), 'differences': diffs[:4]})))
    failed += 0 if ok else 1
print('\n%s' % ('%d of %d walk(s) FAILED' % (failed, len(WALKS)) if failed else 'ALL OK (%d walks, PHP = C)' % len(WALKS)))
sys.exit(1 if failed else 0)
