#!/usr/bin/env python3
"""Task 212 parts 2 and 3: the read cost and the sizes of variant H against today, in a scratch database `topo_h_scratch` on the lab's MariaDB (created here, dropped at the end, also on an error).
The `zabbix` database is only read (R1 snapshots, table sizes, the structure of topo_observations); nothing is written to it.

Data: B1 = the bench generator, 300 reporters (reports/B1-300.json config), step 0 (no stored B1 snapshots exist on this machine: the bench removes its hosts); R1 = the snapshots that are in the
`zabbix` database now (the stand after `run R1 --reset`).
Tables (prefix b1_ / r1_):
  today:  snap       one row per rule: itemid, hostid, topology_type, clock, rows_hash, rows_json (the whole JSON), counters   (as topo_lld_snapshot)
  H:      hdr        the header: the same columns without rows_json, plus generation
          obs        the rows: id, itemid, generation, rawkey (the key with the remote name when there is no chassis, first row wins), fields (the row as JSON), status;  UNIQUE (itemid, rawkey), KEY (itemid, generation)
          res        the run's result per Neighbors observation (topo_observation_result): observation id, outcome, local_port_id, edge_id, device_id, precision, far_port_reason, precision_lower, last_seen
          tobs       today's topo_observations for the same neighbors (LIKE zabbix.topo_observations), filled with the same rows
Reads, the run's input of every rule as Python objects (rows per rule):
  today          SELECT all snapshots, json.loads of each rows_json
  H-join         one statement: headers LEFT JOIN rows of their generation, json.loads of each row
  H-tx           a read-only REPEATABLE READ transaction: SELECT headers; SELECT rows JOIN headers (the generation of each)
  Each: 3 cold (the buffer pool is filled with a scratch table that is read just before) and 3 warm runs; also the time without the decode (query and fetch only).
  scratch.py [--no-b1] [--keep]
"""
import json
import os
import sys
import time

import mysql.connector

import common as C

DB = 'topo_h_scratch'


def connect(database=None):
    return mysql.connector.connect(user='zabbix', password='', unix_socket='/var/run/mysqld/mysqld.sock', database=database, autocommit=True)


def exec_(cur, sql, args=None):
    cur.execute(sql, args)


def make_tables(cur, p):
    exec_(cur, 'CREATE TABLE %ssnap (itemid BIGINT UNSIGNED NOT NULL PRIMARY KEY, hostid BIGINT UNSIGNED NOT NULL, topology_type INT NOT NULL, clock INT NOT NULL, rows_hash VARCHAR(64) NOT NULL, '
                'rows_json LONGTEXT NOT NULL, rows_total INT NOT NULL, rows_valid INT NOT NULL, mib_state INT NOT NULL, rows_dropped INT NOT NULL, rows_received INT NOT NULL, KEY (hostid)) ENGINE=InnoDB' % p)
    exec_(cur, 'CREATE TABLE %shdr (itemid BIGINT UNSIGNED NOT NULL PRIMARY KEY, hostid BIGINT UNSIGNED NOT NULL, topology_type INT NOT NULL, clock INT NOT NULL, rows_hash VARCHAR(64) NOT NULL, '
                'generation BIGINT NOT NULL, rows_total INT NOT NULL, rows_valid INT NOT NULL, mib_state INT NOT NULL, rows_dropped INT NOT NULL, rows_received INT NOT NULL, KEY (hostid)) ENGINE=InnoDB' % p)
    exec_(cur, 'CREATE TABLE %sobs (id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY, itemid BIGINT UNSIGNED NOT NULL, generation BIGINT NOT NULL, rawkey VARCHAR(255) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL, '
                'fields TEXT NOT NULL, status TINYINT NOT NULL DEFAULT 0, UNIQUE KEY (itemid, rawkey), KEY (itemid, generation)) ENGINE=InnoDB' % p)
    exec_(cur, 'CREATE TABLE %sres (observation_id BIGINT UNSIGNED NOT NULL PRIMARY KEY, outcome VARCHAR(32) NOT NULL, local_port_id BIGINT UNSIGNED NULL, edge_id BIGINT UNSIGNED NULL, '
                'device_id BIGINT UNSIGNED NULL, link_precision VARCHAR(16) NULL, far_port_reason VARCHAR(32) NULL, precision_lower TINYINT NOT NULL DEFAULT 0, last_seen INT NOT NULL) ENGINE=InnoDB' % p)
    exec_(cur, 'CREATE TABLE %stobs LIKE zabbix.topo_observations' % p)


def load(cur, p, rules, kinds_rows, hostids, clock=1797000000):
    """rules: {rule: rows}; every rule gets an itemid, a hostid by its host."""
    snap, hdr, obs, tobs, res = [], [], [], [], []
    itemid = 1000
    obs_id = 0
    toid = 0
    for rule, rows in sorted(rules.items()):
        itemid += 1
        host, kind = rule.rsplit('/', 1)
        hostid = hostids.setdefault(host, 5000 + len(hostids))
        tt = {'device': 5, 'ports': 1, 'lldp': 2, 'cdp': 2}[kind]
        txt = json.dumps(rows, separators=(',', ':'))
        h = 'a' * 64
        n = len(rows)
        snap.append((itemid, hostid, tt, clock, h, txt, n, n, 0, 0, n))
        hdr.append((itemid, hostid, tt, clock, h, 1, n, n, 0, 0, n))
        seen = set()
        for r in rows:
            k = C.raw_key_ext(kind, r)[:255]
            if k in seen:
                continue
            seen.add(k)
            obs_id += 1
            obs.append((obs_id, itemid, 1, k, json.dumps(r, separators=(',', ':')), 0))
            if kind in ('lldp', 'cdp'):
                res.append((obs_id, 'applied', 7000 + obs_id, 9000 + obs_id, 8000 + obs_id, 'port', None, 0, clock))
                toid += 1
                tobs.append((toid, itemid, str(r.get('loc_port_num') or r.get('if_index')), 7000 + obs_id, k, json.dumps(r, separators=(',', ':')), 'applied', 9000 + obs_id, 8000 + obs_id, 'port', None, 0, clock))
    def many(sql, data, step=2000):
        for i in range(0, len(data), step):
            cur.executemany(sql, data[i:i + step])
    many('INSERT INTO %ssnap VALUES (%s)' % (p, ','.join(['%s'] * 11)), snap, 100)
    many('INSERT INTO %shdr VALUES (%s)' % (p, ','.join(['%s'] * 11)), hdr)
    many('INSERT INTO %sobs (id,itemid,generation,rawkey,fields,status) VALUES (%%s,%%s,%%s,%%s,%%s,%%s)' % p, obs)
    many('INSERT INTO %sres VALUES (%s)' % (p, ','.join(['%s'] * 9)), res)
    cols = [r[0] for r in (cur.execute('SHOW COLUMNS FROM %stobs' % p), cur.fetchall())[1]]
    cur.execute('SHOW COLUMNS FROM %stobs' % p)
    cols = [r[0] for r in cur.fetchall()]
    return len(snap), len(obs), len(res), len(tobs), cols, tobs


def fill_tobs(cur, p, cols, tobs):
    want = ['id', 'itemid', 'local_port_ref', 'local_port_id', 'remote_key', 'remote_attrs', 'outcome', 'edge_id', 'device_id', 'link_precision', 'far_port_reason', 'precision_lower', 'last_seen',
            'first_seen']
    missing = [c for c in cols if c not in want]
    use = [c for c in want if c in cols]
    idx = [min(want.index(c), 12) for c in use]       # first_seen = last_seen
    data = [tuple(t[i] for i in idx) for t in tobs]
    for i in range(0, len(data), 2000):
        cur.executemany('INSERT INTO %stobs (%s) VALUES (%s)' % (p, ','.join(use), ','.join(['%s'] * len(use))), data[i:i + 2000])
    return missing


def evict(cur):
    cur.execute("SELECT COUNT(*) FROM filler WHERE pad LIKE '%zzzz%'")
    cur.fetchall()


def read_today(conn, p, decode=True):
    cur = conn.cursor()
    cur.execute('SELECT itemid,hostid,topology_type,clock,rows_hash,rows_json FROM %ssnap' % p)
    out = {}
    for r in cur.fetchall():
        out[r[0]] = (r[:5], json.loads(r[5]) if decode else r[5])
    cur.close()
    return out


def read_join(conn, p, decode=True):
    cur = conn.cursor()
    cur.execute('SELECT h.itemid,h.hostid,h.topology_type,h.clock,h.rows_hash,o.rawkey,o.fields FROM %shdr h LEFT JOIN %sobs o ON o.itemid=h.itemid AND o.generation=h.generation AND o.status=0 ORDER BY h.itemid,o.id' % (p, p))
    out = {}
    for r in cur.fetchall():
        e = out.setdefault(r[0], [r[:5], []])
        if r[5] is not None:
            e[1].append(json.loads(r[6]) if decode else r[6])
    cur.close()
    return out


def read_tx(conn, p, decode=True):
    cur = conn.cursor()
    cur.execute('SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ')
    cur.execute('START TRANSACTION READ ONLY')
    cur.execute('SELECT itemid,hostid,topology_type,clock,rows_hash,generation FROM %shdr ORDER BY itemid' % p)
    out = {r[0]: [r[:5], []] for r in cur.fetchall()}
    cur.execute('SELECT o.itemid,o.rawkey,o.fields FROM %sobs o JOIN %shdr h ON h.itemid=o.itemid AND h.generation=o.generation WHERE o.status=0 ORDER BY o.itemid,o.id' % (p, p))
    for r in cur.fetchall():
        out[r[0]][1].append(json.loads(r[2]) if decode else r[2])
    cur.execute('COMMIT')
    cur.close()
    return out


def timeit(fn, *a):
    t = time.perf_counter()
    fn(*a)
    return time.perf_counter() - t


def measure(conn, evict_cur, p, label, out):
    for name, fn in (('today', read_today), ('H-join', read_join), ('H-tx', read_tx)):
        row = {}
        for decode in (True, False):
            cold, warm = [], []
            for _ in range(3):
                evict(evict_cur)
                time.sleep(1)
                cold.append(timeit(fn, conn, p, decode))
            fn(conn, p, decode)
            for _ in range(3):
                warm.append(timeit(fn, conn, p, decode))
            row['decode' if decode else 'fetch'] = (cold, warm)
        out.append((label, name, row))


def sizes(cur, p, label):
    cur.execute("SELECT table_name, table_rows, data_length, index_length FROM information_schema.tables WHERE table_schema=%s AND table_name LIKE %s ORDER BY table_name", (DB, p + '%'))
    return cur.fetchall()


def live_sizes():
    c = connect('zabbix')
    cur = c.cursor()
    cur.execute("SELECT table_name, table_rows, data_length, index_length FROM information_schema.tables WHERE table_schema='zabbix' AND table_name IN ('topo_lld_snapshot','topo_observations')")
    r = cur.fetchall()
    cur.execute('SELECT COUNT(*), COALESCE(SUM(LENGTH(rows_json)),0) FROM topo_lld_snapshot')
    s = cur.fetchall()
    cur.execute('SELECT COUNT(*) FROM topo_observations')
    o = cur.fetchall()
    cur.execute('SELECT itemid, rows_json, topology_type, hostid FROM topo_lld_snapshot')
    snaps = cur.fetchall()
    cur.execute('SELECT i.itemid, h.host, i.key_ FROM items i JOIN hosts h ON h.hostid=i.hostid WHERE i.itemid IN (SELECT itemid FROM topo_lld_snapshot)')
    names = {r[0]: (r[1], r[2]) for r in cur.fetchall()}
    c.close()
    return r, s, o, snaps, names


def main():
    keep = '--keep' in sys.argv
    root = connect()
    cur = root.cursor()
    cur.execute('DROP DATABASE IF EXISTS %s' % DB)
    cur.execute('CREATE DATABASE %s' % DB)
    try:
        conn = connect(DB)
        cur = conn.cursor()
        # the filler that evicts the buffer pool (128 MB here) before a cold read
        cur.execute('CREATE TABLE filler (id INT AUTO_INCREMENT PRIMARY KEY, pad VARCHAR(1000) NOT NULL) ENGINE=InnoDB')
        cur.execute("INSERT INTO filler (pad) SELECT REPEAT(MD5(seq), 30) FROM seq_1_to_300000")
        report = []
        results = []
        live, snap_live, obs_live, snaps, names = live_sizes()
        # R1 from the live snapshots (read only)
        r1 = {}
        for itemid, rows_json, tt, hostid in snaps:
            host, key = names.get(itemid, ('h%d' % hostid, 'k%d' % itemid))
            kind = {'topology.device': 'device', 'topology.ports': 'ports', 'topology.lldp': 'lldp', 'topology.cdp': 'cdp'}.get(key, key)
            r1['%s/%s' % (host, kind)] = json.loads(rows_json)
        datasets = [('r1', 'R1 (live snapshots)', r1)]
        if '--no-b1' not in sys.argv:
            steps, counts = C.bench_steps()
            datasets.append(('b1', 'B1-300 step 0 (generator)', steps[0]))
        for p, label, rules in datasets:
            pr = p + '_'
            make_tables(cur, pr)
            n_snap, n_obs, n_res, n_tobs, cols, tobs = load(cur, pr, rules, None, {})
            fill_tobs(cur, pr, cols, tobs)
            cur.execute('ANALYZE TABLE %ssnap, %shdr, %sobs, %sres, %stobs' % ((pr,) * 5))
            cur.fetchall()
            exec_(cur, 'SET GLOBAL innodb_stats_persistent=1') if False else None
            kinds = {}
            for rule, rows in rules.items():
                k = C.kind_of(rule)
                kinds[k] = kinds.get(k, 0) + len(rows)
            report.append((p, label, n_snap, n_obs, n_res, n_tobs, kinds, sizes(cur, pr, label)))
            measure(conn, cur, pr, label, results)
        out = {'sizes': [(p, label, ns, no, nr, nt, kinds, sz) for p, label, ns, no, nr, nt, kinds, sz in report], 'reads': results,
               'live': {'tables': live, 'snapshots': snap_live, 'topo_observations': obs_live}}
        json.dump(out, open(os.path.join(C.HERE, 'results', 'scratch.json'), 'w'), indent=1, default=str)
        print('written results/scratch.json')
    finally:
        if not keep:
            root.cursor().execute('DROP DATABASE IF EXISTS %s' % DB)
            print('dropped', DB)


if __name__ == '__main__':
    main()
