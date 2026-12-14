#!/usr/bin/env python3
"""Task 212 part 1: row churn per rule and step, and the writes of H against today (offline, from the lab reports and the bench generator).

A value = the rows of one rule at one step (step 0 is a first value: everything is added). Today (topo_lld_snapshot): same rows hash -> one UPDATE of the header (clock, counters, no rows);
other rows -> one UPDATE/INSERT of the row with the whole JSON text (bytes = the JSON of all rows).
H, two readings of the note's "generation":
  H-status   a row is current or lost; the unchanged rows are not written (added: INSERT, changed: UPDATE, removed: UPDATE to lost, or DELETE at lifetime 0) + the header (1 UPDATE).
  H-gen      a generation number in every row (the note, section 2: "LLD writes the rows of a new value and then moves the header to the new generation"): every row of a changed value is written
             (INSERT for the added, UPDATE of the generation for the others), the removed ones are deleted or marked lost + the header.
The same data (same hash) writes only the header in both.
Statements are counted batched: one header statement + at most one INSERT, one UPDATE and one DELETE statement per value (LLD writes by batches). Bytes = the JSON of the row written (+ the key).
  churn.py > results/churn.txt          churn.py --collisions > results/collisions.txt
"""
import hashlib
import json
import sys
from collections import Counter, defaultdict

import common as C


def rows_hash(rows):
    return hashlib.sha256(json.dumps(sorted(json.dumps(r, sort_keys=True) for r in rows)).encode()).hexdigest()


def keyed(kind, rows, keyfn):
    """-> (key -> row, number of duplicates: rows whose key is already taken, the first wins)"""
    out, dup = {}, 0
    for r in rows:
        k = keyfn(kind, r)
        if k in out:
            dup += 1
            continue
        out[k] = r
    return out, dup


def transition(kind, prev, cur, keyfn):
    """prev: rows or None (no value yet)."""
    new, dups = keyed(kind, cur, keyfn)
    old = keyed(kind, prev, keyfn)[0] if prev is not None else {}
    same = prev is not None and C_hash(prev) == C_hash(cur)
    added = [k for k in new if k not in old]
    removed = [k for k in old if k not in new]
    changed = [k for k in new if k in old and json.dumps(new[k], sort_keys=True) != json.dumps(old[k], sort_keys=True)]
    unchanged = [k for k in new if k in old and k not in changed]
    today_bytes = 0 if same else len(json.dumps(cur, separators=(',', ':')))
    res = {'rows': len(cur), 'dups': dups, 'same': same, 'added': len(added), 'removed': len(removed), 'changed': len(changed), 'unchanged': len(unchanged),
           'today_stmts': 1, 'today_bytes': today_bytes}
    kb = lambda ks: sum(C.row_bytes(new[k]) + len(k) for k in ks)
    if same:
        res.update(hs_stmts=1, hs_rows=0, hs_bytes=0, hg_stmts=1, hg_rows=0, hg_bytes=0)
    else:
        w = added + changed
        res['hs_rows'] = len(w) + len(removed)
        res['hs_stmts'] = 1 + (1 if added else 0) + (1 if changed else 0) + (1 if removed else 0)
        res['hs_bytes'] = kb(w)
        allw = list(new)
        res['hg_rows'] = len(allw) + len(removed)
        res['hg_stmts'] = 1 + (1 if added else 0) + (1 if len(allw) - len(added) else 0) + (1 if removed else 0)
        res['hg_bytes'] = kb(allw)
    return res


_hash_cache = {}


def C_hash(rows):
    k = id(rows)
    if k not in _hash_cache:
        _hash_cache[k] = rows_hash(rows)
    return _hash_cache[k]


def run(name, steps, keyfn=C.raw_key):
    tot = Counter()
    per_rule = defaultdict(Counter)
    for si, st in enumerate(steps):
        for rule, rows in st.items():
            kind = C.kind_of(rule)
            prev = steps[si - 1].get(rule) if si else None
            r = transition(kind, prev, rows, keyfn)
            for k, v in r.items():
                tot[k] += v
                per_rule[rule][k] += v
            tot['values'] += 1
            tot['same_values'] += r['same']
            per_rule[rule]['values'] += 1
    return tot, per_rule


COLS = ['values', 'same_values', 'rows', 'added', 'removed', 'changed', 'unchanged', 'dups', 'today_stmts', 'today_bytes', 'hs_stmts', 'hs_rows', 'hs_bytes', 'hg_stmts', 'hg_rows', 'hg_bytes']


def table(items):
    print('| scenario | steps | ' + ' | '.join(COLS) + ' |')
    print('|---|---|' + '---|' * len(COLS))
    for name, nsteps, tot in items:
        print('| %s | %d | ' % (name, nsteps) + ' | '.join(str(tot[c]) for c in COLS) + ' |')


def main():
    sc = C.scenarios()
    sc['B1-300'], counts = C.bench_steps()
    if '--collisions' in sys.argv:
        return collisions(sc)
    items, worst = [], []
    for name, steps in sc.items():
        tot, per_rule = run(name, steps)
        items.append((name, len(steps), tot))
        for rule, c in per_rule.items():
            worst.append((c['hg_rows'], c['hs_rows'], c['today_bytes'], c['hg_bytes'], name, rule, c['values'], c['rows']))
    print('Columns: values = rule values (rule x step); same_values = same rows hash (header only in every variant); rows/added/removed/changed/unchanged = row counts summed over the values;')
    print('dups = rows with an already used raw key (first wins); today_* = the snapshot row; hs_* = H-status (unchanged rows not written); hg_* = H-gen (every row of a changed value written).')
    print('stmts = batched statements, bytes = JSON of the rows written (+ key). B1-300: the bench generator, 300 reporters, steps 0-2 (%s).\n' % ', '.join('%s %s' % kv for kv in sorted(counts.items())))
    table(items)
    print('\nTotals over all scenarios:')
    tot = Counter()
    for _, _, t in items:
        tot.update(t)
    print({c: tot[c] for c in COLS})
    print('\nWorst rules by H-gen row writes (hg_rows; hs_rows, today bytes, hg bytes, scenario, rule, values, rows summed):')
    for w in sorted(worst, reverse=True)[:8]:
        print('  ', w)
    print('\nWorst rules by bytes ratio hg_bytes / today_bytes (today_bytes > 0, at least 10 rows):')
    ratio = sorted(((w[3] / w[2], w) for w in worst if w[2] > 0 and w[7] >= 10), reverse=True)[:5]
    for r, w in ratio:
        print('   %.2f' % r, w)


def collisions(sc):
    print('Rows that collide on the raw key inside one value (rule x step). Key: LLDP loc_port_num/rem_chassis_type/rem_chassis/rem_port, CDP if_index/rem_sysname/rem_port, Ports if_index.')
    print('key = the note\'s key; ext = with the remote system name when the chassis is empty.\n')
    summary = []
    for name, steps in sc.items():
        n_key = n_ext = 0
        seen = []
        for si, st in enumerate(steps):
            for rule, rows in st.items():
                kind = C.kind_of(rule)
                if kind == 'device':
                    continue
                for label, fn in (('key', C.raw_key), ('ext', C.raw_key_ext)):
                    groups = defaultdict(list)
                    for r in rows:
                        groups[fn(kind, r)].append(r)
                    for k, g in groups.items():
                        if len(g) > 1:
                            if label == 'key':
                                n_key += len(g) - 1
                                if len(seen) < 6 and (name, rule, k) not in [(a, b, c) for a, b, c, _ in seen]:
                                    seen.append((name, rule, k, [(x.get('rem_sysname'), x.get('rem_port'), x.get('rem_chassis')) for x in g][:4]))
                            else:
                                n_ext += len(g) - 1
        summary.append((name, n_key, n_ext, seen))
    print('| scenario | duplicate rows on key (all steps) | on ext |')
    print('|---|---|---|')
    for name, a, b, _ in summary:
        print('| %s | %d | %d |' % (name, a, b))
    print('\nExamples (scenario, rule, key, [(rem_sysname, rem_port, rem_chassis)]):')
    for name, a, b, seen in summary:
        for s in seen:
            print('  ', s)


if __name__ == '__main__':
    main()
