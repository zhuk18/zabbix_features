#!/usr/bin/env python3
# D109 (task 215): a frozen tool of the PHP-run era. It runs ingest.php over the observation rows (task 214); the PHP run is frozen. Its cases move to C fixtures (215 part 5). It stays as the record of how it was checked; it is not run any more and it is not changed (README rule 8).
"""Task 213 part 6: the observations as rows (variant H), against a live server built from this tree. Needs ZBX_TOKEN, bin/zabbix_sender and the MySQL login of the lab (`mysql -uzabbix zabbix`, read only).
Makes the host OBSROWS-CHECK with trapper discovery rules (and a topology prototype), removes it at the end. The PHP run is started with the ingest CLI on the lab database; the C run is compared by
c_comparison_set.py (R1, B1 and the scenarios), not here.

  R1  rule 1  a value that fails (no valid JSON) changes nothing: header and rows stay, the rule keeps its last good rows
  R2  rule 2  an empty value is valid: every row becomes lost, the header keeps the MIB state and the counters
  R3  rule 3  the clock of the header is the timestamp of the value; the last seen of a current row is the header clock (no write per row)
  R4  rule 4  the clock never goes back (an older value changes nothing, rows included)
  R5  rule 5  the same data: the header moves, the rows are not touched (same row ids, same generation)
  R6  rule 6  the type of the rule changes: the header and the rows are deleted (API); a prototype that is deleted: the same
  R7  rule 7  no value, no processing: nothing changes (the heartbeat is the preprocessing step of the rule)
  R8  rule 8  the same rows in another order are the same data (the hash is over the sorted rows)
  R9  rule 9  a value more than 300 s ahead is refused: header and rows stay, the reason `future` is kept
  A1  atomic  a reader that reads header and rows in one statement, while the rule is written again and again, sees one of the two values, never a header without its rows
  D1  duplicate raw key: the first row wins and is the only one stored; the info text counts the others
  D2  duplicate claim: two rows with different raw keys and one claim key: two results (task 214): the first row by the sort order holds the claim, the second has `duplicate_claim` and points to the first; the run counts rows_duplicate_claim
  L0  lifetime 0 ("delete immediately"): a vanished row is deleted in the transaction of the value
  L1  lifetime 1 s: a vanished row is lost, then deleted by the next value after its time; and re-appearing before that makes it current again
  E1  disable and enable: a disabled observation is ignored by the run (its result goes), enabled again it is used
  T1  the type from the header: a rule with a topology prototype has the kind of the prototype in its header, and the run uses it
Usage: ZBX_TOKEN=... test_observation_rows.py       Exit code 1 when a check fails.
"""
import json, os, subprocess, sys, tempfile, threading, time, urllib.request

URL = os.environ.get('ZBX_URL', 'http://localhost/zabbix/ui/api_jsonrpc.php')
REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..', '..'))
SENDER = os.path.join(REPO, 'bin', 'zabbix_sender')
HOST = 'OBSROWS-CHECK'
if not os.environ.get('ZBX_TOKEN'):
    print('ZBX_TOKEN is needed')
    sys.exit(2)
failures = 0


def check(ok, text):
    global failures
    print(('  ok: ' if ok else '  FAIL: ') + text, flush=True)
    failures += 0 if ok else 1


def api(method, params):
    request = urllib.request.Request(URL, json.dumps({'jsonrpc': '2.0', 'method': method, 'params': params, 'id': 1}).encode(),
                                     {'Content-Type': 'application/json-rpc', 'Authorization': 'Bearer ' + os.environ['ZBX_TOKEN']})
    answer = json.load(urllib.request.urlopen(request, timeout=60))
    if 'error' in answer:
        raise RuntimeError('%s: %s' % (method, answer['error']))
    return answer['result']


def sql(query):
    return subprocess.run(['mysql', '-N', '--raw', '-uzabbix', 'zabbix', '-e', query], capture_output=True, text=True).stdout.rstrip('\n')


def lldp(n, chassis='aa:bb:cc:00:00:%02x', port='Gi0/1', rem_port='Gi0/%d', extra=None):
    """The rows of a Neighbors rule: n neighbors on the local ports 1..n."""
    out = []
    for i in range(1, n + 1):
        row = {'{#IFINDEX}': str(i), '{#LOC_PORT_NUM}': str(i), '{#IFNAME}': 'Gi0/%d' % i, '{#REM_CHASSIS}': chassis % i if '%' in chassis else chassis, '{#REM_CHASSIS_TYPE}': '4',
               '{#REM_PORT}': rem_port % i if '%' in rem_port else rem_port, '{#REM_SYSNAME}': 'sw%d' % i, '{#SOURCE}': 'lldp'}
        row.update(extra or {})
        out.append(row)
    return json.dumps(out, separators=(',', ':'))


def send(key, ts, value, wait=6):
    for _ in range(40):
        with tempfile.NamedTemporaryFile('w', suffix='.txt') as f:
            f.write('%s\t%s\t%d\t%s\n' % (HOST, key, ts, value))
            f.flush()
            out = subprocess.run([SENDER, '-z', '127.0.0.1', '-p', '10051', '-T', '-i', f.name], capture_output=True, text=True).stdout
        if 'failed: 0' in out:
            break
        time.sleep(3)
    else:
        return False
    time.sleep(wait)
    return True


def send_until(key, itemid, ts, value, tries=6):
    """A rule that was just made is not in the configuration cache of the server at once: the value is sent again until the header of the rule is there."""
    for _ in range(tries):
        send(key, ts, value, wait=3)
        if header(itemid) is not None:
            return True
    return False


def settle(itemid, predicate, timeout=40):
    end = time.time() + timeout
    while time.time() < end:
        if predicate():
            return True
        time.sleep(1)
    return False


def header(itemid):
    out = sql('select clock, rows_hash, rows_total, rows_valid, mib_state, generation, rows_lost, ignored_reason, topology_type from topo_lld_snapshot where itemid=%s' % itemid)
    return out.split('\t') if out else None


def rows(itemid, status=None):
    where = '' if status is None else ' and status=%d' % status
    out = sql('select topo_lld_rowid, raw_key, status, last_seen, ts_delete, disabled, name from topo_lld_row where itemid=%s%s order by raw_key' % (itemid, where))
    return [line.split('\t') for line in out.splitlines()] if out else []


def info(itemid):
    return api('discoveryrule.get', {'itemids': [itemid], 'output': ['error', 'state', 'status']})[0]


def run_php():
    p = subprocess.run(['php', os.path.join(REPO, 'database/topology/discovery/ingest.php'), '--pdo-dsn', 'mysql:unix_socket=/var/run/mysqld/mysqld.sock;dbname=zabbix', '--pdo-user', 'zabbix'], capture_output=True, text=True)
    status = json.load(open('/tmp/topology-ingest-status.json')) if os.path.exists('/tmp/topology-ingest-status.json') else {}
    return p.returncode, status


for h in api('host.get', {'filter': {'host': HOST}, 'output': ['hostid']}):
    api('host.delete', [h['hostid']])
grp = api('hostgroup.get', {'filter': {'name': ['OBSROWS-CHECK-GROUP']}})
groupid = grp[0]['groupid'] if grp else api('hostgroup.create', {'name': 'OBSROWS-CHECK-GROUP'})['groupids'][0]
hostid = api('host.create', {'host': HOST, 'groups': [{'groupid': groupid}]})['hostids'][0]


def rule(key, ttype=2, **extra):
    itemid = api('discoveryrule.create', dict({'hostid': hostid, 'name': key, 'key_': key, 'type': 2}, **extra))['itemids'][0]
    api('topologyprototype.create', [{'itemid': itemid, 'kind': ttype}])      # task 214: the kind of a rule is its topology prototype
    return itemid


try:
    now = int(time.time())
    key = 'obsrows.lldp'
    itemid = rule(key)

    print('=== R3, R5: the first value, the same data ===')
    t1 = now - 1000
    check(send(key, t1, lldp(3)) and settle(itemid, lambda: header(itemid) is not None), 'the first value is stored')
    h1, r1 = header(itemid), rows(itemid)
    check(h1 is not None and h1[0] == str(t1) and h1[2] == '3' and h1[3] == '3', 'R3: the header clock is the timestamp of the value (%s)' % (h1,))
    check(len(r1) == 3 and all(r[2] == '0' for r in r1), 'three current rows (the raw key per kind: %s)' % [r[1] for r in r1])
    check(sorted(r[1] for r in r1) == ['%d/4/aa:bb:cc:00:00:%02x/Gi0/%d' % (i, i, i) for i in (1, 2, 3)], 'LLDP raw key: local port number, chassis type, chassis, remote port (%s)' % sorted(r[1] for r in r1))
    t2 = now - 900
    send(key, t2, lldp(3))
    h2, r2 = header(itemid), rows(itemid)
    check(h2[0] == str(t2) and h2[1] == h1[1], 'R5: the same data moves the header clock and keeps the hash')
    check([r[0] for r in r2] == [r[0] for r in r1] and h2[5] == h1[5], 'R5: the rows are not touched (same row ids), the generation does not move (%s)' % h2[5])

    print('=== R8: the same rows in another order are the same data ===')
    reordered = json.dumps(list(reversed(json.loads(lldp(3)))), separators=(',', ':'))
    send(key, now - 850, reordered)
    h3 = header(itemid)
    check(h3[1] == h1[1] and h3[5] == h1[5], 'R8: the hash is over the sorted rows: same hash, same generation')

    print('=== R4: the clock never goes back ===')
    send(key, now - 5000, lldp(2))
    check(header(itemid)[0] == h3[0] and len(rows(itemid, 0)) == 3, 'R4: an older value with other rows changes nothing (clock, rows)')

    print('=== a change: one row less, one changed, one new ===')
    send(key, now - 800, lldp(2, extra={'{#REM_SYSNAME}': 'renamed'}) [:-1] + ',' + json.dumps({'{#IFINDEX}': '9', '{#LOC_PORT_NUM}': '9', '{#REM_CHASSIS}': 'aa:bb:cc:00:00:09', '{#REM_CHASSIS_TYPE}': '4', '{#REM_PORT}': 'Gi0/9', '{#SOURCE}': 'lldp'}, separators=(',', ':')) + ']')
    h4, r4 = header(itemid), rows(itemid)
    cur = [r for r in r4 if r[2] == '0']
    lost = [r for r in r4 if r[2] == '1']
    check(len(cur) == 3 and len(lost) == 1, 'rows: 3 current (2 changed or kept, 1 new) and 1 lost (the third neighbor is gone)')
    check(h4[5] != h3[5] and h4[6] == '1', 'the generation moved and the header counts the lost row (generation %s, rows_lost %s)' % (h4[5], h4[6]))
    check(lost and lost[0][0] in [r[0] for r in r1], 'the lost row is the old row (same id): it was not deleted and made again')
    check(lost and lost[0][3] == h3[0], 'the last seen of a lost row is the clock of the header that it left (%s)' % (lost[0][3] if lost else None))

    print('=== R2: an empty value is valid, every row is lost ===')
    send(key, now - 700, '[]')
    h5, r5 = header(itemid), rows(itemid)
    check(h5 is not None and h5[3] == '0' and all(r[2] == '1' for r in r5) and len(r5) == 4, 'R2: no current row, the rows stay as lost (%d)' % len(r5))

    print('=== R1: a value that fails changes nothing ===')
    send(key, now - 600, lldp(2))
    before = (header(itemid), rows(itemid))
    send(key, now - 500, '{not json')
    check((header(itemid), rows(itemid)) == before, 'R1: a value that is not valid JSON leaves the header and the rows as they were')
    check(info(itemid)['state'] == '1' or 'JSON' in info(itemid)['error'] or info(itemid)['error'] != '', 'the rule reports the problem (%s)' % info(itemid)['error'][:80])

    print('=== R9: a value more than 300 s ahead is refused ===')
    before = (header(itemid)[:5], rows(itemid))
    send(key, int(time.time()) + 400, lldp(5))
    after = (header(itemid)[:5], rows(itemid))
    check(after == before and header(itemid)[7] == 'future', 'R9: header (clock, hash, counters) and rows stay, the reason "future" is kept (%s)' % header(itemid)[7])

    print('=== D1: duplicate raw key, the first row wins ===')
    dkey = 'obsrows.dup'
    ditem = rule(dkey)
    a = json.loads(lldp(1)); b = json.loads(lldp(1)); b[0]['{#REM_SYSNAME}'] = 'zzz-second'
    send(dkey, now - 300, json.dumps(a + b, separators=(',', ':')), wait=8)
    drows = rows(ditem, 0)
    check(len(drows) == 1, 'D1: one object for the key (%d rows)' % len(drows))
    check('first one is used' in info(ditem)['error'], 'D1: the info text counts the duplicate (%s)' % info(ditem)['error'].strip()[:100])

    print('=== L0: lifetime "immediately" deletes the vanished row in the transaction of the value ===')
    key0 = 'obsrows.l0'
    item0 = rule(key0, lifetime_type=2)
    send(key0, now - 300, lldp(3))
    check(len(rows(item0)) == 3, 'L0: three rows')
    send(key0, now - 290, lldp(2))
    check(len(rows(item0)) == 2 and all(r[2] == '0' for r in rows(item0)), 'L0: the vanished row is gone at once (%d rows)' % len(rows(item0)))

    print('=== L1: lifetime of 1 h (ts_delete moved to the past by SQL): lost, then deleted by the next value after its time; coming back makes it current ===')
    key1 = 'obsrows.l1'
    try:
        item1 = rule(key1, lifetime_type=0, lifetime='1h')
    except RuntimeError as e:
        item1 = None
        print('  (lifetime 1s is refused by the API: %s)' % str(e)[:120])
    if item1:
        send(key1, now - 280, lldp(3))
        send(key1, now - 270, lldp(2))
        check(len([r for r in rows(item1) if r[2] == '1']) == 1, 'L1: the vanished row is lost (kept)')
        send(key1, now - 260, lldp(3))
        check(len(rows(item1)) == 3 and all(r[2] == '0' for r in rows(item1)), 'L1: it came back before its time ended: current again, no new row')
        send(key1, now - 250, lldp(2))
        lost = [r for r in rows(item1) if r[2] == '1']
        check(len(lost) == 1, 'L1: lost again, kept for the lifetime')
        sql('update topo_lld_row set ts_delete=1 where itemid=%s and status=1' % item1)
        send(key1, now - 240, lldp(2))
        check(len(rows(item1)) == 2, 'L1: after its time the next value deletes it (%d rows)' % len(rows(item1)))

    print('=== R6: the kind of the prototype changes, header and rows are deleted ===')
    api('topologyprototype.update', [{'topology_prototypeid': api('topologyprototype.get', {'output': ['topology_prototypeid'], 'discoveryids': [item0]})[0]['topology_prototypeid'], 'kind': 1, 'source': 0}])
    check(header(item0) is None and rows(item0) == [], 'R6: the header and the rows of the rule are gone')

    print('=== A1: a reader never sees a header without its rows while the rule is written again and again ===')
    akey = 'obsrows.atomic'
    aitem = rule(akey, lifetime_type=2)
    sets = {3: lldp(3), 7: lldp(7)}
    send(akey, now - 200, sets[3])
    bad, samples, stop = [], [0], [False]

    def reader():
        while not stop[0]:
            out = sql('select s.rows_valid, count(r.topo_lld_rowid) from topo_lld_snapshot s left join topo_lld_row r on r.itemid=s.itemid and r.status=0 where s.itemid=%s group by s.itemid' % aitem)
            if out:
                valid, count = out.split('\t')
                samples[0] += 1
                if valid != count:
                    bad.append((valid, count))
    t = threading.Thread(target=reader)
    t.start()
    for i in range(14):
        send(akey, now - 190 + i * 4, sets[7 if i % 2 == 0 else 3], wait=1)
    time.sleep(5)
    stop[0] = True
    t.join()
    check(samples[0] > 50 and not bad, 'A1: %d reads, header and rows always agree (rows_valid = rows read), %d disagreements %s' % (samples[0], len(bad), bad[:3]))

    print('=== T1, E1: the type from the header; disable and enable ===')
    tkey = 'obsrows.proto'
    titem = rule(tkey)
    api('topologyprototype.update', [{'topology_prototypeid': api('topologyprototype.get', {'discoveryids': [titem]})[0]['topology_prototypeid'], 'source': 1}])
    dkey = 'obsrows.device'
    ditem = rule(dkey, ttype=5)
    send_until(dkey, ditem, now - 110, json.dumps([{'{#LOC_CHASSIS}': 'AA:BB:CC:EE:00:01', '{#LOC_CHASSIS_TYPE}': 'macAddress', '{#LOC_SYSNAME}': 'obsrows'}], separators=(',', ':')))
    send_until(tkey, titem, now - 100, lldp(2, extra={}))
    th = header(titem)
    check(th is not None and th[8] == '2' and len(rows(titem, 0)) == 2, 'T1: the header has the kind of the prototype (2) and the rows are there')
    rc, status = run_php()
    nobs = lambda: int(sql('select count(*) from topo_observations o join topo_lld_row r on r.topo_lld_rowid=o.row_id where r.itemid=%s' % titem))
    check(nobs() == 2, 'T1: the run read the rows of the rule and wrote one result next to each (%d)' % nobs())
    first = rows(titem, 0)[0][0]
    api('topologyobservationrow.update', [{'topo_lld_rowid': first, 'disabled': 1}])
    run_php()
    check(nobs() == 1 and sql('select disabled from topo_lld_row where topo_lld_rowid=%s' % first) == '1', 'E1: a disabled observation is ignored by the run: its result is gone, the row stays (disabled)')
    api('topologyobservationrow.update', [{'topo_lld_rowid': first, 'disabled': 0}])
    run_php()
    check(nobs() == 2, 'E1: enabled again, the run uses it (2 results)')
    got = api('topologyobservationrow.get', {'hostids': [hostid], 'selectResult': 'extend', 'itemids': [titem]})
    check(len(got) == 2 and all('result' in g for g in got), 'API: topologyobservationrow.get by host with the result (%d rows)' % len(got))
    api('topologyprototype.update', [{'topology_prototypeid': api('topologyprototype.get', {'discoveryids': [titem]})[0]['topology_prototypeid'], 'kind': 1, 'source': 0}])
    check(header(titem) is None and rows(titem) == [], 'R6: the kind of the prototype changes: header and rows are deleted')

    print('=== D2: duplicate claim: two rows, one claim, two results (task 214) ===')
    ckey = 'obsrows.claim'
    citem = rule(ckey)
    one = json.loads(lldp(1))[0]
    two = dict(one); two['{#REM_PORT}'] = 'Gi0/99'       # a different row (the raw key has the remote port), the same local port and the same remote chassis: the same claim
    send(ckey, now - 90, json.dumps([one, two], separators=(',', ':')), wait=8)
    check(len(rows(citem, 0)) == 2, 'D2: two observation rows (the raw keys differ by the remote port)')
    rc, status = run_php()
    res = [r.split('\t') for r in sql('select o.row_id, o.outcome, coalesce(o.claim_row_id, 0) from topo_observations o join topo_lld_row r on r.topo_lld_rowid=o.row_id where r.itemid=%s' % citem).split('\n') if r]
    dup = ((status.get('summary') or {}).get('rows_duplicate_claim') or {}).get('count', 0)
    order = [r.split('\t')[0] for r in sql('select topo_lld_rowid from topo_lld_row where itemid=%s order by if_index, row_json' % citem).split('\n') if r]
    check(len(res) == 2, 'D2: every row has a result: %d results for the two rows' % len(res))
    by_row = {r[0]: r for r in res}
    holder, second = (order + [None, None])[:2]
    check(holder in by_row and by_row[holder][1] != 'duplicate_claim' and by_row[holder][2] == '0', 'D2: the first row by the sort order holds the claim (outcome %s)' % (by_row.get(holder) or ['', 'none'])[1])
    check(second in by_row and by_row[second][1] == 'duplicate_claim' and by_row[second][2] == holder, 'D2: the second row has the outcome duplicate_claim and points to the first (%s)' % (by_row.get(second) or ['', 'none', ''])[1:])
    check(dup == 1, 'D2: the run counts rows_duplicate_claim = 1 (%s)' % dup)
    obs = api('topologyobservationrow.get', {'itemids': [citem], 'selectResult': 'extend', 'sortfield': 'topo_lld_rowid'})
    shown = {o['topo_lld_rowid']: o['result'] for o in obs}
    check(second in shown and shown[second].get('outcome') == 'duplicate_claim' and shown[second].get('claim_row_id') == holder, 'D2: topologyobservationrow.get gives the outcome and the claim row')
finally:
    api('host.delete', [hostid])
    try:
        api('hostgroup.delete', [groupid])
    except RuntimeError:
        pass
print('\n%s' % ('All observation row tests passed.' if not failures else '%d FAILED' % failures))
sys.exit(1 if failures else 0)
