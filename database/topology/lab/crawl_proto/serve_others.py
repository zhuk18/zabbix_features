#!/usr/bin/env python3
"""The devices of the stand that are not hosts (lab-seed-only.yaml) are not started by `labsim show`; this starts their snmpsim (as labsim does, data of `labsim gen R1`) so
that the crawl can probe them. `start` writes the pids to run/crawl-snmpsim.pids; `stop` stops those pids only (checks /proc/pid/cmdline)."""
import os, subprocess, sys, signal, yaml
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PIDS = os.path.join(HERE, 'run', 'crawl-snmpsim.pids')
VENV = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(HERE))), '.venv')
lab = yaml.safe_load(open(os.path.join(HERE, 'crawl_proto/lab-seed-only.yaml')))
port = lab['settings']['snmp_port']
if sys.argv[1:] == ['start']:
    pids = []
    for name, d in sorted(lab['devices'].items()):
        if d['zabbix']['monitored']:
            continue
        p = subprocess.Popen([VENV + '/bin/snmpsim-command-responder', '--data-dir=%s/data/R1/%s' % (HERE, name), '--agent-udpv4-endpoint=%s:%s' % (d['ip'], port),
                              '--variation-modules-dir=%s/lib/python3.14/site-packages/snmpsim/variation' % VENV, '--variation-modules-dir=%s/variation' % HERE],
                             stdout=open('%s/run/crawl-snmpsim-%s.log' % (HERE, name), 'w'), stderr=subprocess.STDOUT, start_new_session=True)
        pids.append(p.pid)
    open(PIDS, 'w').write('\n'.join(map(str, pids)))
    print('started', len(pids))
elif sys.argv[1:] == ['stop']:
    for pid in map(int, open(PIDS).read().split()):
        try:
            if b'snmpsim-command-responder' in open('/proc/%d/cmdline' % pid, 'rb').read():
                os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    os.remove(PIDS)
