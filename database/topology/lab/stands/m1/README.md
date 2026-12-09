# Lab stand "m1" — two tenants in two monitoring scopes

Lab spec 2.45 §9 M1 (task 183). Synthetic devices K, SA, SB (192.0.2.180–.182) and the neighbors A1, B1, B2. Two tenants, A and B, each with the proxy of its own
scope, and a core switch monitored by the server.

| Scope (model §6.7.0) | Hosts | Host group |
|---|---|---|
| server | K | `lab-core` (only a Super admin reads it) |
| `proxy:<id>`: `lab-proxy-a`, in no proxy group | SA | `lab-tenant-a` |
| `pg:<id>`: the proxy group `lab-pg-b` with the proxy `lab-proxy-b` | SB | `lab-tenant-b` |

## Which step shows what release 2 changes

**Step 1 is the behavior that release 2 changes.** Step 1 (`b2-clone-sa`: B2 advertises the chassis MAC of SA) records the release 1 rule: a MAC hardware ID is
valid in all monitoring scopes (model §6.7.0), so the row of `SB:Gi0/3`, a reporter of tenant B, finds the Device of SA, a Device of tenant A: no new Device, the link
to B2 is superseded, and a device link from `SB:Gi0/3` goes to the Device of SA. User B then reads the Device of SA with the name and the addresses that SB heard from the clone (here `B2` and no address), not with SA's own values (access control
spec §3.12 item 2, §9 question 5). Release 2 changes the expected values of step 1, not the stand. Step 0 is the same in both releases.

## Run

```
setup/lab-proxies.sh start              # both proxies (CLAUDE.md)
labsim --lab stands/m1/lab-m1.yaml provision M1     # the proxies, the proxy group, the host groups, the three hosts
labsim --lab stands/m1/lab-m1.yaml run M1 --reset
```

Stop the other stand first (`labsim down`), and the proxies when the scenario is over.

## What is reused, what is added

- Host groups `lab-tenant-a`, `lab-tenant-b`, `lab-core` and the users A and B come from the access lab (`access_probe/`, task 165). `provision` makes the three
  host groups when they are missing (a device names its group in `zabbix.group`); the users and their groups are made by `access_probe/setup.py` (part 4 of task 183).
  Nothing of `access_probe` was changed.
- Added to `labsim`: `proxy_group` of a device (part 2); `zabbix.group` of a device; `settings.proxy_groups` (the proxies of a proxy group, with the address and the
  port that the group reaches them on); the chassis subtype `networkAddress` and `mgmt_ip` of a device that is no host; `{proxy:NAME}` and `{pg:NAME}` in the expected
  keys of `device_keys`; `observation_count` without `edge` (the whole run).

## What the table of lab spec 2.46 says, and the stand does

- The key of A1 is `chassis:networkAddress:proxy:<id>:01:0a:00:00:01`: a networkAddress is the address family octet and the address, written as hex text (normalization spec
  §4.3). The scenario expects the hex text.
- The link from `SB:Gi0/3` to the Device of SA is a device link (`device_link`, `far_port_reason: port_unmatched`): B2 reports the port `eth0`, and SA has no such port.
  No pseudo port and no physical link are made.
- User B reads the Device of SA with what SB heard (the `remote_attrs` of the observation of SB), `lab/m1_access_check.py` takes the expected name and address from there.
