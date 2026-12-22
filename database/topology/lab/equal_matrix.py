#!/usr/bin/env python3
# D109 (task 215): a frozen tool of the PHP-run era. It runs two builds of ingest.php (base and new) and compares them; the PHP run is frozen, no new build of it is made. It stays as the record of how it was checked; it is not run any more and it is not changed (README rule 8).
"""Task 154 part 1: the equality check on R1 or on B1: two codes (BASE and NEW), cold (empty topology) and warm (the topology is there), the stored topologies compared by natural keys (topo_equal.py).

  ~/work/labenv/bin/python equal_matrix.py --target r1|b1 --base <ingest.php> --new <ingest.php> --out DIR [--reporters 300] [--keep]

R1: the stand is up (the snapshots of its hosts are in the database). B1: the stand of the lab is down; the bench hosts are made, step 0 rows sent, the snapshots waited for (removed at the end unless --keep).
Sequence: base cold, base warm, new cold, new warm: the topology tables are emptied before each cold run (topo_decision and the snapshots stay). Compared: base cold = new cold, base warm = new warm
(and, for the information of the determinism of the code, base cold = base warm). Prints EQUAL or the differences; exit 1 when a pair differs. Only the `zabbix` database.
"""
import argparse, json, os, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import topo_equal as E
from labsim import bench, db, model, zbx

BENCH_YAML = os.path.join(HERE, 'stands', 'bench', 'bench-model61.yaml')


def run_ingest(settings, code, php='php'):
    dsn = 'mysql:unix_socket=%s;dbname=%s' % (settings['db_socket'], settings['database'])
    cmd = ['/usr/bin/time', '-f', 'RSSKB %M', php, code, '--pdo-dsn', dsn, '--pdo-user', settings.get('db_user', 'zabbix')]
    t0 = time.time()
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=3000)
    wall = time.time() - t0
    if p.returncode not in (0, 3):
        raise SystemExit('ingest failed (%d): %s' % (p.returncode, (p.stderr or p.stdout).strip()[-600:]))
    rss = next((int(l.split()[1]) for l in p.stderr.splitlines() if l.startswith('RSSKB')), None)
    stats = {}
    try:
        stats = json.load(open('/tmp/topology-ingest-status.json')).get('summary', {}).get('stats', {})
    except Exception:
        pass
    return {'wall_seconds': round(wall, 2), 'rss_mb': round((rss or 0) / 1024), 'queries': stats.get('sql_queries'), 'php_peak_mb': round((stats.get('peak_memory_bytes') or 0) / 1048576), 'stages': stats.get('stages')}


def wipe(conn):
    cur = conn.cursor()
    cur.execute('SET FOREIGN_KEY_CHECKS = 0')
    for t in ('topo_identity_keys', 'topo_observations', 'topo_edges', 'topo_nodes'):
        cur.execute('DELETE FROM %s' % t)
    for t in ('topo_observations', 'topo_edges', 'topo_nodes'):
        cur.execute('ALTER TABLE %s AUTO_INCREMENT = 1' % t)
    cur.execute('SET FOREIGN_KEY_CHECKS = 1')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--target', choices=('r1', 'b1'), required=True)
    ap.add_argument('--base', required=True)
    ap.add_argument('--new', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--new-php', default='php', help='the php command for the NEW code (task 157: a CLI with only the extensions of the web image)')
    ap.add_argument('--reporters', type=int, default=300)
    ap.add_argument('--keep', action='store_true')
    ap.add_argument('--apart-from-cause', action='store_true', help='task 176: the links are compared without the cause of their replacement (topo_equal.CAUSE), which the base code does not write')
    ap.add_argument('--reuse', action='store_true', help='b1: the bench hosts and their snapshots are there already (made by an earlier --keep run): do not make them again')
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    lab = model.load_lab(None)
    settings = lab.settings
    conn = db.connect(settings)
    api = zbx.Api(settings['zabbix']['url'])
    result = {'target': a.target, 'base': a.base, 'new': a.new, 'runs': {}, 'diffs': {}}
    path = os.path.join(a.out, 'equal-%s.json' % a.target)
    made = False
    try:
        if a.target == 'b1' and a.reuse:
            pass
        elif a.target == 'b1':
            cfg = bench.load_config(BENCH_YAML, reporters=a.reporters)
            net = bench.generate(cfg)
            db.reset_topo(conn)
            bench.provision(api, cfg, net, log=lambda *x: None)
            made = True
            time.sleep(40)
            clock = int(time.time())
            sent = bench.send(net['rows_at'](0), clock, log=lambda *x: None)
            bench.wait_snapshots(conn, sent, clock, log=lambda *x: None)
        fps = {}
        for name, code, cold in (('base_cold', a.base, True), ('base_warm', a.base, False), ('new_cold', a.new, True), ('new_warm', a.new, False)):
            if cold:
                wipe(conn)
            result['runs'][name] = run_ingest(settings, code, a.new_php if name.startswith('new') else 'php')
            fps[name] = E.fingerprint(conn)
            json.dump(fps[name], open(os.path.join(a.out, 'fp-%s-%s.json' % (a.target, name)), 'w'))
            print('%-10s %s' % (name, result['runs'][name]), flush=True)
        result['counts'] = fps['base_cold']['counts']
        result['observations_by_outcome'] = fps['base_cold']['observations_by_outcome']
        for left, right in (('base_cold', 'new_cold'), ('base_warm', 'new_warm'), ('base_cold', 'base_warm'), ('new_cold', 'new_warm')):
            result['diffs']['%s=%s' % (left, right)] = E.compare(fps[left], fps[right], a.apart_from_cause)
            print('%-22s %s' % ('%s = %s' % (left, right), 'EQUAL' if not result['diffs']['%s=%s' % (left, right)] else 'DIFFERENT ' + json.dumps(result['diffs']['%s=%s' % (left, right)])[:600]), flush=True)
        print('counts', result['counts'], result['observations_by_outcome'], flush=True)
    finally:
        json.dump(result, open(path, 'w'), indent=1, default=str)
        if made and not a.keep:
            bench.remove(api, log=lambda *x: None)
            print('bench hosts removed', flush=True)
    sys.exit(1 if any(result['diffs'].get(k) for k in ('base_cold=new_cold', 'base_warm=new_warm')) else 0)


if __name__ == '__main__':
    main()
