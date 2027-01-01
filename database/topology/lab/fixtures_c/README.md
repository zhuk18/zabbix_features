# C fixtures of the run tests (task 215 part 5, D109)

Task 241 removed the PHP tests of this inventory; they are at the tag `topology_prototypes_final`.

The PHP tests of the run (`discovery/test_*.php` that run the ingest) are not adapted any more (D109 item 3). Their cases move to **C fixtures**: data that a runner loads into the lab, runs the C run on, and compares
with the expected graph. This folder holds the format, the inventory of the tests, one ported test (`claim_key.json`, from `discovery/test_claim_key.php`) and the runner `../fixture_run.py`.
No other test is ported here.

`used_groups.json` (task 264, D244): the two groups of the page (`topologyneighbor.get` `used`), with `expect.used` [used, not used] and no expected graph.

## 1. Inventory: the PHP tests that run the ingest

43 files, found by the call: `ingest.php` started as a process (`PHP_BINARY ... ingest.php`), or the classes of the run (`IngestRun`, `IngestWorker`) made in the test. Five more, which only load functions
of `ingest.php` without a run, left the levels later (task 216, D113 item 4) and are the last five rows of the table. `test_closing_ticks` and `test_json_conditions` are not listed and stay in the level 1 run. "Cases" is the number of `check(` calls in the file (a count of assertions, not of scenarios; the catalog has one case per scenario). "Covered by part 2" means: a scenario with expected
fingerprints (R1 steps 0 to 4, D1, B1 300, the corpus) exercises the area; it is a judgement from the title of the test, not a measurement (no case of a test was run against a scenario). Part 2 holds no
operator decisions, no manual links, no old snapshots with a macro, and no failed run.

| test | cases | rules checked (model section) | what the input is | covered by part 2 |
|---|---|---|---|---|
| `test_accept_discovery.php` | 28 | model 2.145 §9.6 Accept discovery: the manual link is marked accepted, a full run is requested, the run deletes the manual link and revives the discovered one; no partial run | operator decision (accept) + previous state with a manual link | no |
| `test_allowed_age.php` | 12 | model 2.96 §6.2, §8.8: allowed age of a snapshot = max(3 x interval, 600 s), at most the freshness threshold; dependent rules take the master interval | header clock + item intervals + macro | no |
| `test_bind_interface.php` | 94 | model 2.91 §9.7 Bind to interface: bind / unbind through the controllers; the ingest side: the bound Port keeps its Host | state with Host nodes; controllers are API, not the run | no (the page check of Bind stays) |
| `test_cdp_device_key.php` | 18 | model 2.55 §6.7.0, §6.7.1, normalization §4.9, §4.10: a CDP device id that is not a MAC is the key `cdp:<segment>:<name>` of a non-reporter Device (cases L1-L8) | LLDP/CDP rows | partly: corpus CDP walks, R1 CDP-only neighbors |
| `test_chassis_subtypes.php` | 19 | model 2.60 §6.7.0, normalization §4.2: chassis subtype interfaceAlias / portComponent / interfaceName is not a hardware ID (no chassis key; claim without chassis) | neighbor rows | partly: corpus |
| `test_claim_key.php` | 10 | model 2.62 §7.1: the identity of an observation is the claim (itemid, local_port_ref, remote_key); the Port is the resolution and may change | ports + neighbor rows, 4 cases, repeated runs | no (ported as the example) |
| `test_decision_key_rule.php` | 3 | model §6.7.8: the rule that finds the Devices of the key of a decision exists in the run and in the frontend (CTopologyGets::devicesOfKeys); the two agree | decision records + Devices | no |
| `test_decisions.php` | 96 | model §6.7.8, 2.106: operator decisions as records; a run applies them; rebuild from snapshots + records; merge, chained merges, not_same wins | decisions + previous state | no (D1 step 3 has a merge; the cases are not covered) |
| `test_device_last_seen.php` | 27 | model §8.7 Device not seen, attrs.last_seen = max(clock of the usable snapshots of its own reporter, last_seen of its observations) | headers with clocks | no |
| `test_device_links.php` | 123 | model "Acceptance criteria", device-level links (port uniqueness invariant after every run) | neighbor rows over many runs | partly: R1/D1 device-level links |
| `test_device_row.php` | 25 | model 2.96 §6.4 steps 2-4, 8, §6.7.5 reporter_cdp_key, §12.2: the identity of a reporter from its DEVICE row (chassis first, CDP key in MAC form, own capabilities) | DEVICE rows | partly: R1, corpus |
| `test_duplicate_candidates.php` | 146 | model §6.7.5, §6.4 step 1: possible duplicates in attrs.duplicate_candidates (same_address, same_name, reporter_key_shared, reporters_share_key, reporter_chassis_change); never merges | rows over runs | partly: R1/D1 same_address candidates |
| `test_far_device_lookup.php` | 25 | model §6.7.1 Far Device (2.47): the lookup table row by row and the match rule | neighbor rows | partly: R1/D1/corpus |
| `test_far_port_identification.php` | 5 | model §6.7.2 Far port: by port id subtype (interfaceName/CDP name, macAddress: Port mac, local numeric: ifIndex else name); description only a fallback; port_shared_id | neighbor rows | partly: corpus |
| `test_graph_endpoint.php` | 143 | topology.devices.get (the data endpoint of the graph): empty start, too many nodes, why the graph is empty (model 2.117, 2.136, 2.137; FR-C V-1); the run only fills the data | a stored topology + API stub | no (page/API test; its run is the setup only) |
| `test_identity_keys.php` | 14 | model §6.7.0 identity key table: a Device with no key gets its chassis keys from its attributes in the next run; segment of a reporter Device | state without keys | no |
| `test_ifname_local_port.php` | 19 | model 2.104 §5.2, §6.7.6: a NEIGHBORS row with only `if_name` is resolved by name against the PORTS rows (cleaned names, then the name key); no match / several matches | ports + neighbor rows | partly: corpus local_port_unresolved |
| `test_ingest_identity.php` | 6 | access control §2.1: the run is a system process (no API arguments, settings through the environment); the reporter is found in the tables | process environment | no (a property of the PHP process; the C run has its own, task 192) |
| `test_ingest_lock.php` | 53 | model 2.65 §6.1: the run lock is the row of topo_run (conditional UPDATE, heartbeat, timeout); two runs exclude each other; --if-requested | two processes | no (C: c_fence_check.py, server_manager_check.py) |
| `test_link_replacement.php` | 98 | model "Replacement of discovered links": a link on a port that another neighbor now claims is superseded; revival; cause | rows over runs | no (S14 is in the comparison set, not in part 2) |
| `test_linked_port_claims.php` | 20 | model 2.40/2.41 §8.5: a port with an active link whose claims resolve to several Devices: all claims ambiguous, no new link | rows + previous link | no |
| `test_manual_contradiction.php` | 54 | model "Manual links": a manual link that discovery contradicts stays, hidden neighbors `shadowed`, manual_links_contradicted | manual link + rows | no |
| `test_manual_device.php` | 53 | model 2.80 §9.7 Manual Device, §11: operations through the controllers; in the run the hardware ID joins a manual Device | manual Device + rows | no (the page check of Manual Device stays) |
| `test_manual_link_busy_port.php` | 41 | model "Manual links": linkPorts() rejects a port with an active manual link; an active discovered link is superseded at once; Accept revives it | manual link + rows | no |
| `test_norm_version.php` | 19 | model §6.7.8 (2.133): one normalization version per installation, topo_run.norm_version = the constant; a run does not start on a mismatch | run row | no |
| `test_old_snapshot.php` | 31 | model 2.60 §6.2, §7.2, §8.8: a NEIGHBORS snapshot older than the freshness threshold is kept but gives no link and no Device: observations `old_snapshot` | headers with old clocks + macro | partly: R1 old reporters |
| `test_port_alias.php` | 13 | model 2.100 §3.2 / §6.6: ifAlias of a PORTS row stored on the Port as given; empty clears it; never the port name | ports rows | partly: R1 ports |
| `test_port_follows_name.php` | 21 | model 2.65 §6.6: a port follows its name (a row whose name is on one stored Port gives that Port its if_index; swaps) | ports rows over runs | no |
| `test_port_limit.php` | 22 | model 2.65/2.66 §6.7.7, §7.2, §8.5: more than 128 identities on a port (was {$TOPOLOGY.PORT.NEIGHBORS.MAX}, 32): no Device; observations `port_limit` | neighbor rows | partly: fixture `port_limit.json` (128 and 129) |
| `test_port_mac_reporter.php` | 22 | model §6.7.1 row 1 (2.169, D99): a claim whose chassis is a port MAC of exactly one other reporter finds its Device | rows without own chassis | no (its scenario S15 is in the comparison set, not in part 2) |
| `test_ports_differ.php` | 19 | model 2.104 §4.3, §8.5: LLDP and CDP rows of one port name different remote ports: device_link `lldp_cdp_ports_differ`, mark, refinement | LLDP + CDP rows | no |
| `test_profile.php` | 25 | task 146: `ingest.php --profile` measures a run and changes nothing else | PHP option | no (PHP only; nothing to move) |
| `test_pseudo_port_index.php` | 11 | model §6.6: a pseudo port has a negative if_index; a real port never lands on it; one from a numeric local id keeps the ifIndex | neighbor rows | no |
| `test_remote_attrs_cap.php` | 7 | model 2.64 §7.1: the observation keeps `rem_sys_cap` in remote_attrs as received | neighbor rows | partly: fingerprint holds remote attrs |
| `test_reporting_unit.php` | 8 | model §5.4 Reporting unit (2.133): the snapshots of a reporter grouped by (hostid, unit); release 1 writes only `''` | headers with unit | no |
| `test_run_input.php` | 15 | model 2.67 §12.7, §6.1: a run writes the rows_hash of the snapshots into topo_run_input (full run replaces all, partial the reporters', a failed run nothing) | headers | partly: run_input in the set; not in the fingerprint |
| `test_run_summary.php` | 19 | model 2.57 §12.7, §6.11: the run summary (started_by, status label, Needs attention, new duplicate candidates, CLI text) | rows + failures | no |
| `test_scenario_catalog.php` | 1 per scenario (135) | the reconciliation catalog (task 009): 135 real-network scenarios with the expected result by natural keys, real run per step, 3 more runs after the last step, and the reversed order | rows over steps | no (the catalog is its own set of 135 scenarios) |
| `test_shared_identifier.php` | 48 | model §6.7.1, §6.7.4 (FR 4.h), §10.2: strongest key first; a weaker key matches only a Device without the stronger; more than one match is a shared identifier | rows over runs | partly: D1 step 3 |
| `test_snapshot_ingest.php` | 88 | model "Ingest", "Observations", "Acceptance criteria": the LLD snapshot path end to end | rows over runs | partly: R1/D1/B1 |
| `test_stable_ingest.php` | 39 | model 2.29: a key never makes a second Device, source priority of attributes, same-port join, same claim key rows, a port with an active link | rows over runs | partly |
| `test_steps.php` | 32 | model §6.0: the steps of the reconciliation called alone (Normalize, Identify, Link ...): input -> output, no run | step inputs (PHP functions) | no (a unit test of PHP steps; the C steps are tested in C) |
| `test_two_ports_rules.php` | 14 | model 2.93 §6.6 Two PORTS rules of one host: agree: join by if_index; disagree: the Ports of the host do not change | two ports snapshots | no |
| `test_device_link_validation.php` | 15 | model "Relationships": a physical_link with a Device end, a device_link with a Port dst and an unknown far_port_reason are refused; fdb_mac_only is accepted | the write check of an edge (a PHP function) | partly: the edges of R1/D1 are valid ones; no refusal |
| `test_identity_normalization.php` | 14 | model "Identity normalization": idempotent on the rows of the preprocessing of the template; other spellings normalized, what cannot be is refused | rows (step_golden/expected and other spellings) | partly: corpus rows; no other spelling, no refusal |
| `test_normalization.php` | 6 | normalization §3-§4: the cases of `tests/zabbix_server/topology/normalization_cases.json` | the case file | partly: the C unit test `tests/zabbix_server/topology` runs the same case file (it needs cmocka) |
| `test_generated.php` | 4 | normalization §3-§5: generated values give the same result everywhere, stable, no byte lost, classes, no crash | generated values (fixed seed) | no |
| `test_ingest_connection.php` | 16 | task 157 (D43): the connection settings of the PHP run | settings file | no (PHP only; nothing to move) |

Reading the table: five tests have nothing to move to a fixture: `test_profile` (a PHP option), `test_ingest_identity` and `test_ingest_connection` (properties of the PHP process), `test_ingest_lock` (the lock and the fence of the C run have
`c_fence_check.py` and `server_manager_check.py`) and `test_steps` (a unit test of PHP functions; the C steps have their own in C). The others have cases that a fixture can hold (rows in, expected graph out), some only
with the additions of section 3 (decisions, manual links, a failed run). The tests with rows over several runs (`test_device_links`, `test_link_replacement`, `test_snapshot_ingest`, `test_stable_ingest`,
`test_duplicate_candidates`) need steps (section 2). The 135 scenarios of `test_scenario_catalog` are the largest set: the catalog already has its expected results by natural key.

## 2. The format

A fixture is one JSON file: `fixtures_c/<name>.json`, the expected fingerprints are next to it in `fixtures_c/<name>/<case>.step<N>.json` (the masked fingerprint of `lab/expected_check.py`, the 213 format, see `../expected/README.md`).

```
{
 "name": "claim_key",                              the folder of the expected files
 "from": "discovery/test_claim_key.php ...",       where the cases come from (test, task, model section)
 "settings": {"topology_link_stale_period": "60s"},   settings of Administration -> General -> Topology for the fixture; the runner puts them back
 "hosts": {"R101": {"ip": "10.215.9.1", "rules": ["ports", "lldp"]}},   hosts and their rules (the rules of the bench: device, ports, lldp, cdp; or a name of "sections")
 "sections": {"all": [1, 2]},                       optional: rules of the fixture with several sections (1 Port, 2 Neighbor, 5 Device); a ROW of such a rule has "section"
 "cases": [
  {"name": "resolution_changes",
   "note": "...",
   "steps": [                                      the steps of a case; the state of step N is what steps 0 to N-1 left ("previous state"): nothing is loaded again that is not listed
    {"load": {"R101/ports": {"clock": "now", "rows": [ROW, ...]},       the header (clock) and the rows of one rule, written as the LLD worker writes them
              "R101/lldp":  {"clock": "now-3600", "rows": [ROW, ...]}},
     "decisions": [ ... ],                         operator decisions (rows of topo_decision) written before the runs; not used by the example (reserved, see section 3)
     "runs": 1,                                    how many C runs follow the load (user requests, each waited for)
     "expect": {
        "summary": {"rows_duplicate_claim.count": 1},          values of the summary of the FIRST run of the step (a dotted path)
        "observations_stable": true,                           the observation rows (id, reference, Port set, first_seen) do not change between the runs of the step
        "observations_keep_ids_of_step": 0                     the observation rows keep the ids, references and first_seen that they had after step 0
     }}                                            the expected graph of the step is the file <name>/<case>.step<N>.json (always compared)
   ]}
 ]}
ROW = {"raw_key": "r1", "name": "", "if_index": 1, "row_json": {...the row as the LLD worker stores it...}}      the columns of topo_lld_row that a run reads
```

- The rows are **the rows of `topo_lld_row` as the stand-in database of the PHP tests holds them** after the setup of the test (214 part 6: the triggers of `standin_rows.inc.php` make one row per element of the
  list: `raw_key` `r<position>`, `if_index` the position, `name` empty, `row_json` the element, section the section of the rule). The runner adds what a row needs of the table: the id (reserved in `ids` as the server does),
  the rule, its prototype, the section, `first_seen` and `last_seen` (the clock of the header). A row that stays in a later `load` of the same rule (same `raw_key`) is updated in place, so its result stays with it; a row that is not
  listed any more is deleted (this is the UPDATE of the PORTS snapshot in `test_claim_key.php` case 3, "a REPLACE of the rule would delete its observations by the foreign key").
- The header (`topo_lld_snapshot`) gets the clock, the hash of the rows and the counters; `clock` is an integer, `now`, `now-N` or `now+N` (seconds, taken once when the case starts).
- A step with `"fingerprint": false` has no expected graph: its rules are in `expect` (`port_limit.json`, where the graph is 128 Devices of the same shape).
- The expected graph is the fingerprint of the whole stored topology after the last run of the step, with the ids masked (`expected_check.py`): Devices, Ports, links, observations by natural key. What a
  fingerprint does not hold (ids, times, counters of the run) is checked by `expect`.
- The runner is `fixture_run.py <fixture> [--case NAME] [--write] [--expected-dir DIR]`. It resets the topology tables of the lab (`labsim` reset of the `zabbix` database: restore R1 afterwards), makes the hosts with
  the bench machinery (tag `lab.stand=bench`), runs the cases, deletes the hosts. `--write` writes the expected files from the C run (a commit of its own, naming the task and the reason).

### The "api" step (task 231 part 1)

A step may have `"api": [...]`: calls that run **after the `load` of the step and before its `runs`**, in the order given. An entry is one of:

```
{"method": "topologydevice.update", "params": {"deviceid": {"$device": "chassis:mac:c0:00:00:00:00:03"}, "hostid": {"$host": "R102"}}}     an API method, called by token (ZBX_TOKEN)
{"call": "topology.ports.bind", "params": {"id": {"$port": ["chassis:mac:c0:..:03", "p1"]}, "if_index": 3}}                                 the code of a controller of the page (php/fixture_call.php): topology.ports.bind (if_index or name), topology.ports.unbind
{"interfaces": {"R102": [{"index": 3, "name": "ether3"}, {"name": "eth9"}]}}                                                              discovered interface items on a host (an item prototype and LLD data of zabbix_sender; waits until they exist)
```

`"expect_error": "text"` on a method or call: it must be refused, with a message that has the text; without it the call must succeed. References in `params`: `{"$host": name}` the hostid of a host of the fixture,
`{"$device": key}` the id of the Device with an identity key (`chassis:mac:..`, `ip:..`, or `host:<name>` for the Device that a host represents), `{"$port": [key, name]}` the id of its Port with that name.
The step's `expect` also has `"ports": [{"device": key, "port": name, "has": {attr: value}, "lacks": [attr], "absent": true}]`: the stored attributes of a Port after the runs of the step (`absent`: the Port is gone).
Task 232 built `topologyport.update`: a bind is a `"method"` entry (`pseudo_port_binding.json` uses it); the `"call"` entries remain for `topology.ports.link` (`topologylink.create` is not built) and for a bind through the page code.

## 3. What is not in the format yet (for the next ports)

- `decisions` is reserved: the example has none. A decision is a row of `topo_decision` (kind, the key of the Devices, the user); `test_decisions.php` (96 checks) and `test_accept_discovery.php` need it, with the manual links
  (`topo_edges` made by the page) as the "previous state". The previous state of such a test is better made by steps that call the API (`topologydecision.create`, `topologylink.create`) than by SQL; the runner would
  call the API between the load and the runs (`"api": [{"method": ..., "params": ...}]`).
- A run that **fails** (`test_run_input`, `test_run_summary`) has no hook in the C run (the PHP `--fail-pass-b`); a fixture cannot ask for it. Needs a decision.
- A **second process** (`test_ingest_lock`) is not a fixture: the C fence has its own checks.
- The scratch database: the runner uses the lab database `zabbix` after a reset (the C run is the server, and the server has one database). A fixture run on its own database needs a second server process with its
  own configuration; it was not built. For Dima to decide.

## 4. The example

`claim_key.json`: 5 cases (the 4 of `test_claim_key.php`, case 1 in two halves), 6 steps. `python fixture_run.py claim_key.json` (ZBX_TOKEN; the server with `StartTopologyProcessor=1`) loads them, runs the C run
and compares; `--write` wrote the expected files in `claim_key/`. Changing one expected value (for example the outcome of an observation in `claim_key/two_unresolved_refs.step0.json`) makes it fail with the entry by
natural key; the proof is in the report of task 215.

`sections_support.json` (task 223 part 3): the unit of support is (rule, source). LLDP moves to another neighbor on a port while CDP still reports the first one: the LLDP observation is `conflict`, the link
stays (discovered via CDP). The case `one_rule` has one rule with the sections Port and Neighbor, the case `two_rules` the same rows in rules of one source each; their expected graphs are equal.
