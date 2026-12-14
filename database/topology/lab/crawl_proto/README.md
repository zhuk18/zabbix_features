# crawl_proto: "Discover network" (lab prototype, handoff task 208)

From one seed host, hop by hop: the Devices without a host that LLDP/CDP reported, with a management address in the allowed subnets and a bridge or router capability, get a
host; the topology is built by the normal run. Only API calls with the token (`ZBX_TOKEN`, from the environment). No change of ingest, run, server, API, frontend, template, schema
or the existing lab scripts. Hosts are made only in a crawl host group, with the tag `topology.crawl=<crawl name>`.

| File | Use |
|---|---|
| `crawl.py` | `preview` (one hop, nothing changed) and `run` (hops until one makes no host, or `--depth`, or `--max-hosts`). One hop: candidates, SNMP probe from this machine (`snmpget` sysName), `host.create`, `topologydevice.update`, check now of `topology.walk.core`, wait for the LLDP snapshot, `topologyrun.request`, wait for `topologyrun.get`. A report per hop (`--json`). |
| `test_crawl.py` | tests on a fake API: `python3 -m unittest discover -s crawl_proto` (from the lab directory) |
| `lab-seed-only.yaml`, `scenarios/R1.yaml` | the office stand with only SW12 a host (the others are served, not monitored): `labsim --lab crawl_proto/lab-seed-only.yaml show R1 --reset`. `serve_others.py start|stop` starts and stops (by pid) the snmpsim of the others after `labsim --lab stands/office/lab-office.yaml gen R1`. |
| `cleanup.py NAME` | deletes the hosts of one crawl (by tag) |
| `lifecycle.py NAME` | disable, enable, delete the hosts of a crawl, a run after each, a table of counts from the API |
| `compare_fp.py REF NEW` | compares two `topo_equal.py fingerprint` files, host references masked |

Lab commands (office stand; the lab Devices carry 192.0.2.N already: the stand remaps 192.168.17.N, so no address map is needed; the SNMP port 1611 and the community are inputs):

    ZBX_TOKEN=... crawl.py run --seed SW12-10-CORE-6000-48G --groupid <crawl group> --template "Network Generic Device by SNMP" --template "Topology by SNMP" \
        --port 1611 --community zbxlab --subnet 192.0.2.0/24 --depth 4 --crawl c1

After the experiment restore the stand: `labsim provision R1` (the crawl and `host.delete` leave no R1 hosts), `run R1 --reset`, `up R1`.
`create_hosts.py` can not be imported (it parses arguments at import), so its steps are done in `crawl.py`; `host_name.py` is imported.
