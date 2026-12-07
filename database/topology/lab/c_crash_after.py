#!/usr/bin/env python3
"""server/011 part 5: after a crash the next C run must give the same topology as a clean C run.
Usage: ZBX_TOKEN=... python3 c_crash_after.py OUTDIR  (the crash was made before; the state in the tables is what the crash left)"""
import json, sys
out = sys.argv[1]
sys.argv = [sys.argv[0], 'crash', out]
import c_full_compare as cf
cf.parse_args()
cf.run_c()
after = cf.fingerprint()
cf.wipe()
cf.run_c()
clean = cf.fingerprint()
d = []
for t in ('nodes', 'keys', 'edges', 'observations', 'run_input'):
    d += cf.diff(clean[t], after[t], t)
print('rows', {k: len(v) for k, v in clean.items()}, 'differences clean vs after-crash:', len(d))
import collections
print(collections.Counter((e['path'].split('/')[0], e['path'].rsplit('/',1)[-1] if e['path'].count('/')>1 and e['path'].split('/')[0] in ('observations','nodes') else '', e.get('note','')) for e in d))
json.dump(d, open(out + '/crash-diff.json', 'w'), indent=1, default=str)
TS = ('first_seen', 'last_seen', 'last_seen_src', 'last_seen_dst', 'last_seen_port', 'updated_at')
rest = [e for e in d if e['path'].rsplit('/', 1)[-1] not in TS]
print('without timestamp fields:', len(rest))
for e in rest[:15]:
    print(json.dumps(e, default=str)[:400])
