# Expected results of the C run (task 215 part 2, D109)

The stored topology after the C run, as `topo_equal.py` fingerprints (the 213 format: Devices, Ports, links, observations by natural key, the counts) with the raw ids masked. One file per step.

- **Freeze commit:** `df592ccbb8e19d2afdfcbe5d74748c93881132a2` (the last commit of task 214; the comparison set of task 215 part 1 gave 0 differences PHP against C on it). Spec commit read: `4dfa8ea3af802d55127056225145ae3f373244e5`.
- **Files:** `R1/step0..4`, `D1/step0..10`, `B1/step0..2` (300 reporters), `corpus/<walk>` (128 walks of the vendor corpus, one per walk). A file over 256 KiB is `.json.gz` (written with mtime 0: the same content gives the same bytes).
- **Written again** (task 220 part 2, D117 item 3): `S8`, `S9`, `S10`, `S12`, `S13`, `S14`, `S15` and `decisions/` with the code of `server/028` (D116). Against the files of task 216, after the direction of physical links is normalized: the S files are equal, each decision case has `discovered_via` `cdp` → `lldp` on 7 links, nothing else.
- **The mask** (`expected_check.py`, `MASKS`): `host:<id>` and `proxy:<id>` in a signature; `port:<id>:` (the host id in a Port key of `merged_keys`, task 241); the rule id `"item": <id>` of an observation; `superseded_by`, `superseded_run`, `superseded_reporter` (the ids of the run and of the reporter that replaced a link); `"at": <time>` (the clock of an operator decision, task 216); `manual:<32 hex>` (the key of a manual Device is random). Everything else is compared as it is. The lists are sorted again after the mask.
- **Command that made them** (the lab and the server up with `StartTopologyProcessor=1`, `ZBX_TOKEN` set; from `database/topology/lab`):
  `python expected_check.py R1 --write`, `... D1 --write`, `... B1 --write`, `... corpus --write`.
  R1 and D1: `labsim show <scenario> --step N --reset` for every step, the fingerprint, `labsim down`; B1: `labsim bench run stands/bench/bench.yaml --reporters 300` with `BENCH_FP_DIR`; corpus: `labsim c1 run` (every walk alone through the SNMP simulators, `C1_FP_DIR`), the corpus net `198.51.100.0/24` must be a local route (lab spec 2.48 §6.1).
  The run of each step is `labsim.runner.run_ingest`: one user request of the C run (`topologyrun.request`).
- **Reused:** `lab/baseline/` (the baseline of the old VM: times, verdicts, hashes of the PHP-era harness) and `discovery/step_golden/expected/` (the rows of the template script per walk, not the stored topology) hold other things; nothing of them is the fingerprint of the stored topology, so nothing is reused and no file is kept twice. `stands/corpus/baseline*.json` (the per-walk record of C1: rules, counts of the run) stays; it is not a fingerprint either.
- **PHP = C at the freeze commit** (the last time the PHP run ran; the PHP fingerprints were made with `ingest.php` put back into `labsim`, same code, same masks): `expected_check.py --diff <php dir> <c dir>`: R1 5 of 5 equal, D1 11 of 11, B1 3 of 3, corpus 128 of 128.

## Check

`expected_check.py <scenario> [--step N] [--run]` (see its header). Without `--run` it compares the topology that is stored now with the step (default: the last); with `--run` it stands up every step. Exit 0 when equal, 1 with the differences by natural key (the Device, Port or link signature), 2 for a usage error.

## Changing an expected file

A change of a file here is a commit of its own; its message names the task and the reason (D109 item 2). Never regenerate to make a check pass without reading the difference.
