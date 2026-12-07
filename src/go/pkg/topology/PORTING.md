# The topology run in Go (server/004): state of the port

The PHP code is the reference (`database/topology/discovery/ingest.php` and `ingest/*.php`, `database/topology/topology_*.inc.php`,
`ui/include/classes/topology/CTopology{Address,DecisionRules,RunSummary,RunAudit}.php`); the rules are frozen (D25). A Go package
follows one PHP file or class; the names of the methods follow the PHP methods so that a reader can put the two side by side.

Build and test from `src/go` (the cgo flags link the static libraries of this tree's server build; run `make` at the top first):

    . pkg/zbxtopodb/env.sh
    go test ./pkg/topology/...
    ./cmd/zabbix_topology/build.sh && ./cmd/zabbix_topology/zabbix_topology -c ../../conf/zabbix_server.conf -once -run-now

## Packages

| Go | PHP | State |
|---|---|---|
| `pkg/zbxtopodb` | (none: the C layer of the server through cgo) | done (part 1): config, Vault, connections, select/execute/begin/commit/rollback, quote |
| `pkg/topology/runrow` | `topology_run.inc.php` (`TopologyRunRow`, `topology_worker_decision`) | done (part 2), `go test`: the decision table |
| `cmd/zabbix_topology` | `ingest/IngestWorker.php`, the lock and status part of `ingest.php` (`write_status`, `finish_run`, `ingest_tick`) | done (part 2) with a placeholder run |
| `pkg/topology/normalize` | `ingest/TopologyNormalize.php`, `CTopologyAddress.php` | done: 321 cases of `normalization_cases.json` pass (all groups but `local_port`, which is `IngestObserve::resolveLocalPort`) |
| `pkg/topology/ingest` | `ingest.php` main flow, `IngestRun`, `IngestData`, `IngestStore`, `IngestKeys`, `IngestIdentify`, `IngestSelf`, `IngestObserve`, `IngestFarPort`, `IngestLinks`, `IngestDecisions`, `IngestMarks` | in progress (below) |

### `pkg/topology/ingest`, file by file

| Go file | PHP | State |
|---|---|---|
| `phpjson.go` | `json_encode` / `json_decode` semantics | done: json.Number keeps int/float apart, empty map = `[]`, float `1.0`, `\/` and `\uXXXX` escapes, ordered `OMap` for the summary |
| `state.go` | `IngestRun.php` | done |
| `data.go` | `IngestData.php` (task 154, read once) | done |
| `store.go` | `IngestStore.php` | done; `Same()` compares maps without the order of keys (PHP `===` compares it: see "Differences" below) |
| `keys.go` | `IngestKeys.php` | done |
| `identify.go` | `IngestIdentify.php` | done |
| `self.go` | `IngestSelf.php` | done |
| `freshness.go` | `topology_freshness.inc.php` | done |
| `observe.go` | `IngestObserve.php` (452 lines) | to do: `resolveLocalPort`, `remoteKey`, `neighborIdentity`, `limitedPorts` read; `reporterNeighbors` read to line 320 |
| `farport.go` | `IngestFarPort.php` (560) | done but `classifyCandidates` (pass B) |
| `links.go` | `IngestLinks.php` (1120) | `linkReporterSelf` done (`links_self.go`); the rest to do |
| `decisions.go`, `decisionrules.go` | `IngestDecisions.php` (636), `CTopologyDecisionRules.php` (226) | done |
| `marks.go` | `IngestMarks.php` (171) | to do |
| `contradiction.go` | `topology_contradiction.inc.php` (77) | to do |
| `run.go` | `ingest.php` main flow (1375) | done to the end of pass A (the claims of the reporters, key_shared, accepted manual links, orphaned associations, pass A steps 1 and 2 and the candidates between them); `-pass-a` stops there; pass B, resolve and the closing work to do |
| `pkg/topology/summary` | `CTopologyRunSummary.php` (184), `CTopologyRunAudit.php` | to do |

### Pass A compared (server/004 addendum, D63)

`s004_passa.py` (in the handoff `server/004-data/`): a PHP full run and the Go run stopped after pass A, each from empty `topo_*` tables, on the Devices of the reporters (by `host_ref`), their keys and their Ports (by `if_index`). R1: 14 reporters, 722 Ports; B1 300: 300 reporters, 14 400 Ports: equal, except `attrs.mac` of every reporter's Device, which PHP fills in pass B (a neighbor row whose chassis is MAC-shaped fills the empty `mac` of the reporter's Device, `IngestObserve.php:360`): an effect of comparing pass A against a full run, not of the port. D1: see the report.

### Differences found while porting (for the table of part 4)

1. `IngestStore::observation()` and `writeAttrs()` compare arrays with `===`, which compares the order of the keys of nested maps. A stored JSON comes back from MySQL in its own key order, so PHP finds "changed" where nothing changed and writes the same value again: in a warm run of B1 300, 23 881 `UPDATE topo_observations` (server/001 trace) that change nothing. The port compares the values only (`Same()`): the stored topology is the same, the statements are fewer. A PHP behaviour that the spec does not state (an inefficiency, not a rule).
2. A PHP array key that is a numeric string becomes an integer (`$sysnames['123']`): a reporter whose sysname is all digits would store `sysname` as a JSON number in PHP and as a string in Go. Not seen in the lab data; to check in the corpus comparison.

## Decisions of the port (not of the rules)

- One `Run` struct holds what `IngestRun` and the closures of `ingest.php` share; a PHP closure `$snap_x = [$run->m, 'x']` is a method `m.x`.
- PHP values decoded from JSON are `map[string]any` / `[]any` / `float64` / `string` / `bool` / `nil`; the helpers `normalize.PHPString`, `PHPInt`, `Isset` give the casts of PHP.
- An empty PHP array is written as `[]` in JSON (also where Go has an empty map): the JSON writer of the port follows `json_encode`.
- The heartbeat is a goroutine of the executor on the lock connection; `Context.Tick()` is the place where PHP calls `ingest_tick()` and stops a run whose lock was lost.
- Not ported: `--zabbix-host` (the scoped run), the test hooks (`--fail-pass-b`, `--reporter-order`), `--profile`.
