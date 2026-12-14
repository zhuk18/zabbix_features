# Experiment: topology objects owned by LLD rules (P1, P2), office capture

Date: 2026-12-14. Offline, no Zabbix. Input: `../rows/*.json` (12 office switches, capture 2026-10-14).
Reference: `../tools/resolve.py` (simplified first full run; 93 Devices, 94 links, the same count as R1 step 0).
Normalization: imported from `resolve.py`; name forms from `$TOPOLOGY_SPECS/normalization/port-name-forms.tsv`.

Run: `python3 compare.py` (set `TOPOLOGY_SPECS` or `TOPOLOGY_NORMALIZATION_FORMS` if the specs are not in /media/sf_topology-specs).

## Engines
48 rules (device, ports, lldp, cdp for each of 12 hosts), processed one at a time in a given order.
- **P1**: each rule owns what its rows create; a rule references only its own host's Device and Ports.
- **P2**: Devices upserted by identity key across all rules (first matching key in priority order chassis, ip,
  sysname); remote Ports upserted on the found Device by normalized port id; a PORTS row claims a Port by if_index,
  else by name key; links deduplicated by their ends. No LLDP/CDP correlation, no several-neighbors rule, no port
  uniqueness, no "different MAC = different device" rule.
Orders: reporter order, reverse, neighbors first, own data first, 20 random (seeds 0-19).

## Results (one static snapshot, no lifecycle)

| | Reference | P1 | P2 |
|---|---:|---:|---:|
| Devices | 93 | 153 | 115 |
| Duplicate Device objects | 0 | 63 | 26 |
| Wrong merges (one object for several real devices) | 0 | 3 | 2 |
| Phantom ports on reporters (random orders) | 0 | 59-120 | 2-25 |
| Phantom ports on reporters (all 24 orders) | 0 | 40-158 | 2-46 |
| Links matching the reference | 94 | 90 | 90 |
| Links missing / extra | | 4 / 2 | 4 / 2 |
| Distinct final graphs over 24 orders | 1 | 20 | 19 |

What the P2 differences are:
- **26 duplicates**: endpoints on HP switches seen by LLDP (chassis subtype local = host name) and by CDP (device ID
  only). The reference joins them on the same port (model 2.29 "same-port join"); P2 has no LLDP/CDP correlation.
- **2 wrong merges**: four FortiAP-231K with different chassis MACs share the factory address 192.168.1.2; P2 matches
  the second, third and fourth by IP and merges all four into one Device (4 missing links). The reference keeps
  them apart ("different MAC HW-IDs are different devices, also with an equal address"). Same for the two MikroTik
  observations on SW18 port 6.
- **2 extra links**: SW18:46 and SW20:46. LLDP names the far port `1/1/24`, CDP names it by its description
  (`Trunk to SW18-09-ACC-2530-48G`). The reference makes one link at the best precision; P2 adds a second link to a
  phantom port.
- **Phantom ports depend on the order**: when a neighbor row is processed before the far reporter's PORTS row, the
  far port is created as a pseudo port; a PORTS row claims it only when the names match.
- **The final graph depends on the order** even with one static snapshot: 19 of 24 orders give different graphs.

## Predictions of task 207
1. P1 duplicates every neighbor seen by several reporters: confirmed (63).
2. P2 matches on hardware-ID Devices: partly. It also merges different devices that share a secondary key (IP).
3. P2 phantom ports depend on the order: confirmed (2-46).
4. P2 differs on several neighbors on one port and LLDP/CDP disagreement: confirmed for LLDP/CDP (2 extra links);
   several neighbors: 17-35 ports with more than one link (the reference: 1 such port, no link).
5. Lifetime: not tested (one snapshot).

## Limits
- The reference is `resolve.py`, a reading of the spec, not the PHP or C run.
- One snapshot: no lifecycle, no stateful rules (precision only up, stale, supersede).
- The engines are a first implementation; a difference may still be an engine error. Each difference above was
  checked by hand against the rows.

## Next
- P2+: add one resolver rule at a time (MAC chassis never merges with another MAC; same-port LLDP/CDP join; claim
  of pseudo ports by description) and count how many rules reach the reference.
- Several steps (R1 steps 1-3: chassis change, recabling) for lifecycle and order effects over time.

# Part 2 (same day): P2+ ladder, lost resources and repeated LLD cycles

`engines2.py`, `compare2.py` (`--both` also runs a new random order in every cycle), `results2.json`.
Each rule re-derives its objects on every run; objects it no longer references lose it as an owner and are deleted
without owners (lifetime 0). 1, 2, 3 and 6 cycles with the same data, 24 orders. Measure fixed (fix): device mapping by
the strongest key kind first (chassis, then IP), so devices that share only an address are not counted as merged.

The reference's rules were added one at a time. Numbers of the final run (`results2.json`); "same order" = the same
order in every cycle, "new order" = a new random order in every cycle; 24 orders.

| Step | Rule added | After 6 cycles, same order | New order | Equal to reference |
|---|---|---|---|---:|
| P2 | shared registry: upsert by key, dedup links | 1 graph, wrong: 26 duplicates, FortiAPs merged, 4 links missing | same | 0/24 |
| +mac | different MAC never merges; a weaker key never joins a Device with a key of a stronger kind (model 6.7.1) | 1 graph: all 94 links, 26 duplicates, 4 extra links | same | 0/24 |
| +join | same-port join of a sysname-only row (model 2.29) | 1 graph: 0 duplicates, 4 extra links, 2 phantom ports | same | 0/24 |
| +claim | PORTS claims pseudo ports by name, description, alias | 4 graphs (2-4 extra links, 0-2 phantom ports), each order fixed | 7/24 orders fixed | 0/24 |
| +corr | LLDP and CDP links on one port to one Device are one link | 3 graphs (2 extra links) | fixed | 0/24 |
| +merge | a rule merges two existing Devices on its port | no change against +corr on this data | | 0/24 |
| +several | several Devices on one port: no link (model 8.5), judged from the links of other rules | 6 graphs | 12/24 orders not fixed after 6 cycles (flapping: MikroTik on SW18:6) | 2/24 |
| +repport | an unmatched far port of a reporter makes no pseudo port | 2 graphs | 12/24 not fixed | 9/24 (new order: 7/24) |
| +obs | rules publish their observations per port; the several-neighbors check reads the observations of all rules | 1 graph | 1 graph | **24/24 from cycle 2**; cycle 1: 10/24 |

Correction (2026-12-14, after review): an earlier version of this table said that `+claim` locks in two objects for one
device and that `+merge` removes them. That came from an intermediate engine whose join was broader than the
reference's; with the reference's join (sysname-only rows, stronger-key rule) it does not happen on this data.

Writes to objects owned by other rules (`foreign`) are counted cumulatively over all cycles of a run: up to 46 in the
first cycle (the build from an empty state), 0-1 per cycle after convergence (+obs: 0-47 after 6 cycles).

Deterministic is not correct: P2, +mac and +join converge to one graph for every order, and that graph is wrong.

## L1 / L2 / L3 of the rows (reference observations, office capture)

| Class | Rows | Share |
|---|---:|---:|
| L1: one rule, no shared object | 48 | 31% |
| L2: shared identity only (another rule or a reporter) | 12 | 8% |
| L3 only because LLDP and CDP agree on one port | 56 | 36% |
| L3 hard: several devices on a port, shared address with another MAC, same-port join, far port unmatched or found by description, LLDP/CDP disagree, ambiguous | 38 | 25% |

(10 rows have no identity and are dropped by every engine.)

## Conclusions for this network
1. LLD-owned objects can reach the same graph, but only with all of the reference's rules, plus rules reading other
   rules' observations (a snapshot table by another name), plus writes to objects owned by other rules while the
   graph converges.
2. It takes two full LLD cycles to converge from an empty state; the first cycle is wrong in 14 of 24 orders. Whether
   the same holds after a change of the topology is a hypothesis until task 207.
3. Intermediate rule sets show both failure modes of local rules: wrong fixed points (P2 to +repport converge to wrong
   graphs) and flapping (several neighbors judged from other rules' links, visible when the order changes).
4. Reconciliation is not an exception here: 61% of rows need it, 25% even if LLDP and CDP were one rule.

## Limits
"Equal to reference" means equal in the measured projection (Devices by keys, Ports, links by their ends and precision)
to `resolve.py`, not equivalence with the Zabbix run.
One network (HP-heavy, many LLDP+CDP pairs), one snapshot; the reference has no history, so the stateful rules
(precision only up, stale, supersede, an existing link keeping its port) are not tested yet. Next: R1 steps 1-3.
