"""Ids for rows that a lab fixture or a check writes by SQL (D165 item 4).

topo_nodes, topo_link and topo_decision take their ids from the table "ids", as the server and the frontend do: a row inserted with another id could
later collide with one of theirs.
"""

import re

RESERVED = ('topo_nodes', 'topo_link', 'topo_decision')
_KEYS = {'topo_nodes': 'id', 'topo_link': 'topo_linkid', 'topo_decision': 'decisionid'}


def key_column(table):
    return _KEYS[table]


def statements(table, count=1):
    """The statements that reserve `count` ids of `table`, to run in one session; the last one returns the first of them."""
    if table not in RESERVED:
        raise ValueError('no id rule for the table %r' % table)
    column = key_column(table)
    return [
        "INSERT IGNORE INTO ids (table_name, field_name, nextid) SELECT '%s', '%s', COALESCE(MAX(%s), 0) FROM %s" % (table, column, column, table),
        "UPDATE ids SET nextid = LAST_INSERT_ID(nextid + %d) WHERE table_name = '%s' AND field_name = '%s'" % (count, table, column),
        'SELECT LAST_INSERT_ID() - %d + 1' % count,
    ]


def reserve(sql, table, count=1):
    """The first of `count` new ids; `sql(statement)` executes on one connection and returns the rows of a SELECT."""
    for statement in statements(table, count):
        rows = sql(statement)
    return int(rows[0][0])


def reserve_cli(db, table, count=1):
    """The same for a `db(statements)` that runs the mysql client once and returns its output."""
    return int(db('; '.join(statements(table, count))).split('\n')[-1])


_INSERT = re.compile(r'^\s*insert\s+into\s+(topo_nodes|topo_link|topo_decision)\s*\(', re.IGNORECASE)


def manual_link(src, dst, created_by=None, at=0):
    """The insert of a manual link between two Ports (the far Device is read from the far Port)."""
    return ("insert into topo_link (src_portid, dst_portid, dst_deviceid, discovered_via, last_seen, created_at, updated_at, created_by) select %s, id, device_id, 'manual', %d, %d, %d, %s "
            "from topo_nodes where id = %s" % (src, at, at, at, 'NULL' if created_by is None else created_by, dst))


def with_id(statement):
    """For the mysql client: a one-row INSERT into a topology table without an id column gets a reserved one. It stays in LAST_INSERT_ID() of the
    session, as with an AUTO_INCREMENT column. Any other statement is returned as it is."""
    found = _INSERT.match(statement)
    if found is None:
        return statement
    table = found.group(1).lower()
    column = key_column(table)
    head, rest = statement[:found.end()], statement[found.end():]
    columns, source = rest.split(')', 1)
    if column in [name.strip() for name in columns.split(',')]:
        return statement
    source, rows = re.subn(r'^(\s*values\s*\()|^(\s*select\s+)', lambda m: m.group(0) + 'LAST_INSERT_ID(), ', source, count=1, flags=re.IGNORECASE)
    if rows != 1 or re.search(r'\)\s*,\s*\(', source):
        raise ValueError('with_id handles one row: %s' % statement)
    reserve_sql = statements(table)[:-1]
    return '; '.join(reserve_sql + ['%s%s, %s)%s' % (head, column, columns, source)])


def lldp_link(linkid, src, dst, at):
    """The SQL of a link that LLDP made between two Ports (model §3.3): for the fixtures of the page checks."""
    return ("INSERT INTO topo_link (topo_linkid, src_portid, dst_deviceid, dst_portid, discovered_via, last_seen, created_at, updated_at) "
            "SELECT %d, %d, device_id, id, 'lldp', %d, %d, %d FROM topo_nodes WHERE id = %d" % (int(linkid), int(src), at, at, at, int(dst)))
