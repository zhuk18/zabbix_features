# The preprocessing of "Topology by SNMP" — golden tests

Tests of the two preprocessing steps of the template's discovery rule (`topology-2-lld-delivery.md` §4): "SNMP walk to JSON" (a Zabbix step) and the JavaScript `../topology_rows.js`. The tests run the
C function and the script engine of Zabbix with the parameters and the script of the template file itself. The expected results were written by the preprocessing step type 31 that these two replaced
(task 257, D221), and are unchanged since.

| File | What |
|---|---|
| `driver.c`, `build.sh` | a standalone driver of the two steps, linked against the built tree (`make` the server first) |
| `template_steps.inc.php` | reads the parameters of the steps from the template file and runs the driver |
| `compare.php` | the golden test: the steps on every walk of `fixtures/` against `expected/` |
| `edge_cases.php` | LLD spec §6.2: anchors and missing sources, garbage, escaping, lines without a value, the LLDP index, decoding, port aliases |
| `record_fixture.sh`, `walk_oids.txt` | records the walk of a lab device as a fixture: what the walk item of the template returns |
| `make_synthetic.php` | writes `fixtures/synthetic-*.walk` (what the lab walks lack: subtypes, FDB, LAG, CDP, Hex-STRING ids) |
| `expected/*.json` | the rows for each walk and source; those of `fdb` and `lag` are for release 3 and no step reads them |
| `expected/results.json` | the `topology` of each walk and source (`mib`: found or not_found, `dropped`); every drop path of LLD spec §4.5 has its count here |

    ./build.sh                      # builds ./topo_rows
    php compare.php                 # the steps vs expected
    php compare.php --write         # rewrite the rows of ports, lldp, cdp, device and mndp in expected/; the diff is the review
    php compare.php --results       # rewrite expected/results.json; the diff is the review
    php edge_cases.php

Rows are compared as sets: the order of rows carries no meaning (LLD spec §4.3).

## What the script can't do that the step type 31 did

"SNMP walk to JSON" gives text only; the type of a value is lost.

- A text that looks like octets (two or more pairs of hex digits, `10 20`) is read as octets.
- One pair of hex digits is text, also when the walk has it as `Hex-STRING`.
- A capability that a walk gives as `INTEGER` is read as octets (the lab fixtures `lab-switch1`; `compare.php` names it).

The walk step knows no comment lines, so the tests take the comment off the start of a synthetic fixture. A walk without `ifType` is broken and the script fails: the tests of another source add one
interface to such a fixture.
