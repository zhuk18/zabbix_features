#!/usr/bin/env python3
"""Task 223 part 1 (D121; LLD spec 2.34 §2.2; model 2.177 §5.4): the upgrade to topology prototypes with sections, on a copy of the lab database.

The check:
  1. copies the database `zabbix` (before the upgrade, so it must still have topology_prototype.kind) to the scratch database `topo_t_223`, without history, trends and the audit log;
     a few observation rows of the copy are disabled and a few prototypes get a field mapping, so that "disabled stays" and the move of the fields are checked;
  2. starts the server of this tree on the copy with no pollers, discoverers or topology manager, waits for the upgrade and stops it;
  3. compares: every prototype has one section, of its old kind, with its source, templates and field mapping; every observation row is the same, with `section` = the old `kind`;
     rows are unique on (itemid, section, raw_key); the header has no topology_type, mib_state and rows_dropped; topo_lld_source is there and empty.
`--keep` leaves the copy. The source database is read only. Needs mysql and mysqldump as the zabbix user. Exit code 1 when a check fails."""
import json, os, shutil, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
SERVER = os.path.join(REPO, 'src', 'zabbix_server', 'zabbix_server')
SOURCE, COPY = 'zabbix', 'topo_t_223'
failed = 0


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)[:600]))
    failed += 0 if condition else 1


def sql(db, statement):
    out = subprocess.run(['mysql', '-N', '--raw', '-uzabbix', db, '-e', statement], capture_output=True, text=True, check=True).stdout
    return [line.split('\t') for line in out.rstrip('\n').split('\n')] if out.strip('\n') else []


def copy_database():
    subprocess.run(['mysql', '-uzabbix', '-e', 'drop database if exists %s; create database %s character set utf8mb4 collate utf8mb4_bin' % (COPY, COPY)], check=True)
    big = [r[0] for r in sql(SOURCE, "select table_name from information_schema.tables where table_schema='%s' and (table_name like 'history%%' or table_name like 'trends%%'"
            " or table_name='auditlog')" % SOURCE)]
    base = ['mysqldump', '-uzabbix', '--single-transaction', '--routines', '--triggers']
    for args in ([*base, *['--ignore-table=%s.%s' % (SOURCE, t) for t in big], SOURCE], [*base, '--no-data', SOURCE, *big]):
        dump = subprocess.Popen(args, stdout=subprocess.PIPE)
        subprocess.run(['mysql', '-uzabbix', COPY], stdin=dump.stdout, check=True)
        if dump.wait() != 0:
            raise SystemExit('mysqldump failed')


def request_run():
    """One user request of a run, written into the run row as the API writes it; waits until the manager of the second server has done it."""
    before = sql(COPY, 'select started_at from topo_run where id=1')[0][0]
    sql(COPY, "update topo_run set requested_at=unix_timestamp(),requested_by='Admin',requested_reason='user' where id=1")
    end = time.time() + 600
    while time.time() < end:
        status, started, reason = sql(COPY, 'select status,started_at,started_reason from topo_run where id=1')[0]
        if status in ('done', 'error') and started != before and reason == 'user':
            check(status == 'done', 'the run of the upgraded copy ended with status done', status)
            return
        time.sleep(2)
    check(False, 'the run of the upgraded copy finished in 600 s')


def fingerprint():
    import mysql.connector
    import expected_check
    import topo_equal
    conn = mysql.connector.connect(user='zabbix', database=COPY, autocommit=True, unix_socket=sql(COPY, 'select @@socket')[0][0])
    try:
        return expected_check.mask(topo_equal.fingerprint(conn))
    finally:
        conn.close()


def merge_rules():
    """The rules of each host of the copy become one rule with sections (the shape of the new template): the rows, the observations and the sections move to the lowest rule that has
    neighbor rows, the other rules lose their header and their prototype. Returns the number of hosts and of rules merged away."""
    hosts = {}
    for hostid, itemid in sql(COPY, 'select s.hostid,s.itemid from topo_lld_snapshot s join topology_prototype tp on tp.itemid=s.itemid and tp.discover=0 order by s.hostid,s.itemid'):
        hosts.setdefault(hostid, []).append(itemid)
    merged = gone = 0
    for hostid, items in hosts.items():
        if len(items) < 2:
            continue
        neighbor = sql(COPY, 'select min(tp.itemid) from topology_prototype tp join topology_prototype_section s on s.topology_prototypeid=tp.topology_prototypeid'
                ' where s.section=2 and tp.discover=0 and tp.itemid in (%s)' % ','.join(items))[0][0]
        target = neighbor if neighbor != 'NULL' else items[0]
        proto = sql(COPY, 'select topology_prototypeid from topology_prototype where itemid=%s and discover=0' % target)[0][0]
        for itemid in items:
            if itemid == target:
                continue
            sql(COPY, 'update ignore topology_prototype_section s join topology_prototype tp on tp.topology_prototypeid=s.topology_prototypeid'
                    ' set s.topology_prototypeid=%s where tp.itemid=%s' % (proto, itemid))
            sql(COPY, 'update topo_lld_row set itemid=%s,topology_prototypeid=%s where itemid=%s' % (target, proto, itemid))
            sql(COPY, 'update topo_observations set itemid=%s where itemid=%s' % (target, itemid))
            sql(COPY, 'delete from topo_lld_snapshot where itemid=%s' % itemid)
            sql(COPY, 'delete from topology_prototype where itemid=%s' % itemid)
            gone += 1
        merged += 1
    return merged, gone


def graph():
    """--graph: the copy as it is (no rows disabled, no mappings added), upgraded; the stored graph before and after one run of the new server is the same."""
    import expected_check
    copy_database()
    sql(COPY, 'delete from ha_node')
    upgrade()
    before = fingerprint()
    if '--merge' in sys.argv:
        print('merged: the rules of %d hosts into one each, %d rules gone' % merge_rules())
    upgrade(managers=1)
    differences = expected_check.differences(before, fingerprint())
    print('graph: %s' % ', '.join('%s %d' % (k, len(v)) for k, v in before.items() if isinstance(v, (list, dict))))
    print(sql(COPY, 'select started_at,finished_at,started_reason,status from topo_run where id=1'))
    check(not differences, 'the graph after one run equals the graph before the upgrade', '\n'.join(differences[:40]))
    if '--keep' not in sys.argv:
        subprocess.run(['mysql', '-uzabbix', '-e', 'drop database ' + COPY], check=True)
    print('All checks passed' if not failed else '%d check(s) FAILED' % failed)
    return 1 if failed else 0


def upgrade(managers=0):
    work = tempfile.mkdtemp(prefix='t223.')
    conf, log = os.path.join(work, 'server.conf'), os.path.join(work, 'server.log')
    with open(conf, 'w') as f:
        f.write('\n'.join(['DBName=' + COPY, 'DBUser=zabbix', 'ListenPort=10098', 'LogFile=' + log, 'PidFile=' + os.path.join(work, 'server.pid'), 'SocketDir=' + work,
                'StartPollers=0', 'StartPollersUnreachable=0', 'StartHTTPPollers=0', 'StartDiscoverers=0', 'StartPingers=0', 'StartAgentPollers=0', 'StartSNMPPollers=0',
                'StartHTTPAgentPollers=0', 'StartTopologyManagers=%d' % managers, '']))
    server = subprocess.Popen([SERVER, '-c', conf, '-f'], stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    text = ''
    try:
        end = time.time() + 120
        while time.time() < end and server.poll() is None:
            text = open(log, errors='replace').read() if os.path.exists(log) else ''
            if 'database upgrade failed' in text or ('server #0 started' in text if managers else 'database upgrade fully completed' in text):
                break
            time.sleep(1)
        if managers:
            check('server #0 started' in text and server.poll() is None, 'the second server started', text[-1500:])
            request_run()
    finally:
        if server.poll() is None:
            server.terminate()
            server.wait(60)
    text = open(log, errors='replace').read()
    shutil.rmtree(work)
    return text


def main():
    if not sql(SOURCE, "show columns from topology_prototype like 'kind'"):
        raise SystemExit('the database %s is upgraded already: the check needs one before the upgrade' % SOURCE)
    if '--graph' in sys.argv:
        return graph()
    copy_database()
    sql(COPY, 'delete from ha_node')
    sql(COPY, 'update topo_lld_row set disabled=1 where mod(topo_lld_rowid,50)=0')
    # the lab keeps the default mappings (no rows): give some prototypes a mapping of their own, so that the move of the fields is checked
    sql(COPY, 'set @n := (select ifnull(max(topology_prototype_fieldid),0) from topology_prototype_field);'
            " insert into topology_prototype_field (topology_prototype_fieldid,topology_prototypeid,name,value)"
            " select @n := @n + 1,p.topology_prototypeid,x.name,x.value from topology_prototype p join"
            " (select 'ifindex' name,'{#OWN.INDEX}' value union select 'ifname','{#OWN.NAME}') x where mod(p.topology_prototypeid,3)=0")
    rows_query = ('select topo_lld_rowid,itemid,ifnull(topology_prototypeid,0),raw_key,%s,name,row_json,if_index,status,first_seen,last_seen,ts_delete,disabled'
            ' from topo_lld_row order by topo_lld_rowid')
    rows = sql(COPY, rows_query % 'kind')
    protos = sql(COPY, 'select topology_prototypeid,kind,source,source_macro,name_template,key_template from topology_prototype order by 1')
    fields = sql(COPY, 'select topology_prototype_fieldid,topology_prototypeid,name,value from topology_prototype_field order by 1')
    disabled = sum(1 for r in rows if r[-1] != '0')
    print('before: %d prototypes, %d fields, %d rows, %d of them disabled' % (len(protos), len(fields), len(rows), disabled))

    text = upgrade()
    check('database upgrade fully completed' in text, 'the upgrade completed', text[-1500:])
    after_rows = sql(COPY, rows_query % 'section')
    sections = sql(COPY, 'select topology_prototypeid,section,source,source_macro,name_template,key_template from topology_prototype_section order by 1')
    after_fields = sql(COPY, 'select f.topology_prototype_fieldid,s.topology_prototypeid,f.name,f.value from topology_prototype_field f'
            ' join topology_prototype_section s on s.topology_prototype_sectionid=f.topology_prototype_sectionid order by 1')
    print('after: %d sections, %d fields, %d rows, %d of them disabled' % (len(sections), len(after_fields), len(after_rows), sum(1 for r in after_rows if r[-1] != '0')))
    check(sections == protos, 'one section per prototype, of its kind, with its source and templates', [len(protos), len(sections)])
    check(fields and after_fields == fields, 'the field mapping is that of the section', [len(fields), len(after_fields)])
    check(rows and disabled and after_rows == rows, 'the rows and their disabled are unchanged (kind is section)', [r for r in rows if r not in after_rows][:3])
    columns = {t: [r[0] for r in sql(COPY, 'show columns from ' + t)] for t in ('topology_prototype', 'topo_lld_snapshot', 'topo_lld_row')}
    check(not {'kind', 'source', 'source_macro', 'name_template', 'key_template'} & set(columns['topology_prototype']), 'the prototype has no kind, source and templates', columns)
    check(not {'topology_type', 'mib_state', 'rows_dropped'} & set(columns['topo_lld_snapshot']), 'the header has no topology_type, mib_state and rows_dropped', columns)
    index = [r[4] for r in sql(COPY, "show index from topo_lld_row where Key_name='topo_lld_row_1'")]
    check(index == ['itemid', 'section', 'raw_key'], 'rows are unique on (itemid, section, raw_key)', index)
    check(sql(COPY, 'select count(*) from topo_lld_source') == [['0']], 'no topo_lld_source rows are written by the upgrade')
    fks = sorted(r[0] for r in sql(COPY, "select constraint_name from information_schema.referential_constraints where constraint_schema='%s' and table_name in"
            " ('topology_prototype_section','topology_prototype_field','topo_lld_source','topo_lld_row')" % COPY))
    check(fks == ['c_topo_lld_row_1', 'c_topo_lld_row_2', 'c_topo_lld_source_1', 'c_topology_prototype_field_1', 'c_topology_prototype_section_1'], 'the foreign keys', fks)
    if '--keep' not in sys.argv:
        subprocess.run(['mysql', '-uzabbix', '-e', 'drop database ' + COPY], check=True)
    print('All checks passed' if not failed else '%d check(s) FAILED' % failed)
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
