# Lab stand "cap" — two MikroTik cAP ac that advertise a port MAC as their chassis

Lab spec 2.47 §9 CAP1 (task 191; this README: task 193). The fixture of corpus F23 and of D99 (model 2.169 §6.7.1 row 1): a RouterOS device does not answer
`lldpLocChassisId` and sends the MAC of the sending port as its LLDP chassis, so the claim of a neighbor cannot be matched to the device by a chassis key. The scenario
CAP1 shows that, with D99, the claims of two monitored MikroTiks find the Devices of the hosts.

## What the stand replays

Two real devices, walked on 2026-12-11 with a small SNMP v2c client (the format of `walks/*.walk` is `OID = TYPE: value`):

| Walk | Device | RouterOS | Role on the real stand | Replay address (lab) |
|---|---|---|---|---|
| `walks/cap-9D.walk` | MikroTik cAP ac `cap-9D` | 7.11.2 | host of the dev Zabbix, 10.88.0.11 | 203.0.113.240 (`lab-cap-9D`) |
| `walks/cap-7A.walk` | MikroTik cAP ac `cap-7A` | 7.13.4 | host of the dev Zabbix, 10.88.0.12 | 203.0.113.241 (`lab-cap-7A`) |

The cable is `cap-9D` ether2 – `cap-7A` ether1. A PC is on `cap-9D` ether1; its LLDP frames are forwarded by the bridge of `cap-9D`, so `cap-7A` sees it on its
ether1 next to `cap-9D` (D99 item 5, FR-A R-15). A phone on the Wi-Fi of `cap-7A` is in the FDB and ARP only: a device without LLDP or CDP, not in this stand.

What each walk holds that matters here: the IF-MIB rows (`ether1`, `ether2`, `wlan1`, `wlan2`, `bridge1`), the LLDP remote table (the neighbor of each port: its chassis is a
port MAC, its port id `ether1` or `bridge1/ether2`), and `lldpLocalSystemData` without `lldpLocChassisId` (F23). `lldpRemManAddrTable` rows exist in the capture but the step gives
no address for them (index of 3 parts, F6; D99 item 3).

## The names of the hosts, and why

The devices are replayed as **`lab-cap-9D` and `lab-cap-7A`**, not as `cap-9D` and `cap-7A`. The two real hosts `cap-9D` and `cap-7A` are in the Zabbix of the dev machine
(they are monitored for real), and the lab must not provision, change or delete them. So `tools/make_stand.py` writes the new name into every string value of the walk
that is exactly the old one: `sysName`, `lldpLocSysName` and `lldpRemSysName`. Nothing else of the capture is changed except the format (below); the MACs, the port ids
(`bridge1/ether2`) and the address rows are as captured.

## How to make `data/`

`data/` (the replay files `data/<device>/zbxlab.snmprec` and `manifest.json`) is not in git: it is made from the walks.

```
cd database/topology/lab/stands/cap
python3 tools/make_stand.py
```

The changes to the capture, the same for both walks (the docstring of the tool has them): T1 the type tags of snmprec (`STRING` and `Hex-STRING` as `4x`, `INTEGER` 2,
`Counter32` 65, `Gauge32` 66, `Counter64` 70, `OID` 6, `Timeticks` 67; an empty string as `4`); T2 the host names, as above; T3 the end record `1.3.6.1.4.1.99999.1.0`
(lab spec 5.2); T4 the OIDs sorted numerically.

## How to run CAP1

```
cd database/topology/lab
labsim down                                            # the stand that is up (R1 or another); one state file for all stands
labsim --lab stands/cap/lab-cap.yaml run CAP1 --reset  # needs ZBX_TOKEN (a Super admin), the Zabbix server and the database `zabbix`
```

`--reset` clears the `topo_*` tables first (lab spec 8.2); restore R1 afterwards (`labsim --lab stands/office/lab-office.yaml run R1 --reset`, then `up R1`).
The scenario writes `reports/CAP1.json` (git-ignored).

## What CAP1 checks

Step 0 only (the two walks as captured), two observations:

| Reporter | Local port | The claim (remote) | Expected |
|---|---|---|---|
| `lab-cap-9D` | ether2 | the chassis `48:8f:5a:f2:77:7a`, a port MAC of `lab-cap-7A` | `applied`, to the Device of `lab-cap-7A` |
| `lab-cap-7A` | ether1 | the chassis `2c:c8:1b:0d:7e:9e`, a port MAC of `lab-cap-9D` | `applied`, to the Device of `lab-cap-9D` |

Without D99 each claim makes a Device "Not a Zabbix host" next to the host's Device, and both assertions fail (the key is ambiguous). With D99 the link
`lab-cap-7A:ether1 – lab-cap-9D:ether2` is active (a `physical_link` from LLDP, no far port reason). The PC is `device_only` on both reporters; the scenario does not assert it.

## A Device without a host (D99 item 4)

The scenario asserts the two observations, **not the ends of the link**. The server polls its hosts one after the other, and a run of the server can take the snapshot of one
host alone: it sees the claim of that host with a port MAC of a host that it has not read yet, and makes a Device for it (a Device without a host and without a reporter). When the
second host is polled, the claim finds the host's Device by D99 and the first Device is left with no observation: it becomes "not seen" after the freshness threshold (§8.7) and the
operator or the housekeeper deletes it (R-10; no migration). So, after one run, the name `lab-cap-9D` can name two Devices (one with the host, one without), and a check of the link
ends by the name would be flaky. The observations name the Device that each claim resolved to, and that is what the scenario reads.
