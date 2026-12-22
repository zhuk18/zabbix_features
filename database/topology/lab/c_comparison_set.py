#!/usr/bin/env python3
# D109 (task 215): a frozen tool of the PHP-run era. The comparison set runs the PHP run against the C run; it was run for the last time at the freeze point (215 part 1). The expected results of the C run are checked by expected_check.py. It stays as the record of how it was checked; it is not run any more and it is not changed (README rule 8).
"""server/012: the comparison set of the task, one command. Each item is run on its own stand and compared PHP against C (c_full_compare.py,
c_incremental.py, c_decision_compare.py, c_full_b1.py). One line of result per item; the details are in OUTDIR/<item>/.

Usage: ZBX_TOKEN=... python3 c_comparison_set.py OUTDIR [--only item,item] [--skip item,item]
Items: R1, D1, S8, S9, S10, S12, S13, D1inc, S14inc (a run that supersedes links, server/014 part 2), S15inc (reporters without an own chassis: the port MAC of a reporter finds it, model 2.169 §6.7.1 row 1; steps 0 to 2; task 201), decisions, B1-300, corpus (the 128 walks, c_corpus_compare.py).
The server must run from CF_SERVER_ROOT with StartTopologyManagers=1. The B1 item stops and starts the server (CF_STOP_SERVER, /tmp/zabbix_task009.conf).
"""
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
out = sys.argv[1]
only = sys.argv[sys.argv.index('--only') + 1].split(',') if '--only' in sys.argv else None
skip = sys.argv[sys.argv.index('--skip') + 1].split(',') if '--skip' in sys.argv else []
os.makedirs(out, exist_ok=True)
env = dict(os.environ, CF_SERVER_ROOT=os.environ.get('CF_SERVER_ROOT', os.path.abspath(os.path.join(HERE, '..', '..', '..'))),
           TOPOLOGY_CORPUS=os.environ.get('TOPOLOGY_CORPUS', os.path.join(os.environ.get('TOPOLOGY_SPECS', '/media/sf_topology-specs'), 'corpus')))


def sh(args, log, extra=None, timeout=7200):
    with open(log, 'w') as f:
        p = subprocess.run(args, cwd=HERE, stdout=f, stderr=subprocess.STDOUT, env=dict(env, **(extra or {})), timeout=timeout)
    return p.returncode


def last(log, pattern):
    for line in reversed(open(log, errors='replace').read().splitlines()):
        if re.search(pattern, line):
            return line
    return '(no result line)'


def labsim(*args, log):
    return sh([PY, '-m', 'labsim'] + list(args), log)


def stand(scenario, step, d):
    return labsim('show', scenario, '--step', str(step), '--reset', log=os.path.join(d, 'show.log'))


def compare(name, scenario, step):
    d = os.path.join(out, name)
    os.makedirs(d, exist_ok=True)
    if scenario == 'R1':
        rc = labsim('--lab', 'stands/office/lab-office.yaml', 'run', 'R1', '--reset', '--timeout', '300', log=os.path.join(d, 'run.log'))
    else:
        rc = stand(scenario, step, d)
    if rc != 0:      # server/014: a stand that did not start is a failure of the item, not "0 differences" over the old state
        return 'STAND FAILED: ' + last(os.path.join(d, 'run.log' if scenario == 'R1' else 'show.log'), r'.')
    sh([PY, 'c_full_compare.py', name, d], os.path.join(d, 'compare.log'))
    labsim('down', log=os.path.join(d, 'down.log'))
    return last(os.path.join(d, 'compare.log'), r'differences \d+|Error|error')


def run_item(item):
    d = os.path.join(out, item)
    os.makedirs(d, exist_ok=True)
    # server/014: an earlier item (D1inc) can leave its stand up, and `labsim` then refuses to start the next one: the item would compare the old state ("the stand ... is up; stop it first")
    for lab_file in ([], ['--lab', 'stands/office/lab-office.yaml'], ['--lab', 'stands/office-demo/lab-office-demo.yaml']):
        labsim(*lab_file, 'down', log=os.path.join(d, 'down-before.log'))
    if item == 'R1':
        return compare('R1', 'R1', 0)
    if item in ('D1', 'S8', 'S9', 'S10', 'S12', 'S13'):
        return compare(item, item, {'D1': 3, 'S8': 4, 'S9': 1, 'S10': 3, 'S12': 4, 'S13': 1}[item])
    if item == 'D1inc':
        sh([PY, 'c_incremental.py', 'D1', '1', '5', d], os.path.join(d, 'run.log'))
        return ' | '.join(l for l in open(os.path.join(d, 'run.log')).read().splitlines() if re.search(r'differences|step', l))[:400]
    if item == 'S14inc':
        # S14: step 0 the baseline, step 1 three cables move to spare ports of Switch1 (the run supersedes three links, links_superseded 3, each with superseded_by, superseded_run and
        # superseded_reporter), step 2 no change. PHP and C each keep their own stored topology over the steps; the fields of the cause are compared as c_full_compare.py compares them;
        # the case must really supersede (3 links with the cause on both sides at step 1), else it is reported as a failure of the case, not as 0 differences.
        log = os.path.join(d, 'run.log')
        labsim('down', log=os.path.join(d, 'down-before.log'))      # D1inc leaves its stand up; `labsim show S14` cannot start beside it
        sh([PY, 'c_incremental.py', 'S14', '0', '2', d], log)
        labsim('down', log=os.path.join(d, 'down.log'))
        text = open(log).read()
        found = re.search(r'S14 step 1: superseded links with the cause: PHP (\d+), C (\d+)', text)
        steps = re.findall(r'S14 step (\d+): rows .*differences (\d+); P1 \(C again\) changes (\d+)', text)
        line = ' | '.join('step %s: differences %s, P1 %s' % s for s in steps)
        if not found or found.group(1) != '3' or found.group(2) != '3':
            return 'CASE FAILED: step 1 does not supersede 3 links on both sides (%s) | %s' % (found.group(0) if found else 'no result line', line)
        return 'superseded with the cause PHP 3, C 3 | ' + line
    if item == 'S15inc':
        # S15 (task 201, lab 2.50 §9): T1 and T2 write no own chassis and name each other by the MAC of the sending port; step 1 puts the MAC of T2:ether1 on T3:ether4 too (row 1 matches nothing), step 2 takes it
        # back and adds a loop cable on T1. PHP and C each keep their own stored topology over the steps. A run with fewer than three step lines is a failure of the case, not 0 differences.
        log = os.path.join(d, 'run.log')
        sh([PY, 'c_incremental.py', 'S15', '0', '2', d], log)
        labsim('down', log=os.path.join(d, 'down.log'))
        steps = re.findall(r'S15 step (\d+): rows .*differences (\d+); P1 \(C again\) changes (\d+)', open(log).read())
        line = ' | '.join('step %s: differences %s, P1 %s' % s for s in steps)
        if len(steps) != 3:
            return 'CASE FAILED: %d of 3 steps compared | %s' % (len(steps), line)
        return line
    if item == 'decisions':
        stand('D1', 3, d)
        sh([PY, 'c_decision_compare.py', 'all', d], os.path.join(d, 'run.log'))
        labsim('down', log=os.path.join(d, 'down.log'))
        return last(os.path.join(d, 'run.log'), r'differences|Error|error|P1')
    if item == 'B1-300':
        sh([PY, 'c_full_b1.py', '300', d], os.path.join(d, 'run.log'), extra={'CF_STOP_SERVER': '1'})
        return last(os.path.join(d, 'run.log'), r'differences \d+|Error|error')
    if item == 'corpus':
        sh([PY, 'c_corpus_compare.py', d], os.path.join(d, 'run.log'))
        return last(os.path.join(d, 'run.log'), r'^statuses')
    raise SystemExit('unknown item ' + item)


for item in ('R1', 'D1', 'S8', 'S9', 'S10', 'S12', 'S13', 'D1inc', 'S14inc', 'S15inc', 'decisions', 'B1-300', 'corpus'):
    if (only and item not in only) or item in skip:
        continue
    t0 = time.time()
    result = run_item(item)
    print('%-10s %5.0fs  %s' % (item, time.time() - t0, result), flush=True)
