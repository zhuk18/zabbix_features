#!/usr/bin/env python3
"""server/065: watch the storing of LLD rows and save the state of the server and of MySQL when it stands still.

    lld_stall_watch.py --server-conf <zabbix_server.conf> --out <dir> [--quiet 20]

It runs until it is killed. Every 2 s it reads how many topology snapshots are stored (the database of LAB_DATABASE) and asks the server for `diaginfo=lld`. When nothing was stored for
--quiet seconds while rules are queued (or the LLD manager does not answer), it saves the state into <dir>/stall-<time>-1, and again 20 s later into ...-2.

It needs: gdb and kernel.yama.ptrace_scope=0 (the stacks), PROCESS and SELECT on performance_schema for the database user (the locks). What it can not read, it writes into the file as an error.
"""
import argparse
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from labsim import db, model      # noqa: E402

WANTED = re.compile(r'lld manager|lld worker|history syncer|configuration syncer|topology (processor|manager)|preprocessing manager')
QUEUE = re.compile(r'^\s*\d+:(\d{8}:\d{6}\.\d+) rules:(\d+) values:(\d+)', re.M)


def sh(args, timeout=60):
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout, errors='replace')
        return r.stdout + r.stderr
    except Exception as e:
        return 'error: %s\n' % e


def read_conf(path):
    return dict(line.strip().split('=', 1) for line in open(path) if '=' in line and not line.startswith('#'))


class Watch:
    def __init__(self, conf, out, binary, progress):
        self.conf_path, self.out, self.binary, self.progress = conf, out, binary, progress
        self.conf = read_conf(conf)
        self.settings = model.load_lab().settings
        self.log_at = os.path.getsize(self.conf['LogFile']) if os.path.exists(self.conf['LogFile']) else 0

    def control(self, option):
        return sh([self.binary, '-c', self.conf_path, '-R', option])

    def queue(self):
        """(rules, values) of a fresh `diaginfo=lld`; None when the manager did not answer."""
        self.control('diaginfo=lld')
        time.sleep(0.5)
        with open(self.conf['LogFile'], errors='replace') as f:
            f.seek(self.log_at)
            text = f.read()
            self.log_at = f.tell()
        found = QUEUE.findall(text)
        return (int(found[-1][1]), int(found[-1][2])) if found else None

    def stored(self, conn):
        cur = conn.cursor()
        cur.execute(self.progress)
        return tuple(int(x) for x in cur.fetchone())

    def processes(self):
        main = open(self.conf['PidFile']).read().strip()
        out = []
        for line in sh(['ps', '--ppid', main, '-o', 'pid=,cmd=']).splitlines():
            pid, cmd = line.split(None, 1)
            if WANTED.search(cmd):
                out.append((int(pid), cmd))
        return out

    def threads(self, pids):
        """State, processor time in 1 s and kernel wait place of every thread."""
        def read():
            got = {}
            for pid in pids:
                for tid in os.listdir('/proc/%d/task' % pid):
                    f = open('/proc/%d/task/%s/stat' % (pid, tid)).read().rsplit(')', 1)[1].split()
                    got[(pid, int(tid))] = (f[0], int(f[11]) + int(f[12]))
            return got
        a = read()
        time.sleep(1)
        b = read()
        lines = []
        for key, (state, ticks) in sorted(b.items()):
            try:
                wchan = open('/proc/%d/task/%d/wchan' % key).read()
            except OSError as e:
                wchan = str(e)
            lines.append('pid %d tid %d state %s cpu_ticks_in_1s %d wchan %s' % (key[0], key[1], state, ticks - a.get(key, (state, ticks))[1], wchan))
        return '\n'.join(lines) + '\n'

    def sql(self, conn, query):
        try:
            cur = conn.cursor()
            cur.execute(query)
            names = [d[0] for d in cur.description]
            return ''.join('--- row\n' + ''.join('%s: %s\n' % (n, v.decode(errors='replace') if isinstance(v, (bytes, bytearray)) else v) for n, v in zip(names, row))
                           for row in cur.fetchall()) or '(no rows)\n'
        except Exception as e:
            return 'error: %s\n' % e

    def capture(self, name, why):
        d = os.path.join(self.out, name)
        os.makedirs(d, exist_ok=True)

        def put(file, text):
            with open(os.path.join(d, file), 'w') as f:
                f.write(text)

        conn = db.connect(self.settings)
        put('why.txt', '%s\n%s\n' % (time.strftime('%F %T'), why))
        # MySQL first: a transaction that ends while gdb runs is gone
        put('processlist.txt', self.sql(conn, 'SHOW FULL PROCESSLIST'))
        put('innodb_trx.txt', self.sql(conn, 'SELECT * FROM information_schema.innodb_trx'))
        put('data_locks.txt', self.sql(conn, 'SELECT ENGINE_TRANSACTION_ID, THREAD_ID, OBJECT_SCHEMA, OBJECT_NAME, INDEX_NAME, LOCK_TYPE, LOCK_MODE, LOCK_STATUS, LOCK_DATA FROM performance_schema.data_locks LIMIT 2000'))
        put('data_lock_waits.txt', self.sql(conn, 'SELECT * FROM performance_schema.data_lock_waits'))
        put('metadata_locks.txt', self.sql(conn, "SELECT * FROM performance_schema.metadata_locks WHERE OBJECT_SCHEMA <> 'performance_schema'"))
        put('innodb_status.txt', self.sql(conn, 'SHOW ENGINE INNODB STATUS'))
        put('history_list.txt', self.sql(conn, "SELECT NAME, COUNT FROM information_schema.innodb_metrics WHERE NAME = 'trx_rseg_history_len'"))
        put('statements.txt', self.sql(conn, 'SELECT t.PROCESSLIST_ID, t.PROCESSLIST_TIME, t.PROCESSLIST_STATE, s.TIMER_WAIT / 1e12 AS seconds, s.ROWS_EXAMINED, s.SQL_TEXT '
                                           'FROM performance_schema.threads t JOIN performance_schema.events_statements_current s ON s.THREAD_ID = t.THREAD_ID '
                                           "WHERE t.PROCESSLIST_USER = 'zabbix' AND t.PROCESSLIST_ID <> CONNECTION_ID()"))
        explains = ''
        cur = conn.cursor()
        cur.execute("SELECT ID FROM information_schema.processlist WHERE COMMAND = 'Query' AND ID <> CONNECTION_ID()")
        for (i,) in cur.fetchall():
            explains += '=== connection %d\n%s' % (i, self.sql(conn, 'EXPLAIN FOR CONNECTION %d' % i))
        put('explain.txt', explains or '(no statement was running)\n')
        procs = self.processes()
        put('threads.txt', ''.join('%d %s\n' % p for p in procs) + self.threads([p for p, _ in procs]))
        stacks = ''
        for pid, cmd in procs:
            stacks += '=== %d %s\n%s\n' % (pid, cmd, sh(['gdb', '-p', str(pid), '-batch', '-nx', '-ex', 'set pagination off', '-ex', 'thread apply all bt']))
        put('stacks.txt', stacks)
        at = os.path.getsize(self.conf['LogFile'])
        for option in ('diaginfo=lld', 'diaginfo=historycache', 'diaginfo=locks', 'diaginfo=preprocessing'):
            self.control(option)
        time.sleep(1)
        with open(self.conf['LogFile'], errors='replace') as f:
            f.seek(at)
            put('diaginfo.txt', f.read())
        put('iostat.txt', sh(['iostat', '-dx', '1', '3']))
        put('processlist_after.txt', self.sql(conn, 'SHOW FULL PROCESSLIST'))
        conn.close()

    def run(self, quiet):
        conn = db.connect(self.settings)
        last, since, saved = None, time.time(), False
        while True:
            now_stored = self.stored(conn)
            q = self.queue()
            if now_stored != last:
                last, since, saved = now_stored, time.time(), False
            busy = q is None or q[1] > 0
            if not busy:
                since = time.time()
            still = time.time() - since
            if still >= quiet and not saved:
                name = 'stall-%s' % time.strftime('%H%M%S')
                why = 'nothing stored for %d s; stored %s; lld queue (rules, values) %s' % (still, now_stored, q)
                print(why, '->', name, flush=True)
                self.capture(name + '-1', why)
                time.sleep(20)
                self.capture(name + '-2', 'again 20 s later; stored %s; queue %s' % (self.stored(conn), self.queue()))
                saved = True
            time.sleep(1.5)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--server-conf', required=True)
    p.add_argument('--out', required=True)
    p.add_argument('--binary', default=None, help='zabbix_server for the runtime control (default: src/zabbix_server/zabbix_server of this tree)')
    p.add_argument('--quiet', type=int, default=20)
    p.add_argument('--progress-sql', default='SELECT COUNT(*), COALESCE(SUM(clock), 0) FROM topo_lld_snapshot', help='a query whose result changes while values are stored')
    a = p.parse_args()
    here = os.path.dirname(os.path.abspath(__file__))
    Watch(os.path.abspath(a.server_conf), os.path.abspath(a.out), a.binary or os.path.join(here, '../../../src/zabbix_server/zabbix_server'), a.progress_sql).run(a.quiet)
