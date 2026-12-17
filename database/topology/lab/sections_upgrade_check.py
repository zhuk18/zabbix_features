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


def upgrade():
    work = tempfile.mkdtemp(prefix='t223.')
    conf, log = os.path.join(work, 'server.conf'), os.path.join(work, 'server.log')
    with open(conf, 'w') as f:
        f.write('\n'.join(['DBName=' + COPY, 'DBUser=zabbix', 'ListenPort=10098', 'LogFile=' + log, 'PidFile=' + os.path.join(work, 'server.pid'), 'SocketDir=' + work,
                'StartPollers=0', 'StartPollersUnreachable=0', 'StartHTTPPollers=0', 'StartDiscoverers=0', 'StartPingers=0', 'StartAgentPollers=0', 'StartSNMPPollers=0',
                'StartHTTPAgentPollers=0', 'StartTopologyManagers=0', '']))
    server = subprocess.Popen([SERVER, '-c', conf, '-f'], stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    text = ''
    try:
        end = time.time() + 120
        while time.time() < end and server.poll() is None:
            text = open(log, errors='replace').read() if os.path.exists(log) else ''
            if 'database upgrade fully completed' in text or 'database upgrade failed' in text:
                break
            time.sleep(1)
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
