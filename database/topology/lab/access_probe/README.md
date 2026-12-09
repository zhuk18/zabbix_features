# access_probe (task 143)

Characterization helpers for the topology API and permissions (handoff task 143; API spec 0.9, access spec 0.13 §8). Not a test of the harness (they need the lab and change Zabbix configuration); nothing here is run by `run_php_tests.sh`.

- `zapi.py`: the Zabbix API with a token (`ZBX_TOKEN`) and a web session of a user. Tokens and passwords stay in memory; nothing is written to a file.
- `setup.py`: `setup()` makes host groups `lab143-tenant-a`, `lab143-tenant-b`, `lab143-core` (R1 reporters), user groups, the users `lab143-a`, `lab143-b` (Admin role) and `lab143-s` (Super admin role) with a random throwaway password and an API token each; `teardown(state)` and `cleanup_by_name()` delete every `lab-` object and give the hosts back their own groups.
- `evidence.py`: the evidence hosts of access spec §3.2, read from the `topo_*` tables (read only), and the visible Devices for a set of readable hosts.
- `reads.py`: every read endpoint of the page as each user, compared with the rule (counts of Devices and links that should be visible).
- `writes.py` and `write_probe.php`: every write function of `CTopologyPrototype` called as a user without a session (as the lab's `operator.php` does), with the topology tables dumped before and restored after each call. Changes R1 for the length of the call only.
- `measure.py`: part 5 of the task: the evidence read for a user who reads 150 of 300 reporters of B1, by (a) the visible host ids and (b) a join through `ugsetid`.

Needs R1 (or B1 for `measure.py`), `ZBX_TOKEN` of a Super admin, `mysql`/`mysqldump` as the `zabbix` user. Every `lab143-` object is deleted at the end, also on failure. The prefix is `setup.PREFIX` (task 185, D92): the clean-up deletes only names that start with it, so it does not touch scenario M1 (`lab-core`, `lab-tenant-*`, `lab-m1-*`) or the scripts of tasks 165 and 166 (`lab165`, `lab166`).
