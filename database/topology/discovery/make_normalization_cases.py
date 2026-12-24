#!/usr/bin/env python3
"""Writes normalization_cases.json: input -> output for every function of topology-6-normalization.md §3-§4 (handoff 025), run by the C unit test (tests/zabbix_server/topology, beside which the file lies). One case file, three
implementations; the cases are written here, the forms-table rows are read from the spec file (so a new row of the table is a regenerate).

    python3 make_normalization_cases.py [--spec PATH]

A function is a key; each case is {"in": ..., "out": ...}. `null` is "no value". The groups:
  text_or_hex  §3  input: hex bytes of a Hex-STRING value, output: text or the hex form aa:bb:..
  clean        §4.5 input text (decoded), output the cleaned value
  name_key     §4.6 input a name, output the key
  neighbor_name_key  model §6.7.1 input a neighbor's name, output its name key (C and PHP read this table)
  numeric_id   §4.7 input text, output an integer
  port_mac     §4.8 input {"mac", "ports": [macs of the Device's ports]}, output the 0-based index of the one port that has it
  ip_text      §4.3 input an address in any spelling, output the canonical text
  row          §5 input a NEIGHBORS row (snapshot field names), output the normalized row or null when the row is skipped (invalid identity)\n  placeholder  §4.1 input a MAC text, output its normal form when it is a placeholder MAC (zeros, ff) else null; checked through the row: valid, kept, loc_chassis dropped\n  man_addrs    §4.4 input the space-separated `rem_man_addrs` entries, output the management address text or null
  cdp_id       §4.9, §4.10 input a decoded CDP device id, output ["mac", mac] | ["none"] | ["name", text] (a default name) | ["key", device name key]
  local_port   model §6.7.6 input {"name", "ports": [{if_index, name?, descr?, mac?}], "row": {if_index? loc_port_num loc_port_id loc_port_id_type loc_port_desc}},
               output {"if_index": n|null, "reason": null|name_on_several_ports|if_index_missing|no_ports}
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gen_port_name_forms as forms  # noqa: E402

cases = {
    "text_or_hex": [
        {"in": "74 65 73 74", "out": "test"},
        {"in": "74 65 73 74 00", "out": "test"},
        {"in": "74 65 73 74 00 00 00", "out": "test"},
        {"in": "74 65 00 73 74", "out": "74:65:00:73:74"},
        {"in": "74 65 09 73 74", "out": "te\tst"},
        {"in": "74 65 0a 73 74", "out": "74:65:0a:73:74"},
        {"in": "c3 a4 e2 82 ac", "out": "ä€"},
        {"in": "61 ff 62", "out": "61:ff:62"},
        {"in": "74 65 73 74 20", "out": "test "},
        {"in": "74 65 7f 73", "out": "74:65:7f:73"},
        {"in": "74 65 6e 67 69 67 61 62 69 74 65 74 68 65 72 6e 65 74 31 2f 31 2f 31 00", "out": "tengigabitethernet1/1/1"},
        {"in": "", "out": ""},
        {"in": "00", "out": ""},
    ],
    "clean": [
        {"in": "plain", "out": "plain"},
        {"in": "  a b  ", "out": "a b"},
        {"in": "\t a \r\n", "out": "a"},
        {"in": "a\u0000", "out": "a"},
        {"in": "a\u0000\u0000", "out": "a"},
        # §4.5 step 5 (0.12): repeat until the value does not change
        {"in": "\"\"a\"\"", "out": "a"},
        {"in": "\"a\u0000\"", "out": "a"},
        {"in": "\u201c\"a\"\u201d", "out": "a"},
        {"in": "' \"a\" '", "out": "a"},
        {"in": "a  b", "out": "a  b"},
        {"in": "\"x\"", "out": "x"},
        {"in": "'x'", "out": "x"},
        {"in": "“x”", "out": "x"},
        {"in": "  \" x \"  ", "out": "x"},
        {"in": "\"\"", "out": None},
        {"in": "\"  \"", "out": None},
        {"in": "\"x", "out": "\"x"},
        {"in": "x\"", "out": "x\""},
        {"in": "“x\"", "out": "“x\""},
        # §4.5 step 5 (0.12): the quotes of a pair inside a pair go too
        {"in": "\"'x'\"", "out": "x"},
        {"in": "\"\"x\"\"", "out": "x"},
        {"in": "“GigabitEthernet1/0/1”", "out": "GigabitEthernet1/0/1"},
        {"in": "", "out": None},
        {"in": " \t\n ", "out": None},
        {"in": "a\"b", "out": "a\"b"},
        {"in": "ä€ ", "out": "ä€"},
    ],
    "name_key": [
        # the examples of §4.6
        {"in": "GigabitEthernet0/0/1", "out": "gi0/0/1"},
        {"in": "gi0/0/1", "out": "gi0/0/1"},
        # §4.6 step 3 (0.12): white space after leading letters and hyphens
        {"in": "Port-channel 1", "out": "po1"},
        {"in": "port-channel  10", "out": "po10"},
        {"in": "Eth-Trunk 1", "out": "eth-trunk1"},
        {"in": "GE0/0/1", "out": "gi0/0/1"},
        {"in": "XGigabitEthernet0/0/1", "out": "xge0/0/1"},
        {"in": "TenGigabitEthernet1/1/1\u0000", "out": "te1/1/1"},
        {"in": "Ethernet 0/49", "out": "et0/49"},
        {"in": "Eth1/1", "out": "et1/1"},
        {"in": "ge-0/0/1", "out": "ge-0/0/1"},
        {"in": "Eth-Trunk1", "out": "eth-trunk1"},
        {"in": "Port-channel10", "out": "po10"},
        {"in": "“GigabitEthernet1/0/1”", "out": "gi1/0/1"},
        {"in": "1/1/1", "out": "1/1/1"},
        # the other steps
        {"in": "  Gi0/1 ", "out": "gi0/1"},
        {"in": "GigabitEthernet 0/1", "out": "gi0/1"},
        {"in": "Ethernet  0/49", "out": "et0/49"},
        {"in": "Ethernet\t0/49", "out": "et0/49"},
        {"in": "port 1", "out": "port1"},
        {"in": "port-001", "out": "port-001"},
        {"in": "Port 1", "out": "port1"},
        {"in": "Vlan 10", "out": "vlan10"},
        {"in": "Management1", "out": "management1"},
        {"in": "mgmt1/1/1", "out": "mgmt1/1/1"},
        {"in": "ethernet", "out": "ethernet"},
        {"in": "Ethernet", "out": "ethernet"},
        {"in": "ethernetx1", "out": "ethernetx1"},
        {"in": "GigabitEthernet", "out": "gigabitethernet"},
        {"in": "GigabitEthernet-1", "out": "gigabitethernet-1"},
        {"in": "ge 0/0/1", "out": "gi0/0/1"},
        {"in": "G 0/1", "out": "g0/1"},
        {"in": "G0/1 2", "out": "g0/1 2"},
        {"in": "a b 1", "out": "a b 1"},
        {"in": "ÄBC1", "out": "Äbc1"},
        {"in": "äbc 1", "out": "äbc 1"},
        {"in": "1 Gi", "out": "1 gi"},
        {"in": "10GE1/0/1", "out": "10ge1/0/1"},
        {"in": "twentyfivegige1/0/1", "out": "twe1/0/1"},
        {"in": "TwentyFiveGigabitEthernet1/0/1", "out": "twe1/0/1"},
        {"in": "\"Gi0/1\"", "out": "gi0/1"},
        {"in": "", "out": None},
        {"in": "\"\"", "out": None},
    ],
    "numeric_id": [
        {"in": "1", "out": 1},
        {"in": "01", "out": 1},
        {"in": "0001", "out": 1},
        {"in": "101", "out": 101},
        {"in": "0", "out": None},
        {"in": "00", "out": None},
        {"in": "2147483647", "out": 2147483647},
        {"in": "2147483648", "out": None},
        {"in": "0000000001", "out": 1},
        {"in": "00000000001", "out": None},
        {"in": "12345678901", "out": None},
        {"in": "12a", "out": None},
        {"in": " 12 ", "out": 12},
        {"in": "\"12\"", "out": 12},
        {"in": "-1", "out": None},
        {"in": "+1", "out": None},
        {"in": "1.5", "out": None},
        {"in": "", "out": None},
        {"in": "１２", "out": None},
        {"in": "1/1", "out": None},
    ],
    "port_mac": [
        {"in": {"mac": "aa:bb:cc:00:00:01", "ports": ["aa:bb:cc:00:00:01", "aa:bb:cc:00:00:02"]}, "out": 0},
        {"in": {"mac": "aa:bb:cc:00:00:02", "ports": ["aa:bb:cc:00:00:01", "aa:bb:cc:00:00:02"]}, "out": 1},
        {"in": {"mac": "aa:bb:cc:00:00:01", "ports": ["aa:bb:cc:00:00:01", "aa:bb:cc:00:00:01"]}, "out": None},
        {"in": {"mac": "aa:bb:cc:00:00:01", "ports": ["aa:bb:cc:00:00:01", "aa:bb:cc:00:00:01", "aa:bb:cc:00:00:03"]}, "out": None},
        {"in": {"mac": "00:00:00:00:00:00", "ports": ["00:00:00:00:00:00", "aa:bb:cc:00:00:02"]}, "out": None},
        {"in": {"mac": "aa:bb:cc:00:00:09", "ports": ["aa:bb:cc:00:00:01"]}, "out": None},
        {"in": {"mac": "aa:bb:cc:00:00", "ports": ["aa:bb:cc:00:00"]}, "out": None},
        {"in": {"mac": "", "ports": ["", ""]}, "out": None},
        {"in": {"mac": "aa:bb:cc:00:00:01", "ports": ["", "aa:bb:cc:00:00:01"]}, "out": 1},
        {"in": {"mac": "not a mac", "ports": ["not a mac"]}, "out": None},
        {"in": {"mac": "aa:bb:cc:00:00:01", "ports": []}, "out": None},
        {"in": {"mac": "ff:ff:ff:ff:ff:ff", "ports": ["ff:ff:ff:ff:ff:ff", "aa:bb:cc:00:00:02"]}, "out": None},
        {"in": {"mac": "ff:ff:ff:ff:ff:ff", "ports": ["ff:ff:ff:ff:ff:ff"]}, "out": None},
        {"in": {"mac": "FF:FF:FF:FF:FF:FF", "ports": ["FF:FF:FF:FF:FF:FF"]}, "out": None},
        {"in": {"mac": "00:00:00:00:00:00", "ports": ["00:00:00:00:00:00"]}, "out": None},
        {"in": {"mac": "aa:bb:cc:00:00:02", "ports": ["ff:ff:ff:ff:ff:ff", "aa:bb:cc:00:00:02"]}, "out": 1},
    ],
    "ip_text": [
        {"in": "10.0.0.1", "out": "10.0.0.1"},
        {"in": "2001:db8::1", "out": "2001:db8::1"},
        {"in": "2001:DB8:0:0:0:0:0:1", "out": "2001:db8::1"},
        {"in": "2001:db8:0:0:1:0:0:1", "out": "2001:db8::1:0:0:1"},
        {"in": "2001:db8:0:1:1:1:1:1", "out": "2001:db8:0:1:1:1:1:1"},
        {"in": "::1", "out": "::1"},
        {"in": "::", "out": "::"},
        {"in": "::169.254.2.122", "out": "::a9fe:27a"},
        {"in": "::ffff:10.0.0.1", "out": "::ffff:a00:1"},
        {"in": "fe80::0:0:1", "out": "fe80::1"},
        {"in": "1:0:0:2:0:0:0:3", "out": "1:0:0:2::3"},
        {"in": "10.0.0", "out": None},
        {"in": "300.1.1.1", "out": None},
        {"in": "hello", "out": None},
        {"in": "", "out": None},
    ],
}


def _ports(*specs):
    return [dict({"if_index": i}, **{k: v for k, v in zip(("name", "descr", "mac"), rest) if v is not None}) for i, *rest in specs]


P3 = _ports((1, "Gi0/1", "GigabitEthernet0/1", "02:00:00:00:00:01"), (2, "Gi0/2", "GigabitEthernet0/2", "02:00:00:00:00:02"), (3, "Te1/0/1", "TenGigabitEthernet1/0/1", "02:00:00:00:00:03"))
SHARED_MAC = _ports((1, "p1", "d1", "aa:aa:aa:aa:aa:aa"), (2, "p2", "d2", "aa:aa:aa:aa:aa:aa"), (3, "p3", "d3", "02:00:00:00:00:03"))
DUP = _ports((1, "Eth1", None, None), (2, "eth1", None, None), (3, "Eth3", "uplink", None))
ZERO = _ports((1, "p1", None, "00:00:00:00:00:00"), (2, "p2", None, "00:00:00:00:00:00"))


def lp(name, ports, row, ok=None, reason=None):
    return {"in": {"name": name, "ports": ports, "row": row}, "out": {"if_index": ok, "reason": reason}}


cases["man_addrs"] = [
    {"in": "lldp:1.4.10.0.0.9", "out": "10.0.0.9"},
    {"in": "lldp:1.10.0.0.9", "out": "10.0.0.9"},
    {"in": "lldp:1.5.10.0.0.9.0", "out": "10.0.0.9"},
    {"in": "lldp:1.6.10.0.0.9.0.0", "out": None},
    {"in": "lldp:1.3.10.0.0.1", "out": None},
    {"in": "lldp:1.4.10.0.0.256", "out": None},
    {"in": "lldp:2.16.32.1.13.184.0.0.0.0.0.0.0.0.0.0.0.1", "out": "2001:db8::1"},
    {"in": "lldp:2.32.1.13.184.0.0.0.0.0.0.0.0.0.0.0.1", "out": "2001:db8::1"},
    {"in": "lldp:2.16.0.0.0.0.0.0.0.0.0.0.0.0.10.0.0.1", "out": "::a00:1"},
    {"in": "lldp:2.4.10.0.0.1", "out": None},
    {"in": "lldp:6.6.2.0.0.0.0.1", "out": None},
    {"in": "lldp:7.4.10.0.0.1", "out": None},
    {"in": "lldp:1.4.10.0.0.5 lldp:1.4.10.0.0.20", "out": "10.0.0.5"},
    {"in": "lldp:2.16.32.1.13.184.0.0.0.0.0.0.0.0.0.0.0.1 lldp:1.4.10.0.0.5", "out": "10.0.0.5"},
    {"in": "lldp:6.6.2.0.0.0.0.1 lldp:1.4.10.0.0.5", "out": "10.0.0.5"},
    {"in": "lldp:2.16.32.1.13.184.0.0.0.0.0.0.0.0.0.0.0.1 lldp:2.16.32.1.13.184.0.0.0.0.0.0.0.0.0.0.0.2", "out": "2001:db8::1"},
    {"in": "cdp:1:c0:a8:01:0b", "out": "192.168.1.11"},
    {"in": "cdp:1:C0:A8:01:0B", "out": "192.168.1.11"},
    {"in": "cdp:65535:", "out": None},
    {"in": "cdp:1:c0:a8:01", "out": None},
    {"in": "cdp:1:c0:a8:01:0b:00", "out": None},
    {"in": "cdp:20:20:01:0d:b8:00:00:00:00:00:00:00:00:00:00:00:01", "out": None},
    {"in": "cdp:65535: cdp:1:0a:00:00:07", "out": "10.0.0.7"},
    {"in": "cdp:20:20:01:0d:b8:00:00:00:00:00:00:00:00:00:00:00:01 cdp:1:0a:00:00:07", "out": "10.0.0.7"},
    {"in": "cdp:1:0a:00:00:07 cdp:20:20:01:0d:b8:00:00:00:00:00:00:00:00:00:00:00:01", "out": "10.0.0.7"},
    {"in": "lldp:1.4.10.0.0.9 cdp:1:0a:00:00:07", "out": "10.0.0.9"},
    {"in": "", "out": None},
    {"in": "junk lldp:1.x", "out": None},
]
# Placeholder MAC (normalization §4.1, §6): every input form of the MAC, both placeholders, both cases; the row stays valid (§5), the value is kept in its normal form, and
# loc_chassis is dropped (the reporter has none). "form" is the text as the step passes it on (6 binary octets reach ingest as the hex form `ff:ff:..`).
_PH = []
for _normal in ("00:00:00:00:00:00", "ff:ff:ff:ff:ff:ff"):
    _o = _normal.split(":")
    for _form in (_normal, _normal.upper(), "".join(_o), "".join(_o).upper(), "-".join(_o), "-".join(_o).upper(), _o[0] + _o[1] + "." + _o[2] + _o[3] + "." + _o[4] + _o[5], (_o[0] + _o[1] + "." + _o[2] + _o[3] + "." + _o[4] + _o[5]).upper(),
                  ":".join(x.lstrip("0") or "0" for x in _o)):
        _PH.append({"in": _form, "out": _normal})
cases["placeholder"] = _PH + [{"in": "aa:bb:cc:00:00:01", "out": None}, {"in": "00:00:00:00:00:01", "out": None}, {"in": "fe:ff:ff:ff:ff:ff", "out": None}]
cases["row"] = [
    {"in": {"rem_chassis_type": "macAddress", "rem_chassis": "aa:bb:cc:00:00:01", "rem_sysname": "a"}, "out": {"rem_chassis_type": "macAddress", "rem_chassis": "aa:bb:cc:00:00:01", "rem_sysname": "a"}},
    {"in": {"rem_chassis_type": "macAddress", "rem_chassis": "aa:bb:cc:00:00", "rem_sysname": "a"}, "out": {"rem_chassis_type": "macAddress", "rem_chassis": "aa:bb:cc:00:00", "rem_sysname": "a", "chassis_invalid": True}},      # 2.112: a chassis id of type macAddress shaped like a MAC with the wrong number of octets is no hardware ID: the row stays
    {"in": {"rem_chassis_type": "macAddress", "rem_chassis": "AA-BB-CC-00-00-01-02", "rem_sysname": "a"}, "out": {"rem_chassis_type": "macAddress", "rem_chassis": "AA-BB-CC-00-00-01-02", "rem_sysname": "a", "chassis_invalid": True}},
    {"in": {"rem_chassis_type": "macAddress", "rem_chassis": "AA-BB-CC-00-00-0A"}, "out": {"rem_chassis_type": "macAddress", "rem_chassis": "aa:bb:cc:00:00:0a"}},
    {"in": {"rem_chassis_type": "somethingElse", "rem_chassis": " aa:bb:cc:00:00 ", "rem_sysname": "a"}, "out": {"rem_chassis_type": "somethingElse", "rem_chassis": "aa:bb:cc:00:00", "rem_sysname": "a"}},
    {"in": {"rem_chassis_type": "local", "rem_chassis": "\"sw-1\"\u0000"}, "out": {"rem_chassis_type": "local", "rem_chassis": "sw-1"}},
    {"in": {"rem_chassis": "aa:bb:cc:00:00:99:11"}, "out": {"rem_chassis": "aa:bb:cc:00:00:99:11"}},
    {"in": {"rem_port_type": "macAddress", "rem_port": "00:11:22", "rem_sysname": "a"}, "out": None},
    {"in": {"rem_port_type": "interfaceAlias", "rem_port": "00:11:22", "rem_sysname": "a"}, "out": {"rem_port_type": "interfaceAlias", "rem_port": "00:11:22", "rem_sysname": "a"}},
    {"in": {"rem_chassis_type": "networkAddress", "rem_chassis": "10.0.0.9", "rem_sysname": "a"}, "out": {"rem_chassis_type": "networkAddress", "rem_chassis": "10.0.0.9", "rem_sysname": "a"}},
]
# §4.1 (0.12): 6 groups of 1 or 2 hex digits separated by `:` are a MAC (net-snmp prints `0:c:29:a:b:c`); a group of 1 digit gets a leading 0
cases["row"].append({"in": {"rem_chassis_type": "macAddress", "rem_chassis": "0:c:29:a:b:c", "rem_sysname": "a"}, "out": {"rem_chassis_type": "macAddress", "rem_chassis": "00:0c:29:0a:0b:0c", "rem_sysname": "a"}})
cases["row"].append({"in": {"rem_chassis_type": "macAddress", "rem_chassis": "0:c:29:a:b", "rem_sysname": "a"}, "out": {"rem_chassis_type": "macAddress", "rem_chassis": "0:c:29:a:b", "rem_sysname": "a", "chassis_invalid": True}})
# §4.1 (0.13): one separator in a value: ':' and '-' mixed, or a group of 1 digit with '-', is not a MAC (text, left alone: no key of kind MAC, no invalid row)
cases["row"].append({"in": {"rem_chassis_type": "macAddress", "rem_chassis": "bf:41:c2-66-f5-e2", "rem_sysname": "a"}, "out": {"rem_chassis_type": "macAddress", "rem_chassis": "bf:41:c2-66-f5-e2", "rem_sysname": "a"}})
cases["row"].append({"in": {"rem_chassis_type": "macAddress", "rem_chassis": "0-c-29-a-b-c", "rem_sysname": "a"}, "out": {"rem_chassis_type": "macAddress", "rem_chassis": "0-c-29-a-b-c", "rem_sysname": "a"}})
cases["row"].append({"in": {"rem_chassis_type": "macAddress", "rem_chassis": "0c-29-0a-0b-0c-0d", "rem_sysname": "a"}, "out": {"rem_chassis_type": "macAddress", "rem_chassis": "0c:29:0a:0b:0c:0d", "rem_sysname": "a"}})
# §4.1 (0.33, D215): the last group of a value with '-' has two digits too; more than 16 groups are a wrong number of groups, not text
cases["row"].append({"in": {"rem_chassis_type": "macAddress", "rem_chassis": "f9-93-fe-8a-bb-7", "rem_sysname": "a"}, "out": {"rem_chassis_type": "macAddress", "rem_chassis": "f9-93-fe-8a-bb-7", "rem_sysname": "a"}})
cases["row"].append({"in": {"rem_chassis_type": "macAddress", "rem_chassis": ":".join(["0a"] * 17), "rem_sysname": "a"}, "out": {"rem_chassis_type": "macAddress", "rem_chassis": ":".join(["0a"] * 17), "rem_sysname": "a", "chassis_invalid": True}})
# §4.1, model §6.7.1 (task 066): a CDP device id in ANY MAC form is a hardware ID (the net-snmp form with 1-2 digit groups too); a placeholder in that form is a name
# of no use (no chassis key later); mixed separators are a name
cases["row"].append({"in": {"source": "cdp", "rem_sysname": "0:c:29:a:b:c", "rem_port": "Gi0/1"}, "out": {"source": "cdp", "rem_port": "Gi0/1", "rem_chassis": "00:0c:29:0a:0b:0c", "rem_chassis_type": "macAddress"}})
# 0.15 §4.9 step 1: a placeholder MAC as the CDP device id is no value: the claim has no device id
cases["row"].append({"in": {"source": "cdp", "rem_sysname": "0:0:0:0:0:0", "rem_port": "Gi0/1"}, "out": {"source": "cdp", "rem_port": "Gi0/1"}})
cases["row"].append({"in": {"source": "cdp", "rem_sysname": "204C9E6E08FE", "rem_port": "Gi0/1"}, "out": {"source": "cdp", "rem_port": "Gi0/1", "rem_chassis": "20:4c:9e:6e:08:fe", "rem_chassis_type": "macAddress"}})
cases["row"].append({"in": {"source": "cdp", "rem_sysname": "SEP001122334455", "rem_port": "Port 1"}, "out": {"source": "cdp", "rem_port": "Port 1", "rem_chassis": "00:11:22:33:44:55", "rem_chassis_type": "macAddress"}})
cases["row"].append({"in": {"source": "cdp", "rem_sysname": "Switch", "rem_port": "Gi0/1"}, "out": {"source": "cdp", "rem_sysname": "Switch", "rem_port": "Gi0/1"}})
cases["row"].append({"in": {"source": "lldp", "rem_sysname": "204C9E6E08FE"}, "out": {"source": "lldp", "rem_sysname": "204C9E6E08FE"}})
cases["row"].append({"in": {"source": "cdp", "rem_sysname": "0:c:29-a-b-c", "rem_port": "Gi0/1"}, "out": {"source": "cdp", "rem_sysname": "0:c:29-a-b-c", "rem_port": "Gi0/1"}})
# §4.1 (0.26, D84): 12 hex digits without separators, case ignored, are a MAC in the fields of "Applies to" (corpus F9: the port id of the ciena-sds as 12 hex digits)
cases["row"] += [
    {"in": {"rem_port_type": "macAddress", "rem_port": "001a2b3c4d5e", "rem_sysname": "a"}, "out": {"rem_port_type": "macAddress", "rem_port": "00:1a:2b:3c:4d:5e", "rem_sysname": "a"}},
    {"in": {"rem_port_type": "macAddress", "rem_port": "00AABBCCDDEE", "rem_sysname": "a"}, "out": {"rem_port_type": "macAddress", "rem_port": "00:aa:bb:cc:dd:ee", "rem_sysname": "a"}},
    {"in": {"rem_chassis_type": "macAddress", "rem_chassis": "001A2B3C4D5E", "rem_sysname": "a"}, "out": {"rem_chassis_type": "macAddress", "rem_chassis": "00:1a:2b:3c:4d:5e", "rem_sysname": "a"}},
    {"in": {"loc_chassis_type": "macAddress", "loc_chassis": "001a2b3c4d5e", "rem_sysname": "a"}, "out": {"loc_chassis_type": "macAddress", "loc_chassis": "00:1a:2b:3c:4d:5e", "rem_sysname": "a"}},
    {"in": {"mac": "001a2b3c4d5e", "name": "p1"}, "out": {"mac": "00:1a:2b:3c:4d:5e", "name": "p1"}},
    # the 4 rows of the corpus (F9, ciena-sds): the port id of the subtype macAddress as 12 hex digits as the device sends it
    {"in": {"rem_chassis_type": "macAddress", "rem_chassis": "609C9F7FA480", "rem_port_type": "macAddress", "rem_port": "609C9F7FA496", "rem_sysname": "CC"}, "out": {"rem_chassis_type": "macAddress", "rem_chassis": "60:9c:9f:7f:a4:80", "rem_port_type": "macAddress", "rem_port": "60:9c:9f:7f:a4:96", "rem_sysname": "CC"}},
    {"in": {"rem_chassis_type": "macAddress", "rem_chassis": "CC4E24991C00", "rem_port_type": "macAddress", "rem_port": "CC4E24991C09", "rem_sysname": "MLXe-Lanc"}, "out": {"rem_chassis_type": "macAddress", "rem_chassis": "cc:4e:24:99:1c:00", "rem_port_type": "macAddress", "rem_port": "cc:4e:24:99:1c:09", "rem_sysname": "MLXe-Lanc"}},
    # a placeholder in this form is a valid value, never an identity (the placeholder group checks the rest)
    {"in": {"mac": "000000000000", "name": "p1"}, "out": {"mac": "00:00:00:00:00:00", "name": "p1"}},
    {"in": {"loc_chassis_type": "macAddress", "loc_chassis": "ffffffffffff", "rem_sysname": "a"}, "out": {"loc_chassis_type": "macAddress", "rem_sysname": "a"}},
    # not a MAC: another subtype, no subtype, another length stay text, left alone (no invalid row)
    {"in": {"rem_port_type": "interfaceName", "rem_port": "001a2b3c4d5e", "rem_sysname": "a"}, "out": {"rem_port_type": "interfaceName", "rem_port": "001a2b3c4d5e", "rem_sysname": "a"}},
    {"in": {"rem_port": "001a2b3c4d5e", "rem_sysname": "a"}, "out": {"rem_port": "001a2b3c4d5e", "rem_sysname": "a"}},
    {"in": {"rem_chassis": "001a2b3c4d5e", "rem_sysname": "a"}, "out": {"rem_chassis": "001a2b3c4d5e", "rem_sysname": "a"}},
    {"in": {"loc_chassis": "001a2b3c4d5e", "rem_sysname": "a"}, "out": {"loc_chassis": "001a2b3c4d5e", "rem_sysname": "a"}},
    {"in": {"rem_port_type": "macAddress", "rem_port": "001a2b3c4d5", "rem_sysname": "a"}, "out": {"rem_port_type": "macAddress", "rem_port": "001a2b3c4d5", "rem_sysname": "a"}},
    {"in": {"rem_port_type": "macAddress", "rem_port": "001a2b3c4d5e6", "rem_sysname": "a"}, "out": {"rem_port_type": "macAddress", "rem_port": "001a2b3c4d5e6", "rem_sysname": "a"}},
    {"in": {"rem_port_type": "macAddress", "rem_port": "001a2b3c4d5g", "rem_sysname": "a"}, "out": {"rem_port_type": "macAddress", "rem_port": "001a2b3c4d5g", "rem_sysname": "a"}},
    {"in": {"rem_chassis_type": "local", "rem_chassis": "001a2b3c4d5e", "rem_sysname": "a"}, "out": {"rem_chassis_type": "local", "rem_chassis": "001a2b3c4d5e", "rem_sysname": "a"}},
]
cases["local_port"] = [
    lp("row with if_index is the local port, nothing is looked up", P3, {"if_index": 2, "loc_port_num": 9}, 2),
    lp("no PORTS rows at all", [], {"loc_port_num": 1}, None, "no_ports"),
    lp("step 1 interfaceName: loc_port_id against name", P3, {"loc_port_num": 99, "loc_port_id_type": "interfaceName", "loc_port_id": "Gi0/2"}, 2),
    lp("step 1 interfaceName: against the cleaned name", P3, {"loc_port_num": 99, "loc_port_id_type": "interfaceName", "loc_port_id": "Te1/0/1"}, 3),
    lp("step 1 macAddress: one port has the MAC", P3, {"loc_port_num": 99, "loc_port_id_type": "macAddress", "loc_port_id": "02:00:00:00:00:02"}, 2),
    lp("step 1 macAddress: a MAC on several ports is no match, goes on, then step 3 (loc_port_num is an ifIndex)", SHARED_MAC, {"loc_port_num": 2, "loc_port_id_type": "macAddress", "loc_port_id": "aa:aa:aa:aa:aa:aa"}, 2),
    lp("step 1 macAddress: a MAC on several ports and no other hint: unresolved", SHARED_MAC, {"loc_port_num": 9, "loc_port_id_type": "macAddress", "loc_port_id": "aa:aa:aa:aa:aa:aa"}, None, "if_index_missing"),
    lp("step 1 macAddress: the zero MAC is no match", ZERO, {"loc_port_num": 2, "loc_port_id_type": "macAddress", "loc_port_id": "00:00:00:00:00:00"}, 2),
    lp("step 1 local: a numeric id that is an ifIndex", P3, {"loc_port_num": 99, "loc_port_id_type": "local", "loc_port_id": "3"}, 3),
    lp("step 1 local: leading zeros", P3, {"loc_port_num": 99, "loc_port_id_type": "local", "loc_port_id": "03"}, 3),
    lp("step 1 local: not an ifIndex of the reporter, goes on and ends in step 3", P3, {"loc_port_num": 1, "loc_port_id_type": "local", "loc_port_id": "77"}, 1),
    lp("step 2 id against name when the subtype says nothing", P3, {"loc_port_num": 99, "loc_port_id": "Gi0/1"}, 1),
    lp("step 2 id against descr", P3, {"loc_port_num": 99, "loc_port_id": "GigabitEthernet0/2"}, 2),
    lp("step 2 description against name", P3, {"loc_port_num": 99, "loc_port_desc": "Gi0/1"}, 1),
    lp("step 2 description against descr", P3, {"loc_port_num": 99, "loc_port_desc": "TenGigabitEthernet1/0/1"}, 3),
    lp("step 2 cleaned names before the name key: an exact name wins over a key match", _ports((1, "Gi0/1", None, None), (2, "GigabitEthernet0/1", None, None)), {"loc_port_num": 9, "loc_port_id": "Gi0/1"}, 1),
    lp("step 2 name key: the long form against the short name", P3, {"loc_port_num": 99, "loc_port_id": "GigabitEthernet0/3 "}, None, "if_index_missing"),
    lp("step 2 name key: a long form id against a short name", P3, {"loc_port_num": 99, "loc_port_id": "TenGigabitEthernet1/0/1"}, 3),
    lp("step 2 name key: case and a space before the digit", P3, {"loc_port_num": 99, "loc_port_id": "gi 0/2"}, 2),
    lp("step 2 name key: the id is the long form, the port name the short one", _ports((5, "Gi0/5", None, None)), {"loc_port_num": 99, "loc_port_id": "GigabitEthernet0/5"}, 5),
    lp("step 2 cleaned names are case sensitive: Eth1 is the one port with that exact name", DUP, {"loc_port_num": 3, "loc_port_id": "Eth1"}, 1),
    lp("step 2 a name on several ports (name key only): dropped, step 3 is not tried", DUP, {"loc_port_num": 3, "loc_port_id": "ETH1 "}, None, "name_on_several_ports"),
    lp("step 2 several ports with the name key but the next comparison gives one port: that one wins", DUP, {"loc_port_num": 9, "loc_port_id": "eth1x", "loc_port_desc": "uplink"}, 3),
    lp("step 2 the exact (cleaned) comparison gives one port before the key is tried", _ports((1, "x", None, None), (2, "X", None, None)), {"loc_port_num": 1, "loc_port_id": "x"}, 1),
    lp("step 2 several ports by the name key only: name_on_several_ports", _ports((1, "Gi0/1", None, None), (2, "GigabitEthernet0/1", None, None)), {"loc_port_num": 1, "loc_port_id": "gigabitethernet0/1"}, None, "name_on_several_ports"),
    lp("step 2 an earlier comparison gives several ports, a later one gives one port that is not among them: that port wins (known limit)", _ports((1, "x", None, None), (2, "x", None, None), (3, "y", None, None)), {"loc_port_num": 1, "loc_port_id": "x", "loc_port_desc": "y"}, 3),
    lp("step 3 loc_port_num as an ifIndex when no name matches", P3, {"loc_port_num": 3, "loc_port_id": "nothing", "loc_port_desc": "else"}, 3),
    lp("step 3 only if no name of step 2 matches any port", _ports((1, "x1", None, None), (2, "X1", None, None), (3, "p3", None, None)), {"loc_port_num": 3, "loc_port_id": "x1"}, 1),
    lp("step 4 the ifIndex does not exist", P3, {"loc_port_num": 12, "loc_port_id": "nothing"}, None, "if_index_missing"),
    lp("step 4 no id, no description, the port number does not exist", P3, {"loc_port_num": 0}, None, "if_index_missing"),
    lp("step 4 a row with neither if_index nor loc_port_num", P3, {"loc_port_id": "nothing"}, None, "if_index_missing"),
]


cases["cdp_id"] = [
    # §4.9 step 1: the MAC forms of §4.1, 12 bare hex digits, SEP + 12 hex digits
    {"in": "a8:52:d4:53:11:00", "out": ["mac", "a8:52:d4:53:11:00"]},
    {"in": "A8-52-D4-53-11-00", "out": ["mac", "a8:52:d4:53:11:00"]},
    {"in": "a852.d453.1100", "out": ["mac", "a8:52:d4:53:11:00"]},
    {"in": "0:c:29:a:b:c", "out": ["mac", "00:0c:29:0a:0b:0c"]},
    {"in": "204c9e6e08fe", "out": ["mac", "20:4c:9e:6e:08:fe"]},
    {"in": "204C9E6E08FE", "out": ["mac", "20:4c:9e:6e:08:fe"]},
    {"in": "SEP001122334455", "out": ["mac", "00:11:22:33:44:55"]},
    {"in": "sep00112233445A", "out": ["mac", "00:11:22:33:44:5a"]},
    {"in": " \"SEP001122334455\" ", "out": ["mac", "00:11:22:33:44:55"]},
    # a placeholder MAC is no value
    {"in": "00:00:00:00:00:00", "out": ["none"]},
    {"in": "FF-FF-FF-FF-FF-FF", "out": ["none"]},
    {"in": "000000000000", "out": ["none"]},
    {"in": "SEPFFFFFFFFFFFF", "out": ["none"]},
    {"in": "", "out": ["none"]},
    # not a MAC: 11 or 13 hex digits, SEP with 11, a text with a hex tail
    {"in": "204c9e6e08f", "out": ["key", "204c9e6e08f"]},
    {"in": "204c9e6e08fe0", "out": ["key", "204c9e6e08fe0"]},
    {"in": "SEP00112233445", "out": ["key", "sep00112233445"]},
    {"in": "SEP-001122334455", "out": ["key", "sep-001122334455"]},
    # §4.9 step 3: the device name key (lower case, final parenthesis group, domain)
    {"in": "N9K-1(FDO2101X0AB)", "out": ["key", "n9k-1"]},
    {"in": "SW-X.lab", "out": ["key", "sw-x"]},
    {"in": "Core-SW1", "out": ["key", "core-sw1"]},
    {"in": "10.1.2.3", "out": ["key", "10.1.2.3"]},
    # §4.10: a default name is only a name (kind exact: equal after the device name key)
    {"in": "Switch", "out": ["name", "Switch"]},
    {"in": "switch", "out": ["name", "switch"]},
    {"in": "SWITCH.lab", "out": ["name", "SWITCH.lab"]},
    {"in": "Switch(FOC1234ABCD)", "out": ["name", "Switch(FOC1234ABCD)"]},
    {"in": "Router", "out": ["name", "Router"]},
    {"in": "Switch1", "out": ["key", "switch1"]},
    # 0.16: every exact row of default-names.tsv, a default name is only a name (the vendor in the comment)
    {"in": "Amnesiac", "out": ["name", "Amnesiac"]},          # Juniper
    {"in": "MikroTik", "out": ["name", "MikroTik"]},          # MikroTik
    {"in": "UBNT", "out": ["name", "UBNT"]},                  # Ubiquiti
    {"in": "HUAWEI", "out": ["name", "HUAWEI"]},              # Huawei
    {"in": "H3C", "out": ["name", "H3C"]},                    # H3C
    # the regex rows (HPE ArubaOS-Switch model names): a match and no match each
    {"in": "HP-2530-24G", "out": ["name", "HP-2530-24G"]},
    {"in": "HP-SW16", "out": ["key", "hp-sw16"]},
    {"in": "Aruba-2930F-24G-4SFPP", "out": ["name", "Aruba-2930F-24G-4SFPP"]},
    {"in": "aruba-core", "out": ["key", "aruba-core"]},
    # 0.16 / model 2.56: the dotted MAC of a name keeps its dots; a domain after it is cut (the code gives apa0b1.c2d3.e4f5 for APa0b1.c2d3.e4f5.lab); other domains are cut as before
    {"in": "APa0b1.c2d3.e4f5", "out": ["key", "apa0b1.c2d3.e4f5"]},
    {"in": "APa0b1.c2d3.e4f5.lab", "out": ["key", "apa0b1.c2d3.e4f5"]},
    {"in": "AP-7.lab", "out": ["key", "ap-7"]},
    {"in": "my-switch", "out": ["key", "my-switch"]},
]


def form_cases(table):
    """Every row of the forms table: the long form with a digit after it, in three spellings; and the same without a digit (no replacement)."""
    out = []
    for long_form, short_form in table:
        out.append({"in": "%s1/2" % long_form, "out": "%s1/2" % short_form})
        out.append({"in": "%s1/2" % long_form.upper(), "out": "%s1/2" % short_form})
        # white space is removed between the leading letters and hyphens and the first digit (§4.6 step 3, 0.12): "Port-channel 1" is "po1/2"-style too
        out.append({"in": "%s%s 1/2" % (long_form[0].upper(), long_form[1:]), "out": "%s1/2" % short_form})
        out.append({"in": "%s-1" % long_form, "out": "%s-1" % long_form})
        out.append({"in": long_form, "out": long_form})
    return out


# §4.12 (D200): a neighbor with no chassis, name and address that can match is known by the MAC of its port
cases["row"] += [
    {"in": {'rem_port': 'AA-BB-CC-DD-EE-02', 'rem_port_type': 'macAddress'}, "out": {'rem_port': 'aa:bb:cc:dd:ee:02', 'rem_port_type': 'macAddress', 'rem_chassis': 'aa:bb:cc:dd:ee:02', 'rem_chassis_type': 'macAddress'}},
    {"in": {'rem_port': 'AA-BB-CC-DD-EE-02', 'rem_port_type': 'macAddress', 'rem_chassis': '00:00:00:00:00:00', 'rem_chassis_type': 'local'}, "out": {'rem_port': 'aa:bb:cc:dd:ee:02', 'rem_port_type': 'macAddress', 'rem_chassis': 'aa:bb:cc:dd:ee:02', 'rem_chassis_type': 'macAddress'}},
    {"in": {'rem_port': 'AA-BB-CC-DD-EE-02', 'rem_port_type': 'macAddress', 'rem_chassis': 'ff:ff:ff:ff:ff:ff', 'rem_chassis_type': 'macAddress'}, "out": {'rem_port': 'aa:bb:cc:dd:ee:02', 'rem_port_type': 'macAddress', 'rem_chassis': 'aa:bb:cc:dd:ee:02', 'rem_chassis_type': 'macAddress'}},
    {"in": {'rem_port': 'AA-BB-CC-DD-EE-02', 'rem_port_type': 'macAddress', 'rem_sysname': '', 'rem_mgmt_ip': '169.254.1.1'}, "out": {'rem_port': 'aa:bb:cc:dd:ee:02', 'rem_port_type': 'macAddress', 'rem_chassis': 'aa:bb:cc:dd:ee:02', 'rem_chassis_type': 'macAddress', 'rem_mgmt_ip': '169.254.1.1'}},
    {"in": {'rem_port': 'AA-BB-CC-DD-EE-02', 'rem_port_type': 'macAddress', 'rem_chassis': 'aa:bb:cc:00:00:01', 'rem_chassis_type': 'macAddress'}, "out": {'rem_port': 'aa:bb:cc:dd:ee:02', 'rem_port_type': 'macAddress', 'rem_chassis': 'aa:bb:cc:00:00:01', 'rem_chassis_type': 'macAddress'}},
    {"in": {'rem_port': 'AA-BB-CC-DD-EE-02', 'rem_port_type': 'macAddress', 'rem_sysname': 'sw1'}, "out": {'rem_port': 'aa:bb:cc:dd:ee:02', 'rem_port_type': 'macAddress', 'rem_sysname': 'sw1'}},
    {"in": {'rem_port': 'AA-BB-CC-DD-EE-02', 'rem_port_type': 'macAddress', 'rem_mgmt_ip': '192.0.2.7'}, "out": {'rem_port': 'aa:bb:cc:dd:ee:02', 'rem_port_type': 'macAddress', 'rem_mgmt_ip': '192.0.2.7'}},
    {"in": {'rem_port': '00:00:00:00:00:00', 'rem_port_type': 'macAddress'}, "out": {'rem_port': '00:00:00:00:00:00', 'rem_port_type': 'macAddress'}},
    {"in": {'rem_port': '01:00:5e:00:00:01', 'rem_port_type': 'macAddress'}, "out": {'rem_port': '01:00:5e:00:00:01', 'rem_port_type': 'macAddress'}},
    {"in": {'rem_port': 'aa:bb:cc:dd:ee:02', 'rem_port_type': 'local'}, "out": {'rem_port': 'aa:bb:cc:dd:ee:02', 'rem_port_type': 'local'}},
]


# the name key of a neighbor's name (model §6.7.1 "Names"; the name is cleaned first, §4.5), the one of the run (C) and of the page (PHP)
cases["neighbor_name_key"] = [
    {"in": '"x"', "out": 'x'},
    {"in": '“SW-07”', "out": 'sw-07'},
    {"in": "'SW-X.lab'", "out": 'sw-x'},
    {"in": '""a""', "out": 'a'},
    {"in": '"SW-1.lab (x)"', "out": 'sw-1'},
    {"in": '  SW-X.Lab.Example (FDO1) ', "out": 'sw-x'},
    {"in": 'N9K-1(FDO2101X0AB)', "out": 'n9k-1'},
    {"in": 'APa0b1.c2d3.e4f5', "out": 'apa0b1.c2d3.e4f5'},
    {"in": 'APA0B1.C2D3.E4F5.lab', "out": 'apa0b1.c2d3.e4f5'},
    {"in": 'AP-7.lab', "out": 'ap-7'},
    {"in": '10.0.0.1', "out": '10.0.0.1'},
    {"in": '(serial)', "out": '(serial)'},
    {"in": 'a(b)c', "out": 'a(b)c'},
    {"in": 'a"b', "out": 'a"b'},
    {"in": '"', "out": '"'},
    {"in": '"  "', "out": ''},
    {"in": '', "out": ''},
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", default=forms.SPEC)
    a = ap.parse_args()
    table = forms.read_table(a.spec)
    cases["name_key"] += form_cases(table)
    with open(os.path.join(HERE, "..", "..", "..", "tests", "zabbix_server", "topology", "normalization_cases.json"), "w", encoding="utf-8") as fh:
        json.dump(cases, fh, indent=1, ensure_ascii=False)
        fh.write("\n")
    print({k: len(v) for k, v in cases.items()})


if __name__ == "__main__":
    main()
