#!/usr/bin/env python3
# D109 (task 215): a frozen tool of the PHP-run era. It starts ingest.php while Zabbix deletes hosts (the race of the PHP run); the PHP run is frozen. A race of the C run is a check of its own. It stays as the record of how it was checked; it is not run any more and it is not changed (README rule 8).
"""Task 160 part 3 (D45 item 2; model 2.147 §6.1 "Read once"): a delete made in Zabbix itself (a host, a discovery rule: `ON DELETE CASCADE` removes topology rows without the run lock) while a full
run works on B1 at 300 reporters. For each case the bench is made again (300 reporters, their snapshots), a cold full run starts, and when pass B has begun (the run prints its first "OK: ingested LLD
snapshots" line: pass A has read the tables) the delete is made through the API:
  1. `host.delete` of a reporter host that pass B has not reached;
  2. `discoveryrule.delete` of a topology rule of ANOTHER reporter;
  3. `host.delete` of a host that is associated with a Device (by its inventory MAC) and is not a reporter.
Checks for each case: the run ends (exit 0 or 3: done, or done with warnings), at most the reporter concerned is `reporter_failed` (none of the others), no PHP error outside a reporter's transaction (no
"ERROR: failed to resolve the neighbor links", no Fatal, no Uncaught); the NEXT full run gives a topology equal, by natural keys (lab/topo_equal.py), to a clean cold full run on the same data (after the
delete) without the race. Slow: about 10 minutes for each case. Needs ZBX_TOKEN, the lab Zabbix and the bench hosts' free names (BENCH-*): the bench is removed at the end.
  delete_race_check.py [--cases 1,2,3] [--out DIR]    Exit code 1 when a check fails."""
import argparse, json, os, re, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import equal_matrix as M, topo_equal as E
from labsim import bench, db, model, zbx

INGEST = os.path.join(HERE, '..', 'discovery', 'ingest.php')
failed = 0


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)[:600]), flush=True)
    failed += 0 if condition else 1


def sql(statement):
    return subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', statement], capture_output=True, text=True).stdout.rstrip('\n')


def provision(api, conn):
    """The bench of 300 reporters and their snapshots, from nothing."""
    try:
        bench.remove(api, log=lambda *x: None)
    except Exception:
        pass
    cfg = bench.load_config(M.BENCH_YAML, reporters=300)
    net = bench.generate(cfg)
    db.reset_topo(conn)
    bench.provision(api, cfg, net, log=lambda *x: None)
    time.sleep(40)
    clock = int(time.time())
    sent = bench.send(net['rows_at'](0), clock, log=lambda *x: None)
    bench.wait_snapshots(conn, sent, clock, log=lambda *x: None)
    return net


def reporter_devices(fp, reporters, hosts):
    """The Devices of the named reporters (the Device that their Host represents) and their Ports, from a fingerprint."""
    wanted = {'host:%s' % hosts[h] for h in reporters}
    devices = [json.loads(d) for d in fp['devices']]
    mine = [d for d in devices if d.get('rb') in wanted]
    sigs = {d['sig'] for d in mine}
    ports = [p for p in fp['ports'] if any(json.loads(p)['sig'].startswith('P(%s;' % x) for x in sigs)]
    return sorted(json.dumps(d, sort_keys=True) for d in mine) + sorted(ports)


def run_with_delete(settings, delete):
    """A cold full run; `delete()` is called when the first reporter of pass B has been ingested. Returns the exit code, the output and the time of the delete."""
    dsn = 'mysql:unix_socket=%s;dbname=%s' % (settings['db_socket'], settings['database'])
    proc = subprocess.Popen(['php', INGEST, '--pdo-dsn', dsn, '--pdo-user', settings.get('db_user', 'zabbix')], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    out, done_at = [], None
    for line in proc.stdout:
        out.append(line)
        if done_at is None and line.startswith('OK: ingested LLD snapshots'):
            delete()
            done_at = time.time()
    proc.wait()
    return proc.returncode, ''.join(out), done_at


def summary():
    status = json.load(open('/tmp/topology-ingest-status.json'))
    return status.get('status'), status.get('summary', {}), status.get('error')


def evaluate(case, code, out, expected_failed_host=None):
    status, s, error = summary()
    failed_hosts = [x.get('host') if isinstance(x, dict) else x for x in (s.get('reporters_failed') or {}).get('list', [])]
    check(code in (0, 3) and status in ('done', 'done_with_warnings', 'done with warnings'), 'case %d: the run ends done or done with warnings (exit %s, status %s)' % (case, code, status), error)
    check(len(failed_hosts) <= 1 and (not failed_hosts or expected_failed_host is None or failed_hosts[0] == expected_failed_host),
          'case %d: at most the reporter concerned is reporter_failed (%s)' % (case, failed_hosts), failed_hosts)
    bad = [l for l in out.splitlines() if re.search(r'Fatal|Uncaught|PHP Warning|ERROR: failed to resolve', l)]
    check(not bad, 'case %d: no PHP error and no "failed to resolve the neighbor links" outside a reporter\'s transaction' % case, bad[:3])
    return failed_hosts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--cases', default='1,2,3')
    ap.add_argument('--out', default='/tmp/delete_race')
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    settings = model.load_lab(None).settings
    conn = db.connect(settings)
    api = zbx.Api(settings['zabbix']['url'])
    try:
        for case in [int(c) for c in a.cases.split(',')]:
            print('=== case %d ===' % case, flush=True)
            net = provision(api, conn)
            hosts = {h['host']: h['hostid'] for h in api.call('host.get', {'search': {'host': 'BENCH-'}, 'output': ['hostid', 'host']})}
            names = sorted(hosts)
            late = names[-1]            # a reporter that pass B reaches last
            other = names[-2]
            extra_host = None
            if case == 3:
                # a non-reporter host that is associated with a Device by its inventory MAC: a first run, an end Device without an owner, a host with its MAC, a second run that associates it
                M.wipe(conn)
                M.run_ingest(settings, INGEST)
                mac = sql("SELECT JSON_UNQUOTE(JSON_EXTRACT(attrs, '$.mac')) FROM topo_nodes WHERE type = 'device' AND represented_by_node_id IS NULL AND JSON_UNQUOTE(JSON_EXTRACT(attrs, '$.mac')) LIKE '02:ed:%' ORDER BY id LIMIT 1")      # json-ok: a probe read of the MAC of a bench Device for the check, not a comparison of a typed value
                group = api.call('hostgroup.get', {'filter': {'name': [bench.GROUP]}})
                extra = api.call('host.create', {'host': 'NONREP-DELETE', 'groups': [{'groupid': group[0]['groupid']}], 'inventory_mode': 0, 'inventory': {'macaddress_a': mac}})
                extra_host = extra['hostids'][0]
                M.run_ingest(settings, INGEST)
                owner = sql("SELECT COUNT(*) FROM topo_nodes d JOIN topo_nodes h ON h.id = d.represented_by_node_id WHERE h.host_ref = %s" % extra_host)
                check(owner == '1', 'case 3: the host NONREP-DELETE (not a reporter) is associated with a Device by its inventory MAC (%s)' % mac, owner)
            else:
                M.wipe(conn)
            deleted = {1: lambda: api.call('host.delete', [hosts[late]]),
                       2: lambda: api.call('discoveryrule.delete', [sql("SELECT i.itemid FROM items i WHERE i.hostid = %s AND exists (select 1 from topology_prototype tp where tp.itemid = i.itemid) ORDER BY i.itemid LIMIT 1" % hosts[other])]),
                       3: lambda: api.call('host.delete', [extra_host])}[case]
            if case == 3:
                pass        # a warm run (the topology is there with the association), the delete in its pass B
            code, out, at = run_with_delete(settings, deleted)
            check(at is not None, 'case %d: the delete was made while the run worked (after pass A)' % case)
            evaluate(case, code, out, expected_failed_host={1: late, 2: other, 3: None}[case])
            # the next full run, a second one, then the clean one (a cold run on the same data, after the delete, without the race)
            M.run_ingest(settings, INGEST)
            after = E.fingerprint(conn)
            M.run_ingest(settings, INGEST)
            again = E.fingerprint(conn)
            M.wipe(conn)
            M.run_ingest(settings, INGEST)
            clean = E.fingerprint(conn)
            check(not E.compare(after, again), 'case %d: the full run after the next one changes nothing (the next run has converged)' % case)
            diff = E.compare(after, clean)
            concerned = {1: [late], 2: [other], 3: []}[case]
            mine = reporter_devices(after, [h for h in names if h not in concerned], hosts)
            theirs = reporter_devices(clean, [h for h in names if h not in concerned], hosts)
            check(mine == theirs and len(mine) > 250, 'case %d: the Devices and Ports of the reporters that the delete did not concern (%d Devices) are equal to the clean run' % (case, len(mine)), [len(mine), len(theirs)])
            if case == 3:
                check(not diff, 'case 3: no reporter is concerned: the whole topology is equal to the clean full run (natural keys)', {k: (v.get('only_a'), v.get('only_b'), v.get('sample_a'), v.get('sample_b')) for k, v in diff.items()} if isinstance(diff, dict) else diff)
            else:
                # the model never deletes a Device or a link because a reporter went away (they go stale): what the deleted reporter or rule contributed in this run stays, so the whole topology is not equal to a
                # run that never saw it; the difference is reported, not failed
                print('  info: case %d: against a clean run on the data without the deleted one: %s' % (case, {k: (v.get('only_a'), v.get('only_b')) for k, v in diff.items()} if isinstance(diff, dict) else diff), flush=True)
            json.dump({'case': case, 'exit': code, 'diff_keys': list(diff) if diff else []}, open(os.path.join(a.out, 'case%d.json' % case), 'w'))
    finally:
        try:
            for h in api.call('host.get', {'filter': {'host': ['NONREP-DELETE']}, 'output': ['hostid']}):
                api.call('host.delete', [h['hostid']])
        except Exception:
            pass
        try:
            bench.remove(api, log=lambda *x: None)
        except Exception as error:
            print('  cleanup:', error)
    print('\nALL OK' if not failed else '\n%d FAILED' % failed)
    sys.exit(1 if failed else 0)


main()
