#!/usr/bin/env python3
# D109 (task 215): a frozen tool of the PHP-run era. It profiles ingest.php (`--profile`) on B1; the PHP run is frozen. It stays as the record of how it was checked; it is not run any more and it is not changed (README rule 8).
"""Task 146: the profile of the ingest run on B1 (`ingest.php --profile`), warm and cold database cache said apart.

    ~/work/labenv/bin/python profile_b1.py --reporters 300 --out DIR [--runs full,partial] [--keep]
    run from database/topology/lab/ (the lab file is lab.yaml; the stand of a lab run is not up: `labsim down` first)

What it does (the bench of task 126 with its own run loop, no change of `labsim`): empties the topo_* tables, makes the bench hosts (`stands/bench/bench-model61.yaml`: 48 ports and 88 neighbor
rows per reporter), sends the step 0 rows, then
  - full run F1: empty topology, database cache cold (the buffer pool emptied by a resize);
  - full run F2 and F3: the topology is there, cache warm (the rows are the same, nothing changes);
  - full run F4: the topology is there, cache cold;
  - partial runs of 1, 2 and 4 reporters, 3 each (the first of each cold), `--zabbix-host`.
Each run is `ingest.php --profile <file>` as a process of its own, timed from outside, with the peak resident memory (`/usr/bin/time -f %M`). The bench hosts are removed at the end (unless --keep).
Cold cache: `SET GLOBAL innodb_buffer_pool_size` to the minimum and back (needs SUPER; the value is put back in a `finally`). The page cache of the operating system is not dropped (no root on the VM).
Only the `zabbix` database."""
import argparse
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from labsim import bench, db, model, zbx  # noqa: E402

INGEST = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'discovery', 'ingest.php'))
BENCH_YAML = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'stands', 'bench', 'bench-model61.yaml')


def flush_cache(conn):
    """Empty the InnoDB buffer pool: shrink it to the minimum (the pages are dropped) and give it its size back. Returns the seconds it took."""
    cur = conn.cursor()
    cur.execute('SELECT @@innodb_buffer_pool_size')
    size = int(cur.fetchone()[0])
    t0 = time.time()

    def settle():
        for _ in range(120):
            time.sleep(1)
            cur.execute("SHOW STATUS LIKE 'Innodb_buffer_pool_resize_status'")
            row = cur.fetchone()
            if not row or not row[1] or 'completed' in row[1].lower():
                return

    try:
        cur.execute('SET GLOBAL innodb_buffer_pool_size = %d' % (size // 8))
        settle()
    finally:
        cur.execute('SET GLOBAL innodb_buffer_pool_size = %d' % size)
        settle()
    return round(time.time() - t0, 1)


def run_ingest(settings, out, hosts=()):
    where = 'unix_socket=%s' % settings['db_socket'] if settings.get('db_socket') else 'host=%s' % settings.get('db_host', 'localhost')
    dsn = 'mysql:%s;dbname=%s' % (where, settings['database'])
    cmd = ['/usr/bin/time', '-f', 'RSSKB %M', 'php', INGEST, '--pdo-dsn', dsn, '--pdo-user', settings.get('db_user', 'zabbix'), '--profile', out]
    for h in hosts:
        cmd += ['--zabbix-host', h]
    t0 = time.time()
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    wall = time.time() - t0
    if p.returncode not in (0, 3):
        raise SystemExit('ingest failed (%d): %s' % (p.returncode, (p.stderr or p.stdout).strip()[-600:]))
    rss = next((int(l.split()[1]) for l in p.stderr.splitlines() if l.startswith('RSSKB')), None)
    prof = json.load(open(out))
    return {'wall_seconds': round(wall, 2), 'rss_kb': rss, 'hosts': list(hosts), 'seconds': prof['stats'].get('seconds'), 'stages': prof['stats'].get('stages'), 'queries': prof['totals']['queries'],
            'totals': prof['totals'], 'peak_memory_bytes': prof['peak_memory_bytes'], 'overhead': prof['profile_overhead_seconds'], 'profile': os.path.basename(out)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--reporters', type=int, default=300)
    ap.add_argument('--out', required=True)
    ap.add_argument('--runs', default='full,partial')
    ap.add_argument('--keep', action='store_true')
    ap.add_argument('--no-cold', action='store_true', help='skip the buffer pool flush (the cold runs are then warm: said in the result)')
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    lab = model.load_lab(None)
    settings = lab.settings
    api = zbx.Api(settings['zabbix']['url'])
    conn = db.connect(settings)
    cfg = bench.load_config(BENCH_YAML, reporters=a.reporters)
    net = bench.generate(cfg)
    result = {'reporters': a.reporters, 'counts': net['counts'], 'runs': [], 'cold_method': None if a.no_cold else 'innodb_buffer_pool_size to 1/8 and back', 'started': int(time.time())}
    cur = conn.cursor()
    cur.execute('SELECT @@innodb_buffer_pool_size, @@version')
    result['buffer_pool_bytes'], result['db_version'] = cur.fetchone()

    def record(name, kind, cold, r):
        r.update({'name': name, 'kind': kind, 'cache': 'cold' if cold and not a.no_cold else 'warm'})
        result['runs'].append(r)
        print('%-14s %-8s %-5s wall %6.1f s  stats %s  stages %s  queries %d  php peak %.0f MB  rss %.0f MB  overhead %.1f s' % (
            name, kind, r['cache'], r['wall_seconds'], r['seconds'], r['stages'], r['queries'], r['peak_memory_bytes'] / 1048576, (r['rss_kb'] or 0) / 1024, r['overhead']), flush=True)
        json.dump(result, open(os.path.join(a.out, 'result-%d.json' % a.reporters), 'w'), indent=1, default=str)

    try:
        db.reset_topo(conn)
        print('topology reset; %d reporters, %s' % (len(net['reporters']), net['counts']), flush=True)
        bench.provision(api, cfg, net, log=lambda *x: None)
        time.sleep(40)
        clock = int(time.time())
        sent = bench.send(net['rows_at'](0), clock, log=lambda *x: None)
        bench.wait_snapshots(conn, sent, clock, log=lambda *x: None)
        cur.execute("SELECT COUNT(*), ROUND((SELECT SUM(LENGTH(row_json)) FROM topo_lld_row)/1048576, 1) FROM topo_lld_snapshot")
        result['snapshots'] = cur.fetchone()
        out = lambda n: os.path.join(a.out, '%d-%s.profile.json' % (a.reporters, n))
        if 'full' in a.runs:
            cold_s = None if a.no_cold else flush_cache(conn)
            record('F1', 'full', True, run_ingest(settings, out('F1')))
            for n in ('F2', 'F3'):
                record(n, 'full', False, run_ingest(settings, out(n)))
            cold_s = None if a.no_cold else flush_cache(conn)
            record('F4', 'full', True, run_ingest(settings, out('F4')))
        if 'partial' in a.runs:
            hosts = bench.hosts_of(net)
            mid = len(hosts) // 2
            for k in (1, 2, 4):
                chosen = hosts[mid:mid + k]
                for rep in range(3):
                    cold = rep == 0
                    if cold and not a.no_cold:
                        flush_cache(conn)
                    record('P%d-%d' % (k, rep + 1), 'partial', cold, run_ingest(settings, out('P%d-%d' % (k, rep + 1)), chosen))
        cur.execute("SELECT COUNT(*) FROM topo_nodes WHERE type='device'")
        result['devices'] = cur.fetchone()[0]
        cur.execute('SELECT COUNT(*) FROM topo_edges')
        result['edges'] = cur.fetchone()[0]
        cur.execute("SELECT table_name, ROUND((data_length+index_length)/1048576, 1) FROM information_schema.tables WHERE table_schema = 'zabbix' AND table_name LIKE 'topo_%'")
        result['table_mb'] = dict(cur.fetchall())
    finally:
        json.dump(result, open(os.path.join(a.out, 'result-%d.json' % a.reporters), 'w'), indent=1, default=str)
        if not a.keep:
            bench.remove(api, log=lambda *x: None)
        cur.execute('SELECT @@innodb_buffer_pool_size')
        print('buffer pool now:', cur.fetchone()[0])


if __name__ == '__main__':
    main()
