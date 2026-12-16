# D109 (task 215): a frozen tool of the PHP-run era. It compares two builds of ingest.php on partial runs; the PHP run is frozen. It stays as the record of how it was checked; it is not run any more and it is not changed (README rule 8).
import sys, json, subprocess, time, os
HERE = os.path.dirname(os.path.abspath(__file__))      # the paths come from this file's place (task 187)
sys.path.insert(0, HERE)
import equal_matrix as M, topo_equal as E
from labsim import db, model
lab = model.load_lab(None); s = lab.settings; conn = db.connect(s)
BASE = '/tmp/p154/base/database/topology/discovery/ingest.php'
NEW = os.path.join(HERE, '..', 'discovery', 'ingest.php')
def run(code, hosts):
    dsn = 'mysql:unix_socket=%s;dbname=%s' % (s['db_socket'], s['database'])
    cmd = ['/usr/bin/time', '-f', 'RSSKB %M', 'php', code, '--pdo-dsn', dsn, '--pdo-user', s.get('db_user', 'zabbix')]
    for h in hosts: cmd += ['--zabbix-host', h]
    t0 = time.time(); p = subprocess.run(cmd, capture_output=True, text=True); w = time.time() - t0
    rss = next((int(l.split()[1]) for l in p.stderr.splitlines() if l.startswith('RSSKB')), 0)
    st = json.load(open('/tmp/topology-ingest-status.json'))['summary']['stats']
    return {'rc': p.returncode, 'wall': round(w, 2), 'queries': st.get('sql_queries'), 'rss_mb': round(rss / 1024), 'peak_mb': round((st.get('peak_memory_bytes') or 0) / 1048576)}
out = {}
for n in (1, 2, 4):
    hosts = ['BENCH-%04d' % i for i in range(n)]
    res = {'base': [], 'new': []}
    for rep in range(3):
        for k, code in (('base', BASE), ('new', NEW)):
            res[k].append(run(code, hosts))
    fps = {}
    for k, code in (('base', BASE), ('new', NEW)):
        run(code, hosts); fps[k] = E.fingerprint(conn)
    d = E.compare(fps['base'], fps['new'])
    res['equal'] = not d
    out[n] = res
    print(n, json.dumps(res), flush=True)
json.dump(out, open('/tmp/p154/part/partial.json', 'w'), indent=1)
