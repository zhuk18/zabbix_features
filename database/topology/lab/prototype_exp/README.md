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
