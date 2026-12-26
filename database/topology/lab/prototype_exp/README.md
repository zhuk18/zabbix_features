# Experiment: topology objects owned by LLD rules, against the run and over time (task 207)

Lab only. Nothing here is read by the server, the run, the API or the page. Background: `reviews/topology-prototypes-note-2026-12-14.md` (topology-specs), section 14.
The offline experiment of 2026-12-14 (Claude in claude.ai) is ported here unchanged; its own README is `README-offline.md`, its results `results-offline.json`
and `results2-offline.json`.

| File | What |
|---|---|
| `resolve.py` | the reference of the offline experiment: a simplified first full run, a reading of the spec (93 Devices, 94 links on the office rows) |
| `engines.py` | P1 (rule-owned objects) and P2 (shared registry, upsert by key), one pass, no lifecycle |
| `engines2.py` | the P2+ ladder: +mac +join +claim +corr +merge +several +repport +obs; lost resources; repeated LLD cycles |
| `compare.py`, `compare2.py` | the offline tables (P1, P2; the ladder over 1, 2, 3 and 6 cycles and 24 orders) |
| `fixtures/office_rows/` | the LLD rows of the 12 office switches (capture 2026-10-14), the input of the offline experiment |
| `adapter.py` | the input adapter: rows of `topo_lld_snapshot` (what the server stores) -> the macro rows the engines read |

Run (stdlib only; `TOPOLOGY_SPECS` gives `normalization/port-name-forms.tsv`, default `/media/sf_topology-specs`):
`python3 compare.py` (5 s), `python3 compare2.py --both` (about 25 minutes; writes `results2.json`, git-ignored).
Tests: `python3 -m unittest tests.test_prototype_adapter` from `database/topology/lab/`.

## The input adapter (part 1)
A snapshot row is the LLD row after the macro paths of the template and the normalization of the server: lower-case field names, numbers as numbers. The engines read the
macro rows (`{#IFINDEX}`, `{#REM_CHASSIS}`, `_ifalias` ...) as strings. `adapter.py` maps one to the other and changes no value but int -> str, with one rule that the ingest also has: a chassis
without a subtype is a MAC address when it is one (the older lab scenarios write no `*_chassis_type`; IngestObserve and IngestSelf read null, `''` and `macAddress` alike).
The address of a reporter (the key `ip:...` of its Device) is the SNMP interface of the host: it is not in the rows, the caller gives it.

## Reproduction of the offline tables (part 1)
Run on the ported code, same rows. `compare.py` writes `results.json` equal to `results-offline.json` (P1: 153 Devices, 63 duplicates, 3 wrong merges, 20 graphs; P2: 115, 26, 2, 19 graphs; links 90 of 94, 4 missing, 2 extra).
`compare2.py --both` (21 minutes 29 seconds) writes `results2.json` equal to `results2-offline.json`: all 72 entries (9 variants, 4 cycle counts, 2 modes of order), the same numbers.

## Against the run, one step from an empty state (part 2)
`reports.py` reads a lab report (`reports/<SCENARIO>.json`, written by `labsim run`): the rows of every rule at each step, and what the run stored. `project.py` is the projection both
sides are compared in (the one of the lab's S0 comparison: Devices, Ports, links by name; a multiset comparison, because names are not unique). `reference.py` gives `resolve.py` the same
rows. `step_check.py SCENARIO [STEP]` prints, per step, `resolve.py` against the run and every variant (P1, P2, the ladder after 1 and 3 cycles, 24 orders) against the run.
"rep" is the sense of the offline experiment: Devices, links and the Ports of monitored hosts (the pseudo Ports of neighbors are not counted). Results: `results/step_check_*.txt`.
Needs PyYAML for the addresses of the scenario (`~/work/labenv/bin/python`); no Zabbix.
Only the reports that exist on this machine are used (R1, S1, S10, S12, S14, S15): no new lab run was possible (the API token is rejected).

## Over time (part 3)
`overtime.py SCENARIO... [--workers N]` carries the state of an engine from step to step of a scenario and compares every step with the run (`results-overtime.json`, git-ignored, 17 MB;
`summarize.py > results-overtime.txt` makes the tables, committed). A lineage is one variant x lifetime of lost resources (0 or 1 step) x replay mode x order (24):

| Variant | Content |
|---|---|
| P1 | rule-owned objects; a rule finds only the Devices it owns, the host's own Device is shared by the host's four rules (flag `p1` of `engines2.py`) |
| P2 ... +obs | the ladder of the offline experiment (flags `mac join claim corr merge several repport obs`) |

| Mode | What runs in a cycle |
|---|---|
| full | every rule, cycle after cycle, until the state is the same after two cycles (at most 6; a state that comes back with a period > 1 is an oscillation) |
| changed | one cycle: only the rules whose rows changed since their last run (`rows_hash`) |
| dependency | one cycle of the changed rules; then every rule that references an object that another rule changed after the rule's own last run (the rule I implement: every rule run gets a number; an object records the number of the run that last created, changed or deleted it, a merge deletes the object it takes in, a change of the observations of a Port is a change of the Port; a rule is affected when an object in the set it touched in its last run has a higher number than its own last run; a rule is not affected by what it made itself); until no rule is affected (at most 6 cycles) |

Lifetime: an object that a rule no longer references keeps that rule as an owner for N steps, counted from the first step in which the rule did not reference it (`W.lost`); N = 0 deletes it at
once (as the offline experiment), N = 1 one step later. A rule that is not in the snapshots of a step (a host that left) gives up all its objects the same way. The observations of a rule are never kept.

Equality is the projection of `project.py`: "equal" = Devices, links and the Ports of monitored hosts; "core" = links and those Ports only (differences in the number of Devices not counted:
the run keeps three MikroTik Devices on an ambiguous port that no engine makes). Metrics per step: first-cycle correct, cycles to converge, wrong fixed point (fixed, not equal), oscillation, cross-owner
writes (merges and removals of objects other rules own), cross-rule reads (an object that another rule owns is taken, observations of other rules are read), churn (a natural key deleted and made again),
identity (objects with the same natural key and another id between steps), precision (a run link that the variant has with a pseudo Port), lifecycle (links the run keeps without a report in the step
that the variant deleted; links the variant keeps that the run does not have).
Scenarios: the lab reports of this machine: R1 (5 steps), S1, S10, S12, S14, S15. S2, S3, S4 and S7 have no report and could not be run (the API token is rejected): not replayed.

## Task 209: the lifecycle differences by kind

`lifecycle.py` classifies every link difference between an engine (over time, as `overtime.py`, lifetimes 0, 1, 2, 3, 6) and the run: `match_active`, `retention_lost`, `retention_extra`,
`double_on_port`, `superseded_both`, `not_lifecycle` (definitions in the module docstring). `summarize_lifecycle.py` makes `results-lifecycle.txt` (one table per scenario and variant:
class counts per step, equality (a) against the run's active graph, (b) against the run relaxed, and the share of steps with neither `retention_lost` nor `double_on_port`).
`results-lifecycle.json` (4320 lineages) is not committed (see `.gitignore`).

What the lab reports have: the run's links carry `state` `active` or `superseded` (`natural_state.links` and `links`); there is **no `stale` state** and no `last_seen`. Stale is derived:
a link of the active graph that no observation of the step points at (`edge_id`, outcome `applied`) is kept without a report; its age is the number of steps since an observation
last pointed at it. Found in this task: the 207 comparison (`overtime.run_info`, `project.run_projection`) counted superseded links as present, so most of what 207 called "the run keeps
a stale link" was a **superseded** link; against the active graph lifetime 0 is equal in S1 and S14 except one real retention (S1 step 2).
Rerun: `python3 lifecycle.py` (3 min), `python3 summarize_lifecycle.py --variant +obs > results-lifecycle.txt`.

## Task 211

Part 1, classes on S2, S3, S4, S7 (the lab reports `../reports/S2.json` ... exist; 209 did not use them): `python3 lifecycle.py S2 S3 S4 S7 --out FILE` (20 s, 2880 lineages; lifecycle.py is not
changed; S15 is the only scenario with its own rule there), `python3 summarize_lifecycle.py FILE > results-lifecycle-211a.txt` (committed; the json is not, it is large). Same variants (P2, +several, +obs),
lifetimes 0, 1, 2, 3, 6, full and dependency replay, 24 orders. S4: all snapshots of step 1 are old (`old_snapshot`, the 90 s wait is longer than the 60 s freshness of the scenario), so
the run keeps all 8 links without a report (derived stale, age 1; step 2: 5 links still old, age 2); the engine has no age of a snapshot and reads the rows of the step as current, so in S4 the
only link on which the two differ by retention is the Printer link (removed from LLDP at step 1): `retention_lost` at lifetime 0, and nothing else.

Part 2, "+supersede" (`supersede.py`, `summarize_supersede.py`, `results-supersede.txt`): the variant on top of "+obs" (task 211: when a rule makes or confirms a current link, every other link on either of its Ports that no rule
references in this step, kept only as lost, is deleted at once; a deletion of a link that another rule owns is a cross-owner write). Engines, overtime.py and lifecycle.py are not changed: `E2.run_rule` is wrapped.
`python3 supersede.py --out FILE` (4 min, 4800 lineages: ten scenarios, +obs and +supersede, lifetimes 0, 1, 2, 3, 6, full and dependency, 24 orders), `python3 summarize_supersede.py FILE > results-supersede.txt`,
`--totals` for the one-table summary. The json is not committed. What it does not do: the variant acts only when the NEW link is made; when the rule that owns the OLD link runs after it (a processing order),
the old link becomes lost after the check and stays for the lifetime (S14, order `reverse`, dependency replay: Printer1-Router1 against the new Printer1-Switch1).
