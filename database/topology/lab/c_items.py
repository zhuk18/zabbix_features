"""Freeze and restore the item states of the stand for the comparison scripts (server/012 part 0).

The scripts disable the non-trapper, non-prototype items that are enabled, so that the live stand does not refresh its snapshots between the PHP and the
C run. They must put back exactly the items they disabled, no more: items that were disabled on purpose stay disabled.
The ids are kept in a file, so that a script that died before its `finally` can still be put right by the next call of `restore_items` (or by running
this file: `python3 c_items.py restore`).
"""
import json
import os

STATE = os.path.join(os.environ.get('TMPDIR', '/tmp'), 'topology-c-items-disabled.json')


def freeze_items(conn):
    """Disable the enabled non-trapper items of non-prototypes; remember which ones. Returns the number disabled now."""
    cur = conn.cursor()
    cur.execute('SELECT itemid FROM items WHERE type<>2 AND flags<>2 AND status=0')
    ids = [r[0] for r in cur.fetchall()]
    held = set(json.load(open(STATE))) if os.path.exists(STATE) else set()  # a script that died before its restore: its ids stay on the list
    json.dump(sorted(held | set(ids)), open(STATE, 'w'))
    for i in range(0, len(ids), 1000):
        chunk = ids[i:i + 1000]
        cur.execute('UPDATE items SET status=1 WHERE status=0 AND itemid IN (%s)' % ','.join(['%s'] * len(chunk)), chunk)
    conn.commit()
    return len(ids)


def restore_items(conn):
    """Enable exactly the items the scripts disabled (those that still exist; bench items are removed with their hosts). Returns the number enabled."""
    if not os.path.exists(STATE):
        return 0
    ids = json.load(open(STATE))
    cur = conn.cursor()
    n = 0
    for i in range(0, len(ids), 1000):
        chunk = ids[i:i + 1000]
        cur.execute('UPDATE items SET status=0 WHERE status=1 AND itemid IN (%s)' % ','.join(['%s'] * len(chunk)), chunk)
        n += cur.rowcount
    conn.commit()
    os.remove(STATE)
    return n


if __name__ == '__main__':
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from labsim import db, model
    if sys.argv[1:] != ['restore']:
        raise SystemExit(__doc__)
    print('restored', restore_items(db.connect(model.load_lab(None).settings)))
