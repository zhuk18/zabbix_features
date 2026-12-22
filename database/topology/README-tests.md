# Tests of the topology code (task 046)

One command runs every test that can run on the lab VM:

```
database/topology/run_php_tests.sh zabbix            # MySQL user; MariaDB of the lab, no password
ZBX_UI_USER=... ZBX_UI_PASSWORD=... database/topology/run_php_tests.sh zabbix     # with the checks of the real page
```

It prints `pass` / `FAIL` / `SKIP` per file and a table with the number of checks and the seconds per file. The exit status is 0 when nothing failed. A `SKIP` is a test that needs a state
the lab does not have at that moment; the reason is in the line. Environment: `LABPY` (python with PyYAML and mysql-connector, default `~/work/labenv/bin/python`), `PHPUNIT` (phpunit 8.5 phar,
default `~/work/tools/phpunit-8.5.phar`: 8.5 because `ui/tests/include/CTest.php` calls `TestCase::getAnnotations()`, which PHPUnit 9 removed).

## D109 (task 215): what left the levels

The one executor of the run is the C run of the server (D109); the PHP run (`discovery/ingest.php` and `discovery/ingest/`) is frozen (README rule 8). Out of every level:

1. **The PHP tests that run the ingest**: 43 files of `discovery/test_*.php` (an `ingest.php` process, or the classes of the run, over a stand-in database). They were in level 1 by area, and all of them in level 3.
   They are no longer run by `run_php_tests.sh`; their cases move to C fixtures (task 215 part 5 gives the format; one test is ported as the example, `lab/fixtures_c/`). The scenarios of the C run are
   checked by `lab/expected_check.py` (below). The files stay in the repository, unchanged.

| test | area (level 1 filter) | level it was in |
|---|---|---|
| `discovery/test_accept_discovery.php` | ingest | levels 1 (by area), 2 and 3 |
| `discovery/test_allowed_age.php` | ingest | levels 1 (by area), 2 and 3 |
| `discovery/test_bind_interface.php` | bind | levels 1 (by area), 2 and 3 |
| `discovery/test_cdp_device_key.php` | identity | levels 1 (by area), 2 and 3 |
| `discovery/test_chassis_subtypes.php` | identity | levels 1 (by area), 2 and 3 |
| `discovery/test_claim_key.php` | ingest | levels 1 (by area), 2 and 3 |
| `discovery/test_decision_key_rule.php` | identity | levels 1 (by area), 2 and 3 |
| `discovery/test_decisions.php` | identity | levels 1 (by area), 2 and 3 |
| `discovery/test_device_last_seen.php` | identity | levels 1 (by area), 2 and 3 |
| `discovery/test_device_links.php` | links | levels 2 and 3 (slow), 1 by area |
| `discovery/test_device_row.php` | ingest | levels 1 (by area), 2 and 3 |
| `discovery/test_duplicate_candidates.php` | identity | levels 1 (by area), 2 and 3 |
| `discovery/test_far_device_lookup.php` | ingest | levels 2 and 3 (slow), 1 by area |
| `discovery/test_far_port_identification.php` | ingest | levels 1 (by area), 2 and 3 |
| `discovery/test_graph_endpoint.php` | view | levels 1 (by area), 2 and 3 |
| `discovery/test_identity_keys.php` | identity | levels 1 (by area), 2 and 3 |
| `discovery/test_ifname_local_port.php` | other | levels 1 (by area), 2 and 3 |
| `discovery/test_ingest_identity.php` | ingest | levels 1 (by area), 2 and 3 |
| `discovery/test_ingest_lock.php` | ingest | levels 1 (by area), 2 and 3 |
| `discovery/test_link_replacement.php` | links | levels 2 and 3 (slow), 1 by area |
| `discovery/test_linked_port_claims.php` | ingest | levels 1 (by area), 2 and 3 |
| `discovery/test_manual_contradiction.php` | links | levels 1 (by area), 2 and 3 |
| `discovery/test_manual_device.php` | manual | levels 1 (by area), 2 and 3 |
| `discovery/test_manual_link_busy_port.php` | ingest | levels 1 (by area), 2 and 3 |
| `discovery/test_norm_version.php` | ingest | levels 1 (by area), 2 and 3 |
| `discovery/test_old_snapshot.php` | ingest | levels 1 (by area), 2 and 3 |
| `discovery/test_port_alias.php` | ingest | levels 1 (by area), 2 and 3 |
| `discovery/test_port_follows_name.php` | ingest | levels 1 (by area), 2 and 3 |
| `discovery/test_port_limit.php` | ingest | levels 1 (by area), 2 and 3 |
| `discovery/test_port_mac_reporter.php` | ingest | levels 1 (by area), 2 and 3 |
| `discovery/test_ports_differ.php` | other | levels 1 (by area), 2 and 3 |
| `discovery/test_profile.php` | ingest | levels 1 (by area), 2 and 3 |
| `discovery/test_pseudo_port_index.php` | ingest | levels 1 (by area), 2 and 3 |
| `discovery/test_remote_attrs_cap.php` | ingest | levels 1 (by area), 2 and 3 |
| `discovery/test_reporting_unit.php` | ingest | levels 1 (by area), 2 and 3 |
| `discovery/test_run_input.php` | ingest | levels 1 (by area), 2 and 3 |
| `discovery/test_run_summary.php` | ingest | levels 1 (by area), 2 and 3 |
| `discovery/test_scenario_catalog.php` | ingest | levels 2 and 3 (slow), 1 by area |
| `discovery/test_shared_identifier.php` | identity | levels 1 (by area), 2 and 3 |
| `discovery/test_snapshot_ingest.php` | ingest | levels 1 (by area), 2 and 3 |
| `discovery/test_stable_ingest.php` | ingest | levels 1 (by area), 2 and 3 |
| `discovery/test_steps.php` | ingest | levels 1 (by area), 2 and 3 |
| `discovery/test_two_ports_rules.php` | ingest | levels 1 (by area), 2 and 3 |

   Task 216 (D113 item 4): five more left, because they load the frozen `ingest.php` and check code that no longer runs. The files stay, unchanged; their cases are in `lab/fixtures_c/README.md`.

| test | what it checked | level it was in |
|---|---|---|
| `discovery/test_device_link_validation.php` | the types and reasons that an edge write accepts | levels 1 (by area), 2 and 3 |
| `discovery/test_identity_normalization.php` | the normalization of a row in `ingest.php` | levels 1 (by area), 2 and 3 |
| `discovery/test_normalization.php` | `normalization_cases.json` in `ingest.php`; `test_push.py` and the step checks stay | levels 1 (by area), 2 and 3 |
| `discovery/test_generated.php` | generated values: the native step = `push.py` = `ingest.php`, stable, no byte lost. The step against `push.py` on generated values is checked by nothing now | levels 1 (by area), 2 and 3 |
| `discovery/test_ingest_connection.php` | the connection settings of the PHP run | levels 1 (by area), 2 and 3 |

   Kept, although they read the PHP run: `test_closing_ticks.php` (reads the source of the run) and `test_json_conditions.php` (reads the test names).
   Areas that lost their PHP test: `bind` (`test_bind_interface`), `manual` (`test_manual_device`), `view` (`test_graph_endpoint`); the page checks of these areas stay.
2. **The PHP-against-C comparisons**: `lab/c_comparison_set.py` and the `c_*_compare.py`, `c_full_b1.py`, `c_incremental.py`, `c_passa_*.py`, `c_profile_b1.py` tools (marked as frozen tools, task 215 part 3). They were
   not in `run_php_tests.sh`; they were run by the tasks that changed the run (level 3 of those tasks, and the comparison set at every change of the C run). `lab/c_ipv6_check.py` (PHP = C on four walks of the corpus) is the same kind.

Added: **`lab/expected_check.py <scenario> [--step N] [--run]`** (scenarios R1, D1, B1, corpus; `lab/expected/README.md`). In `run_php_tests.sh` (section 5a): R1 against its step 4 after `labsim run R1 --reset`
(level 3); with `EXPECTED_STANDS=1` R1 (steps 0 to 4), D1 (0 to 10) and B1 (300 reporters, steps 0 to 2), each stood up (level 2 for a task that changes the run, and before a release); the corpus
(`expected_check.py corpus --run`, every walk through SNMP, about 80 minutes) is for a task that changes the collection (see the levels below).

Task 223: `lab/php/graph_page_check.php` and `lab/php/run_row_http_check.php` are not in `run_php_tests.sh` any more. They are frozen tools that start `ingest.php`, and `ingest.php` does not read the schema of D121
(topology prototype sections).

## Levels after D109 (task 216 part 4)

- **Level 1** (quick): `run_php_tests.sh --only <areas of the task>`, after each commit.
- **Level 2** (a task): level 1, the page checks, and the scenarios that the task touches against their expected results (`lab/expected_check.py <scenario> --run [--step N]`).
- **Level 3** (full): `lab/run_level3.sh <user>` (needs `ZBX_TOKEN`): R1 from `--reset`; `run_php_tests.sh` (with the R1 check); D1 (every step, the old D1inc), S8, S9, S10, S12, S13 (one step each), S14, S15 (every step);
  the operator decisions (`expected_check.py decisions`); the rows of the corpus offline (`lab/corpus_rows_check.py`); the run over the corpus (`lab/corpus_run_check.py`); one SNMP walk of C1
  (`moxa-awk_4131a`: walk, simulator, poller, native step, LLD, run). `WITH_B1=1` adds B1-300 (only when the task changes the run).
- **Full C1 through SNMP** (`lab/run_c1_core.sh full`) stays for a task that changes the native step, the SNMP walk preprocessing, the storing of rows by LLD or the normalization, and before a release of the specs.
  `C1-core` (below) is not part of level 3 any more.

The expected results of S8, S9, S10, S12, S13, S14, S15 and of the decisions were made from the C run in task 216, not at the freeze commit, and were not compared with the PHP run.

## Run by area (task 119 section 0a)

`run_php_tests.sh --only <areas> <user>` runs only the tests of the areas, comma separated; `--list` prints every test with its areas (`run_php_tests.sh --list`). With no `--only` the run is the full one. The areas are
given by the name of the test (function `areas_of` of the script); a test can be in more than one area.

| area | what | examples |
|---|---|---|
| `ingest` | reconciliation, snapshot, ports of a snapshot | `test_scenario_catalog`, `test_snapshot_ingest`, `test_port_*`, `test_far_*` |
| `links` | links, contradiction | `test_device_links`, `test_link_replacement`, `test_topology_model` |
| `identity` | identity keys, candidates, classes | `test_identity_*`, `test_device_class` |
| `bind` | Bind to interface | `test_bind_interface.php`, `bind_check.py` (both modes) |
| `manual` | manual Device | `test_manual_device.php`, `manual_device_check.py` |
| `junction` | the Junction projection | `test_junction.php`, `junction_check.py` |
| `native` | the native step, the LLD JavaScript, push | `step_golden/*`, `test_lld_js`, `test_push.py`, `device_rows_check.py`, `test_snapshot_clock.py`, `test_snapshot_result.py`, `test_dialog_value.php` |
| `view` | the graph code without a browser | `test_topology_graph.js`, `test_node_label`, `test_leaf_groups`, `test_freshness` |
| `page` | every check of the real page (headless Chrome) and the HTTP checks of the page | `ui_check_040/*`, `lab/php/*_http_check.php`, `graph_page_check.php` |
| `lab` | the lab unit tests, the corpus, the state of R1 | `lab/tests`, `corpus/*`, `view_scope_check.php` |
| `api` | the API tests of the frontend (phpunit) | `ui/tests/api_json/*` |
| `slow` | 45 s or more in the full run 502 | see the table below |

Examples: level 1 of a task about Bind: `--only bind,view`. About the page: `--only page`. About ingest: `--only ingest,links,identity`. A test of a new area is added in `areas_of`.

### C1, the corpus replay (task 135; lab spec 2.42 §9 C1)
Not in `run_php_tests.sh`: the corpus stand needs the office stand down and ends with it down, so it runs after the common run, with `lab/run_c1_core.sh` (it restores R1 at the end).
- **`C1-core`** (`lab/run_c1_core.sh`; 48 walks, about 30 minutes, baseline `lab/stands/corpus/baseline-core.json`): no longer part of a level (task 216); it stays as a check of the collection of its walks.
- **Full C1** (`lab/run_c1_core.sh full`; 128 walks, 72 minutes, baseline `lab/stands/corpus/baseline.json`): when a task changes the native step, the normalization (`TopologyNormalize.php`, normalization spec), or the
  local port and identity rules of ingest, and before a release of the specs; a night run. Only the differences from the baseline are printed; a difference is read, and the baseline is updated with the changes that
  the task makes on purpose (the report lists them).

### Lab checks of the C run that are not in `run_php_tests.sh` (they need the live server)

- `lab/c_fence_check.py` (tasks 192, 194; D101, D103): the fence of the C run. Needs a server built with `-DZBX_TOPOLOGY_MANAGER_DEBUG` (the recipe is in its header); put the normal build back after it.
- (frozen, D109: left the levels) `lab/c_ipv6_check.py` (task 195; D103 item 18): the C run reads IPv6 addresses in every build. Four corpus walks through `c_corpus_compare.py`, PHP = C. `ZBX_TOKEN`, `CF_SERVER_CONF`; empties the `topo_*` tables, so R1 `--reset` afterwards.

### Times of the full run 502 (2026-11-24, start 12:38:26, 94 passed, 1680 s; code of task 118)

R1 `--reset` before the run: about 5 minutes (restore.sh: `labsim down`, `run R1 --reset`, `up R1`; 12:32 to 12:37:26).

| s | test | what takes the time |
|---|---|---|
| 262 | `discovery/test_scenario_catalog.php` | 135 scenarios, each through the real `ingest.php` process, 3 more runs after the last step of each, and the reversed order |
| 126 | page: deterministic first layout (10 + 10 loads) | 20 starts of Chrome and loads of the page |
| 90 | page: one header for the graph and the last run view | Chrome, two views, kiosk, two window sizes, a resize |
| 68 | page escaping | Chrome, one load of the page with the escaping data and the panels of every node |
| 58 | `discovery/test_device_links.php` | 203 checks, each makes data in the database |
| 57 | `discovery/device_rows_check.py` | makes a host, a rule and waits for the server to poll |
| 54 | page: Bind to interface by name | Chrome, a host of the real DevLinux, the history rows |
| 51 | `lab/php/run_row_http_check.php` | HTTP with the login of the frontend, a run row |
| 50 | `discovery/test_far_device_lookup.php` | database |
| 48 | `discovery/test_link_replacement.php` | database |

Not in the table: `test_snapshot_ingest.php` and the rest of the PHP tests are each under 30 s. The 10 slowest are 864 s of the 1680 s. A run of `--only bind,view` on 2026-11-24 (14:34:50) took 652 s because of an external load on the VM (a load average of 17 from a docker container
that restarted its `s6` scripts all the time, not of this work); its by-name check took 503 s instead of 54 s.

Proposal (for Dima to decide): leave level 1 with `--only <areas of the task>,view` and take the `slow` tests out of it. `test_scenario_catalog` (262 s) and the two Chrome checks with 10 loads (`determinism_check`, 126 s) and `header_check` (90 s)
are for level 2 or 3.

## Every test file of the topology code

| Test | In the common run | Notes |
|---|---|---|
| `discovery/test_device_links.php`, `test_link_replacement.php`, `test_manual_contradiction.php`, `test_topology_model.php`, `test_shared_identifier.php`, `test_pseudo_port_index.php`, `test_far_port_identification.php`, `test_far_device_lookup.php` (056, replaces test_join_identity.php), `test_cdp_device_key.php` (074), `test_run_summary.php` (076), `test_old_snapshot.php`, `test_remote_attrs_cap.php` (084), `test_port_limit.php` (085), `test_port_follows_name.php` (086), `test_two_ports_rules.php` (089: two PORTS rules of one host), `test_run_input.php` (088: the hashes of the snapshots a run read, the heartbeat gap), `test_chassis_subtypes.php` (078, 079), `test_claim_key.php` (079), `test_duplicate_candidates.php`, `test_ingest_identity.php`, `test_identity_keys.php`, `test_scenario_catalog.php`, `test_stable_ingest.php`, `test_linked_port_claims.php` (047), `test_addresses.php` (049), `test_device_last_seen.php` (050), `test_snapshot_ingest.php`, `test_ingest_lock.php` (087: the run row, `--if-requested`, the heartbeat; 192: the fence `topo_run_mark.owner`, the takeover, the timeout of the fence write), `test_manual_link_busy_port.php` | yes | PHP, each in a fresh `topo_t_*` database |
| `test_contradiction_rule.php`, `test_lazy_host_nodes.php` | yes | PHP, fresh `topo_t_*` database |
| `test_freshness.php`, `test_node_label.php`, `test_hop_scope.php`, `test_leaf_groups.php` (090), `test_device_class.php` (091), `test_junction_segment.php` (`server/051`, D143: one segment, one Junction), `test_topology_graph.js` (090, node) | yes | PHP, no database |
| `discovery/test_push.py` | yes (added 046) | Python; no lab needed |
| `discovery/lld_js/test_lld_js.php` | yes (added 046) | needs `src/zabbix_js/zabbix_js` (built); skipped when it is not |
| `discovery/step_golden/compare.php`, `edge_cases.php` | yes (added 046) | the native step of the walk; `build.sh` links the driver against the built tree (skipped when the build fails) |
| `corpus/test_corpus_walk.py` | yes (added 046) | unittest; run with the lab python (with the system python one test is skipped: no PyYAML) |
| `lab/tests/test_*.py` (13 files) | yes (added 046) | `unittest discover`, lab python; `test_reset.py` needs MySQL (it makes and drops `topo_t_lab_reset`) |
| `lab/php/view_scope_check.php` | yes (added 046) | The data path of the view page on the office stand (skipped when the office hosts are not provisioned). Task 112: read only again (row counts of all topo_* tables), and the transient Host node (a start host without a Host node is the transient node `host:<hostid>` of the answer) |
| `lab/php/manual_unlinked_check.php` (`server/053`, D147) | no (by hand) | `getView()` on the stand of 2026-12-21 (host cap-9D, the Device Camera): a manual Device without links is in every view that is not the empty start, with links it follows the scope, a discovered one without links stays out, access §3.2. Fixture nodes in a transaction that is rolled back. Not in `run_php_tests.sh`: it needs that stand, not R1. |
| `lab/php/manual_samename_check.php` (`server/053` part 4, model 2.193 §9.7) | no (by hand) | `findManualSameName()`, the answer of `topology.devices.samename` (the question of the create form): name key equal, manual Devices only, the visibility closure, an empty name. Fixture nodes in a rolled-back transaction. The form itself (the question, Cancel, Continue) is JS: not run in a browser. |
| `ui/tests/api_json/testDiscoveryRuleTopologyStep.php`, `testTopologyBySnmpTemplate.php` | yes (added 046) | phpunit 8.5 against the lab Zabbix; they create and remove their own data (skipped without the phar or `ui/tests/bootstrap.php`). `testDiscoveryRuleTopologyType.php` and `testTopologyTypeExportImport.php` went with the property `topology_type` (task 214); the topology prototype is tested by `lab/prototype_api/test_topology_prototype_api.py` (in the harness since task 220, D117 item 6: area `lab`; needs `ZBX_TOKEN`, `bin/zabbix_sender` and the lab python; 10 tests, about 20 s; its own template and hosts, prefix `tp210-`) |
| `ui_check_040/export_import_check.py` (task 197) | yes when `ZBX_UI_USER`, `ZBX_UI_PASSWORD` (a Super admin) and `ZBX_TOKEN` are set | the frontend export (`export.templates`) of a template with a stored topology prototype of kind 3 (the DB upgrade makes one) writes `kind: LEARNED_MACS`; the frontend import of that file is refused with the unknown-value error and changes nothing; the import with "Delete missing" for discovery rules of a file without that rule removes it from the template and the linked host with its snapshot rows. HTTP against the controllers of the page, own data removed at the end; task 221: moved to topology prototypes part 1 |
| `ui_check_040/page_shot.py --check layout` (1280 × 800 collapsed, 1460 × 900 open), `--check escape`, `--check addresses` (051: the labels of the section Addresses, at both sizes; needs the office host SW15 and its neighbor NA12502000654), `--check duplicates` (057: the reason, the actions and the filter "possible duplicate"; needs the FortiAP Devices of SW19 with a `same_address` candidate, scenario R1), `--check lastrun` (076: the last run view at 1500 × 1100 open and 1280 × 1100 collapsed), `lab/php/lastrun_http_check.php`, `lab/php/run_row_http_check.php` (087: the request, `executor_missing`, the lock of a write action, accept discovery) (076: menu, page for Super admin only, `started_by`, `reporter_hostid`/`port_id`, the filter links; creates and removes one user when `ZBX_TOKEN` is set) | yes when `ZBX_UI_USER` and `ZBX_UI_PASSWORD` are set (added 046) | headless Chrome on the real page, logged in; the login comes from the environment only (skipped otherwise, with the reason) |
| `ui_check_040/panel_time_check.py` (102), `ports_timing.py` (102) | yes when `ZBX_UI_USER` and `ZBX_UI_PASSWORD` are set | the node panel of SW12 is complete within 300 ms (median of 5 clicks, measured in the page; a note when the VM load average is 4 or more); `ports_timing.py` times N calls of `topology.ports.get` of a Device |
| `ui_check_040/determinism_check.py` (101) | yes when `ZBX_UI_USER` and `ZBX_UI_PASSWORD` are set | 10 loads at 1500 × 900 and 10 at 1280 × 800 (a new Chrome each): the node positions equal within 1 px, the overlap check (with lines through a node) passes at every load |
| `ui_check_040/manual_device_check.py` (099) | yes when `ZBX_UI_USER` and `ZBX_UI_PASSWORD` are set | headless Chrome with real mouse and keyboard events: the create dialog, a manual Device (panel, port rename, link, edit class, delete), nothing left in the database (uses `mysql -uzabbix zabbix`; `SHOTS_DIR` saves the screenshots) |
| `discovery/test_manual_device.php` (099) | yes (own database) | the operations of §9.7 through the controllers, their refusals, the run lock, the guest, and the identity of a manual Device in ingest (hardware ID, same name, a run never deletes it, Promote with "A port follows its name") |
| `ui_check_040/no_data_check.py` (110) | yes when `ZBX_UI_USER` and `ZBX_UI_PASSWORD` are set | headless Chrome, real mouse events: the link SW15 - NA12502000654 (an end Device that no host reports): the tooltip and the link panel show the load of the switch side and "no data" (with the reason) for the other side; screenshots with `SHOTS_DIR` (`110-load-one-side.png`, `110-no-data-panel.png`) |
| `ui_check_040/stack_check.py` (098) | yes when `ZBX_UI_USER` and `ZBX_UI_PASSWORD` are set | headless Chrome on the real page: the Fold / Unfold toggle in the group and the parent panel, Back in a panel opened from another panel (the stack, its state, a new stack after a click on the graph and after Apply) |
| `ui_check_040/unlink_superseded_check.py` (238) | yes when `ZBX_UI_USER` and `ZBX_UI_PASSWORD` are set | headless Chrome on the real page: a manual link between free Ports of SW12 and SW13 and a superseded link between the same two Ports; a real click on Delete link removes only the active link, the superseded one stays superseded (API 0.43 §6.3, model §9.1 F-3). Cleans up its rows |
| `ui_check_040/panel_check.py` (094), `hit_check.py` (092), `dblclick_check.py` (091, with the drag of 094) | yes when `ZBX_UI_USER` and `ZBX_UI_PASSWORD` are set | headless Chrome on the real page with DevTools Input mouse events: the node panel (section order, no "Device details", header, one line per Links row, host menu, Focus, row and line hover, Unlink confirmation), the hit area of a line, the double click and the drag |
| `ui_check_040/selection_check.py` (112) | yes when `ZBX_UI_USER` and `ZBX_UI_PASSWORD` are set | Apply with a focus host selects it and opens its panel; Apply without a focus host (also with a panel open) selects nothing and closes the panel; the first load with an empty filter selects nothing (model 2.95 §12.1) |
| `discovery/test_port_alias.php` (119) | yes (own database) | the port alias (`ifAlias`) of a PORTS row is stored on the Port as given, an empty or missing value clears it, it is never the name and never finds a port; the real `ingest.php` runs |
| `discovery/test_ifname_local_port.php` (125) | yes (own database) | a Neighbors row with only the name of its local port: found by the cleaned name or the name key, `name_not_found`, `name_on_several_ports`, `no_ports`; the claim reference `name:<name>`; a row with `loc_port_num` or `if_index` is unchanged |
| `discovery/test_ports_differ.php` (125) | yes (own database) | the LLDP and the CDP rows of one port name different remote ports of one Device: a free port gives one device_link `lldp_cdp_ports_differ` with both ports in the hint; an active port-level link keeps its port and gets `attrs.ports_differ`; the device_link is refined and the mark removed when the two agree; `links_ports_differ` in the run summary |
| `discovery/test_run_reasons.php` (159) | yes (own database, only the table topo_run) | model 2.146 §6.1: the reasons of a request (`user` > `timer` > `data`, a waiting request is not replaced by a weaker one, the first time stays), `started_reason` copied when a run takes the request, a request during a run stays with its reason, `executor_seen_at` |
| `discovery/test_worker_decision.php` (159) | yes (no database) | model 2.146 §6.1: the decision of the worker at one poll for each reason and time: idle, locked, `data` waits for the minimum interval (5 min), `timer` and `user` at once, a lock with an old heartbeat is free; the defaults of D44 |
| `discovery/test_clean_fast_path.php` (154) | yes (no database) | `TopologyNormalize::clean()` with its fast path gives what the loop of §4.5 gave, for 300 000 random strings of white space, NUL, quotes and the bytes of U+201C/U+201D, and 8 fixed ones |
| `discovery/test_closing_ticks.php` (131) | yes (no database) | every loop of the closing stages of a run (`ingest.php` after `ingest_stage('closing')`, the inventory MAC match, the stale observations, the pseudo ports left over, the contradicted manual links, step 8 of `resolveLinks`) starts with `ingest_tick(`, so that the heartbeat gap is the tick interval (model §6.1, 2.110); a loop that may have none says `// no tick: <reason>` on the line before; it reads the source: no database and no timing |
| `discovery/test_decision_keys.php` (129) | yes (no database) | the rules of `CTopologyDecisionRules` (model §6.7.8): the natural key of a Device (the strongest key; `port:<reporter hostid>:<port name key>:<name key>` without a key), the merge classes (a chain A = B, B = C is one class; a `not_same` wins and the later merge is refused), the pairs of a `not_same` |
| `discovery/test_decisions.php` (129) | yes (it reads the tables: the rebuild checks storage) | the operator's decisions as records (§6.7.8; C-022, C-237, C-238, C-250, C-251, C-265): the actions write the records, a run applies them, the **rebuild property** (delete the topology tables except `topo_decision`, run once, the state by natural key is equal), **separation** (delete a merge record, two Devices again), **chain and conflict** (A = B, B = C one Device; a `not_same` of A and C refuses the later merge and lists it), a key that finds several Devices, Accept new chassis, the **upgrade** of data made the old way (`discovery/decisions_upgrade.php`, run once on the prototype data before the first run of this build; it lists the merges that cannot be separated), the chassis of the kept side, Delete Device removes the records that name it. Tool for the checks: `discovery/decision_tool.php list \| delete-merge <key> \| delete <id>` |
| `lab/rebuild_check.py` (129) | **no** (it deletes the topology tables of the lab database: run it by hand right after `labsim run R1 --reset` and before `up R1`, then restore R1) | the rebuild property on R1, and on D1 after its operator steps (the merge of the MikroTik, the Device made by hand and its manual link, which stay); `--separation` on D1 deletes the merge record of the MikroTik and runs once. It reads the database directly (storage); a Device that no current snapshot names ("not seen") is listed and must have no active link |
| `discovery/test_json_conditions.php` (133) | yes (own database) | (1) no raw `JSON_EXTRACT`/`JSON_UNQUOTE`/`JSON_CONTAINS`/`JSON_VALUE`/`->>` in the topology code outside `topology_json.inc.php` and `topology_json.py` (a place that keeps one says `json-ok: <reason>` on the line or the line before); (2) the helper on the database: a number as an integer or as a string, a text, a boolean, null, a float and a bad column or path refused (model §18, 2.111: the same result on MariaDB and MySQL 8.4) |
| `test_find_device.php`, `test_speed_mismatch.php` (119) | yes | no database: the text of the search as a MAC in all forms and the placeholder MAC; the rules of the speed mismatch mark (equal, one end down, unknown, LAG, -1) and of the load percent |
| `ui_check_040/find_check.py` (119) | yes when `ZBX_UI_USER` and `ZBX_UI_PASSWORD` are set | headless Chrome, real mouse and keyboard events: the search field by name, hardware ID, the MAC of a port (every form), IP, the limit of 20, escaping, a Device that the scope hides is drawn, selected, panned to; the filter does not change. Makes its own Devices (`FIND-CHECK-*`, `FIND-LIMIT-*`) |
| `ui_check_040/speed_alias_check.py` (119) | yes when `ZBX_UI_USER` and `ZBX_UI_PASSWORD` are set | the mark "speed mismatch" (tooltip, link panel, Links row) and the port alias (grey, cut, hint box, escaped) on Devices of its own (`MM-*`) |
| `ui_check_040/speed_mark_check.py` (120) | yes when `ZBX_UI_USER` and `ZBX_UI_PASSWORD` are set | the warning mark of a speed mismatch (model 2.101 §12.3) on own Devices MK-*: drawn with no hover on a link and on a bundle with one bad member, not on equal links; the line keeps its channels; the tooltip of the bundle names the member; a click opens the panel; the overlap check (marks vs node boxes, labels, marks) after the layout, an unfold and two drags; the legend row; the short mark in the Links row with the speeds in the hint box |
| `ui_check_040/badge_check.py` (122) | yes when `ZBX_UI_USER` and `ZBX_UI_PASSWORD` are set | the "!" badge of a contradicted link (model 2.103 §12.4): a real click opens the line menu, "Link details" opens the link panel (the contradiction entry is given to the page only; nothing is stored; `SHOTS_DIR` saves `122-badge-menu.png`) |
| `ui_check_040/contradiction_click_check.py` (137) | yes when `ZBX_UI_USER` and `ZBX_UI_PASSWORD` are set | a real contradiction on R1, no injected state (C-020, C-205; model §12.4): an operator makes a manual link M through `topology.ports.link`, one run contradicts it; the "!" badge on the line of M and on the hidden neighbor; a real click on the badge opens the line menu of M; "Link details" opens its panel; **Keep manual** by a real click acknowledges the neighbor (both badges go); Revoke brings them back; **Accept discovery** by a real click deletes M, the page says the change applies at the next run, a run is requested, and one run lets discovery take the port (L active). It runs next to `badge_check.py` (which keeps the injected entry and tests the badge click alone). M is removed at the end. The check takes the first free port whose badge can be clicked (a badge under another node cannot). About 2 minutes |
| `ui_check_040/chassis_invalid_check.py` (137) | yes when `ZBX_UI_USER` and `ZBX_UI_PASSWORD` are set | the kind `rows_chassis_invalid` in "Needs attention" of the last run view (model 2.112, §12.7; task 135): the summary of the last run is written with the kind for one real NEIGHBORS rule of R1 and its list made by `CTopologyRunSummary::attention()` (the run side is `test_scenario_catalog.php` I-17); the line names the host and the rule (both links), the text "Rows with a chassis ID that is not a MAC" and the reason, the count; no element is made from the text. The summary is put back. A few seconds |
| `ui_check_040/stale_junction_check.py` (140) | yes when `ZBX_UI_USER` and `ZBX_UI_PASSWORD` are set | a Junction of old data (model 2.128, §12.6 "Old snapshot"): the observations of the Junction of R1 are made `old_snapshot` in the database (and put back); the read has the Junction with the same Devices and `stale`, the page draws its node and lines faded (opacity 0.45), the panel says it is stale |
| `ui_check_040/unfold_time_check.py` (123) | yes when `ZBX_UI_USER` and `ZBX_UI_PASSWORD` are set | a real click on each group node after Reset (once and three times in a row, from a focus host with depth 2): the leaves are drawn within 500 ms, no main-thread task over 200 ms, one `unfoldGroup` and one `render` per click, no listener added by Reset; the limits fail only when the 1-minute load average is below 4, else notes (as `panel_time_check.py`) |
| `ui_check_040/snapshots_check.py` (125) | yes when `ZBX_UI_USER`, `ZBX_UI_PASSWORD` and `ZBX_TOKEN` are set | the Snapshots part of the last run view and `topology.snapshots.get` (model 2.104 §5.4, §11, §12.7): through the API, `bin/zabbix_sender -T` and the page only (no database read), on an own host SNAP-CHECK with Zabbix trapper rules: `none`, `fresh`, `old` (a value 8 days old), `future` (a value 600 s ahead is not used), `older` (a late value is not used), `not_used` (rule or host disabled), the filters and the pages; removed in a `finally`; R1: the rules of the reporters are fresh |
| `ui_check_040/snapshots_reasons_check.py` (174) | yes when `ZBX_UI_USER`, `ZBX_UI_PASSWORD` and `ZBX_TOKEN` are set | the reasons of an empty or partial snapshot in the Snapshots view and `topology.snapshots.get` (D56; FR-C V-26; C-298, C-299): own host SNAPREASON-CHECK with four trapper rules fed by the real step on golden walks (no LLDP-MIB, a 1-part index, an LLD filter, rows refused by the contract), one line for each reason; R1: SW12 CDP without CDP-MIB says the source table is not in the walk, SW14 CDP (table, no neighbors) says nothing, SW12 LLDP its refused rows; screenshots 174-snapshots-reasons.png, 174-snapshots-r1.png (`--shots`); removed in a `finally` |
| `ui_check_040/failed_run_check.py` (175) | yes when `ZBX_UI_USER` and `ZBX_UI_PASSWORD` are set | a failed run opens no dialog (D57 item 2): a counter of alert/confirm/prompt is put in before the page script; the page polls a run that fails (`ingest.php --fail-pass-b`, one reporter left, as api_stage4b_check), the Last run view says failed, the page opened with the last run error has no dialog and draws the graph; a normal run puts the run row back to done; screenshot 175-failed-run.png (`--shots`) |
| `ui_check_040/snapshots_filter_check.py` (155) | yes when `ZBX_UI_USER` and `ZBX_UI_PASSWORD` are set | the filter row of the Snapshots view on the real page: the controls, each field with Apply, the kept filter (the table `profiles`), a link with a filter, Reset, the width at 1 460 and 1 200 px (page shots `/tmp/topo_t_snapshots_filter_<width>.png`). The runner also saves the kept graph filter of Admin before the page checks and writes it back after them (task 155 part 5) |
| `lab/proxy_check.py` (128) | only with `LAB_PROXY=1` (it changes R1: **restore R1 after it**) | the path through a Zabbix proxy on this VM (`lab/setup/lab-proxy.sh create` once: database `zabbix_proxy`, proxy object `lab-proxy`; `start`, `stop`, `status`, `remove` re-run the step; the built `src/zabbix_proxy/zabbix_proxy`): three R1 reporters (SW13, SW17, SW21) are moved to the proxy through the API; the rules stay supported with no proxy-side configuration, the snapshots equal those of direct monitoring (the same rows_hash, rows_total, rows_valid for 12 rules (4 rules of 3 hosts)), the CDP-only neighbors of the moved reporters are Devices of the segment `proxy:<id>` (the links that change are exactly theirs); then, part 4 (C-197): with the proxy stopped no snapshot gets a clock (the control: collection goes through the proxy), the server sees the proxy offline, the three hosts, and only they, are a blind spot by what the page reads (assigned to an offline proxy: `host.monitored_by`, `host.proxyid`, `proxy.state`) and no problem is raised for them; after the start no host is a blind spot. The badge itself in a browser (task 137): `ui_check_040/blind_spot_check.py` (run after it in the same `LAB_PROXY=1` run when the UI login is set): proxy up → no flag and no "?" badge; proxy stopped and seen offline → the three hosts, and only they, have the flag and the badge, no problem severity on them; proxy started → the badge is gone. Needs `ZBX_TOKEN` (and the UI login for the badge). About 6 minutes |
| `discovery/test_snapshot_clock.py` (128) | yes when `ZBX_TOKEN` is set | the snapshot clock on a live server (model §5.5; C-136 to C-140): the clock is the value timestamp; an older or the same timestamp changes nothing; **identical rows with a newer timestamp change only the time** (C-140, added in 128); 301 s and a day ahead refused with the info text, 299 s and 200 s accepted; a stored clock a day ahead does not block. Own host SNAPCLOCK-CHECK, level 2 (area `native`; about 2 minutes) |
| `discovery/test_snapshot_result.py` (174) | yes when `ZBX_TOKEN` is set | the result of the collection in the snapshot on a live server (D56; model 2.156 §5.4, §5.5 rule 5; LLD spec 2.25 §3.3; C-300): a bare array gives source_state 0 and rows_dropped 0, rows_received counts the rows before the LLD filter; the same rows as the step's object write the result with the same hash and request no run; `[]` with and without the source table keeps one hash, moves the clock and the result, requests no run (a new hash does: the control); two values of one batch with the same rows and another result are not a duplicate in the LLD worker (mutation-checked). Own host SNAPRESULT-CHECK; it clears `topo_run.requested_*` around its sends and puts them back; level 2 (area `native`; about a minute) |
| `discovery/test_dialog_value.php` (174) | yes | the value of the Test dialog of a topology rule (LLD spec 2.25 §2.7, §4.3): the real step on golden walks through `CTopologySection::parseValue()` and `checkRows()`: the rows from `data`, the source table present or absent, the dropped rows; a bare array and an object without `topology` have no result; values that are not LLD JSON are refused (16 checks; no server, no database, no login; area `native`) |
| `discovery/test_host_name.php` (175) | yes | the host name of Create host from the system name (model 2.158 §10.3): the characters a host name can't have are removed, double spaces become one, the ends trimmed, empty when nothing is left; the page (CTopologyPrototype::hostNameFromSysname) and lab/create_hosts.py (lab/host_name.py) on the same 14 cases (no server, no database, no login; area ingest) |
| `discovery/test_contract_tables.php` (141) | yes (no database, no server, no login; level 1, area ingest) | the two copies of the row contract (`src/zabbix_server/lld/lld_topology.c` and `CTopologySection.php`, model §5.2 "Two copies, one check"; C-117, C-120 to C-126) say the same: the list of topology types (read from both files, task 144), topology type, macro, required flag, "one of" group, numeric flag, the `{#SNMPINDEX}` macro and its fallback for PORTS. The comparison is `discovery/contract_tables.inc.php`; fixtures `contract_tables_cases.json` (14, incl. a type that only one copy has); and every macro of the tables is used in a case of `row_contract_cases.json` (a fixture: a macro with no case) |
| `discovery/test_template_built.php` | yes (no database, no server; level 1, area native) | the committed `templates/net/topology_snmp/template_net_topology_snmp.yaml` is what `build_template.php` writes (task 241: the check moved here from `ui/tests`, which may not need this folder) |
| `lab/id_collision_check.py` | yes (server, `ZBX_TOKEN`, `zabbix_sender`; area lab) | the server and the frontend take the ids of `topo_nodes` from the same place: a run that makes a Device, a manual Device with 200 ports, a run that makes a Device again (task 241, D165 item 4) | levels 1 (by area), 2 and 3 |
| `discovery/test_reporting_unit.php` (145) | yes (own database) | model §5.4 "Reporting unit" (2.133; C-017, C-279): `topo_lld_snapshot.unit` is `''` for a row written without it (the server does not write it); ingest groups the snapshots of a host by (hostid, unit): one host with the units `''` and `b` is two reporters, the same data with `''` is not; release 1 one reporter per host as before (R1 and D1 before/after: task 145 report) |
| `discovery/test_norm_version.php` (145) | yes (own database) | model §6.7.8 "One version for the installation" (2.133): `topo_run.norm_version` (default = `CTopologyDecisionRules::NORM_VERSION`, checked against `mysql_schema.sql`); an older stored value: a full and a partial run refuse with exit 1 and the message, the run row has status error and the error, nothing is touched; a newer one: refused; `normalization_upgrade.php` converts a MAC key, the records that name it and writes the version (the run then equals a run without the change), is refused while a run holds the lock, converts nothing with equal values, lists a collision and converts nothing; `topo_decision` has no version column |
| `discovery/test_accept_discovery.php` (158; was 142) | yes (own database) | model §9.6 Accept discovery (2.145; D42; FR-C O-3, O-14; API spec 0.13 §6.3), no partial run: the page action marks the manual link (`accepted_at`, `accepted_by`) and requests a run, deletes nothing; a second Accept and Keep manual on an accepted link are refused; the next full run deletes every accepted link at its start (revived with the same edge id, made, `ambiguous`, `conflict`; also when the contradiction is gone), as the old way (delete, then a run); a batch; a link that is not contradicted refuses the whole call; a run that holds the lock: 5 s, then refused |
| `ui_check_040/row_contract_check.py` (128) | yes when `ZBX_UI_USER`, `ZBX_UI_PASSWORD` and `ZBX_TOKEN` are set | the row contract of model §5.2 (FR-B D-9 to D-14; C-117, C-120 to C-126), table `discovery/row_contract_cases.json` (33 cases: Ports, Neighbors, Device; two `reserved` cases of the release 3 types LEARNED_MACS and LAG are not sent to the server, only the frontend side and the level 1 test use them): one trapper rule for each case on the host ROWCON-CHECK, `zabbix_sender -T`, result through `topology.snapshots.get` (`rows_valid`) and `discoveryrule.get` (state, info text); the same table through `CTopologySection::checkRows()` (`lab/php/row_contract_frontend.php`); a difference between the two sides must be pinned in the table (3 found: a non-numeric IFINDEX and LOC_PORT_NUM, the count of Device rows), and the two contract tables are compared from the sources (since task 141 by the level 1 test `discovery/test_contract_tables.php`; this check no longer compares them). No C unit test (task 128 chose this): the code base has a cmocka frame for the LLD code (`tests/zabbix_server/lld`, yaml data), but this tree is not configured for it (no `tests/Makefile`, no cmocka or libyaml headers on the VM), and `lld_topology_row_build()` is static and reads LLD entries; the same function is exercised through the real path by this table |
| `ui_check_040/unresolved_check.py` (130) | yes when `ZBX_UI_USER` and `ZBX_UI_PASSWORD` are set | the observation list of the last run view shows an observation `local_port_unresolved` with its port reference and its reason (one for each reason, own rows on a rule of R1), the filter by the result shows these rows only, the count of the outcome is a link; the rows are removed in a `finally` (the rows that ingest writes: `discovery/test_ifname_local_port.php`) |
| `discovery/test_snapshot_clock.py` | **no** | Needs a host that has the template "Topology by push" linked and its trapper rule, and writes that rule's snapshot. The lab has such a host only after `labsim provision <scenario> --transport push`, and `provision --prune` removes the office stand hosts. Needs a state of its own (a push-provisioned host) |
| `corpus/walk_text_check.py` | **no** | A measurement tool, not a test: it has no assertion and exit status 0 whatever it finds (it writes `corpus/out/walktext`). It creates two hosts and two simulators and removes them. It runs (19 s) |
| `tests/libs/zbxpreproc/zbx_item_preproc.yaml` (C, "SNMP walk to topology rows" cases) | **no** | The C unit framework needs cmocka and libyaml, which are not installed on this VM (`/usr/include/cmocka.h`, `yaml.h` missing). The same walks and parameters are covered by `step_golden/compare.php` and `edge_cases.php` (the README of step_golden says so) |
| `labsim run S0`–`S6`, `R1` (and `--transport push`, `corpus-smoke`) | **no** | These are the lab scenario runs, not unit tests: 1.5 minutes to 18 minutes each (S6), 30 minutes for the batch, and they reset `topo_*` and provision hosts. They are the "full harness" of the task rules; run them by hand |
| `ui_check_037/` (offline render), `ui_check_015/018/019/` (pictures) | **no** | Screenshot tools and pictures, no assertions |
| `seed.php`, `install_mysql.sh` | **no** | Fixture and installer, not tests |

Page checks (098): `run_php_tests.sh` runs every check of the real page with a limit of 900 s (`PAGE_TIMEOUT`). The limit, "chrome did not start", a failed login and a run without any result line are infrastructure errors: the check is run once more and the summary counts them apart ("infrastructure: <n>", status INFRA when the second run fails the same way). A check that fails is never retried. The overlap check (also inside `--check arc`) keeps the evidence of a failure in `/tmp/topo_evidence/<time>-<pid>-<check>/` (`TOPO_EVIDENCE_DIR`): `evidence.json` (overlapping pairs with px, node and label boxes, label places, node positions) and `screenshot.png`.

Data of a check (task 109, 110): a page check asserts only on the data it made itself: its own link ids, its own Devices (`ISP-Router`, `BIND-TEST`, ...), and removes them by their ids in a `finally`. It does not count "the manual links in the database" or "the manual Devices in the database": somebody can make one by hand on the stand while the harness runs. A check that must see the whole database says so in its text (for example "no edge has a missing end node": a dangling edge is a defect whoever made it). The stand is checked once, at the start of `run_php_tests.sh` (section 4a): a manual Device or a manual link that no check made is reported as `infrastructure` with its id (`/tmp/topo_t_r1_dirty.log`), the checks that read the stand are not run, and nothing is deleted; the stand is restored from `--reset` by whoever runs it next.
