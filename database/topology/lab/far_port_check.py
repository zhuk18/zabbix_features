#!/usr/bin/env python3
"""Task 264 part H item 2: a link keeps its id when its far Port becomes known or unknown in a run of the server, and a far Port moves from one link to another in one run.

The check changes stored neighbor rows (topo_lld_row) and requests runs, so it is for a copy of the database only: the office stand was just run and its devices are down (no poll may
write the rows back), the server runs. The snapshots must be current: the rows of an old one are gone rows, which make no port (model 8.4). The rows are restored at the end. Environment: that of labsim (ZBX_TOKEN)."""

import json
import sys

from labsim import db, model, runner

CHASSIS = ('ZBX-5CG55240H4', 'ZBX-BV1DKC4')      # two far devices of one switch, each named by one row only

failed = []


def check(ok, text, got=None):
    print('%s %s%s' % ('PASS' if ok else 'FAIL', text, '' if ok else ' -> %s' % (got,)))
    if not ok:
        failed.append(text)


def query(conn, sql, args=()):
    conn.commit()
    with conn.cursor() as cur:
        cur.execute(sql, args)
        return cur.fetchall()


def main():
    settings = model.load_lab(None).settings
    conn = db.connect(settings)
    rows = {}
    for rowid, text in query(conn, 'SELECT topo_lld_rowid,row_json FROM topo_lld_row WHERE section=2'):
        if json.loads(text).get('rem_chassis') in CHASSIS:
            rows[json.loads(text)['rem_chassis']] = (rowid, json.loads(text))
    (ra, a), (rb, b) = rows[CHASSIS[0]], rows[CHASSIS[1]]

    def write(rowid, row):
        query(conn, 'UPDATE topo_lld_row SET row_json=%s WHERE topo_lld_rowid=%s', (json.dumps(row, separators=(',', ':')), rowid))
        conn.commit()

    def link(rowid):
        # (id, near port, far Device, name of the far port): a far port that nothing names is deleted and made again with another id (model 8.7)
        got = query(conn, 'SELECT l.topo_linkid,l.src_portid,l.dst_deviceid,p.attrs FROM topo_link_state s JOIN topo_link l ON l.topo_linkid=s.linkid'
                    ' LEFT JOIN topo_nodes p ON p.id=l.dst_portid WHERE s.row_id=%s', (rowid,))
        if not got:
            return None
        return got[0][:3] + (json.loads(got[0][3]).get('name') if got[0][3] else None,)

    def run(title):
        summary = runner.run_ingest(settings, keep_stopped=True)['summary']
        print('== %s: created %s, removed %s' % (title, summary.get('links_created'), summary.get('links_removed')))
        return summary

    def counters(summary, created, removed):
        check((summary.get('links_created', 0), summary.get('links_removed', 0)) == (created, removed), 'links_created %d, links_removed %d' % (created, removed),
              (summary.get('links_created'), summary.get('links_removed')))

    # no far port: the row advertises none. (A name that no port has is another far port of a Device that is not a reporter.)
    unknown = lambda row: {k: v for k, v in dict(row, rem_port='').items() if k != 'rem_port_desc'}
    try:
        with runner.automatic_runs_stopped(conn, lambda *x: None):
            run('the rows as they are')
            a0, b0 = link(ra), link(rb)
            check(a0 is not None and a0[3] is not None and b0 is not None and b0[3] is not None, 'two links with a known far Port', (a0, b0))

            write(ra, unknown(a))
            s = run('the far Port of A is not known')
            a1 = link(ra)
            check(a1 == (a0[0], a0[1], a0[2], None), 'A: the same id and ends, no far Port', (a0, a1))
            counters(s, 0, 0)

            write(ra, a)
            s = run('the far Port of A is known again')
            check(link(ra) == a0, 'A: the same id, the far Port as before', (a0, link(ra)))
            counters(s, 0, 0)

            write(rb, unknown(dict(b, rem_chassis=a['rem_chassis'])))
            s = run('B names the Device of A, no far Port')
            b1 = link(rb)
            check(b1 is not None and b1[2] == a0[2] and b1[3] is None and link(ra) == a0, 'A known and B unknown, both to the Device of A', (link(ra), b1))

            write(ra, unknown(a))
            write(rb, dict(b, rem_chassis=a['rem_chassis'], rem_port=a['rem_port'], rem_port_type=a['rem_port_type']))
            s = run('the far Port moves from A to B in one run')
            check(link(ra) == (a0[0], a0[1], a0[2], None), 'A: the same id, no far Port', link(ra))
            check(link(rb) == (b1[0], b1[1], a0[2], a0[3]), 'B: the same id, the far Port that A had', link(rb))
            counters(s, 0, 0)

            write(rb, unknown(dict(b, rem_chassis=a['rem_chassis'])))
            s = run('two links to one Device, both without a far Port')
            x, y = link(ra), link(rb)
            check(x is not None and y is not None and (x[0], y[0]) == (a0[0], b1[0]) and x[2] == y[2] == a0[2] and x[3] is None and y[3] is None,
                  'both keep their ids', (x, y))
            counters(s, 0, 0)
            s = run('the same rows again')
            check((link(ra), link(rb)) == (x, y), 'nothing changes', (link(ra), link(rb)))
            counters(s, 0, 0)
    finally:
        write(ra, a)
        write(rb, b)
        conn.close()
    print('%d failed' % len(failed))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
