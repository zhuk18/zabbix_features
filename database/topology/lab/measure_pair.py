#!/usr/bin/env python3
# D109 (task 215): a frozen tool of the PHP-run era. It times two builds of ingest.php; the PHP run is frozen. It stays as the record of how it was checked; it is not run any more and it is not changed (README rule 8).
"""Task 154 part 7: BASE and NEW ingest on the bench hosts that are there (B1, `--keep` of equal_matrix.py), interleaved: wall time, statements, RSS, CPU user and system (time -f).
  measure_pair.py --base <ingest.php> --new <ingest.php> --out FILE.json [--cold 2] [--warm 3]
cold: the topology tables are emptied before each run; warm: the topology of the run before is there. Only the `zabbix` database."""
import argparse, json, os, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import equal_matrix as M
from labsim import db, model


def run(settings, code):
    dsn = 'mysql:unix_socket=%s;dbname=%s' % (settings['db_socket'], settings['database'])
    cmd = ['/usr/bin/time', '-f', 'TIMES %U %S %M', 'php', code, '--pdo-dsn', dsn, '--pdo-user', settings.get('db_user', 'zabbix')]
    t0 = time.time()
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=3000)
    wall = time.time() - t0
    line = next(l for l in p.stderr.splitlines() if l.startswith('TIMES'))
    user, system, rss = float(line.split()[1]), float(line.split()[2]), int(line.split()[3])
    st = json.load(open('/tmp/topology-ingest-status.json')).get('summary', {}).get('stats', {})
    return {'rc': p.returncode, 'wall': round(wall, 1), 'cpu_user': user, 'cpu_system': system, 'rss_mb': round(rss / 1024), 'queries': st.get('sql_queries'),
            'php_peak_mb': round((st.get('peak_memory_bytes') or 0) / 1048576), 'stages': st.get('stages')}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', required=True)
    ap.add_argument('--new', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--cold', type=int, default=2)
    ap.add_argument('--warm', type=int, default=3)
    a = ap.parse_args()
    settings = model.load_lab(None).settings
    conn = db.connect(settings)
    out = {'cold': {'base': [], 'new': []}, 'warm': {'base': [], 'new': []}}
    for _ in range(a.cold):
        for k, code in (('base', a.base), ('new', a.new)):
            M.wipe(conn)
            out['cold'][k].append(run(settings, code))
            print('cold', k, out['cold'][k][-1], flush=True)
    for _ in range(a.warm):
        for k, code in (('base', a.base), ('new', a.new)):
            out['warm'][k].append(run(settings, code))
            print('warm', k, out['warm'][k][-1], flush=True)
    json.dump(out, open(a.out, 'w'), indent=1)
    print('MEASURED')


main()
