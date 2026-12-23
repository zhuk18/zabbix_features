# Topology lab simulator

Build spec: `topology-4-lab-simulator.md` (the topology specs).

**The run (D109, task 215).** `labsim run`, `labsim show` (and `--ingest-only`), `bench` and `c1` get their run from the server: one user request (`topologyrun.request`) and a wait for its end
(`labsim/runner.py run_ingest`; the name is from the PHP run that it replaced). The topology is off by default (D170): the server must run with `StartTopologyManagers=1` (the lab's configuration: `run/zabbix_server.conf`, see `ENVIRONMENT.md`) and `ZBX_TOKEN` must be set. The PHP run and the tools that started it were removed by task 241. The expected results of the C run are in `expected/` (`expected_check.py`, `expected/README.md`); the
fixtures for the cases of the PHP run tests are in `fixtures_c/` (`fixture_run.py`).

```
lab.yaml + scenarios/*.yaml ──► labsim gen ──► data/<scenario>/<device>/<community>.snmprec (+ <subtree>/NNNNN.snmprec)
                                labsim up/down/step/fault   one snmpsim process per device
                                labsim provision            Zabbix hosts (API)
                                labsim run                  step loop: switch data, poll, ingest, assert, report
```

## Setup

```
python3 -m venv --system-site-packages ~/work/labenv        # PyYAML comes from the system
~/work/labenv/bin/pip install -r requirements.txt           # snmpsim is pinned to 1.2.2 (see below), with pysmi and lark, which it imports
```

`run_c1_core.sh` uses that venv: `LABPY` defaults to `~/work/labenv/bin/python`, and the script stops with exit code 2 and a message when that python does not exist or has no PyYAML or mysql-connector (make the venv as above, or set `LABPY`). The login of the page checks is read from `ZBX_UI_USER` / `ZBX_UI_PASSWORD`; `run_c1_core.sh` takes `ZABBIX_UI_USER` / `ZABBIX_UI_PASS` when those two are not set (a machine that names them so, report `server/016`). The values are never printed; a message names the variable that is missing. The harness (`run_php_tests.sh`) and the page checks read `ZBX_UI_USER` / `ZBX_UI_PASSWORD` only.

**A foreign host on a walk address** (task 198). The C1 walks and the corpus runs (`corpus-smoke`) all use addresses of the corpus net 198.51.100.0/24 (lab spec 2.48 §6.1; `corpus.IP_PREFIX`, `corpus.batch_addresses`: position i of a batch is 198.51.100.(201 + i); the scenario of the batch takes its `ip` from the same function). Nothing else has an address in that net. An enabled host (`status = 0`, `flags` 0 or 4: a host prototype is not polled) with an SNMP interface (`useip = 1`) on one of them is polled by the server during a walk: it gets a snapshot from the walk's data and the run sees one more Device. `labsim c1 run` and `corpus-smoke` read such hosts before the first walk and stop with exit code 2 and a message with the host name, the hostid, the address and "disable the host or move its interface for the time of the run"; each walk reads them again (at its start and before its run) and fails with the same reason. The runner's own hosts are the ones named for the walks (`zbx.provision` makes them, `delete_hosts` removes them) and are not foreign. `labsim` never disables or changes a host that it did not create.

`labsim` starts the snmpsim from the repository's `.venv` (`settings.snmpsim_bin` overrides it). That venv stays stock.

## Commands (run from this directory)

```
python -m labsim gen S1                 # write data/S1 and hosts.json
python -m labsim export-walks S1 2      # <scenario>.<device>.step2.synthetic.walk files
python -m labsim up S1 / down / status  # start / stop the processes, show pid, step, fault
python -m labsim step 3                 # snmpset every control OID to 3, read each one back
python -m labsim fault AP1 unreachable  # unreachable | none
ZBX_TOKEN=... python -m labsim provision S3 [--prune]
ZBX_TOKEN=... python -m labsim run S1 --reset [--timeout 120] [--report path]
ZBX_TOKEN=... python -m labsim remove UX3 [--yes]   # the hosts of a stand (by the device names of the scenario; lab.managed=1 of its stand; never an adopted host): the list, deleted only with --yes
ZBX_TOKEN=... python -m labsim show D1 --step 3 --reset   # a stand that stays up for a person (lab spec 6.4a): steps 0..3, no assertions
python -m labsim show --ingest-only     # ingest and the summary again for the show that is up
python -m labsim status / down          # which stand is up (name, scenario, step); down also puts "Link is stale after" back after a show
python -m labsim lock take --note TEXT / release / break --reason TEXT   # the owner lock (task 236; "The owner lock" below)
python -m labsim status --json          # the state as one JSON object (task 236; fields below); files and processes only, no database, no API, no token
python -m labsim compare-reports a.json b.json    # equal except clocks and ids
python -m labsim compare-transports lld.json push.json   # one scenario run on each transport: state by natural keys, identity bytes
ZBX_TOKEN=... python -m labsim provision S1 --transport push   # every monitored host on one transport (or settings.transport in the scenario)
ZBX_TOKEN=... python -m labsim run S1 --reset --transport push --sources ports,lldp   # only these sources on LLD hosts (the other rules are off for the run)
python3 -m unittest discover -s tests             # generator, validation, DB guard
python3 -m unittest tests/test_labmultiplex.py    # the snmpsim variation module (needs snmpsim + net-snmp)
```

`run` needs `zabbix_server` running and the lab hosts provisioned. The API token is read **only** from the `ZBX_TOKEN`
environment variable; it is never written to a file. Exit code 0 only if every non-pending assertion passed and no step had an error.

## `labsim status --json` (task 236)

One JSON object on stdout, exit 0, also when nothing is up (then `stand`, `scenario`, `step`, `mode`, `lab` are null, `devices` is empty). It reads `run/state.json` and the other files of `run/`, the
processes and `reports/`; no database, no Zabbix API, no `ZBX_TOKEN`. The text output of `status` is unchanged. Keys are sorted. Each field is **stable** (the panel may rely on it) unless marked.

| field | content | |
|---|---|---|
| `stand` | the stand that is up (`lab`, `lab-office`, ...), or null | stable |
| `scenario`, `step` | the scenario and its current step, or null | stable |
| `mode` | `run` (a test run owns it) or `show` (a person looks at it), null when nothing is up | stable |
| `lab` | the lab file of the stand that is up (a path) | stable |
| `devices` | one row per snmpsim process: `name`, `ip`, `pid`, `alive` (the process exists and is not a zombie), `fault` (null, `unreachable`, `slow`, `wrong_community`) | stable |
| `freshness_macro` | `pending`: `run/freshness.json` exists (a value is waiting to be put back); `value`: the saved value of "Link is stale after" (the key keeps the name of the old macro form) | stable |
| `restore_pending` | the files of `restore` that exist: `schedule`, `sources`, `freshness` | stable |
| `proxies` | `lab-proxy-a`, `lab-proxy-b`: `running`, `pid` (null when not running); read from `run/proxies/<name>.pid` the way `setup/lab-proxies.sh status` reads it | stable |
| `lock` | the owner lock (below), with `age` in seconds, or null | stable |
| `reports` | the last 20 files of `reports/`, newest first: `name`, `mtime` (epoch seconds), `size` (bytes) | stable |
| (any new field) | added fields are not stable until this table says so | not stable |

## The owner lock (task 236)

The lab has at most one owner, so that two people, or a person and the agent, do not work on it at once (a `run --reset` empties `topo_*` under another's `show`; the setting "Link is stale after" is global).
It lives in `labsim`, so it holds for the command line, the scripts and the panel alike.

- The owner is `LABSIM_OWNER` from the environment, else `<user>@<host>`. The agent sets `LABSIM_OWNER=agent`.
- `labsim lock take [--note TEXT]` holds the lab until `labsim lock release`. `labsim lock break --reason TEXT` removes the lock of another owner and appends a line (time, who, whose lock, reason) to
  `run/lock.log`. The lock is the file `run/lock.json` (owner, note, since, pid of the taker, implicit), written atomically. A lock taken with `lock take` is never cleared by itself (a person may be looking at a
  `show`); `status --json` shows its `age`.
- These commands change the lab or Zabbix and check the lock: `up`, `down`, `show`, `step`, `fault`, `provision`, `run`, `restore`, `remove`, `bench` (`provision`, `push`, `run`, `remove`), `c1 run`,
  `corpus-smoke` (not with `--dry-run`). Another owner holds it: exit 3 and "the lab is held by <owner> since <time>: <note>", nothing is changed. These never check it: `status`, `lock`, `export-walks`,
  `compare-reports`, `compare-transports`, `gen`, `c1 baseline|compare|analyze`, `bench gen|shares`.
- A command that finds nobody holding the lock takes it for its own duration and releases it at the end, also on an error, on SIGINT and on SIGTERM. A lock that a command took by itself and whose taker
  is dead (SIGKILL) is cleared by the next command.
- The lock is about the owner, not about which commands may run together: what lab spec 6.4a and the address plan allow stays allowed for one owner. The scripts (`run_level3.sh`, `run_c1_core.sh`,
  `run_php_tests.sh`) take the lock with `lock take` at their start and release it in a `trap`; their `labsim` calls are then the same owner's.
- Scripts (task 236 part 3): `run_level3.sh`, `run_c1_core.sh`, `../run_php_tests.sh` and `setup/lab-proxies.sh` / `setup/lab-proxy.sh` (create, start, stop, remove) source `lock.sh`: `lab_lock_take` at the start
  (`labsim lock take --if-needed`: a lock of the same owner is left to its caller) and `lab_lock_release` in the `trap`. A `*_check.py` or `c_*.py` file that calls `labsim` is covered by `labsim` itself; one
  that writes `topo_*` or the lab hosts by itself (SQL or API) does not take the lock: it runs under `run_php_tests.sh` / `run_level3.sh`, or by hand next to `labsim lock take`.

## The web panel (task 237)

`panel/`: a small web front of `labsim` for testers without a shell (Python standard library only, plus PyYAML as the rest of the lab). It changes the lab only by running `python -m labsim ...` (and
`setup/lab-proxies.sh start|stop`) as a job, reads state only from `labsim status --json` and `reports/`, and does not import `labsim` or touch the database or the Zabbix API.

```
ZBX_TOKEN=... panel/start.sh start                         # http://127.0.0.1:8080/ (loopback only: no password)
ZBX_TOKEN=... LABPANEL_PASSWORD=... panel/start.sh start --listen 192.0.2.10 --port 8080     # on the LAN: a shared password is asked
panel/start.sh status | stop                               # log: run/panel/panel.log; jobs: run/panel/jobs/<id>.{json,log,exit}
python -m panel --listen 127.0.0.1 --port 8080             # in the foreground;  setup/lab-panel.service: a systemd user unit
```

- Variables: `ZBX_TOKEN` (passed to the jobs only; never written to a file or shown: every log line is masked, `***`), `LABPANEL_PASSWORD` (one shared password; without it the panel refuses a non-loopback
  `--listen`), `LABPY` (the lab python), `LABPANEL_TOPOLOGY_URL` (the link to the topology view; default: the Zabbix url of the lab file, as `labsim show` prints it).
- At login a person gives a name. Every command runs with `LABSIM_OWNER=<name>`, so the owner lock applies to people in the panel as to the CLI and the agent. A refusal of the lock (exit 3) is shown as
  "refused: the lab is held", not as an error.
- One job at a time. A job is one command in its own session with its output straight into `run/panel/jobs/<id>.log`; it survives a restart of the panel (the panel finds it by its pid and the exit code a small
  wrapper writes to `<id>.exit`). A job can be stopped: SIGINT first (labsim restores what a run changed; its message is in the log), SIGTERM after 30 s.
- **A tester can:** take, release and break the lock; `show <scenario> [--step n] [--reset]`, `show --ingest-only`, `down`, `step n`, `fault <device> unreachable|none`; `run <scenario> --reset` (the panel always
  adds `--reset`; both ask to confirm); `restore`; start and stop `lab-proxy-a` and `lab-proxy-b`; read the reports, one as a page (steps, failed assertions and why), and compare two.
- **Needs a shell:** `bench`, `c1`, `corpus-smoke`, `provision --prune`, `gen`, editing YAML; and a stand whose data a script of its `tools/` builds (`office-demo`: `cd database/topology/lab/stands/office-demo &&
  python3 tools/add_demo_rows.py`): the panel shows that command when the data is not built.

## Rules the tool keeps

- Only the `zabbix` database (`settings.database`; the tool refuses to start otherwise, and checks `SELECT DATABASE()`).
- Zabbix configuration changes go through the API. Hosts get the tag `lab.managed=1`. A host without the tag is only touched
  when it is listed in `settings.adopt`, and its configuration is exported (`configuration.export`) to
  `settings.export_dir` (default `~/work/lab-backup`) first. `provision --prune` deletes only tagged hosts.
- **No path of the lab deletes an adopted host** (lab spec 2.49 §2, task 200). An adopted host carries `lab.adopted=1` (written by `provision` when it adopts the host, and at the next provision for a host adopted
  before the tag existed; no provision or show removes it); a host named in `settings.adopt` counts as adopted too. `clean_provision` (`zbx.stale_hosts`), `provision --prune`, `corpus.delete_hosts` (corpus-smoke,
  C1) and `bench remove` leave such a host out, whatever its other tags. A show still writes `lab.scenario` on the hosts it uses, adopted ones included; the only reader of that tag is `stale_hosts`, which now skips
  adopted hosts, so for an adopted host it is a note of the last scenario and nothing more.
- **Removing a stand is `labsim remove <scenario>`, not a delete by a tag.** It selects the hosts by the device names of the scenario (after its `base:` and `patch:`), and among them only those with
  `lab.managed=1` of the stand that are not adopted; it prints name, hostid and interface address, and deletes only with `--yes`. A tag alone (`lab.scenario=UX3` also sits on the adopted hosts a show used) never
  selects a host to delete (report 199).
- Writes to `topo_*`: `run --reset` (clear; "Reset" in the spec) and the `zabbix_manual_link` deviation, which runs `php/manual_link.php`
  (`CTopologyPrototype::linkPorts()`, the UI code path; it refuses unless the database is `zabbix`).
- `php/derived.php` is read only (a read-only session): it prints the state the UI derives at read time (`stale`, contradiction,
  badges) for the assertions of the same names. The runner calls it only in steps that have such an assertion.
- A scenario with `settings.freshness_seconds` (>= 60) sets "Link is stale after" (Administration -> General -> Topology) for the run; the old value
  is written to `run/freshness.json` first and put back in `finally`. A killed run is restored by the next `run`
  or by `restore`. The report has `freshness_macro: {before, during, after}`.
  A step can have the key `freshness_seconds` (>= 60, lab spec 8.5, 2.28): the setting is set when that step runs and stays for the later steps (same file, same restore;
  `show --step n` applies it when the step is <= n). The report has `freshness_macro: {before, during, after, from_step}`.
- No topology code is changed by the tool.

**The automatic runs (lab spec §8.2, D108; task 205).** `run`, `show` and `show --ingest-only` read `automatic_runs_stopped` of the run row, set it to 1 and put the read value back at their end, also after a failure, SIGINT or SIGTERM. A run that a user requested ends the stop, so the runner writes it again every 0.1 s while it waits for its own run. The read value is kept in `run/runs_stopped.json`; a killed command leaves the file, and `down`, `restore` or the next `run` / `show` puts the value back. When the server recorded a crashed run meanwhile (`crash_mark`), the stop stays. A step in whose window a run ran that the runner did not request fails.

**When the server asks for a run (server/033, D112 item 5).** A `data` request is written by the LLD manager when no rule has stored other topology rows for `TopologySettleTime` seconds (default 30), or `TopologySettleMax` seconds (default 300) after the first change; the topology manager takes it at its next poll (10 s at most). The 300 s gate between a run and the next `data` run (D108 item 2) is gone. Since server/035 a `data` request waits until 60 s after the end of the last run (`ZBX_TOPOLOGY_DATA_RUN_FLOOR`, D122 item 5); `user` and `timer` are not delayed; with the 10 s poll of the topology manager the runs are at least 60 to 70 s apart (at most about 51 an hour). Measured in server/035 part 2: a change every 60 s gives a run every 70 s, a change every 20 s with 30/300 gives one every 300 s. For the stop above this means: a `data` request can now come inside a step, and the stop keeps it out as before (the take refuses every reason but `user`). It waits in the run row and is taken as soon as a command puts the value back, so a run of the server can follow a command within seconds. A lab command or a measurement that does not stop the automatic runs can now have a run of the server in it at any time, not only 300 s after the last one. `run_request_check.py` checks the requests (the server must run with `TopologyRunPeriod=300`: the check reads the period from the config file of the running `zabbix_server` (its `-c`, or `ZBX_SERVER_CONF`) and stops with exit code 2 at its start when it differs, server/036; it runs about 11 minutes; a kill skips its cleanup).

The lab server (`zabbix_server.conf` of the machine) has `TopologySettleTime=10` and `TopologySettleMax=60`: the stand is small, one wave of polls of its devices is stored within a few seconds, and a crawl or a hand test should not wait half a minute for each hop. An installation keeps the defaults.

## snmpsim: why `labmultiplex`

snmpsim 1.2.2 `multiplex` has two bugs: step files are indexed in `os.listdir()` order, and SET on the control OID raises
`TypeError`. `variation/labmultiplex.py` is a copy with both fixed; generated files use `:labmultiplex`. Keep snmpsim at 1.2.2.
The control OID of a subtree sits **inside** that subtree (`<root>.99999.0`); snmpsim routes a request to the module only
for OIDs under the record's subtree, and the control OID is not in the step files, so walks never return it.

**The guard against hosts outside the stand (task 229, D131 item 10).** `run_level3.sh` and `expected_check.py --run` stop at their start, with exit 2, when a monitored host with a topology template (`Topology by SNMP`, `Topology by push`) is not part of a stand, and name the hosts (`lab_guard.py check`; exit 3). "Part of a stand" is the tag `lab.managed=1` that every provisioned host of every stand, scenario, corpus and bench carries, or a name in `settings.adopt` of a lab file, or `lab.adopted=1`; the stand files list devices only for the office stands, so the tags are the rule that covers all stands. With `--disable-extra` (`run_level3.sh --disable-extra <user>`, `expected_check.py R1 --run --disable-extra`) the hosts are disabled by the API for the run and enabled again at the end, also after a failure or a stop (a trap; the list is in `run/extra-hosts.json`); the script prints what it did. A check killed with SIGKILL leaves the hosts disabled: `lab_guard.py enable` puts them back.

**The stop of the automatic runs.** `expected_check.py` and `corpus_run_check.py` set `topo_run.automatic_runs_stopped` for the time of a check, set it again after each `user` run (which ends it) and put the old value back at the end, also after a failure, SIGINT or SIGTERM. It is the stop of `labsim run` and `show` (`runner.automatic_runs_stopped`): the old value and the process id of the holder are in `run/runs_stopped.json`, and a `labsim` command inside a check leaves it. A check that is killed with SIGKILL leaves it 1: the next `labsim run`, `show`, `down` or `restore`, or the next check, puts the old value back; a run requested by a user (Last run view) also ends it.

## Faults

`unreachable` stops the process (SIGSTOP; SIGCONT clears it). The spec ("Faults") describes `delay` records, which cannot sit inside a
`labmultiplex` subtree. `slow`, `wrong_community`, `lldp_error` are not implemented (no v1 scenario uses them).

## Files

- `lab.yaml` — the current lab, one-to-one with the old `snmpdata/*` fixtures (S0 proves it against `reference-s0.json`).
- `scenarios/S0..S4.yaml` — steps and assertions. A scenario may carry a `patch:` (devices, ports, cables, deviations)
  applied before step 0.
- `reference-s0.json` — natural keys of the `topo_*` state the lab produced before this tool existed.
- `reports/` — run reports (JSON); `data/`, `run/` — generated, not tracked.

## Corpus devices and scenario SC

`corpus_devices:` (in `lab.yaml` or a scenario `patch:`) adds devices whose walk is a file of the vendor corpus (`/media/sf_topology-specs/corpus/`, GPLv3,
read at run time, never copied here): `name: {snmprec: <path>, ip: ..., transport: lld|push, proxy: ...}`. No ports, cables, deviations or step changes. The generator
adds the end record, sorts the OIDs and stops on a line that does not parse.

```
python3 -m labsim corpus-smoke --dry-run      # identity precheck and batch plan only
python3 -m labsim corpus-smoke                # every file, batches of at most 30, then the core set on push; reports/SC.json (git-ignored)
python3 -m labsim run S0 --reset              # back to the normal lab state afterwards
```

Files that share a chassis id (local or remote) never run in one batch; the topo_* state is reset between batches and the corpus hosts are deleted after each one
(only hosts with the lab tag and the batch's names). Fails only on a PORTS/LLDP rule that is unsupported while its anchor is in the walk, an ingest error or a crash.

## Crawl setup (server/026; server/034)

A network discovery rule in topology mode makes hosts for the neighbors of the monitored switch, then for their neighbors. It is set up by hand in the lab's Zabbix, once:

| Object | Settings |
|---|---|
| Global macro | `{$CRAWL_COMMUNITY}` = the community of the stand (`zbxlab`) |
| Host group | `Topology crawl` (empty before a crawl) |
| Discovery rule `Topology crawl s026` | targets from the topology; IP range (the allowed subnets) `192.0.2.0/24`; one check: SNMPv2 agent, port `1611`, community `{$CRAWL_COMMUNITY}`, OID `1.3.6.1.2.1.1.5.0` (sysName), used as the uniqueness criterion, the host name and the visible name; delay `1h` and disabled when not in use (`1m` for a measurement) |
| Discovery action `Topology crawl s026` | conditions: discovery rule equals that rule, discovery status equals Up; operations: add host, add to host group `Topology crawl`, link the templates `Topology by SNMP` and `Generic by SNMP`, add the host tag `topology.crawl: s026` |

`Generic by SNMP` gives a crawl host what discovery does not (server/032 part 5, D120 item 4): a crawl address whose Device has a host is not probed again, so `down` and `lost` events never come; the template has
`zabbix[host,snmp,available]` with the trigger "No SNMP data collection" (and `icmpping`; without `fping` on the server those items are not supported).

**Before a crawl** (from this directory, `ZBX_TOKEN` set). The order matters: `show` of the seed lab rewrites `data/R1` with SW12 only, so `gen` of the office lab comes after it and before the extra simulators.

1. Delete the hosts that an earlier crawl made (the group `Topology crawl`), and the rule's old discovered hosts, which would otherwise be in its events with status Up
   (in the lab database: `delete s from dservices s join dhosts h on h.dhostid=s.dhostid where h.druleid=<the rule>; delete from dhosts where druleid=<the rule>;`).
2. `python -m labsim down`, then `python -m labsim --lab crawl_proto/lab-seed-only.yaml show R1 --step 0 --reset`: SW12 is the only host, the topology knows its neighbors.
3. `python -m labsim --lab stands/office/lab-office.yaml gen R1`
4. `python3 crawl_proto/serve_others.py start`: the simulators of the 13 devices that are not hosts.
5. Enable the rule.

**After it:** disable the rule, `python3 crawl_proto/serve_others.py stop`, delete the crawl hosts and the rule's discovered hosts, **remove the `no_host` records that the deletion wrote** (`python allow_hosts.py`: `topologydevice.allowhost` for every Device, task 232, D133 item 4; it needs ZBX_TOKEN; the page action "Allow creating the host again", `topology.nohost.remove`, calls the same method; the lab has no other `no_host` record; the SQL `DELETE FROM topo_decision WHERE kind = 'no_host'` that this step used before is not needed), `python -m labsim down`, and bring the stand back (`up R1` or `show`). A `no_host` record that stays makes the next crawl not create that host, and 11 of them were left after server/035 (an R1 provision then refused the hosts).

A crawl host that is deleted is not made again: the deletion writes a `no_host` record (model §6.7.8). `d115_crawl.py crawl_proto/lab-seed-only.yaml <switch> two <switch2>` checks that with two hosts.

**A real stand with an OpenWrt neighbor (server/050, D141 item 3, corpus F29).** lldpd on OpenWrt sends and shows CDP, FDP, SONMP and EDP by default (`/etc/config/lldpd`: `enable_cdp`, `enable_fdp`, `enable_sonmp`, `enable_edp` are `1`). In its LLDP-MIB a CDP neighbor has a `local` chassis (the CDP device ID), and the LLDP rows of that port are hidden by its "smart" filter. The crawl then makes a second Device for the same box (`chassis:local:server:<name>` next to the Device of its MAC chassis); `same_address` marks the pair and the operator merges it. For a stand where the neighbors send LLDP, set the four options to `0` in `/etc/config/lldpd` and restart lldpd (`/etc/init.d/lldpd restart`); the neighbor rows then carry the MAC chassis. The model has no rule for the `local` chassis of lldpd (D141 item 3).

## Stands (replay devices)

`stands/<name>/` holds a lab file, scenarios, tools and a README for a set of **replay devices** (lab spec §4.1a): devices whose SNMP data is a snmprec file.
Run it with the lab file of the stand: `python -m labsim --lab stands/office/lab-office.yaml run R1 --reset`; the scenarios next to the lab file are found first.

`stands/office-demo/` is the office stand with a few synthetic LLDP rows and the scenario D1 for the product owners (task 104; README.md and DEMO.md there). Both office stands use the same
addresses and host names: one is up at a time. `show` of one while the other is up refuses with the name of the stand that is up; switch with `labsim down` and then `show` of the other. The tag
`lab.stand` of a host (the lab file name without `.yaml`: `lab-office`, `lab-office-demo`; none = `lab`) says which stand provisioned it; `provision --prune` deletes only the hosts of its own stand.

`stands/office/` is the office network (12 real switches, 2 synthetic gateways). **Not in git:** `stands/office/data/` (the 14 snmprec files and `manifest.json`;
`data/` is in `.gitignore`). They contain real host names, MACs and serial numbers of the Zabbix office network. The files come from the handoff folder
`034-stand-office/` (task 034; the capture of 2026-10-14, converted by `tools/walk2snmprec.py`, gateways by `tools/gen_gateways.py`). Without `stands/office/data/`
the stand does not start (`error: replay file of <device>: ... No such file`).
