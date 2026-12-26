# h_check (task 212): checks of variant H (observations as objects), no product change

`reviews/observations-as-objects-2026-12-14.md` (topology-specs). Nothing here changes ingest, the run, the server, the API, the frontend, the template or the schema of `zabbix`.
Run with `~/work/labenv/bin/python` (PyYAML for `labsim.bench`), from this folder.

| file | what |
|---|---|
| `common.py` | inputs: the lab reports with `snapshot_rows` (16 scenarios), the B1 bench generator (300 reporters, config of `reports/B1-300.json`, steps 0-2), the raw key (`raw_key`, `raw_key_ext`) |
| `churn.py` | part 1: row churn by raw key per rule and step; writes of today against H-status and H-gen (`results/churn.txt`); `--collisions` (`results/collisions.txt`) |
| `scratch.py` | parts 2 and 3: the scratch database `topo_h_scratch` (created and dropped by the script): today / H tables, read timings, sizes (`results/scratch.json`) |
| `summarize_scratch.py` | tables of `results/scratch.json` -> `results/scratch.txt` |

Notes: no stored B1 snapshots exist on this machine (the bench removes its hosts), so B1 is the generator's rows, as the bench pushes them, put into the scratch tables; R1 is the live snapshots of the `zabbix` database
(read only). The cold read evicts the 128 MB buffer pool with a scratch table that is scanned before each cold run; the MariaDB of the lab only (PostgreSQL is running on the machine, but no role is available to the session).
